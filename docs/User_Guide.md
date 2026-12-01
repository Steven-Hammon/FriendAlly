# FriendAlly — your little local friend

FriendAlly is a friend who lives on your computer. You talk out loud; they listen, think, and answer with
their own voice, face and moving lips. They remember what matters to you, have moods of their own, and build
a little world of their own as you talk. Everything runs on your computer: nothing you say is sent anywhere.

## Third-party models and your responsibility

FriendAlly can download and run AI models made by other developers. These models are not part of FriendAlly and are not covered by FriendAlly's own licence: each one comes with its own licence and terms from its developer, and some do not allow commercial use. You are responsible for reading and following the licence of every model you download or use with FriendAlly, including any changes its developer makes later. FriendAlly's authors make no statement about any model's licence and accept no responsibility for how you use a model. FriendAlly is a free, non-commercial research project and is not intended for commercial use; we strongly recommend you don't use it commercially, as that may breach a model's licence.

How to find a model's licence: for a Hugging Face model, go to huggingface.co, search for its name (for example Qwen/Qwen-Image-2.1), and read the licence shown on its model page and in its LICENSE file. For an Ollama model, look it up on ollama.com, or run: ollama show <name> --license. For code from GitHub, read the LICENSE file in its repository. If in doubt, ask the developer.

[THIRD_PARTY_MODELS.md](THIRD_PARTY_MODELS.md) lists the models FriendAlly downloads or can use and where each comes from, so you can look up its licence (in the app: Help > *Third-party models*). Setup lists the models it is about to download and asks you to agree to their licences first, and Settings reminds you whenever you choose a model.

## Getting started

You need Windows 10 or 11 and, for the voice and moving lips, an NVIDIA graphics card (8 GB+; 16 GB for the
best quality) with a current driver. About 30 GB of free disk space (more for the optional downloads below).

