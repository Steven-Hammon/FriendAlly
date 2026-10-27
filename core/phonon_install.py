"""Download and unpack Phonon-2 (Fermion Research, CC-BY-4.0) into models/phonon-2. Used by setup and by Settings.

The Hugging Face repo holds the model packed as phonon-2.bps.tar.zst (~164 MB), with SHA256SUMS.txt. We download
it, check the checksum, and unpack it; the folder only appears when everything succeeded. Interrupted downloads
resume.
"""
import hashlib
import os
import shutil
import tarfile
from pathlib import Path

REPO = "FermionResearch/Phonon-2"
PACK = "phonon-2.bps.tar.zst"
EXTRA = ["SHA256SUMS.txt", "NOTICE", "LICENSE-WEIGHTS-CC-BY-4.0.txt"]
ROOT = Path(__file__).resolve().parent.parent
DEST = ROOT / "models" / "phonon-2"


def installed(dest=DEST):
    return (Path(dest) / "model.fermion").exists()


def _sha256(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def install(dest=DEST, say=print):
    """Returns the model folder. Raises with a readable message if anything goes wrong."""
    dest = Path(dest)
    if installed(dest):
        return dest
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    from huggingface_hub import hf_hub_download
    import zstandard
    dl = dest.with_name("phonon-2.download")                 # resumable: kept until the unpack succeeded
    say(f"downloading {PACK} (~164 MB)...")
    for f in [PACK] + EXTRA:
        hf_hub_download(REPO, f, local_dir=str(dl))
    sums = {}
    for line in (dl / "SHA256SUMS.txt").read_text(encoding="utf-8").splitlines():
        if line.strip():
            digest, name = line.split(maxsplit=1)
            sums[name.strip().lstrip("*")] = digest
    say("checking the download...")
    if sums.get(PACK) and _sha256(dl / PACK) != sums[PACK]:
        (dl / PACK).unlink()
        raise RuntimeError("the Phonon-2 download was damaged and has been removed; try again")
    say("unpacking...")
    tmp = dest.with_name("phonon-2.unpacking")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    with open(dl / PACK, "rb") as raw:
        with zstandard.ZstdDecompressor().stream_reader(raw) as zr:
            with tarfile.open(fileobj=zr, mode="r|") as tar:
                tar.extractall(tmp, filter="data")
    model = next(tmp.rglob("model.fermion"), None)
    if model is None:
        shutil.rmtree(tmp, ignore_errors=True)
        raise RuntimeError("the Phonon-2 pack didn't contain model.fermion")
    folder = model.parent
    for f in EXTRA[1:]:
        shutil.copy2(dl / f, folder / f)
    shutil.rmtree(dest, ignore_errors=True)
    folder.rename(dest)
    shutil.rmtree(tmp, ignore_errors=True)
    shutil.rmtree(dl, ignore_errors=True)
    say("Phonon-2 is ready")
    return dest


if __name__ == "__main__":
    import sys
    install(sys.argv[1] if len(sys.argv) > 1 else DEST)
