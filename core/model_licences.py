"""Third-party AI models: what FriendAlly downloads or can use, and where each one comes from.

FriendAlly deliberately says nothing about what any model's licence allows: licences belong to the models'
developers and can change, so the only reliable place to read one is the developer's own page. Setup lists the
models it is about to download and asks you to agree to their licences (tools/setup_models.py), Settings reminds
you whenever a model is chosen, and docs/THIRD_PARTY_MODELS.md explains how to find each licence.
"""

NOTICE = ("FriendAlly can download and run AI models made by other developers. These models are not part of "
          "FriendAlly and are not covered by FriendAlly's own licence: each one comes with its own licence and terms "
          "from its developer, and some do not allow commercial use. You are responsible for reading and following "
          "the licence of every model you download or use with FriendAlly, including any changes its developer makes "
          "later. FriendAlly's authors make no statement about any model's licence and accept no responsibility for "
          "how you use a model. FriendAlly is a free, non-commercial research project and is not intended for "
          "commercial use; we strongly recommend you don't use it commercially, as that may breach a model's licence.")
REMINDER = ("Before using it, read this model's licence on its developer's page and make sure you agree to it. You "
            "are responsible for following the licences of the models you use, including changes their developers "
            "may make later.")
HOW_TO_FIND = ("How to find a model's licence: for a Hugging Face model, go to huggingface.co, search for its name "
               "(for example Qwen/Qwen-Image-2.1), and read the licence shown on its model page and in its LICENSE "
               "file. For an Ollama model, look it up on ollama.com, or run: ollama show <name> --license. For code "
               "from GitHub, read the LICENSE file in its repository. If in doubt, ask the developer.")

# id (what FriendAlly downloads, by its name at the source): (name, what FriendAlly uses it for, where it comes from)
MODELS = {
    "qwen3.5:4b": ("Qwen3.5 4B", "the brain", "Ollama"),
    "frozenlab/qwen3-asr:0.6b": ("Qwen3-ASR 0.6B", "hearing (if Phonon-2 can't run)", "Ollama"),
    "embeddinggemma:300m": ("EmbeddingGemma 300M", "finding memories by meaning", "Ollama"),
    "hexgrad/Kokoro-82M": ("Kokoro 82M", "the fast voice", "Hugging Face"),
    "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign": ("Qwen3-TTS VoiceDesign", "the designed voice", "Hugging Face"),
    "Qwen/Qwen3-TTS-12Hz-1.7B-Base": ("Qwen3-TTS Base", "the cloned voice", "Hugging Face"),
    "FermionResearch/Phonon-2": ("Phonon-2", "hearing", "Hugging Face"),
    "TMElyralab/MuseTalk": ("MuseTalk 1.5", "lip-sync (MuseTalk)", "GitHub and Hugging Face"),
    "stabilityai/sd-vae-ft-mse": ("SD VAE ft-mse", "lip-sync (MuseTalk, Full quality)", "Hugging Face"),
    "openai/whisper-tiny": ("Whisper tiny", "lip-sync (MuseTalk)", "Hugging Face"),
    "ManyOtherFunctions/face-parse-bisent": ("Face parsing (BiSeNet)", "lip-sync (MuseTalk's face mask)", "Hugging Face"),
    "madebyollin/taesd": ("TAESD", "lip-sync (MuseTalk, Fast quality)", "Hugging Face"),
    "1adrianb/face-alignment": ("face-alignment (FAN, S3FD)", "lip-sync (MuseTalk's face landmarks)", "GitHub"),
    "Qwen/Qwen3-ForcedAligner-0.6B-hf": ("Qwen3-ForcedAligner 0.6B", "lip-sync (MeYouTalk: when each word is said)",
                                         "Hugging Face"),
    "DanielSWolf/rhubarb-lip-sync": ("Rhubarb Lip Sync", "lip-sync (MeYouTalk: word sounds)", "GitHub"),
    "cmusphinx/pocketsphinx": ("PocketSphinx", "lip-sync (MeYouTalk: sounds inside each word)", "GitHub"),
    "Qwen/Qwen-Image-2.1": ("Qwen-Image-2.1", "making a new friend's mouth shapes (MeYouTalk: its text encoder and "
                            "decoder; the whole model for Best quality)", "Hugging Face"),
    "Qwen/Qwen-Image-2.1-Turbo": ("Qwen-Image-2.1-Turbo", "making a new friend's mouth shapes (MeYouTalk)",
                                  "Hugging Face"),
    "unsloth/Qwen-Image-2.1-Turbo-GGUF": ("Qwen-Image-2.1-Turbo GGUF (unsloth)", "the smaller download of "
                                          "Qwen-Image-2.1-Turbo that MeYouTalk uses", "Hugging Face"),
    "unsloth/Qwen-Image-2.1-FP8": ("Qwen-Image-2.1 FP8 text encoder (unsloth)", "the smaller download of "
                                   "Qwen-Image-2.1's text encoder that MeYouTalk's Fast mouth shapes use", "Hugging Face"),
    "Lightricks/LTX-Video": ("LTX-Video 2B", "making idle videos", "Hugging Face"),
    "mcmonkey/google_t5-v1_1-xxl_encoderonly": ("T5 v1.1 XXL encoder", "making idle videos", "Hugging Face"),
    "snakers4/silero-vad": ("Silero VAD", "noticing when you speak", "GitHub"),
}


def lookup(model_id):
    """(name, used for, where it comes from) for a model id or Ollama name, else None."""
    if model_id in MODELS:
        return MODELS[model_id]
    base = str(model_id).split(":")[0]
    for k, v in MODELS.items():
        if k.split(":")[0] == base:
            return v
    return None


def where(model_id):
    """'Hugging Face: Qwen/Qwen-Image-2.1' - where to look up its licence (no claim about what it says)."""
    found = lookup(model_id)
    return f"{found[2] if found else 'its developer'}: {model_id}"


def as_dicts():
    return [{"id": k, "name": v[0], "used_for": v[1], "source": v[2]} for k, v in MODELS.items()]
