"""Turn a voice bake-off (tests/voice_bakeoff.py) into a listening page: page.html + audio/<method>/<n>.mp3.

    .venv\\Scripts\\python tests\\voice_bakeoff_page.py runtime_test\\bakeoff runtime_test\\bakeoff_page
"""
import html
import json
import sys
from pathlib import Path

import av
import soundfile as sf

SRC, OUT = Path(sys.argv[1]), Path(sys.argv[2])
METHODS = {
    "design_now": ("Today's voice", "Voice design from the description, every sentence fresh (steadiness 0.7, as now)."),
    "design_09": ("Today's, livelier", "The same at the 0.9 'sensible' setting: livelier, but does it stay the same girl?"),
    "clone": ("Clone", "One reference clip of her designed voice, cloned for every sentence. Emotion only from the words."),
    "clone_emotion": ("Clone + emotion", "The same clone, also told the emotion (happy, sad...). Does the Base model follow it?"),
    "clone_per_emotion": ("Clone per emotion", "A reference clip for each emotion, all designed from the same description."),
    "clone_xvec": ("Clone, fingerprint only", "Cloned from the voice fingerprint only (no reference recording): faster, looser."),
    "clone_small": ("Small clone (0.6B)", "The smaller cloning model: less graphics memory, maybe faster."),
}


def mp3(src, dst):
    a, sr = sf.read(src, dtype="float32")
    dst.parent.mkdir(parents=True, exist_ok=True)
    with av.open(str(dst), "w") as out:
        s = out.add_stream("libmp3lame", rate=sr)
        s.bit_rate = 96000
        s.layout = "mono"
        frame = av.AudioFrame.from_ndarray(a.reshape(1, -1), format="flt", layout="mono")
        frame.sample_rate = sr
        for p in s.encode(frame):
            out.mux(p)
        for p in s.encode(None):
            out.mux(p)


data = json.loads((SRC / "results.json").read_text(encoding="utf-8"))
res = data["results"]
lines = res["design_now"]["lines"]
for m in res:
    for i in range(len(lines)):
        mp3(SRC / m / f"{i}.wav", OUT / "audio" / m / f"{i}.mp3")
mp3(SRC / "refs" / "neutral.wav", OUT / "audio" / "ref.mp3")

best_sim = max(r["similarity_mean"] for r in res.values())
fastest = min(r["first_s_mean"] for r in res.values())


def pct(x):
    return f"{x * 100:.1f}%"


cards = []
for m, (name, about) in METHODS.items():
    r = res.get(m)
    if not r:
        continue
    flags = []
    if r["similarity_mean"] == best_sim:
        flags.append('<span class="chip good">most consistent</span>')
    if r["first_s_mean"] == fastest:
        flags.append('<span class="chip good">quickest start</span>')
    cards.append(f'''<article class="method" id="m-{m}">
  <h3>{html.escape(name)}</h3>
  <p class="about">{html.escape(about)}</p>
  <dl>
    <div><dt>Sounds like the reference</dt><dd>{pct(r["similarity_mean"])} <small>lowest line {pct(r["similarity_min"])}</small></dd></div>
    <div><dt>Lines sound alike</dt><dd>{pct(r["between_lines_mean"])}</dd></div>
    <div><dt>Voice starts after</dt><dd>{r["first_s_mean"]:.2f} s</dd></div>
    <div><dt>Speed</dt><dd>{r["rtf"]:.2f}× real time</dd></div>
  </dl>
  <div class="chips">{"".join(flags)}</div>
</article>''')

head_cells = "".join(f'<th scope="col">{html.escape(METHODS[m][0])}</th>' for m in METHODS if m in res)
rows = []
for i, ln in enumerate(lines):
    cells = []
    for m in METHODS:
        if m not in res:
            continue
        sim = res[m]["lines"][i].get("similarity", 0)
        cells.append(f'<td><button class="play" data-src="audio/{m}/{i}.mp3" aria-label="Play {html.escape(METHODS[m][0])}: '
                     f'{html.escape(ln["emotion"])}"><span class="tri"></span></button><span class="sim">{pct(sim)}</span></td>')
    rows.append(f'<tr><th scope="row"><span class="emo">{html.escape(ln["emotion"])}</span>'
                f'<span class="line">{html.escape(ln["text"])}</span></th>{"".join(cells)}</tr>')

