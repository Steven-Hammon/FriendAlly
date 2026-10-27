"""Runs beside the app and frees Ollama's GPU memory when the app ends, however it ends (console window closed,
Ctrl+C or a crash). The app keeps its models loaded while it runs (keep_alive forever) so replies stay fast.

    python core/exit_cleanup.py <app pid> <ollama host> [--used=<models_used.json>] <model> [<model> ...]
"""
import json
import sys
import urllib.request


def wait_for_exit(pid):
    if sys.platform != "win32":
        import os
        import time
        while True:
            try:
                os.kill(pid, 0)
            except OSError:
                return
            time.sleep(2)
    import ctypes
    k = ctypes.windll.kernel32
    handle = k.OpenProcess(0x00100000, False, pid)          # SYNCHRONIZE
    if handle:
        k.WaitForSingleObject(handle, 0xFFFFFFFF)


def unload(host, model):
    req = urllib.request.Request(f"{host}/api/generate", data=json.dumps({"model": model, "keep_alive": 0}).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        urllib.request.urlopen(req, timeout=20).read()
    except Exception:
        pass


if __name__ == "__main__":
    pid, host, models = int(sys.argv[1]), sys.argv[2], sys.argv[3:]
    used_file = None
    if models and models[0].startswith("--used="):          # every model the app loaded this session
        used_file, models = models[0][len("--used="):], models[1:]
    wait_for_exit(pid)
    if used_file:
        try:
            with open(used_file, encoding="utf-8") as f:
                models = sorted(set(models) | set(json.load(f)))
        except Exception:
            pass
    for m in models:
        unload(host, m)
