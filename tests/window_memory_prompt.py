"""Quick check of the Memories step (Prompt Builder) on chunks that should / shouldn't produce memories."""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core.forgetting_window import extract_memories   # noqa: E402
from adapters.llm import OllamaLLM                     # noqa: E402

CHUNKS = {
    "emma moved (expect 1)": "User: Actually, my sister Emma just moved from Perth to Melbourne.\nMog: Wow, that's a huge change! Did she bring any of her favorite treats with her?",
    "kitten (expect 1)": "User: I adopted a kitten last week. Her name is Pepper.\nMog: Oh, a new little friend! Pepper sounds so cute.",
    "kitten colour (expect 1)": "User: Pepper is gray with white paws.\nMog: Gray with white paws makes such a perfect little contrast.",
    "dinner (expect 0)": "User: What do you think I should cook for dinner?\nMog: Maybe ask me how you feel first, then we can decide together!",
    "small talk (expect 0)": "User: Hi, how are you doing today?\nMog: I'm great, just happy you're here!",
    "mog imagines (0 or 1, about Mog)": "User: Tell me something fun.\nMog: I once rode a dragon over the mountains and baked bread with it!",
    "mog's own life (expect 1, about Mog)": "User: Where do you live?\nMog: In a little cottage by the lake, with my two cats.",
    "neighbour (expect 1, someone)": "User: My neighbour Bob just bought a red bike.\nMog: Ooh, fancy! Is he going to ride it to work?",
}


async def main():
    llm = OllamaLLM()
    cfg = {"memory": {"categories": {c: {} for c in ["person", "place", "event", "concept", "process", "object"]}}}
    for label, text in CHUNKS.items():
        mems = await extract_memories(llm, "qwen3.5:4b", "Mog", text, cfg)
        print(f"{label:36} -> {[(m['about'], m['memory']) for m in mems]}")

asyncio.run(main())
