"""Download everything FriendAlly needs and choose quality settings for this computer (run by setup.bat).

Safe to run again: finished downloads are skipped and interrupted ones resume.

    .venv\\Scripts\\python tools\\setup_models.py [--tier high|standard|basic]

What it fetches:
    Ollama models   qwen3.5:4b (the brain), frozenlab/qwen3-asr:0.6b (hearing if Phonon-2 fails),
                    embeddinggemma:300m (finds memories by meaning, 621 MB, runs on the processor)
    Kokoro          the fast voice (~350 MB)
    MuseTalk 1.5    lip-sync code (pinned version) and weights (~4 GB), face landmark models
    Phonon-2        hearing, runs on the processor (~164 MB; if it fails, Qwen3-ASR hears instead)
    Qwen3-TTS       the emotional voice, only for 16 GB+ graphics cards (~4.5 GB)
    MeYouTalk       its word aligner (Qwen3-ForcedAligner, ~1.8 GB) and speech tools (Rhubarb Lip Sync, ~90 MB)
Optional, asked at the end (only for making your own): MeYouTalk's mouth-shape model (Fast ~17 GB or Best ~33 GB;
also download_mouth_model.bat) and the idle-video studio's models (~16 GB; also download_idle_video_models.bat).

A local downloads folder (FriendAlly\\downloads, or the FRIENDALLY_DOWNLOADS environment variable) is used instead of
the internet for whatever it holds (see downloads\\README.txt): MuseTalk, phonon-2, the aligner, Rhubarb and the
mouth-shape model are linked or copied from it. The shared caches (Ollama, Hugging Face, uv) need nothing.

Every model has its own licence from its developer: before downloading, setup lists the models and where they come
from, says how to find their licences, and asks you to agree (1) or stop (2). FriendAlly makes no statement about
what any licence says. --accept-licences agrees without asking (only once you have read them).
"""
import argparse
import io
import os
import shutil
import subprocess
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")   # Windows without developer mode: fine
os.environ.setdefault("HF_HUB_VERBOSITY", "error")                # no "set a HF_TOKEN" nagging
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT))
import gpu_tier  # noqa: E402
from core import model_licences  # noqa: E402

MUSETALK = ROOT / "avatar_studio" / "MuseTalk"
MUSETALK_COMMIT = "0a89dec45a0192b824e3cf4daf96c239440c5ed8"
VIDEO_PY = ROOT / ".venv-video" / "Scripts" / "python.exe"
OLLAMA_MODELS = ["qwen3.5:4b", "frozenlab/qwen3-asr:0.6b", "embeddinggemma:300m"]
PHONON = ROOT / "models" / "phonon-2"
QWEN_TTS = "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign"
QWEN_CLONE = "Qwen/Qwen3-TTS-12Hz-1.7B-Base"
LOCAL = Path(os.environ.get("FRIENDALLY_DOWNLOADS") or ROOT / "downloads")


def link_or_copy(src, dst):
    """A hard link (same drive: no extra space), else a copy; a file already there (same size) is kept."""
    if os.path.isfile(dst) and os.path.getsize(dst) == os.path.getsize(src):
        return dst
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)
    return dst


def from_local(name, target):
    """Use downloads\\<name> (a finished copy) instead of the internet. True when it was there."""
    src = LOCAL / name
    if not src.is_dir():
        return False
    print(f"   from {src}", flush=True)
    shutil.copytree(src, target, copy_function=link_or_copy, dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("__pycache__"))
    return True


def step(n, total, text):
    print(f"\n[{n}/{total}] {text}", flush=True)


def retry(what, fn, tries=3):
    for i in range(tries):
        try:
            return fn()
        except Exception as e:                       # network hiccups: try again (downloads resume)
            print(f"   {what}: {e}" + ("  - trying again" if i < tries - 1 else ""), flush=True)
            time.sleep(3)
    raise RuntimeError(f"{what} failed")


# ---- Ollama -------------------------------------------------------------------------------------------------
def ollama_exe():
    found = shutil.which("ollama")
    if found:
        return found
    p = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe"
    return str(p) if p.exists() else None


