"""Ollama client: streaming chat for speech, JSON-schema chat for bounded decisions.
Every call is written to the trace with its full prompt and raw output."""
import json
import os
import time
from pathlib import Path

import httpx

from core import pipeline
from core.trace import TRACE


THINK_BUDGET = 1024                           # extra tokens for models that always think first
_THINKERS_FILE = Path(os.environ.get("FRIENDALLY_RUNTIME", Path(__file__).resolve().parent.parent / "runtime")) / "models_thinking.json"
try:
    THINKERS = json.loads(_THINKERS_FILE.read_text(encoding="utf-8"))
except Exception:
    THINKERS = {}


USED_FILE = _THINKERS_FILE.with_name("models_used.json")   # every model loaded this session: unloaded on exit


def _save_thinkers():
    try:
        _THINKERS_FILE.write_text(json.dumps(THINKERS, indent=1), encoding="utf-8")
    except Exception:
        pass


class OllamaLLM:
    def __init__(self, host="http://localhost:11434"):
        self.host = host
        self.used = set()                 # models this session loaded into Ollama (kept loaded while it runs)
        try:
            USED_FILE.write_text("[]", encoding="utf-8")      # a new session: nothing loaded by us yet
        except Exception:
            pass
        self.num_ctx = 4096           # fixed per model: a different num_ctx makes Ollama reload the model
        self.client = httpx.AsyncClient(timeout=httpx.Timeout(600, connect=5))

    def _mark(self, model):
        """Remember a model this session keeps loaded, for core/exit_cleanup.py to unload when the app ends."""
        if model and model not in self.used:
            self.used.add(model)
            try:
                USED_FILE.write_text(json.dumps(sorted(self.used)), encoding="utf-8")
            except Exception:
                pass

    def _payload(self, model, messages, think=False, options=None, **extra):
        # think=False: quick replies, no reasoning traces (set llm.think: true in config to allow them).
        return {"model": model, "messages": messages, "think": bool(think), "keep_alive": -1,
                "options": {"num_ctx": self.num_ctx, **(options or {})}, **extra}

    async def always_thinks(self, model):
        """Some reasoning models (DeepSeek-R1) think before every answer even when thinking is off: the thinking uses
        up the reply's token budget and the reply comes back empty. Tested once per model (a few seconds), then
        remembered."""
        if model in THINKERS:
            return THINKERS[model]
        try:
            payload = self._payload(model, [{"role": "user", "content": "Say hi."}], False, stream=False,
                                    options={"num_predict": 40, "temperature": 0})
            if model not in self.used:
                payload["keep_alive"] = 0          # just a check: don't leave it in graphics memory
            r = await self.client.post(f"{self.host}/api/chat", json=payload, timeout=120)
            m = r.json().get("message", {})
            THINKERS[model] = bool((m.get("thinking") or "").strip()) or "<think>" in (m.get("content") or "")
        except Exception:
            return False
        _save_thinkers()
        TRACE("LLM", f"{model}: {'always thinks before answering' if THINKERS[model] else 'answers straight away'}")
        return THINKERS[model]

    async def stream_chat(self, model, messages, max_tokens=60, temperature=0.8, think=False, purpose="LLM", info=None):
        """Yields the reply in pieces. info (a dict, optional) gets "cut": True when the reply ran into max_tokens
        (it then ends in the middle of a sentence)."""
        if not think and await self.always_thinks(model):
            max_tokens += THINK_BUDGET                 # room to think, or the reply comes back empty
        self._mark(model)
        payload = self._payload(model, messages, think, stream=True,
                                options={"num_predict": max_tokens, "temperature": temperature})
        t0 = time.perf_counter()
        first, out, thinking, stopped_early = None, "", "", True
        try:
            async with self.client.stream("POST", f"{self.host}/api/chat", json=payload) as r:
                if r.status_code != 200:
                    raise RuntimeError(f"Ollama error {r.status_code}: {(await r.aread()).decode()[:300]}")
                async for line in r.aiter_lines():
                    if not line:
                        continue
                    data = json.loads(line)
                    msg = data.get("message", {})
                    thinking += msg.get("thinking") or ""
                    piece = msg.get("content")
                    if piece:
                        first = first or time.perf_counter()
                        out += piece
                        yield piece
                    if data.get("done"):
                        stopped_early = False
                        if info is not None:
                            info["cut"] = data.get("done_reason") == "length"
                        break
        finally:
            TRACE(purpose, f"{model}  first token {((first or time.perf_counter()) - t0) * 1000:.0f} ms, "
                           f"total {(time.perf_counter() - t0) * 1000:.0f} ms"
                           + ("  (stream closed early: sentence limit or interrupted)" if stopped_early else "")
                           + ("  (reached max_tokens: the last sentence is unfinished)" if (info or {}).get("cut") else ""),
                  model=model, options=payload["options"], think=payload["think"], messages=messages,
                  thinking=thinking or "(none)", output=out)
            pipeline.remember_sent(purpose, model, messages, out, time.perf_counter() - t0)

    async def json_chat(self, model, messages, schema, temperature=0.0, max_tokens=400, purpose="LLM-JSON"):
        if await self.always_thinks(model):
            max_tokens += THINK_BUDGET
        self._mark(model)
        payload = self._payload(model, messages, stream=False, format=schema,
                                options={"temperature": temperature, "num_predict": max_tokens})
        t0 = time.perf_counter()
        r = await self.client.post(f"{self.host}/api/chat", json=payload)
        if r.status_code != 200:
            TRACE(purpose, f"{model} ERROR {r.status_code}", messages=messages, error=r.text[:500])
            raise RuntimeError(f"Ollama error {r.status_code}: {r.text[:300]}")
        raw = r.json()["message"]["content"]
        TRACE(purpose, f"{model}  {(time.perf_counter() - t0) * 1000:.0f} ms", model=model,
              messages=messages, schema=schema, output=raw)
        pipeline.remember_sent(purpose, model, messages, raw, time.perf_counter() - t0)
        return json.loads(raw)

    async def embed(self, model, texts, cpu=True, purpose="EMBED"):
        """Embedding vectors for `texts` from an Ollama embedding model. cpu=True keeps it off the graphics card
        (num_gpu 0): a small embedding model is fast enough on the processor and saves graphics memory."""
        self._mark(model)
        payload = {"model": model, "input": list(texts), "keep_alive": -1,
                   "options": {"num_gpu": 0} if cpu else {}}
        t0 = time.perf_counter()
        r = await self.client.post(f"{self.host}/api/embed", json=payload)
        if r.status_code != 200:
            raise RuntimeError(f"Ollama embed error {r.status_code}: {r.text[:300]}")
        vecs = r.json()["embeddings"]
        TRACE(purpose, f"{model} {len(texts)} text(s) in {(time.perf_counter() - t0) * 1000:.0f} ms"
              f"{' (processor)' if cpu else ''}")
        return vecs

    async def warm(self, model):
        self._mark(model)
        await self.client.post(f"{self.host}/api/chat",
                               json={"model": model, "messages": [], "keep_alive": -1,
                                     "options": {"num_ctx": self.num_ctx}})

    async def unload(self, model):
        """Free a model's GPU memory now (it reloads automatically on next use)."""
        try:
            await self.client.post(f"{self.host}/api/generate", json={"model": model, "keep_alive": 0})
            self.used.discard(model)
            USED_FILE.write_text(json.dumps(sorted(self.used)), encoding="utf-8")
        except Exception:
            pass

    async def pull(self, model, progress=lambda pct: None):
        """Download a model into Ollama (resumes if interrupted). progress(percent) as it goes."""
        async with self.client.stream("POST", f"{self.host}/api/pull", json={"model": model},
                                      timeout=httpx.Timeout(None, connect=5)) as r:
            async for line in r.aiter_lines():
                if not line:
                    continue
                m = json.loads(line)
                if m.get("error"):
                    raise RuntimeError(m["error"])
                if m.get("total"):
                    progress(round(100 * m.get("completed", 0) / m["total"]))
                if m.get("status") == "success":
                    return True
        return False

    async def list_models(self):
        try:
            r = await self.client.get(f"{self.host}/api/tags")
            return sorted(m["name"] for m in r.json().get("models", []))
        except Exception:
            return []

    async def available(self):
        try:
            await self.client.get(f"{self.host}/api/version")
            return True
        except Exception:
            return False
