"""Write docs/THIRD_PARTY_MODELS.md from core/model_licences.py (run after changing the list)."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from core import model_licences as M  # noqa: E402

lines = ["# Third-party models and your responsibility", "", M.NOTICE, "", M.HOW_TO_FIND, "",
         "## What FriendAlly downloads or can use", "",
         "These are the models FriendAlly's setup and features download, by their name at the source, so you can look "
         "up each licence yourself. FriendAlly doesn't describe or summarise any licence: read it on the developer's "
         "own page. Models you add yourself (another brain from Ollama, for example) have their own licences too.", "",
         "| Model | What FriendAlly uses it for | Where it comes from |", "|---|---|---|"]
for d in M.as_dicts():
    lines.append(f"| {d['name']} | {d['used_for']} | {d['source']}: `{d['id']}` |")
lines.append("")
(ROOT / "docs" / "THIRD_PARTY_MODELS.md").write_text("\n".join(lines), encoding="utf-8")
print("wrote docs/THIRD_PARTY_MODELS.md")