1. Put the FriendAlly folder where you like (e.g. `C:\FriendAlly`). Avoid folders that sync to the cloud.
2. Double-click **`start.bat`**. The first time it runs the setup, which installs everything into this folder
   (and [Ollama](https://ollama.com), which runs the language models, if you don't have it yet; Windows may ask
   you to accept its installer). It downloads about 14 GB (19 GB on 16 GB+ cards), so it takes a while. If it
   stops (no internet, closed window), just run it again: it carries on where it stopped. Before downloading it
   lists the AI models and asks you to agree to their licences. At the end it offers two **optional** downloads,
   only for making your own: MeYouTalk's mouth-shape model (Fast, about 17 GB, or Best, about 33 GB) and the
   idle-video studio (about 16 GB). FriendAlly works without them; get them later from Settings or with
   `download_mouth_model.bat` / `download_idle_video_models.bat`.
3. Setup picks the quality for your graphics card:
   - **20 GB or more** (e.g. RTX 3090 / 4090): the emotional Qwen3-TTS voice and full-quality lips.
   - **16–19 GB** (e.g. RTX 4080, 4060 Ti 16 GB): the emotional Qwen3-TTS voice and fast lips.
   - **10–15 GB** (e.g. RTX 3060 12 GB): the fast Kokoro voice and fast lips.
   - **Less** (or no NVIDIA card): the Kokoro voice, without moving lips.
   You can change all of this later in Settings. To choose yourself, run `setup.bat high`, `setup.bat standard`
   or `setup.bat basic` (or `setup.bat best`).
4. After that, **`start.bat`** opens FriendAlly. The window appears when everything has loaded (20–40 seconds).

The first time, FriendAlly adds the two **starter friends**: Poppy, who starts talking to you straight away (she
has emotion videos), and Sue (she has MeYouTalk mouth videos; switch to her in Settings > Friends). The first
time you open ⚙ Settings, a welcome explains how to **import** a friend someone shared with you or **create**
your own (the **Help** button next to *Friends* shows it again any time).

## Talking

- Use a headset or speakers and just talk. FriendAlly listens all the time; pause and they answer.
- You can interrupt them mid-sentence, like a real conversation. You can also type in the box at the bottom.
- When you open the window, they say hello and remember where you left off.
- After a while of quiet they fall asleep (and tidy their memories). Talk to wake them up.
- 🎙 mutes the microphone, 🧠 shows what's going on inside (mood, memories), ⚙ opens Settings.

## Friends (Settings → Friends)

- **+ New friend**: give them a name. They start as a copy of Poppy (her settings, Rules, voice and her identity with the new name), then make them your own: photo, personality and voice in the sections below.
- **Talk to …** switches friends. Each friend has their own face, voice, mood, memories and conversation.
- **Export** makes one `.zip` to share a friend or keep a backup. It asks whether to include memories: by
  default it doesn't (memories can contain private things you told them).
- **Import a friend**: copy a shared `.zip` into the **`imports`** folder (button: *Open the imports
  folder*), choose it and press **Import**. Choose **into** a new friend, or into one of your friends to replace
  only some **parts** of them:
  - **Identity**: identity text, photo, voice.
  - **Prompts**: the Prompt Builder steps, brain (which models), conversation style, memory settings. They become that friend's defaults
    (*Restore default prompts* goes back to them). Emotions and videos are never touched.
  - **Emotions & videos** (one part: emotions belong with their videos): the videos, the emotions with their
    strengths and default, which video each shows (the whole setup is replaced by the file's), idle and sleeping
    videos, mouth looks. Videos with the same file name replace yours.
  - **Memories**: memories, conversations, the Current situation and About the User. They replace, never merge. Memories can be
    private: only bring them in from someone you trust.

  Before anything is replaced, the whole friend is saved to `backups\<Name> <date time>.zip` (it shows in the
  import list, so going back is just another import). The name stays, unless you tick *Also change their name*
  when importing an Identity; their folder is renamed the next time FriendAlly starts.
- **Remove** takes a friend off the list and keeps them as `removed_friends\<Name>.zip`, memories included.
  They appear in the import list, so you can bring them back any time.

## Making a friend

- **Photo**: a portrait with the face near the middle works best.
- **Identity**: who they are, how they talk, what they care about.
- **Voice**: Kokoro (fast, many voices) or Qwen3-TTS (describe any voice in words; very expressive; needs a
  16 GB graphics card when used with moving lips).
- **Idle video**: makes the photo come alive (breathing, blinking). *Make idle video* creates one from the
  photo; or add your own `.mp4` (ideally a seamless loop, face towards the camera, mouth closed). All of a
  friend's videos stay in their library; switch any time.
- **Emotions**: the moods they can feel. Link a video to an emotion and they show it as body language while
  you are talking (they always go back to the idle video to think and to talk, so their lips can move).
  **Strengths** are how strongly a feeling is felt (the list is yours, weakest first: e.g. *slightly /
  moderately / intensely*: "slightly happy" is a small smile, "intensely happy" is overjoyed). Each row has a
  strength: "All strengths", or a video just for one (e.g. sad → Sad, sad/intensely → Crying; angry/slightly →
  Pouting, angry/moderately → Annoyed, angry/intensely → Angry). Nothing changes until **Update emotions**: it
  saves the whole section at once (emotions, strengths, default emotion, videos) and shows it again as saved;
  *Back to what's saved* throws changes away. The strength drop-downs follow the list as you type it, and a
  strength renamed in the same place keeps its videos.
  *Import a folder* links a whole set at once: name each video after its emotion (`Videos\Poppy\Happy.mp4`,
  `Angry.mp4`, …; "Angry" finds the emotion "angry or hateful"). `Idle.mp4` becomes the idle video,
  `Sleeping.mp4` the sleeping video, and a picture in the folder can become the photo. A video with no
  matching emotion becomes a new emotion named after it, and a video with the same name as one already linked
  replaces it. One sub-folder per emotion works too (`Happy\clip.mp4`).
- **Video names**: each slot shows the video's own file name. Adding a video with the same name for the same
  emotion replaces the old one. If that name already belongs to a different video used elsewhere, FriendAlly
  asks before saving the new one as `Angry(1).mp4`. *Remove unused videos* (next to *+ Add emotion*) deletes
  videos that no emotion, the idle video or the sleeping video uses; *Export* only includes used videos.

## Lip-sync and the mouth (Settings → Lip-sync)

The talking mouth is drawn onto the idle video by MuseTalk. A new video is prepared once (1–3 minutes); the
status next to *Save* at the top of Settings shows when the lips are ready (dark red = preparing,
dark green = ready).

**Engine**: *MuseTalk* draws a mouth for any face. *MeYouTalk* (the default) draws it from a **mouth pack**:
pictures of the friend's own mouth shapes, made once for one idle video, timed to the spoken words by a small
aligner (about 1.9 GB of graphics memory). Both come with FriendAlly and setup installs both. Choose *MeYouTalk*
and press *Update lip-sync*: a friend whose idle video has a pack uses MeYouTalk (Poppy's and Sue's come with FriendAlly),
any other friend keeps MuseTalk (the note under Engine says which, and why). Only the chosen engine's settings
show. *MeYouTalk quality*: *Standard* (13 mouth shapes), *Transitions* (23: in-between shapes for smoother
changes, if the pack has them) or *Video* (short mouth-transition videos: the lips and jaw really move between
sounds; for a pack with a `MeYouTalk Video` folder, see `MeYouTalk\VIDEO_MOUTHS.md`). MeYouTalk times each whole sentence from its words, so the voice waits for the
first mouth frames: about 3 seconds at first, then adapting to this computer's speed (1.5-6 s); its thinking
sounds are analysed in advance and start sooner. Each engine has its own timing (MuseTalk −300 ms, MeYouTalk
0 ms) and its own mouth look for each video.

**Mouth pack** (with MeYouTalk chosen) shows the idle video's first frame with a **red dot** (the left corner of
the lips) and a **blue dot** (the right corner), and a *Mouth size* slider. For a friend with a pack the dots
show where its mouth is: move them (or the size) and press *Move the mouth here* to re-place it in a few seconds
(the shapes stay the same; the previous position is kept).
**A new idle video** (even the same face with a blue shirt) is a different file, so the pack isn't placed on it
yet and the friend uses MuseTalk meanwhile: the title says *placed on another idle video* and the dots start
where the mouth was. Check them and press *Use this mouth pack here* (or *Update lip-sync*): a few seconds, no
new shapes. The pack remembers its place on each idle video, so switching back needs nothing. **Mouth pack to
use** can also put another friend's pack (or one that comes with MeYouTalk) on this friend: they get a copy (their
own pack is kept beside it) and the mouth blend starts on *Automatic*, since a big blend would bring the other
face's nose and cheeks along. Best on a similar face; a human mouth on a cartoon works, and looks it.
*Make a mouth pack* makes one from the idle video
(for a human face the corners are found for you): it needs the mouth-shape model, downloaded once after you
agree to its licences, **Fast** (about 17 GB, Qwen-Image-2.1-Turbo, a little less detail) or **Best** (about
33 GB, Qwen-Image-2.1, about twice as slow), then takes about 10 minutes on a 12 GB graphics card while your
friend pauses. Making one works best with 32 GB of memory (RAM): Settings warns with less, and the download
stops before it starts if the disk is too full. The pack goes in the friend's folder (`lipsync-library\`); a
previous one is kept beside it, and *Move the mouth here* keeps the previous position in
`avatar-calibration.previous.json`.
**Mouth movement** sets how one mouth picture fades into the next: *Dissolve: up to N frames* (a
shape fades in over its own length, up to that many frames, so long shapes glide and quick ones stay crisp)
and *Ghost on quick shapes* (how much of the previous mouth still shows on the last fade frame). For *Video*
quality: *Video fade frames* (the crossfade where two sounds meet on their way to and from neutral; 0 = off),
*Motion blur* with its *strength*, *Blur up to* (only movements this short are blurred), *Blur from* (where on
the mouth the blur starts, around the lower lip) and *Blur edge* (how softly it starts).

