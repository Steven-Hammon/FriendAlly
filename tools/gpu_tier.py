"""Pick FriendAlly's quality settings from the graphics card (run by setup.bat; safe to run again).

    .venv\\Scripts\\python tools\\gpu_tier.py            show what it would choose
    .venv\\Scripts\\python tools\\gpu_tier.py --apply    write it into config.yaml
    options: --tier high|standard|basic (choose yourself), --config <file>, --assume-mb <MB> (testing)

Tiers (graphics memory). Measured use: brain (qwen3.5:4b) 3.8 GB, Qwen3-TTS voice ~4.6 GB, Kokoro ~0.5 GB,
lips fast 2.6 GB / full 4.6 GB; hearing is Phonon-2 on the processor (0 GB). Plus the desktop, ~1-2 GB.
    Qwen3-TTS (RTX 3060): cloned voice 1.7B 5.1 GB, small clone 0.6B 3.3 GB, designed every sentence 4.6 GB.
    best      >= 20 GB  Qwen3-TTS cloned voice + emotion, full-quality lips - e.g. RTX 3090 / 4090 (~16 GB)
    high      >= 16 GB  Qwen3-TTS cloned voice + emotion, fast lips - e.g. RTX 4080 / 4060 Ti 16 GB (~14 GB)
    standard  >= 10 GB  Kokoro voice, fast lips - e.g. an RTX 3060 12 GB (~8 GB)
    basic     less / no NVIDIA card: Kokoro voice, no lip-sync (the idle video or photo still works)
Prints a last line "TIER=<name>" for setup.bat.
"""
import argparse
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
PRESETS = {
    "best": {"tts.backend": "qwen3-clone", "lipsync.enabled": True, "lipsync.decoder": "full", "lipsync.fps": 0},
    "high": {"tts.backend": "qwen3-clone", "lipsync.enabled": True, "lipsync.decoder": "fast", "lipsync.fps": 0},
    "standard": {"tts.backend": "kokoro", "lipsync.enabled": True, "lipsync.decoder": "fast", "lipsync.fps": 0},
    "basic": {"tts.backend": "kokoro", "lipsync.enabled": False, "lipsync.decoder": "fast", "lipsync.fps": 0},
}
WHY = {
    "best": "plenty of graphics memory: the cloned Qwen3-TTS voice with emotion and full-quality lips",
    "high": "the cloned Qwen3-TTS voice with emotion and fast lips (full-quality lips need a 20 GB+ card)",
    "standard": "the fast Kokoro voice and fast lips, so everything fits in graphics memory",
    "basic": "not enough graphics memory for lip-sync: Kokoro voice, idle video or photo without moving lips",
}


def detect():
    """(name, total MB) of the biggest NVIDIA card, or (None, 0)."""
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=20).stdout
    except Exception:
        return None, 0
    best = (None, 0)
    for line in out.strip().splitlines():
        try:
            name, mb = [x.strip() for x in line.rsplit(",", 1)]
            if int(mb) > best[1]:
                best = (name, int(mb))
        except ValueError:
            continue
    return best


def tier_for(mb):
    if mb >= 19500:                      # 20 GB+ (cards report a little under their size)
        return "best"
    if mb >= 15500:                      # 16 GB cards report a little under 16384
        return "high"
    if mb >= 10000:
        return "standard"
    return "basic"


def apply(config_path, tier):
    config_path = Path(config_path)
    if not config_path.exists():                     # first setup: start from the shipped defaults
        config_path.write_text((ROOT / "config.default.yaml").read_text(encoding="utf-8"), encoding="utf-8")
    cfg = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    for path, value in PRESETS[tier].items():
        d = cfg
        *parents, last = path.split(".")
        for k in parents:
            d = d.setdefault(k, {})
        d[last] = value
    cfg.setdefault("setup", {})["tier"] = tier
    config_path.write_text(yaml.safe_dump(cfg, sort_keys=False, allow_unicode=True), encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--tier", choices=list(PRESETS))
    ap.add_argument("--config", default=str(ROOT / "config.yaml"))
    ap.add_argument("--assume-mb", type=int)
    ap.add_argument("--write-tier", help="also write the tier name to this file (for setup.bat)")
    a = ap.parse_args()
    name, mb = detect()
    if a.assume_mb is not None:
        name, mb = "assumed card", a.assume_mb
    tier = a.tier or tier_for(mb)
    print(f"Graphics card: {name or 'no NVIDIA card found'}" + (f", {mb / 1024:.0f} GB" if mb else ""))
    print(f"Quality: {tier} - {WHY[tier]}")
    if a.apply:
        apply(Path(a.config), tier)
        print(f"Saved to {a.config} (change any of it later in Settings).")
    print(f"TIER={tier}")
    if a.write_tier:
        Path(a.write_tier).write_text(tier, encoding="ascii")


if __name__ == "__main__":
    sys.exit(main())