page = f'''<title>Poppy Voice Bake-off</title>
<meta name="claude:viewport-fit-sides" content="cover">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Fraunces:opsz,wght@9..144,600&family=Atkinson+Hyperlegible:wght@400;700&display=swap">
<style>
/* Layout: a listening sheet. Method cards on top, then one row per line with a play button per method. */
:root {{
  --bg: #f6f3ee; --surface: #fffdf9; --ink: #2a2622; --muted: #756c62; --line: #e2dbd0;
  --accent: #3f7d6a; --accent-ink: #ffffff; --good: #2f7a4f;
  --display: "Fraunces", Georgia, serif; --body: "Atkinson Hyperlegible", system-ui, sans-serif;
}}
@media (prefers-color-scheme: dark) {{ :root:not([data-theme="light"]) {{
  --bg: #1a1917; --surface: #23221f; --ink: #ece6dc; --muted: #a59d92; --line: #39362f;
  --accent: #6cbca2; --accent-ink: #10201b; --good: #7fcf9d; color-scheme: dark }} }}
:root[data-theme="dark"] {{ --bg: #1a1917; --surface: #23221f; --ink: #ece6dc; --muted: #a59d92; --line: #39362f;
  --accent: #6cbca2; --accent-ink: #10201b; --good: #7fcf9d; color-scheme: dark }}
body {{ background: var(--bg); color: var(--ink); font: 15px/1.5 var(--body); }}
.wrap {{ max-width: 1180px; margin: 0 auto; padding-block: 28px 56px;
  padding-left: max(16px, env(safe-area-inset-left, 0px)); padding-right: max(16px, env(safe-area-inset-right, 0px)); }}
h1 {{ font: 600 clamp(26px, 4vw, 38px)/1.1 var(--display); margin: 0 0 8px; text-wrap: balance; }}
h2 {{ font: 600 20px/1.2 var(--display); margin: 36px 0 12px; }}
.lede {{ max-width: 68ch; color: var(--muted); margin: 0 0 6px; }}
.ref {{ display: flex; gap: 12px; align-items: center; flex-wrap: wrap; margin: 18px 0 0; padding: 12px 14px;
  background: var(--surface); border: 1px solid var(--line); border-radius: 10px; }}
.ref p {{ margin: 0; min-width: 0; flex: 1; }}
.methods {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(250px, 1fr)); gap: 12px; }}
.method {{ background: var(--surface); border: 1px solid var(--line); border-radius: 10px; padding: 14px 16px;
  display: flex; flex-direction: column; gap: 8px; min-width: 0; }}
.method h3 {{ margin: 0; font: 600 17px/1.25 var(--display); }}
.about {{ margin: 0; color: var(--muted); font-size: 13.5px; }}
dl {{ margin: 0; display: grid; gap: 4px; }}
dl div {{ display: flex; justify-content: space-between; gap: 10px; border-top: 1px dashed var(--line); padding-top: 4px; }}
dt {{ color: var(--muted); font-size: 13px; }}
dd {{ margin: 0; font-variant-numeric: tabular-nums; font-weight: 700; text-align: right; }}
dd small {{ display: block; font-weight: 400; color: var(--muted); font-size: 11.5px; }}
.chips {{ display: flex; gap: 6px; flex-wrap: wrap; }}
.chip {{ font-size: 11.5px; letter-spacing: .03em; padding: 2px 8px; border-radius: 99px; border: 1px solid var(--good); color: var(--good); }}
.table-box {{ overflow-x: auto; background: var(--surface); border: 1px solid var(--line); border-radius: 10px; }}
table {{ border-collapse: collapse; width: 100%; min-width: 860px; }}
th, td {{ padding: 10px 10px; border-bottom: 1px solid var(--line); vertical-align: middle; }}
thead th {{ font-size: 12px; letter-spacing: .04em; text-transform: uppercase; color: var(--muted); text-align: center; font-weight: 700; }}
tbody th {{ text-align: left; font-weight: 400; width: 30%; }}
.emo {{ display: block; font-size: 11.5px; letter-spacing: .06em; text-transform: uppercase; color: var(--accent); font-weight: 700; }}
.line {{ display: block; }}
td {{ text-align: center; white-space: nowrap; }}
.sim {{ display: block; font-size: 11.5px; color: var(--muted); font-variant-numeric: tabular-nums; margin-top: 2px; }}
.play {{ width: 38px; height: 38px; border-radius: 50%; border: 1.5px solid var(--accent); background: transparent;
  color: var(--accent); cursor: pointer; display: inline-grid; place-items: center; }}
.play .tri {{ width: 0; height: 0; border-left: 11px solid currentColor; border-top: 7px solid transparent;
  border-bottom: 7px solid transparent; margin-left: 3px; }}
.play.on {{ background: var(--accent); color: var(--accent-ink); }}
.play.on .tri {{ width: 10px; height: 10px; border: 0; background: currentColor; margin: 0; }}
.play:focus-visible {{ outline: 3px solid var(--accent); outline-offset: 2px; }}
.how {{ max-width: 70ch; color: var(--muted); font-size: 13.5px; }}
@media (prefers-reduced-motion: reduce) {{ * {{ transition: none !important; }} }}
</style>
<div class="wrap">
  <h1>Poppy Voice Bake-off</h1>
  <p class="lede">The same eight lines, said seven ways. Today's voice is designed from a description
    ("{html.escape(data["description"])}") for every sentence. The others clone one reference clip of that designed
    voice. Listen across a row: which sounds like the same girl every time, and which still sounds happy, sad or scared?</p>
  <div class="ref"><button class="play" data-src="audio/ref.mp3" aria-label="Play the reference clip"><span class="tri"></span></button>
    <p><strong>The reference clip</strong> (designed once, then cloned): "{html.escape(data["ref_text"])}"</p></div>

  <h2>The methods</h2>
  <div class="methods">{"".join(cards)}</div>

  <h2>Listen</h2>
  <div class="table-box"><table>
    <thead><tr><th scope="col" style="text-align:left">Line</th>{head_cells}</tr></thead>
    <tbody>{"".join(rows)}</tbody>
  </table></div>
  <p class="how">The percentage under each button: how close that line's voice fingerprint is to the reference clip
    (the cloning model's own speaker encoder; 100% = the same voice). Numbers can't hear emotion: that part is yours.
    Measured on an RTX 3060 with nothing else loaded; "voice starts after" is the time to her first sound.</p>
</div>
<script>
let cur = null, curBtn = null;
document.addEventListener('click', (e) => {{
  const b = e.target.closest('.play');
  if (!b) return;
  if (curBtn === b && cur && !cur.paused) {{ cur.pause(); b.classList.remove('on'); return; }}
  if (cur) {{ cur.pause(); curBtn && curBtn.classList.remove('on'); }}
  cur = new Audio(b.dataset.src); curBtn = b; b.classList.add('on');
  cur.onended = () => b.classList.remove('on');
  cur.play().catch(() => b.classList.remove('on'));
}});
</script>
'''
(OUT / "page.html").write_text(page, encoding="utf-8")
print("ok", OUT / "page.html")
