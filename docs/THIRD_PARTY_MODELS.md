# Third-party models and your responsibility

FriendAlly can download and run AI models made by other developers. These models are not part of FriendAlly and are not covered by FriendAlly's own licence: each one comes with its own licence and terms from its developer, and some do not allow commercial use. You are responsible for reading and following the licence of every model you download or use with FriendAlly, including any changes its developer makes later. FriendAlly's authors make no statement about any model's licence and accept no responsibility for how you use a model. FriendAlly is a free, non-commercial research project and is not intended for commercial use; we strongly recommend you don't use it commercially, as that may breach a model's licence.

How to find a model's licence: for a Hugging Face model, go to huggingface.co, search for its name (for example Qwen/Qwen-Image-2.1), and read the licence shown on its model page and in its LICENSE file. For an Ollama model, look it up on ollama.com, or run: ollama show <name> --license. For code from GitHub, read the LICENSE file in its repository. If in doubt, ask the developer.

## What FriendAlly downloads or can use

These are the models FriendAlly's setup and features download, by their name at the source, so you can look up each licence yourself. FriendAlly doesn't describe or summarise any licence: read it on the developer's own page. Models you add yourself (another brain from Ollama, for example) have their own licences too.

| Model | What FriendAlly uses it for | Where it comes from |
|---|---|---|
| Qwen3.5 4B | the brain | Ollama: `qwen3.5:4b` |
| Qwen3-ASR 0.6B | hearing (if Phonon-2 can't run) | Ollama: `frozenlab/qwen3-asr:0.6b` |
| EmbeddingGemma 300M | finding memories by meaning | Ollama: `embeddinggemma:300m` |
| Kokoro 82M | the fast voice | Hugging Face: `hexgrad/Kokoro-82M` |
| Qwen3-TTS VoiceDesign | the designed voice | Hugging Face: `Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign` |
| Qwen3-TTS Base | the cloned voice | Hugging Face: `Qwen/Qwen3-TTS-12Hz-1.7B-Base` |
| Phonon-2 | hearing | Hugging Face: `FermionResearch/Phonon-2` |
| MuseTalk 1.5 | lip-sync (MuseTalk) | GitHub and Hugging Face: `TMElyralab/MuseTalk` |
| SD VAE ft-mse | lip-sync (MuseTalk, Full quality) | Hugging Face: `stabilityai/sd-vae-ft-mse` |
| Whisper tiny | lip-sync (MuseTalk) | Hugging Face: `openai/whisper-tiny` |
| Face parsing (BiSeNet) | lip-sync (MuseTalk's face mask) | Hugging Face: `ManyOtherFunctions/face-parse-bisent` |
| TAESD | lip-sync (MuseTalk, Fast quality) | Hugging Face: `madebyollin/taesd` |
| face-alignment (FAN, S3FD) | lip-sync (MuseTalk's face landmarks) | GitHub: `1adrianb/face-alignment` |
| Qwen3-ForcedAligner 0.6B | lip-sync (MeYouTalk: when each word is said) | Hugging Face: `Qwen/Qwen3-ForcedAligner-0.6B-hf` |
| Rhubarb Lip Sync | lip-sync (MeYouTalk: word sounds) | GitHub: `DanielSWolf/rhubarb-lip-sync` |
| PocketSphinx | lip-sync (MeYouTalk: sounds inside each word) | GitHub: `cmusphinx/pocketsphinx` |
| Qwen-Image-2.1 | making a new friend's mouth shapes (MeYouTalk: its text encoder and decoder; the whole model for Best quality) | Hugging Face: `Qwen/Qwen-Image-2.1` |
| Qwen-Image-2.1-Turbo | making a new friend's mouth shapes (MeYouTalk) | Hugging Face: `Qwen/Qwen-Image-2.1-Turbo` |
| Qwen-Image-2.1-Turbo GGUF (unsloth) | the smaller download of Qwen-Image-2.1-Turbo that MeYouTalk uses | Hugging Face: `unsloth/Qwen-Image-2.1-Turbo-GGUF` |
| Qwen-Image-2.1 FP8 text encoder (unsloth) | the smaller download of Qwen-Image-2.1's text encoder that MeYouTalk's Fast mouth shapes use | Hugging Face: `unsloth/Qwen-Image-2.1-FP8` |
| LTX-Video 2B | making idle videos | Hugging Face: `Lightricks/LTX-Video` |
| T5 v1.1 XXL encoder | making idle videos | Hugging Face: `mcmonkey/google_t5-v1_1-xxl_encoderonly` |
| Silero VAD | noticing when you speak | GitHub: `snakers4/silero-vad` |