def ollama_up():
    try:
        urllib.request.urlopen("http://localhost:11434/api/version", timeout=3).read()
        return True
    except Exception:
        return False


def ollama_models():
    exe = ollama_exe()
    if not exe:
        raise RuntimeError("Ollama isn't installed. Get it from https://ollama.com/download and run setup again.")
    if not ollama_up():
        subprocess.Popen([exe, "serve"], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        for _ in range(30):
            if ollama_up():
                break
            time.sleep(1)
    import json
    have = {t["name"] for t in json.loads(urllib.request.urlopen("http://localhost:11434/api/tags", timeout=10)
                                          .read()).get("models", [])}
    for m in OLLAMA_MODELS:
        if m in have or f"{m}:latest" in have:       # never re-pull: that would update a model already in use
            print(f"   {m}: already there", flush=True)
            continue
        print(f"   ollama pull {m}", flush=True)
        if subprocess.run([exe, "pull", m]).returncode != 0:
            raise RuntimeError(f"ollama pull {m} failed")


# ---- Hugging Face ---------------------------------------------------------------------------------------------
def hf_snapshot(repo, **kw):
    from huggingface_hub import snapshot_download
    return retry(repo, lambda: snapshot_download(repo, **kw))


def hf_file(repo, files, local_dir):
    from huggingface_hub import hf_hub_download
    for f in files:
        retry(f"{repo}/{f}", lambda f=f: hf_hub_download(repo, f, local_dir=str(local_dir)))


def kokoro():
    hf_snapshot("hexgrad/Kokoro-82M", allow_patterns=["config.json", "kokoro-v1_0.pth", "voices/*.pt"])


def musetalk_code():
    if (MUSETALK / "musetalk").is_dir():
        print("   already there", flush=True)
        return
    if from_local("MuseTalk", MUSETALK):                  # its code and weights
        return
    url = f"https://codeload.github.com/TMElyralab/MuseTalk/zip/{MUSETALK_COMMIT}"
    data = retry("MuseTalk code", lambda: urllib.request.urlopen(url, timeout=120).read())
    tmp = MUSETALK.with_name("MuseTalk.download")
    shutil.rmtree(tmp, ignore_errors=True)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        z.extractall(tmp)
    inner = next(tmp.iterdir())                      # MuseTalk-<commit>/
    models = MUSETALK / "models"                     # keep weights from an earlier, interrupted setup
    if models.exists():
        shutil.move(str(models), str(inner / "models"))
    shutil.rmtree(MUSETALK, ignore_errors=True)
    inner.rename(MUSETALK)
    shutil.rmtree(tmp, ignore_errors=True)


def musetalk_weights():
    m = MUSETALK / "models"
    if not (LOCAL / "MuseTalk" / "models").is_dir():      # else musetalk_code brought them
        musetalk_hf_weights(m)
    print("   face landmark models...", flush=True)
    code = ("import face_alignment as F; F.FaceAlignment(F.LandmarksType.TWO_D, device='cpu', compile=False); "
            "print('   ok')")
    if subprocess.run([str(VIDEO_PY), "-c", code]).returncode != 0:
        raise RuntimeError("face landmark models failed")


def musetalk_hf_weights(m):
    hf_file("TMElyralab/MuseTalk", ["musetalkV15/unet.pth", "musetalkV15/musetalk.json"], m)
    hf_file("stabilityai/sd-vae-ft-mse", ["config.json", "diffusion_pytorch_model.bin"], m / "sd-vae")
    hf_file("openai/whisper-tiny", ["config.json", "pytorch_model.bin", "preprocessor_config.json"], m / "whisper")
    hf_file("ManyOtherFunctions/face-parse-bisent", ["79999_iter.pth", "resnet18-5c106cde.pth"], m / "face-parse-bisent")
    hf_snapshot("madebyollin/taesd", allow_patterns=["config.json", "diffusion_pytorch_model.safetensors"])


def phonon():
    from core import phonon_install
    if phonon_install.installed(PHONON):
        print("   already there", flush=True)
        return
    if from_local("phonon-2", PHONON) and phonon_install.installed(PHONON):
        return
    retry("Phonon-2", lambda: phonon_install.install(PHONON, say=lambda m: print(f"   {m}", flush=True)))


def qwen_tts():
    hf_snapshot(QWEN_TTS)                      # voice design: makes a friend's voice from a description
    hf_snapshot(QWEN_CLONE)                    # voice cloning: says everything in that voice


MEYOUTALK = ROOT / "MeYouTalk"


def meyoutalk_aligner():
    """MeYouTalk's word aligner, the transformers-native checkpoint (runs in FriendAlly's own environment)."""
    target = MEYOUTALK / "models" / "Qwen3-ForcedAligner-0.6B-hf"
    if not from_local("Qwen3-ForcedAligner-0.6B-hf", target):
        hf_snapshot("Qwen/Qwen3-ForcedAligner-0.6B-hf", local_dir=str(target))
    (target / "provenance.json").write_text('{"repo": "Qwen/Qwen3-ForcedAligner-0.6B-hf", "licence": "apache-2.0"}',
                                            encoding="utf-8")


RHUBARB = ("https://github.com/DanielSWolf/rhubarb-lip-sync/releases/download/v1.14.0/Rhubarb-Lip-Sync-1.14.0-Windows.zip",
           "62fa416a8d5e382a3828ee4bef358ce520d0b4cabdeaea75a7ac266d098d1fe3")


def meyoutalk_rhubarb():
    """Rhubarb Lip Sync 1.14.0 (its official release, checked): MeYouTalk's pronunciation dictionary, and its timing
    guide for sounds like "uhm"."""
    import hashlib
    target = MEYOUTALK / "tools" / "Rhubarb-Lip-Sync-1.14.0-Windows"
    if (target / "rhubarb.exe").is_file() and (target / "res" / "sphinx" / "cmudict-en-us.dict").is_file():
        print("   already there", flush=True)
        return
    if from_local("Rhubarb-Lip-Sync-1.14.0-Windows", target):
        return
    data = retry("Rhubarb Lip Sync", lambda: urllib.request.urlopen(RHUBARB[0], timeout=300).read())
    if hashlib.sha256(data).hexdigest() != RHUBARB[1]:
        raise RuntimeError("Rhubarb Lip Sync's download doesn't match its published release")
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        z.extractall(MEYOUTALK / "tools")


MOUTH_MODEL_MB = 11500                         # the mouth-shape maker peaks near 10 GB: 12 GB cards and up


def meyoutalk_mouth_fast():
    """MeYouTalk's mouth-shape model, Fast: Qwen-Image-2.1-Turbo (unsloth GGUF) with an FP8 text encoder."""
    subprocess.run([sys.executable, "-u", str(MEYOUTALK / "image_creator" / "download_models.py")],
                   cwd=str(MEYOUTALK), check=True)


def meyoutalk_mouth_best():
    """MeYouTalk's mouth-shape model, Best: Qwen-Image-2.1 itself."""
    subprocess.run([sys.executable, "-u", str(MEYOUTALK / "image_creator" / "download_models.py"), "--best"],
                   cwd=str(MEYOUTALK), check=True)


def idle_video_models():
    """The idle-video studio's models (LTX-Video 2B distilled + T5)."""
    import download_idle_models
    download_idle_models.download()


def ask(question, choices):
    """A numbered question; the chosen key, or None when no one can answer."""
    if not sys.stdin or not sys.stdin.isatty():
        return None
    print("\n" + question)
    for i, (_, label) in enumerate(choices, 1):
        print(f"  {i} = {label}")
    while True:
        try:
            answer = input(f"  Your choice (1-{len(choices)}): ").strip()
        except EOFError:
            return None
        if answer.isdigit() and 1 <= int(answer) <= len(choices):
            return choices[int(answer) - 1][0]


def optional_downloads(mb, mouth=None, idle=None):
    """The big optional models, only for making your own: ask (Settings and the .bat files can fetch them later)."""
    if mb < MOUTH_MODEL_MB:
        return []
    plan = []
    print("\n==== Optional: only for making your own (FriendAlly works without them) ====")
    if (MEYOUTALK / "image_creator" / "download_models.py").exists():
        mouth = mouth or ask("Mouth shapes for MeYouTalk (to make a mouth pack for a new friend or idle video):",
                             [("fast", "Fast: about 17 GB (Qwen-Image-2.1-Turbo; a little less detail)"),
                              ("best", "Best: about 33 GB (Qwen-Image-2.1; about twice as slow)"),
                              ("no", "Not now (Settings > Lip-sync or download_mouth_model.bat can get it later)")])
        if mouth == "fast":
            plan.append(("MeYouTalk mouth-shape model, Fast (~17 GB)", meyoutalk_mouth_fast, False))
        elif mouth == "best":
            plan.append(("MeYouTalk mouth-shape model, Best (~33 GB)", meyoutalk_mouth_best, False))
    idle = idle or ask("The idle-video studio (to make new idle videos from a picture):",
                       [("yes", "Download its models now: about 16 GB (LTX-Video)"),
                        ("no", "Not now (download_idle_video_models.bat can get them later)")])
    if idle == "yes":
        plan.append(("idle-video studio models (~16 GB)", idle_video_models, False))
    return plan


# which models each step downloads (for the licence list)
STEP_MODELS = {"ollama_models": OLLAMA_MODELS, "kokoro": ["hexgrad/Kokoro-82M"], "phonon": ["FermionResearch/Phonon-2"],
               "musetalk_code": ["TMElyralab/MuseTalk"],
               "musetalk_weights": ["TMElyralab/MuseTalk", "stabilityai/sd-vae-ft-mse", "openai/whisper-tiny",
                                    "ManyOtherFunctions/face-parse-bisent", "madebyollin/taesd", "1adrianb/face-alignment"],
               "qwen_tts": [QWEN_TTS, QWEN_CLONE],
               "meyoutalk_aligner": ["Qwen/Qwen3-ForcedAligner-0.6B-hf"],
               "meyoutalk_rhubarb": ["DanielSWolf/rhubarb-lip-sync"],
               "meyoutalk_mouth_fast": ["Qwen/Qwen-Image-2.1-Turbo", "unsloth/Qwen-Image-2.1-Turbo-GGUF",
                                        "unsloth/Qwen-Image-2.1-FP8", "Qwen/Qwen-Image-2.1"],
               "meyoutalk_mouth_best": ["Qwen/Qwen-Image-2.1"],
               "idle_video_models": ["Lightricks/LTX-Video", "mcmonkey/google_t5-v1_1-xxl_encoderonly"]}


def agree(plan, accept=False):
    """List the models this setup downloads and where they come from, and ask. True = agreed. (What a licence
    says is for the developer to state, not FriendAlly: only where to read it.)"""
    ids = list(dict.fromkeys(m for _, fn, _ in plan for m in STEP_MODELS.get(fn.__name__, [])))
    print("\n==== Third-party models and their licences ====")
    print(model_licences.NOTICE)
    print("\nSetup is about to download these models. Each comes with its own licence from its developer:\n")
    for m in ids:
        name, used, _ = model_licences.lookup(m) or (m, "", "")
        print(f"  - {name} ({used})\n      from {model_licences.where(m)}")
    print("\n" + model_licences.HOW_TO_FIND)
    print("\nPlease read each licence before you agree. You are responsible for following them, including any "
          "changes their developers make later.")
    if accept:
        print("\n(--accept-licences: agreed)")
        ok = True
    else:
        if not sys.stdin or not sys.stdin.isatty():
            print("\nSetup needs your answer here (or run it with --accept-licences once you have read them).")
            return False
        while True:
            try:
                answer = input("\n  1 = I have read and agree to these licences: download them\n"
                               "  2 = I don't agree: stop setup\n  Your choice (1 or 2): ").strip()
            except EOFError:                         # no one to answer (input closed): don't download
                print("\nSetup needs your answer here (or run it with --accept-licences once you have read them).")
                return False
            if answer in ("1", "2"):
                break
        ok = answer == "1"
    if ok:
        import json
        (ROOT / "runtime").mkdir(exist_ok=True)
        (ROOT / "runtime" / "licences_agreed.json").write_text(json.dumps(
            {"agreed": time.strftime("%Y-%m-%d %H:%M:%S"), "models": ids}, indent=1), encoding="utf-8")
    return ok


# ---- quality for this computer --------------------------------------------------------------------------------
def choose(tier, have_qwen, have_phonon, have_lips):
    """gpu_tier's preset, adjusted to what actually downloaded."""
    cfg_path = ROOT / "config.yaml"
    gpu_tier.apply(cfg_path, tier)
    import yaml
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    notes = []
    if cfg["tts"]["backend"] in ("qwen3-tts", "qwen3-clone", "qwen3-clone-small") and not have_qwen:
        cfg["tts"]["backend"] = "kokoro"
        notes.append("Qwen3-TTS didn't download: using the Kokoro voice (run setup again to retry)")
    if tier != "basic" and not have_lips:
        cfg["lipsync"]["enabled"] = False
        notes.append("lip-sync didn't install: no moving lips (run setup again to retry)")
    # Hearing: Phonon-2 on the processor (as accurate, ~0.3 s slower, saves ~1.7 GB of graphics memory);
    # Qwen3-ASR only if Phonon-2 couldn't be downloaded.
    cfg["stt"]["backend"] = "phonon" if have_phonon else "ollama-asr"
    if not have_phonon:
        notes.append("Phonon-2 didn't download: hearing with Qwen3-ASR (Settings > Hearing can download it later)")
    cfg_path.write_text(yaml.safe_dump(cfg, sort_keys=False, allow_unicode=True), encoding="utf-8")
    return notes


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tier", choices=list(gpu_tier.PRESETS))
    ap.add_argument("--accept-licences", action="store_true",
                    help="agree to the listed model licences without asking (only after reading them)")
    ap.add_argument("--mouth-model", choices=["fast", "best", "no"],
                    help="MeYouTalk's mouth-shape model without asking: fast (~17 GB), best (~33 GB) or no")
    ap.add_argument("--idle-models", choices=["yes", "no"],
                    help="the idle-video studio's models (~16 GB) without asking")
    a = ap.parse_args()
    name, mb = gpu_tier.detect()
    tier = a.tier or gpu_tier.tier_for(mb)
    print(f"Graphics card: {name or 'no NVIDIA card found'}" + (f", {mb / 1024:.0f} GB" if mb else ""))
    print(f"Quality: {tier} - {gpu_tier.WHY[tier]}")

    ok, warnings = {}, []
    plan = [("brain and hearing (Ollama)", ollama_models, True),
            ("Kokoro voice", kokoro, True),
            ("Phonon-2 hearing", phonon, False)]
    if tier != "basic":                              # basic: not enough graphics memory for moving lips
        plan += [("lip-sync code (MuseTalk)", musetalk_code, False),
                 ("lip-sync weights (~4 GB)", musetalk_weights, False)]
    if tier in ("best", "high"):
        plan.append(("Qwen3-TTS emotional voice (~4.5 GB)", qwen_tts, False))
    if tier != "basic" and (MEYOUTALK / "lipsync_worker.py").exists():
        plan += [("MeYouTalk word aligner (~1.8 GB)", meyoutalk_aligner, False),
                 ("MeYouTalk speech tools (Rhubarb Lip Sync, ~90 MB)", meyoutalk_rhubarb, False)]
    plan += optional_downloads(mb, a.mouth_model, a.idle_models)
    if not agree(plan, a.accept_licences):
        print("\nNothing was downloaded. Run setup again when you're ready to agree to the model licences.")
        return 1
    for i, (label, fn, needed) in enumerate(plan, 1):
        step(i, len(plan), label)
        try:
            fn()
            ok[fn.__name__] = True
        except Exception as e:
            ok[fn.__name__] = False
            print(f"   !! {e}", flush=True)
            if needed:
                print("\nSetup can't continue without this. Fix the problem above and run setup again.")
                return 1
            warnings.append(f"{label}: {e}")
    notes = choose(tier, ok.get("qwen_tts", False), (PHONON / "model.fermion").exists(),
                   ok.get("musetalk_code", False) and ok.get("musetalk_weights", False))
    print("\nSettings for this computer saved to config.yaml (change them any time in Settings).")
    for w in warnings + notes:
        print(f"   note: {w}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
