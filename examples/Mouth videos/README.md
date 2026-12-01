# Mouth videos: how Sue's 37 were made

<p align="center"><img src="../../docs/media/sue-talking.gif" width="400" alt="Sue talking with MeYouTalk Video quality"><br>
<i>Sue talking with MeYouTalk Video quality, made from these 37 mouth videos</i></p>

Sue's natural mouth comes from 37 short videos, each moving her lips and jaw from one sound back to a relaxed
mouth. These files are the ComfyUI workflows and prompts they were made with, so you can make the same 37 for your
own friend. **Drag a video into ComfyUI to load its workflow** (the workflow is saved inside the video).

| File | What it is |
|---|---|
| `Get Shapes Workflow.mp4` | Makes your friend slowly say lists of sounds, so you can grab a still of every mouth shape |
| `Create Mouth Transitions Workflow.mp4` | Makes one mouth video: from a sound's mouth shape (first frame) to a relaxed mouth (last frame) |
| `Prompts.txt` | Every prompt used: the sound lists for the shapes, and one transition prompt per video |

Sue's idle video, `starter\sue\idle_videos\Idle.mp4`, holds the workflow for her idle and emotion videos too.

The workflows use MiniMax H3 in ComfyUI. The model files are linked in the workflows' notes. Video editing
was done in DaVinci Resolve, but any editor that can grab stills, cut, and change clip speed works.

## Steps

1. **Save their face.** In FriendAlly: Settings → Lip-sync (engine *MeYouTalk*). Put the dots on the lip corners and
   press *Save their face for mouth videos*. You get `characters\<friend>\mouth-video-face.png`, their face framed
   exactly like Sue's mouth videos. Start from this picture so the finished videos line up with the idle video.
2. **Get the mouth shapes.** Run *Get Shapes Workflow* with each sound list from `Prompts.txt` (the first set of
   prompts). In your video editor, grab a still for every mouth shape, plus the two relaxed mouths: *Neutral Ee*
   (lips slightly apart, as after "ee") and *Neutral Oh* (rounder, as after "oh").
3. **Line the stills up.** The head moves a little in these videos, so move each still until the eyes and nose sit
   exactly over the neutral still. Fill any gaps from the neutral picture. **Don't skip this:** stills that aren't
   lined up make the mouth videos drift. Sue's drift by a couple of pixels in many of hers.
4. **Make the 37 transitions.** In *Create Mouth Transitions Workflow*, the sound's still is the first frame and a
   neutral still is the last frame. Use the transition prompts from `Prompts.txt`: the *Neutral Ee* ones end on
   Neutral Ee and the *Neutral Oh* ones end on Neutral Oh. Which neutral each sound goes to is in the checklist in
   [`MeYouTalk/VIDEO_MOUTHS.md`](../../MeYouTalk/VIDEO_MOUTHS.md#the-37-videos-checklist). For example, "lee" uses
   the L shape towards Neutral Ee, but "loo" and "low" go towards Neutral Oh.
5. **Even them out.** In the video editor, cut the repeated still frames at the start. Where the mouth moves too
   fast, slow that part down; where it crawls, speed it up. Make each video **24 frames** and export it.
6. **Name them exactly like Sue's**, capitals and commas included (`Neutral-Ee_Ee,I.mp4`, `Neutral-Oh_T,D,Y.mp4`…).
   Sue's are in `starter\sue\lipsync-library\MeYouTalk Video\`, and the list is in `MeYouTalk\VIDEO_MOUTHS.md`.
7. **Make the pack.** In Settings → Lip-sync, press *Open their MeYouTalk Video folder* and copy the 37 into it.
   Reopen Settings and choose *Their own mouth videos (37 of 37)* in *Mouth pack to use*. Check the dots are on the lip
   corners, then press *Make the pack from these videos*. It takes under a minute. Choose **MeYouTalk quality:
   Video** and press *Update lip-sync*.

If one sound looks wrong later, make that video again and put it in
`characters\<friend>\lipsync-library\MeYouTalk Video\` with the same name. Then press *Update lip-sync*.

The full guide is in the [User Guide](../../docs/User_Guide.md#your-own-mouth-videos-video-quality-for-your-own-friend).
