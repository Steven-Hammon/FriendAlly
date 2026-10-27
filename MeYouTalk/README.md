# MeYouTalk (inside FriendAlly)

MeYouTalk is a lip-sync engine that draws a friend's mouth from a **mouth pack**: pictures of their own mouth
shapes, made once from the first frame of their idle video, timed to the spoken words. FriendAlly runs it in its
own environment; choose it in Settings > Lip-sync. This folder holds only what FriendAlly needs. A standalone
MeYouTalk (its own repository, command-line tools and review pages) comes later.

| Part | What it does |
|---|---|
| `lipsync_worker.py` | The worker FriendAlly starts: loads a pack, then turns each spoken sentence into mouth frames. |
| `mouth_library.py`, `mouth_transitions.py` | Placing the mouth pictures on the idle video; dissolves and in-between shapes. |
| `spelling.py`, `text_timing.py`, `qwen_timing.py` | Mouth shapes from the text, timed by the aligner (`qwen_worker.py`, started by `qwen_client.py`). |
| `integration/` | The mouth look (colour, blend, dissolve), shared with FriendAlly. |
| `image_creator/` | Making a mouth pack (`create_pack.py`) and downloading its model (`download_models.py`). |
| `assets/poppy-mouths-v2`, `poppy-avatar.json` | Poppy's mouth pack and its calibration. |

Downloaded by FriendAlly's setup (not in the repository): `models/` (the word aligner),
`tools/Rhubarb-Lip-Sync-1.14.0-Windows/` (Rhubarb Lip Sync, its own MIT licence) and, only if you choose it,
`image_creator/models/` (the mouth-shape model). Those are third-party models and tools with their own licences:
see FriendAlly's Help > Third-party models.

MeYouTalk's own code is under the MIT licence (`LICENSE`).
