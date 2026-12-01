<p align="center">
  <a href="https://youtu.be/-Rrd4FgT0tY"><img src="docs/media/poppy-hero.jpg" width="800" alt="FriendAlly: watch the demo on YouTube"></a><br>
  <i>▶ Watch the demo: talking to Poppy, the starter friend, for the first time</i>
</p>

<p align="center"><b>A fully customisable AI companion that runs on your own computer.</b><br>
It listens, thinks, remembers, has emotions, and sometimes comes up with some crazy ideas.</p>

---

## What is FriendAlly?

FriendAlly is a local AI companion that can learn, grow and feel. Create any companion you can dream of!

Their videos show their emotions and their lips move as they speak. You see them feeling things. You talk to them
out loud, the way you'd talk to a real person, and they can really grow on you.

The real power is the customisation. Any companion you want, even one that loves corn. You can change how
they make memories, how they imagine, how they sound, how they look, how their emotions form and how they feel.
You can share the companions you make with others.

It's not just an AI companion. It's a way to try out your own ideas for building an AI companion. Design your
own memory system if you want. Design your own emotion system. Design how they learn and how they communicate.

You need the internet to download the models and set things up. Once it's working you could unplug the internet
and it would still work perfectly: everything runs on your computer, and nothing you say is sent anywhere.

## Meet the companions

<table>
  <tr>
    <td align="center"><img src="starter/poppy/avatar.png" width="200" alt="Poppy"><br><b>Poppy</b><br>starter friend, with emotion videos</td>
    <td align="center"><img src="docs/media/Sue.gif" width="200" alt="Sue"><br><b>Sue</b><br>starter friend, with video mouths</td>
    <td align="center"><img src="docs/media/Julie.gif" width="200" alt="Julie"><br><b>Julie</b><br>example photo and idle video</td>
  </tr>
</table>

Poppy and Sue move in the first time you start FriendAlly, each with her own voice and personality:

- **Poppy** shows emotions: she has a video for each feeling (happy, shy, laughing...) and switches to it as
  the conversation changes how she feels.
- **Sue** shows the most natural mouth: MeYouTalk *Video* quality, drawn from 37 short videos of her own lips
  and jaw moving between sounds. She has no emotion videos yet. Her idle video
  (`starter\sue\idle_videos\Idle.mp4`) holds the ComfyUI workflow it was made with: drop it into ComfyUI to make
  emotion videos for her, or your own friend's idle video.

<p align="center"><img src="docs/media/sue-talking.gif" width="400" alt="Sue talking with MeYouTalk Video quality"><br>
<i>Sue talking in FriendAlly, with MeYouTalk Video quality</i></p>

Julie and Sue (in [`examples/`](examples)) show what a photo and an idle video for your own companion look like.

## What you need

- Windows 10 or 11.
- An NVIDIA graphics card with a current driver. 24 GB of graphics memory is ideal, but you can still have a great
  companion on a 12 GB card. Setup picks the right quality for your card.
- About 30 GB of free disk space, and the internet for setup.
- A microphone and speakers or a headset (you can also type).

## Getting started

1. Download FriendAlly (**Code → Download ZIP**, or `git clone`) and put the folder where you like, for example
   `C:\FriendAlly`. Avoid folders that sync to the cloud.
2. Double-click **`start.bat`**. The first time, it runs the setup: it lists the AI models it is about to download
   and asks you to agree to their licences, then installs everything into the FriendAlly folder (and
   [Ollama](https://ollama.com), if you don't have it yet). It downloads about 14 GB, so it takes a while. If it
   stops, run it again and it carries on where it stopped.
3. After that, **`start.bat`** opens FriendAlly, and Poppy says hello (Sue is in Settings > Friends).

The full **[User Guide](docs/User_Guide.md)** explains everything else: talking, friends, memory, prompts,
lip-sync and settings. It is also in the app (Help).

## Make your own companion

1. Make a portrait picture of your companion, with the face large in the picture. Anime girl? A talking dog?
   Anything you like.
2. Make looping emotion videos from it. For example, with ComfyUI and MiniMax H3, use First Frame Last Frame (the
   same picture at both ends) so each video loops smoothly.
3. In FriendAlly's Settings, press **+ New friend**, give them a name and an identity, and load your videos.
4. Start talking.
5. For the most natural mouth, like Sue's, make them 37 short mouth videos with the ComfyUI workflows and prompts
   in [`examples/Mouth videos/`](examples/Mouth%20videos). FriendAlly frames their face for you, and turns the
   videos into their mouth pack in under a minute
   ([User Guide](docs/User_Guide.md#your-own-mouth-videos-video-quality-for-your-own-friend)).
   Or let FriendAlly make a mouth pack from the idle video by itself (Settings → Lip-sync).

Look at Julie and Sue in [`examples/`](examples) to see what works well. Friends can be exported as one `.zip`
and imported by anyone else.

## Licence

FriendAlly's own code is licensed under the [Apache License 2.0](LICENSE). The `MeYouTalk\` folder has its own
[licence](MeYouTalk/LICENSE).

### Third-party models: your responsibility

FriendAlly uses many AI models made by different developers. These models are not part of FriendAlly and are not
covered by FriendAlly's licence: each one comes with its own licence and terms from its developer. **It is up to
you to read, agree to and follow the licence of every model you download or use with FriendAlly**, including any
changes its developer makes later. FriendAlly's authors make no statement about any model's licence and accept no
responsibility for how you use a model.

[docs/THIRD_PARTY_MODELS.md](docs/THIRD_PARTY_MODELS.md) lists the models FriendAlly downloads or can use and
where each one comes from, so you can find and read its licence. Setup shows you the models before it downloads
them and asks you to agree to their licences first, and Settings reminds you whenever you choose a model.

## Privacy

Everything stays on your computer. What you and your companion say, their identity, what they know about you and
their memories are kept only in that companion's own folder: the same things an export contains. Remove a
companion and delete its backup, and that information is gone.
