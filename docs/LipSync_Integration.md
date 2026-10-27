# A new lip-sync engine for FriendAlly: the "would be great to have" list

FriendAlly 2.x talks to MuseTalk through a small worker process (`avatar_studio/lipsync_worker.py`) over a local
WebSocket. The easiest way for a new engine to slide in is to **speak the same protocol** (section 1): then
FriendAlly only needs a new choice under *Settings > Lip-sync > Quality*, and nothing else changes. Everything
after that is a wish list, most important first.

## 1. The protocol FriendAlly already speaks (keep it, add to it)

A process FriendAlly starts (its own Python venv is fine), listening on `ws://127.0.0.1:<port>`
(`--port 8766` on the command line). JSON text messages in, JSON events and binary frames out. Listen on whatever
`--port` says: 8766 is only the first choice, and if another program already has it FriendAlly passes the next
free port (since 2.5.2). Print a line containing `"listening"` once ready.

| From FriendAlly | What it means | Answer |
|---|---|---|
| `{"cmd":"load","folder":"<friend folder>","video":"<idle .mp4>","look":{...}}` | Use this video. Prepare it once (cache in the folder), then be ready. | `{"event":"progress","pct":n}` while preparing, then `{"event":"ready","frames":N,"fps":25,"w":W,"h":H,"lip_fps":25}`; `{"event":"error","error":"..."}`; `{"event":"superseded"}` if a newer load came in |
| `{"cmd":"speak","turn":t,"seq":k,"start_frame":f,"sample_rate":24000,"pcm":"<base64 int16 mono>","text":"<the sentence, as spoken>","sentence":n,"part":i}` | Mouth frames for this audio chunk, starting on frame `f` of the looping video. `text` is the whole sentence the chunk belongs to, `part` 0 = the sentence starts here; thinking sounds have `sentence` -1 | binary frames (below), then `{"event":"done","turn":t,"seq":k,"frames":n,"seconds":s,"fps":x,"gen_s":..,"send_wait_s":..,"queued_s":..}` or `{"event":"done",...,"skipped":true}` |
| `{"cmd":"cancel","turn":t}` | The user interrupted: drop everything for turns up to `t`, at once | nothing |
| `{"cmd":"look","look":{...}}` | Mouth position, size, colour match, blend (see `mouth_look.py`), for the next frames | nothing |
| `{"cmd":"preview","id":n,"look":{...},"frame":k,"show_area":bool,"sample_rate":sr,"pcm":"..."}` | A still for Settings | `{"event":"preview","id":n,"jpeg":"<base64>"}` |
| `{"cmd":"frame","id":n,"frame":k}` | A plain frame + the face box (for marking the mouth) | `{"event":"frame","id":n,"jpeg":"...","box":[x,y,w,h]}` |
| `{"cmd":"prime","sample_rate":sr,"pcm":"..."}` | Thinking sounds ("hmm") that will be spoken often: analyse them now | nothing |

**Binary frames:** 4-byte big-endian header length, a JSON header `{"turn","seq","i","frame","t"}` (`t`: seconds from the chunk start; `frame` is the
video frame number it belongs on), then the JPEG of the whole frame. The window draws it over the idle video at
that frame's time.

**The important rule:** frame numbers must line up with the looping idle video the window is playing (no
ping-pong, no re-timing). `start_frame` is the frame that will be on screen when the audio starts.

## 2. Must haves

1. **Streams.** Frames go out as they're made, chunk by chunk (FriendAlly sends audio sentence by sentence,
   0.3-8 s each). The first frame within ~150 ms of a chunk arriving; overall at least 2x faster than real time
   at 25 fps, so it never falls behind while she talks.
2. **In sync without fudging.** MuseTalk's mouth lags its audio, so FriendAlly shows frames 300 ms early
   (`offset_ms`). An engine whose frame *n* matches audio at *n / fps* needs no offset (or report the right one in
   `ready`: `"offset_ms": 0`).
3. **Cancels at once.** `cancel` stops work within one batch (barge-in is common).
4. **Less graphics memory, and says how much.** Report it in `ready` (`"vram_mb": 2300`). Everything shares one card
   with the brain (3-7 GB) and the voice (3-5 GB); near full, things fail. A `{"cmd":"unload"}` that frees it all
   (the video studio borrows the card) and `load` to come back.
5. **Stylised faces.** Poppy is a cartoon with a small mouth. Face detection that copes with cartoons and pets,
   or accepts a mouth box given by hand (FriendAlly already has a "mark the mouth" tool). A clear `error` if no
   face is found, never a crash.
6. **Short and silent audio.** 0.3 s "hmm", silence at the ends, quiet breaths: a closed, still mouth, no
   twitching.
7. **Windows, offline.** Pinned dependencies, no mmcv / compiling, a setup script that downloads the models once
   (with sizes), then works without the internet. A licence that allows sharing FriendAlly.

## 3. Would be great

1. **Talk over any video, not just the idle one** (your emotion-video idea). `load` several videos (or
   `{"cmd":"add_video","name":"happy.mp4"}`) prepared in the background, and `speak` with `"video":"happy.mp4"`.
   Then she can talk while her happy (or sad) video plays. Preparation shared between videos of the same face
   would make adding emotions quick.
2. **Only the mouth patch** instead of whole frames: `{"frame","box":[x,y,w,h]}` + a PNG/WebP patch with soft
   alpha edges. Much less to send, and the window blends it.
3. **Expression from the emotion**: `speak` with `"emotion":"happy","intensity":"slightly"`, so the mouth smiles
   while talking (FriendAlly knows the emotion per sentence).
4. **A hello / capabilities reply**: `{"cmd":"hello"}` -> `{"event":"hello","engine":"name","version":"1.0",
   "talks_over_any_video":true,"mouth_patch":true,"emotion":false,"max_fps":30,"vram_mb":...}` so Settings shows
   only the options it supports.
5. **Quality knobs** with sensible defaults: output resolution of the face (MuseTalk's 256 px face looks soft on
   close-ups), sharpness, how wide the mouth opens, teeth / tongue on or off.
6. **Preparation**: progress events, cached by the video's content + the settings that matter, seconds rather
   than MuseTalk's 1-3 minutes.
7. **Health**: `{"cmd":"ping"}` -> `{"event":"pong"}`, so FriendAlly's watchdog can restart it if it hangs, and a
   log file of its own.
8. **Timings in `done`** (already there for MuseTalk) so the trace shows where the time goes.

## 4. What FriendAlly does on its side (for when it's ready)

- A choice under *Settings > Lip-sync > Quality* (e.g. "New engine"), started instead of MuseTalk; MuseTalk stays
  as the other choice.
- If it supports talking over any video: the emotion video keeps playing while she talks, instead of going back
  to idle.
- The mouth-look settings apply if it accepts `look`; hidden otherwise.

Send the engine (or its protocol notes) when it's ready and FriendAlly gets wired to it, with a speed and memory
comparison against MuseTalk on the same video.
