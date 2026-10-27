"""How far do the generated mouth frames drift in colour from the idle video? Uses silence (mouth stays closed,
so the generated face should match the original) and measures the blended region with each decoder.

    .venv-video\\Scripts\\python tests\\mouth_color.py <friend folder> [out folder]
"""
import sys
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "avatar_studio"))
import lipsync_worker as W  # noqa: E402


def stats(name, orig, out, mask):
    m = mask > 0.5
    o, g = orig[m].astype(np.float32), out[m].astype(np.float32)
    ho = cv2.cvtColor(orig, cv2.COLOR_BGR2HSV)[m].astype(np.float32)
    hg = cv2.cvtColor(out, cv2.COLOR_BGR2HSV)[m].astype(np.float32)
    d = g.mean(0) - o.mean(0)
    print(f"{name:10} mean BGR change {d.round(1)}  saturation {hg[:, 1].mean() - ho[:, 1].mean():+.1f}  "
          f"brightness {hg[:, 2].mean() - ho[:, 2].mean():+.1f}  mean abs diff {np.abs(g - o).mean():.1f}")


def main(folder, out_dir):
    folder, out_dir = Path(folder).resolve(), Path(out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    ls = W.LipSync(8, "fast")
    videos = sorted((folder / "idle_videos").glob("*.mp4")) or [folder / "idle.mp4"]
    ls.load_avatar(folder, video=videos[0])
    av = ls.avatar
    silence = np.zeros(16000 * 2, np.float32)
    k = 10
    orig = av["frames"][k]
    x1, y1, x2, y2 = av["coords"][k]
    # mask of the blended area in full-frame coordinates
    cb = av["boxes"][k]
    mask = np.zeros(orig.shape[:2], np.float32)
    mk = av["masks"][k].astype(np.float32) / 255.0
    if mk.ndim == 3:
        mk = mk[..., 0]
    mask[cb[1]:cb[1] + mk.shape[0], cb[0]:cb[0] + mk.shape[1]] = mk[:orig.shape[0] - cb[1], :orig.shape[1] - cb[0]]
    cv2.imwrite(str(out_dir / "original.png"), orig)
    runs = [(d + (" fixed" if fix else ""), tiny, fix) for d, tiny in (("fast", ls.tiny), ("full", None))
            for fix in (False, True)]
    for name, tiny, fix in runs:
        ls.tiny = tiny
        ls.color_fix = ls._fit_color() if fix else None
        faces = [f for i, kk, f in ls.faces_for(silence, -1, 0)]
        face = cv2.resize(np.ascontiguousarray(faces[k]).astype(np.uint8), (x2 - x1, y2 - y1))
        from musetalk.utils.blending import get_image_blending
        out = get_image_blending(orig, face, [x1, y1, x2, y2], av["masks"][k], av["boxes"][k])
        cv2.imwrite(str(out_dir / f"{name.replace(' ', '_')}.png"), out)
        stats(name, orig, out, mask)
        # the raw 256x256 face against the original crop (before blending)
        crop = cv2.resize(orig[y1:y2, x1:x2], (256, 256), interpolation=cv2.INTER_LANCZOS4)
        raw = np.ascontiguousarray(faces[k]).astype(np.uint8)
        lower = slice(128, 256)                      # MuseTalk only regenerates the lower half
        stats(name + " raw", crop[lower], raw[lower], np.ones(crop[lower].shape[:2], np.float32))
    ls.tiny = None


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else str(ROOT / "runtime_test" / "mouth_color"))
