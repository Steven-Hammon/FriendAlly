"""The idle-video studio's models: LTX-Video 2B 0.9.8 distilled and its T5 text encoder (~16 GB), into the normal
Hugging Face cache. Safe to stop and run again: it resumes. Run by setup (when chosen) and
download_idle_video_models.bat."""
import os
import shutil
from pathlib import Path

os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
from huggingface_hub import snapshot_download, try_to_load_from_cache  # noqa: E402
from huggingface_hub.constants import HF_HUB_CACHE  # noqa: E402

PARTS = [("LTX-Video 2B distilled (6.3 GB)", "Lightricks/LTX-Video", ["ltxv-2b-0.9.8-distilled.safetensors"]),
         ("LTX configs and tokenizer (tiny)", "Lightricks/LTX-Video-0.9.5",
          ["model_index.json", "scheduler/*", "tokenizer/*", "transformer/config.json", "vae/config.json",
           "text_encoder/config.json"]),
         ("T5 text encoder (9.5 GB)", "mcmonkey/google_t5-v1_1-xxl_encoderonly",
          ["config.json", "model.safetensors", "spiece.model", "tokenizer_config.json", "special_tokens_map.json"])]
BIG = [("Lightricks/LTX-Video", "ltxv-2b-0.9.8-distilled.safetensors", 6.3e9),
       ("mcmonkey/google_t5-v1_1-xxl_encoderonly", "model.safetensors", 9.5e9)]


def check_space():
    """Stops before downloading when the drive is too full (with 2 GB to spare)."""
    need = sum(size for repo, name, size in BIG if not isinstance(try_to_load_from_cache(repo, name), str))
    cache = Path(HF_HUB_CACHE)
    cache.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(cache).free
    if need and free < need + 2e9:
        raise RuntimeError(f"Not enough free disk space: the idle-video studio needs about {need / 1e9:.0f} GB and "
                           f"{free / 1e9:.0f} GB is free on {cache.anchor}. Free up about "
                           f"{(need + 2e9 - free) / 1e9:.0f} GB and try again.")


def download():
    check_space()
    for i, (label, repo, patterns) in enumerate(PARTS, 1):
        print(f"[{i}/{len(PARTS)}] {label}...", flush=True)
        snapshot_download(repo, allow_patterns=patterns)


if __name__ == "__main__":
    try:
        download()
    except RuntimeError as e:
        print(e, flush=True)
        raise SystemExit(1)
    print("The idle-video studio is ready.", flush=True)