**For power users: edit the mouth shapes yourself.** A mouth pack is plain PNG pictures, so any image editor
can touch them up or replace them. They're in `characters\<friend>\lipsync-library\images\`: one per mouth shape
(`ah.png`, `ee.png`, `oo.png`...) and the in-betweens (`mid_ah.png`...). To keep them working: keep the file
names, keep each picture 512 × 512, and don't move, resize or crop the face (it must line up with `rest.png`).
Only an oval around the mouth is blended onto the video, so changes elsewhere are ignored. The in-betweens
don't follow your edits: change them to match. Copy the folder first, then press *Update lip-sync* to see the
result. The pictures that guide new packs are in `MeYouTalk\image_creator\references\poppy-expanded13\crops\`
(256 × 256 mouth close-ups, same names): change them to steer every pack made afterwards.

### Your own mouth videos (Video quality for your own friend)

Sue's natural mouth comes from 37 short videos of her lips and jaw, each moving from one sound back to a relaxed
mouth. You can make the same 37 for your own friend, and FriendAlly turns them into their mouth pack in under a
minute (no mouth-shape model to download). It's the most work, and gives the most natural mouth.

1. **Save their face.** In Settings → Lip-sync (engine *MeYouTalk*), put the red and blue dots on the lip corners
   and press *Save their face for mouth videos*. It saves `characters\<friend>\mouth-video-face.png`: their
   idle video's face, framed exactly like Sue's mouth videos (512 × 512, the mouth in the same place and the same
   size). Start every mouth video from this picture, so they all line up. A sharp, front-facing idle video works
   best.
2. **Make the 37 videos.** `examples\Mouth videos\` has the two ComfyUI workflows and all the prompts Sue's were
   made with, and its README has the steps. Drag a workflow video into ComfyUI to load it. In short:
   - Make your friend say lists of sounds (*Get Shapes Workflow*) and grab a still of each mouth shape.
   - Line the stills up on the neutral one, so the eyes and nose don't move.
   - Make each video from a sound's still to a relaxed mouth (*Create Mouth Transitions Workflow*).
   - Even the speed out to 24 frames in a video editor.

   Sue's own 37 are in `starter\sue\lipsync-library\MeYouTalk Video\`.
3. **Check each one.** It should start on the sound's mouth shape and end on a relaxed, closed or slightly open
   mouth, without the head or camera moving. 512 × 512 and 24 frames like Sue's is best; other sizes and lengths
   work if the framing is the same.
4. **Name them exactly like Sue's**, including capitals and commas (`Neutral-Ee_Ee,I.mp4`,
   `Neutral-Oh_T,D,Y.mp4`...). The full list is in `MeYouTalk\VIDEO_MOUTHS.md`.
5. **Give them to your friend.** Press *Open their MeYouTalk Video folder* in the Mouth pack box (it makes
   `characters\<friend>\MeYouTalk Video\`) and copy the videos into it.
6. **Make the pack.** Reopen Settings. *Mouth pack to use* now offers *Their own mouth videos (37 of 37)*. Check
   the dots are on the lip corners and press *Make the pack from these videos* (or *Update lip-sync*). The still
   mouth shapes for Standard and Transitions quality are taken from the videos too. The videos move into the
   pack, and any earlier pack is kept beside it (`lipsync-library.old-…`).
7. Choose **MeYouTalk quality: Video** and press *Update lip-sync*. If one sound looks wrong, make that video
   again, put it in `characters\<friend>\lipsync-library\MeYouTalk Video\` with the same name, and press
   *Update lip-sync*.

Missing videos are named in Settings before you start. The 13 that the still shapes come from must be there;
for any other missing video, another one stands in and the log names the missing one.

**Quality** chooses the decoder that turns MuseTalk's result into the picture: *Fast* (a tiny decoder, about
2.6 GB of graphics memory, about 60 mouth frames a second on an RTX 3060 (12 GB)) or *Full* (the original Stable Diffusion
decoder, sharper, about 4.6 GB and about 18 frames a second on an RTX 3060 (12 GB): for 20 GB+ cards). **Advanced** has
the rest: frames per batch (16 is fastest: 68 frames a second and 3.5 GB with Fast on an RTX 3060 (12 GB); Full at 8 uses
4.6 GB, at 4 3.6 GB), how much sound each mouth frame hears (snappy vs. smooth), face-tracking smoothing, how
close-ups are enlarged (MuseTalk draws a 256-pixel face), and picture quality (JPEG, 95 by default).

**Mouth look preview** (per video) shows a real generated mouth on the video as you change:

- **Mouth position and size**: *Automatic* finds the mouth on human-like faces. For cartoon or creature faces,
  untick it and move the zone sliders until the **green box** covers the closed lips; the **yellow box** shows
  the mouth that will be drawn (*Mouth size* scales it; have fun with huge mouths).
- **Mouth color**: automatic color matching, then brightness, contrast, saturation, sharpness.
- **Mouth blend area**: MuseTalk's automatic lower-face area, or a custom box-to-oval shape around the mouth,
  with its size, fall-off and roundness.

Each part has its own *Default* button: it goes back to how this friend's video arrived (an imported friend's own settings, Poppy's for Poppy). **Where the mouth is drawn inside the blend** (Mouth blend area) moves the moving mouth up, down or sideways without moving the blend: the preview's red dot is where MuseTalk draws it, the blue dot where it will appear (shows at once). A new idle video starts with the mouth look you were using (a friend's very first video: the automatic mouth position at MuseTalk's own mouth size; Poppy keeps her own look). **Saved versions** keeps looks you like (with the Advanced settings) in 9 named slots per friend: *Load* fills the section, *Update lip-sync* applies it. Nothing changes for your friend until you press **Update lip-sync**,
the one button for the whole section: it applies the quality, Advanced options and mouth look together, then
the preview shows the new mouth. *Back to what's running* throws your changes away.

## Memory

They remember important things about anyone: you, themselves ("Poppy lives in a treehouse by the creek"),
and the people and pets in your lives, written with names. They keep **About the User**: a short profile of who you
are (Name, Gender, Age, Role, Description, Preferences, Relationship, one line each; Settings → Character, under Identity), which they
update when something lasting about you comes up (untick *Let … update this* to write it yourself). Settings →
Memory shows what they remember. *Start fresh* forgets everything (the old data is moved to the friend's
`data\old_<date>` folder, not deleted).

**The Current situation** keeps track of what is happening between you right now: *Previously* (what just
finished), *Currently* (what each of you is doing: who does what to whom) and *Future plans*. Every time you
speak it is updated from the last 60 lines, in its own request before the reply (about a second; asked together
with the emotion it missed changes like "we're at the creek now").
(Until 2.7.9 it was asked together with the imagined thought and leaked into it: a third fewer memories were
found. The imagined thought is now asked on its own.) It believes you first, then the two roles (Identity and About the User), then what it already had, and
your friend's own words last: if your friend slips and says something that swaps who does what, it isn't taken as
fact. A suggestion stays a plan until it's done, and "okay" or "so..." changes nothing. The reply sees the
situation and only the last 8 lines, so a finished activity stays finished. Settings → Memory shows it (*Clear
the situation* starts it again).

New memories are made when something in the situation finishes (the shared experience: "Steve lifted Mia overhead
at training and then...") and from lines that leave the memory window (Brain, 80 lines). They leave 6 at a time
(Brain → *Lines leaving at once*), so the memory model sees a whole exchange, with the 2 lines before them shown only
to understand them (Prompts → Memories, the Leaving entry). Related memories already stored are shown next to them
so nothing is repeated: a memory nearly the same as a stored one (by meaning, *Skip a new memory this close…*, 0.8)
isn't saved, and sleep merges a change ("no longer likes chocolate, now strawberry") into the old one. Memories are one to five sentences in the third person with names, keep who did what to whom,
and leave out what's only happening now.

How a memory comes back when you finish talking:

1. **The imagined thought**, asked on its own: what a memory would be about ("The user has
   a sister."), a guess at the answer ("The user's sister is called Maya.") and up to 4 search words.
2. Two searches through all the memories, and both sets of results go to the Judge:
   - **a. Find by meaning**: the embedding model (`embeddinggemma:300m`, on the processor) compares the imagined
     thought with every memory, so "my pup" finds "the user's dog". The closest 4 go on, if at least 0.35 similar.
   - **b. Find by words**: a plain text search, like a search box, for the search words plus your own last words
     (little words like "the" left out). Any one word is a match; memories with more of the words rank higher, and
     rare words (a name like Biscuit) count far more than common ones (like broke). The best 3 go on.
   Searching 10,000 memories takes a few milliseconds, so there's no need to split them up.
3. **The Judge**: the memory model scores each memory found from 0 to 1 (would a close friend think of it right
   now?). Then the program adds the *newer memory bonus*: 0.08 to the newest (by the date it was made), down in
   equal steps to 0 for the oldest, and the same for memories made together, so a correction wins over the memory
   it corrects. Memories scoring at least 0.75, up to
   2, go into the reply. If none pass, the guess is scored on its own and, if it passes, goes in labelled
   *imagined, not a real memory*. Memories and guesses are background: your friend mentions them only when it
   matters, and a guess as a guess.

Each memory has two dates: when it was **made** (never changes) and when it was **last recalled** (when it last
reached a reply). When a category is full, the memories recalled longest ago are forgotten first.

New memories keep the emotion felt about them and up to two categories. After updating to 2.0, the first sleep
rewrites what your friend said about their own life in the third person and writes About the User from what they
remember about you.

Tested on 2,000 and 10,000 made-up memories with 30 real ones hidden among them: imagining first brings back
3-4 times more of the right memories than searching with your words, and the whole recall takes about 2.4 s
whatever the number of memories. Settings > Memory > *Get another model* downloads other embedding models. Of
those tried (10,000 memories), embeddinggemma:300m found the most, then qwen3-embedding:0.6b (3 times slower on
the processor), then nomic-embed-text; embeddinggemma-2 only runs on Macs for now.

Every number in these steps is in Settings → Memory; every prompt is in Settings → Prompts.

## Settings worth knowing

- **App → Full screen**: the video as big as the window and held still (no sway or tilt), captions over it, and
  the buttons fade until you move the mouse. On a wide screen the captions and a taller typing box sit on the left (Enter sends, Shift+Enter for a new line) and the buttons bottom right. Just start typing: any key brings the typing box back and types there, no mouse needed. The window opens full screen; double-click the video or press F11 to
  switch, Esc to leave. **Dark mode** next to it (until you choose, it follows Windows).
- **App → Allow Background Running**: your friend keeps listening and talking while FriendAlly is minimised or
  behind a movie, YouTube or a game. Off (the default): while the window is hidden your friend hears nothing. Use
  headphones with it on, or your friend hears the movie or game too. While the window is hidden the lips don't
  move (nobody sees them), which leaves the graphics card to the game.
- **Typing**: while you type, your friend reacts as if you were saying it ("reading…"): their emotion and emotion
  videos follow your words, and they don't fall asleep. They answer when you press Enter. Stop typing without
  sending and they finish the emotion video they're playing, then go back to idle.
- **How they feel**: the Live emotion step sees both roles (Identity and About the User), the Current situation
  and the last 6 lines, but what you're saying right now counts most, and it's asked to feel like a normal person
  would: calm about everyday things, sad about bad news, strong feelings only when it's natural. It is shown the
  list of emotions and strengths (without the list, a model that wanted "delighted" was forced into "disgusted").
- **A friend's brain goes with them**: the models chosen in Brain belong to the friend. Switching friend
  switches models (the last friend's are unloaded); if this computer doesn't have one, FriendAlly asks to
  download it, or the friend keeps today's brain.
- **Steady emotions**: while you talk or type, a feeling never drops back to neutral midway, a new feeling has to
  show up twice in a row before it replaces the current one, and each expression is held at least 5 seconds
  (Emotions > Hold each expression).
- **Voice → Voice engine**: *their voice cloned + emotion* (the default on 16 GB+ cards) says every sentence in
  one voice clip of your friend, so they always sound the same, with their current emotion guiding how it's said
  (about 5 GB of graphics memory; the *small* clone about 3.3 GB). *Designed for every sentence* makes the voice
  fresh from the description each time (it can drift a little); *Kokoro* is fast and light. To change a cloned
  voice: describe it (tone first: "Husky, mid-pitched woman in her twenties."), *Make 3 takes*, listen, *Use this
  one*. *Advanced* takes a recording instead (5-20 s, only voices you have the right to use); FriendAlly writes
  down what's said in it for you to check. The voice clip goes with the friend in exports.
- **Close FriendAlly** (⏻ in the window, click twice): "Shutting down FriendAlly…" while the conversation is
  saved into memories and About the User, then the window and FriendAlly close together. Closing the window
  saves too. If saving gets stuck, *Close without saving* (or closing again) closes at once, and after 2 minutes
  FriendAlly closes anyway; what wasn't saved is saved next time. When the computer sleeps, FriendAlly stays open
  while its window does. Starting FriendAlly while one is still closing waits for it; while one is running, its
  window opens.
- **Emotions → After talking, show how they feel**: when they finish talking, the video for the emotion they
  feel plays once ("I'm so excited about our walk!", then the Excited video), then the idle video. Talking or
  typing to them while it plays switches to what they feel now, as usual. On for starter Poppy.
- **Contents** (top of Settings): every section and box in Settings; click one and it opens, ready to edit,
  with the page scrolled to it. Boxes you open stay open the next time Settings opens.
- **Emotions → Play the emotion videos' sound**: breathing, sighs and giggles from the emotion videos, softly,
  while you're talking to them, and when an emotion video plays once after they talk (never over their voice).
  The idle and sleeping videos stay silent.
- **Brain → Daydreaming**: each time the sleep timer ticks there's a chance (1 in 10 by default) that your friend
  lets their mind wander: two random words and two memories become a curious question ("Have you ever thought
  about…?"). *Worth asking?* scores it; if it's good enough they ask you out loud, waking up if they were asleep,
  otherwise they sleep on. Only while their window is on screen and can hear you; nothing is saved for later.
  The words are in `core\daydream_words.txt` (add your own).
- **Brain → Conversation model**: any Ollama model works. Reasoning models (DeepSeek-R1 and the like) think before
  every answer, even with thinking off: FriendAlly gives them room for it so a reply still comes, and Settings
  warns that replies start several seconds later.
- **App → Hide the console window**: the black console disappears once the window is open; closing the window
  then closes FriendAlly completely.
- **Hearing**: Phonon-2 (the default: accurate, runs on the processor, no graphics memory), Qwen3-ASR (a
  little faster, about 1.7 GB of graphics memory) or faster-whisper. Hover the ⓘ for details. If Phonon-2 isn't
  downloaded, *Download Phonon-2* appears under Hearing.
- **Voice steadiness** (Qwen3-TTS): lower keeps the same voice line after line; higher is livelier but can drift.
  Describe the voice in a few words that fit only one kind of voice ("A cute 14-year-old girl."); every sentence
  is spoken fresh from the description, so long descriptions drift. The mood is added as how it's said.
- **Brain**: the memory window (how many lines of conversation are kept before they become memories; the Reply
  itself sees the last 8 and the Current situation 60, set in Prompts), and whether they say hello when you open
  the window.
- **None options** for small graphics cards (or to make room for a bigger brain): Voice engine *None* (replies
  appear as text), Hearing *None* (type to talk), Lip-sync quality *None* (no moving lips). Each frees its
  graphics memory; only the brain is always needed.

## Prompts (Settings → Prompts)

Everything FriendAlly asks the language models, as **steps** in the order they happen:

- **Each turn**: *Live emotion* (while you talk) → *Imagine* + *Current situation* → *Memory search* → *Judge* →
  *Reply*.
- **When the window opens**: *Greeting* (*Where we left off* only if you add it to the Greeting).
- **Memory making** (something finished, or old lines leaving the memory window): *Memories*, *About the User*.
- **Asleep**: *Tidy memories*.

Each step is a list of **entries**, sent top to bottom, each with ✔ on/off, ↑ ↓ and ✕:

- **Simple text**: your own words; `{assistant_name}` (your friend) and `{user_name}` (you, from About the User;
  "The User" until they know your name) are filled in. Ctrl+Z / Ctrl+Y undo and redo any change in Prompts.
- **Stored** entries: *Identity* and *About the User* (both under Character), *Rules*, and your own (*Stored entries* at the
  top: write something once, use it in several steps).
- **Live** information, filled in at that moment: what the user is currently saying, the conversation, the emotion, the memories,
  the Current situation, the time since your last chat... *+ Add entry* only offers what that step has.
- A stored or live entry can carry **sub-entries before and after** it. If it's empty, they're all left out, or
  its *if empty* text is used instead (e.g. the "THINGS YOU REMEMBER" heading only appears with memories).
- 🔒 entries are how FriendAlly works and can't be removed: the answer format (sent as a JSON schema), where
  the instructions end and the request starts, and the Greeting's use of the Reply's instructions.

Every step has **Preview prompt** (exactly what would be sent, with ticks to pretend each piece of live
information is there or empty), **What was sent last** (and the answer), **Test this step** (runs it now;
nothing is saved), its usual speed, and **Default**. Layout matters to small models: one extra blank line once
made the Judge score the right memories 0, so test after changing a step.

Prompts belong to each friend: **Save prompts** keeps your edits. **Saved versions** has 9 slots: *Save into
this slot…* keeps the prompts on screen under a few words of your own, *Load* brings a version back. *Default*
(what the friend arrived with: the starter, the file they were imported from, or FriendAlly's own) can be loaded
but never saved over, so trying things is safe. If a step can't work (for example nothing is left below the 🔒
line), Save says which one and marks it in red; nothing is saved. They go with
*Export*, and importing a friend's *Prompts* part makes them that friend's new defaults. Personality belongs in
**Identity**.

**Updating to 2.4**: the steps were rebuilt around the Current situation, so each friend's steps from before go
into a save slot named *Before 2.4* (load it to compare) and they get the new ones. Stored entries such as your
Rules stay as they are. Identity and About the User work best in the new one-line-each form (Name, Gender, Age, Role,
Description, Preferences, Relationship); Poppy's starter identity shows it.

**What an export holds**: everything about the friend (photo, identity, voice, emotions and videos, mouth
settings, memory settings, prompts, conversation style such as max sentences and temperature), and their
memories (with About the User) only if you choose. Their brain (which models) goes with them; settings about your computer stay behind: hearing, voice
engine, lip-sync quality and the app window.

## If something goes wrong

- **The lips don't move**: check the status next to *Save* in Settings: after a new video or a mouth change, the
  lips are being prepared (1–3 minutes).
- **Only the idle video plays, they don't fall asleep, or "talking" shows with no voice**: usually the graphics
  card's memory is full. The brain, the voice, the lips and the window's videos all share it, and when it runs
  out, whatever asks last doesn't get any: an emotion or sleeping video doesn't load, or a sentence can't be
  spoken. Watch the graphics memory in Task Manager (Performance → GPU → Dedicated GPU memory); near the top
  (for example 23 of 24 GB), expect this. Other programs (games, browsers with video) use it too, so it can happen
  with less in use by FriendAlly. What helps: *Settings → App → Play the videos on the processor* (on by default:
  the videos then need no graphics memory), a smaller voice (the *small* clone, or Kokoro), *Fast* lips, or a
  smaller brain. If the voice fails, the rest of the reply is shown as captions, and the trace says
  `TTS FAILED`; a video that doesn't play is tried once more and the trace says `VIDEO-ERROR`.
- **"FriendAlly is already running"**: close the other FriendAlly console window first.
- **Logs**: `runtime\friendally.log` (what happened), `runtime\trace\` (every step in detail, with the
  words left out: see Privacy), `runtime\crash.log` (if FriendAlly ever stops unexpectedly).

## Privacy

Everything stays on this computer. What you and your friend say, their Identity, About the User, the Current
situation and their memories are kept only in the friend's own folder (`characters\<friend>\`): the same things
Export puts in a friend file. The logs keep what happened and how long it took; the words themselves are written
as "Text redacted for privacy". To make a friend forget for good: *Remove* them (Settings → Friends), then delete
their file in `removed_friends\` (and any copies in `backups\` or exports you made). *Start fresh* keeps the old
memories in the friend's `data\old_<date>` folder: delete it to forget them for good. The first time 2.7.8
starts, it deletes the older traces (they held the words) and takes the words out of `friendally.log`.

## Folders

| Folder | What's in it |
|---|---|
| `characters\` | your friends: settings, photo, videos, memories |
| `imports\` | put shared friend files here to import them |
| `removed_friends\` | removed friends, as importable `.zip` files |
| `backups\` | a friend as they were before an import replaced parts of them (importable `.zip` files) |
| `starter\` | the starter friends (Poppy and Sue) |
| `runtime\` | logs and FriendAlly's own working files |
| `avatar_studio\` | MuseTalk (lip-sync) and the idle-video studio |
| `MeYouTalk\` | the MeYouTalk lip-sync engine and mouth-pack maker (its own MIT licence; see its README) |
| `characters\<friend>\lipsync-library\` | the friend's mouth pack (MeYouTalk): pictures, placement, `MeYouTalk Video\` |
| `characters\<friend>\MeYouTalk Video\` | your own mouth videos, waiting to become the friend's pack (see *Your own mouth videos*) |
| `examples\Mouth videos\` | the ComfyUI workflows (inside the videos) and prompts Sue's mouth videos were made with |
