"""Private Telegram bot that generates images with the installed Qwen-Image LoRA.

    uv run modal deploy telegram_bot.py
    uv run modal run telegram_bot.py::set_webhook

Settings come from the Modal secret `comfyui-telegram` (see README).
"""

import asyncio
import hmac
import json
import os
import random
import re
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from typing import NamedTuple

import modal

from main import MODELS_DIR, image, models

APP_NAME = "comfyui-telegram"
app = modal.App(APP_NAME)
secret = modal.Secret.from_name(APP_NAME)
web_image = (
    modal.Image.debian_slim(python_version="3.13")
    .pip_install("fastapi")
    .add_local_python_source("main")
)

COMFY_PORT = "8188"
COMFY_URL = f"http://127.0.0.1:{COMFY_PORT}"
START_TIMEOUT = 300
RENDER_TIMEOUT = 480

# Instagram shapes: 4:5 post, square post, 9:16 story and landscape post.
SIZES = {
    "tall": (1024, 1280),
    "square": (1024, 1024),
    "story": (864, 1536),
    "wide": (1216, 832),
}
SHAPE_NAMES = {"tall": "📷 Portrait", "square": "⬜ Square", "story": "📱 Story", "wide": "🌄 Wide"}
DEFAULT_SIZE = "tall"
# Video sizes: multiples of 64, because the first pass runs at half size.
VIDEO_SIZES = {
    "tall": (768, 960),
    "square": (960, 960),
    "story": (768, 1344),
    "wide": (1152, 768),
}
VIDEO_FPS = 24
VIDEO_FRAMES = 5 * VIDEO_FPS + 1
# Added to every prompt. Describes the photo, not the person, whose look comes from the LoRA.
STYLE = (
    ". Bright, airy lifestyle photo, 85mm lens, soft light from one side, face well lit and in "
    "sharp focus, softly blurred uncluttered background, natural skin texture, "
    "fresh true-to-life colours"
)
NEGATIVE = (
    "blurry, low quality, noisy, harsh flash, underexposed, face in shadow, blank white sky, "
    "washed out, oversaturated, plastic skin, stiff pose, wide open mouth, short sleeves, "
    "bare forearms, sheer fabric, cluttered background, distorted hands, extra fingers, text, "
    "watermark, logo"
)
MAX_PROMPT = 1000  # a caption holds 1024
MAX_CAPTION = 1024  # Telegram's limit
REWRITE = (
    "Rewrite this photo description so that it includes the change. If they conflict, the change "
    "wins and the old detail goes. Keep every other detail. Reply with only the new description, "
    "in English, on one line.\n\nDescription: {prompt}\nChange: {change}"
)
MOTION = (
    "This photo will become a 5-second video: {prompt}\n\nWrite what happens in it, in English, "
    "in one or two short sentences: {action}. Do not describe the clothes, the place or the "
    "camera. Reply with only those sentences."
)
ACTION = (
    "she keeps her pose, her hands and her gentle expression, looking the same way with her eyes "
    "open, while one small thing beside or behind her moves softly, such as leaves, steam, rain or "
    "light"
)
# Likeness drops when the camera moves, the face is small, or hands come near the face.
VIDEO_STYLE = (
    " Her face, hair and clothes stay exactly the same throughout. Slow, natural, realistic "
    "movement. The camera does not move. Soft ambient sound, no speech, no music."
)
# The LoRA is of a real person, so sexual prompts are refused.
BLOCKED_WORDS = (
    r"nud\w*", "naked", "nsfw", "topless", r"undress\w*", "unclothed",
    "lingerie", "bikinis?", "underwear", "bras?", "pant(?:y|ies)", "thongs?",
    r"(?:no|without)(?: \w+)? cloth(?:es|ing)", r"bare[- ]?(?:chest|breast)\w*",
    r"sex\w*", r"erotic\w*", r"porn\w*", r"seductive\w*", r"sensual\w*",
    "cleavage", "breasts?", r"boob\w*", "nipples?", r"genital\w*", r"fetish\w*",
)
BLOCKED = re.compile(rf"\b({'|'.join(BLOCKED_WORDS)})\b", re.IGNORECASE)

HELP = (
    "Tap a button below and I'll invent a scene:\n"
    "🎲 New picture\n"
    "🎬 New video, 5 seconds, in reel shape\n\n"
    "Under each picture you can get another version, animate it or change its shape.\n\n"
    "You can also describe your own picture, or reply to one to change it: red hijab\n\n"
    "If you post a video, turn on Instagram's AI label."
)
# These buttons stay at the bottom of the chat; tapping one sends its text.
SURPRISES = {"🎲 New picture": "photo", "🎬 New video": "video"}
KEYBOARD = {"keyboard": [[{"text": name} for name in SURPRISES]], "resize_keyboard": True}
KEYBOARD["is_persistent"] = True

# A random scene takes one item from FRAMINGS, a look and a scene from the same set, and one of
# MOODS; repeated lines are more likely. Close shots keep the face best.
FRAMINGS = {
    "photo": (
        "chest-up portrait, face large in the frame, body turned slightly to one side",
        "chest-up portrait, face large in the frame, body turned slightly to one side",
        "waist-up photo, slightly off-centre, body at a relaxed angle",
        "waist-up photo, slightly off-centre, body at a relaxed angle",
        "waist-up photo, slightly off-centre, body at a relaxed angle",
        "three-quarter length photo, body at a relaxed angle",
    ),
    "video": ("waist-up photo, hands in view, body turned slightly to one side",),
}
MOODS = (
    "looking at the camera with a soft closed-mouth smile",
    "looking at the camera with a soft closed-mouth smile",
    "looking at the camera, calm and relaxed",
    "glancing to one side with a small smile",
    "a small natural laugh, eyes smiling",
)
# Every garment has its own colour, or the model paints the whole outfit like the hijab.
INDOOR_LOOKS = (
    "mocha jersey hijab, oatmeal knitted cardigan over a loose ivory dress",
    "white cotton hijab, loose dusty blue linen dress with long sleeves",
    "olive green modal hijab, loose cream knitted jumper with long sleeves",
    "dusty rose modal hijab, warm grey cardigan over a loose white blouse",
)
INDOOR_SCENES = (
    ("sitting at a cafe table by a large window, both hands around a ceramic cup, soft daylight "
     "from the side, warm wood interior behind"),
    ("at a kitchen counter, placing white tulips in a glass vase, morning window light from the "
     "side, plain pale cupboards behind"),
    ("sitting on a linen sofa with an open book on the lap, one hand on the page, late afternoon "
     "window light, plain warm wall behind"),
    ("beside a tall window on a rainy day, holding a mug at chest height, cool soft window light, "
     "one warm lamp far behind"),
    ("watering a potted plant on a windowsill with a small metal can, bright morning side light, "
     "plain white wall behind"),
    ("in a quiet library, one hand resting on a wooden shelf, soft window light from the side, "
     "wooden shelves far behind"),
)
SUNNY_LOOKS = (
    "ivory modal hijab, loose powder blue cotton dress with long sleeves",
    "sand cotton hijab, loose white linen shirt with long sleeves and a tan skirt",
    "pale pink modal hijab, loose ivory dress with long sleeves",
    "soft blue modal hijab, loose cream linen abaya",
)
SUNNY_SCENES = (
    ("sitting on a stone garden bench, holding a small bunch of white daisies in the lap, morning "
     "sun through leaves, fresh greenery behind"),
    ("under a blossoming cherry tree, one hand lightly touching a low branch, bright open shade, "
     "pale blossom behind"),
    ("in a lavender field, holding a few lavender stems at waist height, low golden sun from "
     "behind, soft purple rows behind"),
    ("on a quiet beach, holding a straw bag in both hands, warm low sun from the side, calm sea "
     "behind"),
    ("on a balcony with potted olive trees, both hands resting on the railing, early morning side "
     "light, hazy rooftops behind"),
    ("in front of a flower stall, holding a paper-wrapped bunch of cream roses, bright shade, "
     "green stems behind"),
)
COOL_LOOKS = (
    "cream wool hijab, camel wool coat over a chocolate brown dress",
    "soft grey jersey hijab, navy wool coat over a cream knitted jumper",
    "burgundy modal hijab, beige trench coat over a cream knitted jumper",
)
COOL_SCENES = (
    ("on a park path in autumn, both hands around a plain paper cup, low golden sun from behind, "
     "amber trees behind"),
    ("beside a mountain lake, hands loosely clasped, soft misty morning light, green pine slopes "
     "behind"),
    ("on a wooden bridge in a forest, one hand resting on the rail, soft light through tall trees, "
     "sunlit green forest behind"),
    ("in a quiet old street, one hand resting on a stone wall, late afternoon side light, "
     "warm stone houses behind"),
    ("holding a plain clear umbrella in light rain, soft grey daylight, wet street with blurred "
     "warm shop lights behind"),
    ("sitting on a wooden park bench, holding one golden leaf in the lap, late afternoon side "
     "light, golden trees behind"),
)
DRESSY_LOOKS = (
    "champagne chiffon hijab, flowing emerald green kaftan with fine gold embroidery",
    "pearl grey chiffon hijab, flowing black abaya with silver embroidered cuffs",
    "dusty mauve chiffon hijab, loose ivory salwar kameez with fine mauve embroidery",
)
DRESSY_SCENES = (
    ("in an arched stone courtyard, one hand resting on a column, golden hour side light, pale "
     "arches behind"),
    ("sitting in a velvet armchair in an elegant lounge, hands resting in the lap, warm lamp light "
     "from the side, cream panelled wall behind"),
    ("on a marble staircase, one hand on the banister, soft daylight from a tall window, pale "
     "stone wall behind"),
    ("at a dinner table by a window just after sunset, both hands around a small tea glass, warm "
     "lamp light on the face, blue evening window behind"),
    ("beside a garden arch of white roses, holding a small clutch bag in both hands, soft evening "
     "sun from the side, green hedge behind"),
    ("on a terrace just after sunset, holding a small glowing lantern at waist height, warm light "
     "on the face, dusky blue sky behind"),
)
SETS = (
    (INDOOR_LOOKS, INDOOR_SCENES),
    (SUNNY_LOOKS, SUNNY_SCENES),
    (COOL_LOOKS, COOL_SCENES),
    (DRESSY_LOOKS, DRESSY_SCENES),
)
REPLIES = {
    "help": HELP,
    "blocked": "I can't make that kind of picture.",
    "lost": "I can't read that picture any more. Please send the description again.",
}
FAILED = "😕 That one didn't work."
COMMANDS = {
    "square": "Square post",
    "story": "Full-screen story or reel cover",
    "wide": "Landscape post",
    "help": "How to use this bot",
}


class Order(NamedTuple):
    """A picture to make, or only a reply (a key of REPLIES) when `reply` is set."""

    prompt: str = ""
    size: str = DEFAULT_SIZE
    seed: int | None = None  # None: a new random picture
    change: str = ""  # to work into the prompt first, or what happens in a video
    kind: str = "photo"  # or "file" or "video"
    reply: str = ""


# The bot stores nothing: a picture's caption is its prompt, and its buttons hold shape and seed.
# A video's caption also has what was asked to happen in it, after this mark.
ACTION_MARK = "\n\n🎬 "


def button(text: str, size: str, seed: int | None, kind: str = "photo") -> dict:
    return {"text": text, "callback_data": f"{size}:{'new' if seed is None else seed}:{kind}"}


def picture_buttons(size: str, seed: int) -> dict:
    shapes = [button(name, key, seed) for key, name in SHAPE_NAMES.items() if key != size]
    first = [button("🔄 Another", size, None), button("📥 Full size", size, seed, "file")]
    animate = [button("🎬 Animate", size, seed, "video")]
    return {"inline_keyboard": [first, animate, shapes]}


def video_buttons(size: str, seed: int) -> dict:
    return {"inline_keyboard": [[button("🎬 Another take", size, seed, "video")]]}


def surprise(kind: str) -> Order:
    """Return an order for a random scene."""
    looks, scenes = random.choice(SETS)
    prompt = ", ".join(map(random.choice, (FRAMINGS[kind], looks, scenes, MOODS)))
    return Order(prompt, "story" if kind == "video" else DEFAULT_SIZE, kind=kind)


def trim(text: str, limit: int = MAX_PROMPT) -> str:
    """Cut to a length the way Telegram counts, in UTF-16 units."""
    return text.strip().encode("utf-16-le")[: limit * 2].decode("utf-16-le", "ignore")


def join_action(prompt: str, action: str) -> str:
    return trim(f"{prompt}{ACTION_MARK}{action}", MAX_CAPTION) if action else prompt


def split_action(caption: str) -> tuple[str, str]:
    prompt, _, action = caption.partition(ACTION_MARK)
    return prompt, action


def parse_button(data: str, message: dict) -> Order:
    if data.startswith("idea:"):  # from help messages sent before SURPRISES existed
        return surprise("photo")
    # A picture has its prompt as the caption; a failure message has it after a blank line.
    prompt = message.get("caption") or (message.get("text") or "").partition("\n\n")[2]
    match = re.fullmatch(r"(\w+):(new|\d+):(photo|file|video)", data)
    if not prompt or not match or match[1] not in SIZES:
        return Order(reply="lost")
    seed = None if match[2] == "new" else int(match[2])
    prompt, action = split_action(prompt)
    return Order(prompt, match[1], seed, action if match[3] == "video" else "", match[3])


def parse_text(message: dict) -> Order:
    text = (message.get("text") or "").strip()
    if text in SURPRISES:
        return surprise(SURPRISES[text])
    size = None
    if text.startswith("/"):
        command, *rest = text.split(maxsplit=1)
        size = command[1:].split("@")[0].lower()
        if size not in SIZES:
            return Order(reply="help")
        text = rest[0] if rest else ""
    original = message.get("reply_to_message") or {}
    if original.get("caption") and (original.get("from") or {}).get("is_bot") and (text or size):
        old = Order(split_action(original["caption"])[0])
        for row in (original.get("reply_markup") or {}).get("inline_keyboard", []):
            for key in row:
                if key.get("callback_data", "").endswith((":file", ":video")):
                    old = parse_button(key["callback_data"], original)
        # The same seed keeps the new picture close to the old one.
        kind = "video" if original.get("video") else "photo"
        return Order(old.prompt, size or old.size, old.seed, trim(text) or old.change, kind)
    return Order(trim(text), size or DEFAULT_SIZE) if text else Order(reply="help")


def parse_update(update: dict, allowed: set[str]) -> tuple[str, Order] | None:
    """Return the chat ID and order, or None when the update must be ignored."""
    query = update.get("callback_query")
    message = (query or update).get("message") or {}
    chat = message.get("chat") or {}
    chat_id = str(chat.get("id", ""))
    if chat.get("type") != "private" or chat_id not in allowed:
        return None
    order = parse_button(query.get("data", ""), message) if query else parse_text(message)
    if BLOCKED.search(f"{order.prompt} {order.change}"):
        order = Order(reply="blocked")
    return chat_id, order


def node(class_type: str, **inputs) -> dict:
    return {"class_type": class_type, "inputs": inputs}


def text_encoder() -> dict:
    return node(
        "CLIPLoader",
        clip_name="qwen3vl_8b_int8_convrot.safetensors",
        type="qwen_image",
        device="default",
    )


def build_text_graph(request: str) -> dict:
    """Return a workflow in which the picture model's own text encoder answers a request."""
    return {
        "clip": text_encoder(),
        "write": node(
            "TextGenerate",
            clip=["clip", 0],
            prompt=request,
            max_length=400,
            sampling_mode="off",
        ),
        "show": node("PreviewAny", source=["write", 0]),
    }


def build_graph(prompt: str, lora: str, size: str, seed: int) -> dict:
    """Return the ComfyUI workflow; ["name", n] links to output n of that node."""
    width, height = SIZES[size]
    return {
        "model": node(
            "UNETLoader",
            unet_name="qwen_image_2.1_int8_convrot.safetensors",
            weight_dtype="default",
        ),
        "lora": node(
            "LoraLoaderModelOnly", model=["model", 0], lora_name=lora, strength_model=1.0
        ),
        "cache": node("QwenImage21Cache", model=["lora", 0], device="auto", dtype="default"),
        "clip": text_encoder(),
        "vae": node("VAELoader", vae_name="qwen_image_2.1_vae_bf16.safetensors"),
        "text": node(
            "TextEncodeQwenImage21",
            clip=["clip", 0],
            prompt=prompt + STYLE,
            negative_prompt=NEGATIVE,
            resolution=1024,
        ),
        "latent": node("EmptyLatentImage", width=width, height=height, batch_size=1),
        "sample": node(
            "KSampler",
            model=["cache", 0],
            positive=["text", 0],
            negative=["text", 1],
            latent_image=["latent", 0],
            seed=seed,
            steps=30,
            cfg=3.0,
            sampler_name="euler",
            scheduler="simple",
            denoise=1.0,
        ),
        "decode": node("VAEDecode", samples=["sample", 0], vae=["vae", 0]),
        # Preview files go to ComfyUI's temp folder, so no picture is kept.
        "save": node("PreviewImage", images=["decode", 0]),
    }


def build_video_graph(picture: dict, motion: str, size: str, seed: int) -> dict:
    """Extend a picture workflow so that LTX-2.5 (distilled) animates the picture.

    It makes a half-size video first, then doubles it and refines it in a short second pass.
    Both passes start and end on the picture, so that the face cannot drift away from it.
    """
    width, height = VIDEO_SIZES[size]
    audio = {"v_half": ["v_empty_audio", 0], "v_full": ["v_half_split", 1]}

    def sample(noise_seed: int, sigmas: str, latent: str) -> dict:
        """Denoise a video whose first frame is the picture, and pin its last frame too."""
        return {
            f"{latent}_start": node(
                "LTXVImgToVideoInplace",
                vae=["v_vae", 0],
                image=["v_image", 0],
                latent=[latent, 0],
                strength=1.0,
                bypass=False,
            ),
            f"{latent}_pinned": node(
                "LTXVAddGuide",
                positive=["v_prompt", 0],
                negative=["v_prompt", 1],
                vae=["v_vae", 0],
                latent=[f"{latent}_start", 0],
                image=["v_image", 0],
                frame_idx=-1,
                strength=1.0,
            ),
            f"{latent}_av": node(
                "LTXVConcatAVLatent",
                video_latent=[f"{latent}_pinned", 2],
                audio_latent=audio[latent],
            ),
            f"{latent}_guider": node(
                "LTXVDualCFGGuider",
                model=["v_model", 0],
                positive=[f"{latent}_pinned", 0],
                negative=[f"{latent}_pinned", 1],
                video_cfg=1.0,
                audio_cfg=1.0,
            ),
            f"{latent}_noise": node("RandomNoise", noise_seed=noise_seed),
            f"{latent}_sigmas": node("ManualSigmas", sigmas=sigmas),
            f"{latent}_sample": node(
                "SamplerCustomAdvanced",
                noise=[f"{latent}_noise", 0],
                guider=[f"{latent}_guider", 0],
                sampler=["v_sampler", 0],
                sigmas=[f"{latent}_sigmas", 0],
                latent_image=[f"{latent}_av", 0],
            ),
            f"{latent}_split": node("LTXVSeparateAVLatent", av_latent=[f"{latent}_sample", 0]),
            # The pinned frame was added after the last one; this takes it off again.
            f"{latent}_done": node(
                "LTXVCropGuides",
                positive=[f"{latent}_pinned", 0],
                negative=[f"{latent}_pinned", 1],
                latent=[f"{latent}_split", 0],
            ),
        }

    return {
        **{name: item for name, item in picture.items() if name != "save"},
        "v_model": node(
            "UNETLoader",
            unet_name="ltx-2.5-22b-distilled-transformer-comfy-int8-convrot.safetensors",
            weight_dtype="default",
        ),
        "v_clip": node(
            "CLIPLoader",
            clip_name="gemma4-12b-with-proj-ltx-2.5-comfy-int8-convrot.safetensors",
            type="ltxv",
            device="default",
        ),
        "v_vae": node("VAELoader", vae_name="ltx-2.5-video-vae-bf16.safetensors"),
        "v_audio_vae": node("VAELoader", vae_name="ltx-2.5-audio-vae-bf16.safetensors"),
        "v_upscaler": node(
            "LatentUpscaleModelLoader",
            model_name="ltx-2.5-latent-spatial-upscaler-x2-bf16-1.0.safetensors",
        ),
        # The picture has an alpha channel, which LTX cannot read.
        "v_rgb": node("SplitImageWithAlpha", image=["decode", 0]),
        "v_image": node("LTXVPreprocess", image=["v_rgb", 0], img_compression=18),
        "v_text": node("CLIPTextEncode", clip=["v_clip", 0], text=motion + VIDEO_STYLE),
        "v_negative": node("CLIPTextEncode", clip=["v_clip", 0], text="cartoon, video game, ugly"),
        "v_prompt": node(
            "LTXVConditioning",
            positive=["v_text", 0],
            negative=["v_negative", 0],
            frame_rate=float(VIDEO_FPS),
        ),
        "v_sampler": node("KSamplerSelect", sampler_name="euler_ancestral"),
        "v_half": node(
            "EmptyLTXVLatentVideo",
            width=width // 2,
            height=height // 2,
            length=VIDEO_FRAMES,
            batch_size=1,
        ),
        "v_empty_audio": node(
            "LTXVEmptyLatentAudio",
            audio_vae=["v_audio_vae", 0],
            frames_number=VIDEO_FRAMES,
            frame_rate=VIDEO_FPS,
            batch_size=1,
        ),
        **sample(
            seed,
            "1.0, 0.99375, 0.9875, 0.98125, 0.975, 0.909375, 0.725, 0.421875, 0.0",
            "v_half",
        ),
        "v_full": node(
            "LTXVLatentUpsampler",
            samples=["v_half_done", 2],
            upscale_model=["v_upscaler", 0],
            vae=["v_vae", 0],
        ),
        **sample(seed, "0.85, 0.7250, 0.4219, 0.0", "v_full"),
        "v_frames": node(
            "VAEDecodeTiled",
            samples=["v_full_done", 2],
            vae=["v_vae", 0],
            tile_size=512,
            overlap=64,
            temporal_size=64,
            temporal_overlap=16,
        ),
        "v_audio": node(
            "LTXVAudioVAEDecode", samples=["v_full_split", 1], audio_vae=["v_audio_vae", 0]
        ),
        "v_video": node(
            "CreateVideo", images=["v_frames", 0], audio=["v_audio", 0], fps=float(VIDEO_FPS)
        ),
        "save": node(
            "SaveVideo",
            video=["v_video", 0],
            filename_prefix="video",
            format="mp4",
            **{"format.codec": "h264"},
        ),
    }


def encode_file(fields: dict, name: str, data: bytes) -> tuple[bytes, str]:
    """Return a multipart form body with a file in the field `name`, and its content type.

    The file is an MP4 when the field is "video", otherwise a PNG.
    """
    filename, mime = ("video.mp4", "video/mp4") if name == "video" else ("picture.png", "image/png")
    boundary = uuid.uuid4().hex
    head = "".join(
        f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'
        for key, value in fields.items()
    )
    head += (
        f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; '
        f'filename="{filename}"\r\nContent-Type: {mime}\r\n\r\n'
    )
    body = head.encode() + data + f"\r\n--{boundary}--\r\n".encode()
    return body, f"multipart/form-data; boundary={boundary}"


def telegram(method: str, fields: dict, file: tuple[str, bytes] | None = None) -> dict:
    """Call a Telegram Bot API method, optionally with a file as (field name, data)."""
    url = f"https://api.telegram.org/bot{os.environ['TELEGRAM_BOT_TOKEN']}/{method}"
    if file is None:
        body, content_type = json.dumps(fields).encode(), "application/json"
    else:
        body, content_type = encode_file(fields, *file)
    request = urllib.request.Request(url, body, {"Content-Type": content_type})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        # Raised without the URL, which contains the token.
        detail = error.read().decode(errors="replace")[:300]
        raise RuntimeError(f"Telegram {method} failed: {error.code} {detail}") from None


def try_telegram(method: str, fields: dict) -> dict:
    """Call Telegram for something optional: a failure is only logged."""
    try:
        return telegram(method, fields)
    except (OSError, RuntimeError) as error:
        print(error)
        return {}


def comfy(path: str, payload: dict | None = None) -> bytes:
    """Call the local ComfyUI server: GET, or POST when there is a payload."""
    data = None if payload is None else json.dumps(payload).encode()
    request = urllib.request.Request(COMFY_URL + path, data)
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read()


@app.cls(
    image=image.add_local_python_source("main"),
    gpu="L40S",
    timeout=1500,  # covers start(), write(), one picture or video, and the Telegram calls
    scaledown_window=180,  # stay ready while the user looks at the picture and taps a button
    max_containers=1,
    volumes={MODELS_DIR: models},
    secrets=[secret],
)
class Generator:
    server = None

    def running(self) -> bool:
        return bool(self.server) and self.server.poll() is None

    # Not a modal.enter hook: Modal restarts containers that fail there forever, on a paid GPU.
    def start(self):
        """Start ComfyUI and wait until it answers, unless it is already running."""
        if self.running():
            return
        self.server = subprocess.Popen(
            ["python", "main.py", "--port", COMFY_PORT], cwd="/root/ComfyUI"
        )
        deadline = time.monotonic() + START_TIMEOUT
        while True:
            try:
                comfy("/system_stats")
                return
            except OSError:
                if self.server.poll() is not None or time.monotonic() > deadline:
                    raise RuntimeError("ComfyUI did not start") from None
                time.sleep(1)

    def run(self, graph: dict) -> dict:
        """Run a workflow and return its outputs by node name."""
        prompt_id = json.loads(comfy("/prompt", {"prompt": graph}))["prompt_id"]
        deadline = time.monotonic() + RENDER_TIMEOUT
        while time.monotonic() < deadline:
            entry = json.loads(comfy(f"/history/{prompt_id}")).get(prompt_id)
            if entry:
                if not entry["outputs"]:
                    raise RuntimeError(f"ComfyUI failed: {json.dumps(entry['status'])[:1500]}")
                return entry["outputs"]
            time.sleep(0.5)
        raise RuntimeError("ComfyUI timed out")

    def write(self, request: str) -> str:
        """Return the text model's answer on one line."""
        text = self.run(build_text_graph(request))["show"]["text"][0]
        return trim(" ".join(text.split()).strip('"'))

    def render(self, prompt: str, size: str, seed: int, motion: str = "") -> bytes:
        """Make one picture and return it as PNG, or with a motion as an MP4 that starts from it."""
        prompt = os.environ.get("PROMPT_PREFIX", "") + prompt
        graph = build_graph(prompt, os.environ["LORA_NAME"], size, seed)
        if motion:
            graph = build_video_graph(graph, motion, size, random.getrandbits(48))
        file = self.run(graph)["save"]["images"][0]
        query = {key: file[key] for key in ("filename", "subfolder", "type")}
        return comfy(f"/view?{urllib.parse.urlencode(query)}")

    def stop(self):
        if self.server:
            self.server.kill()
            self.server.wait()

    @modal.method()
    def generate(self, chat_id: str, order: Order, status_id: int | None):
        """Make a picture or video and send it, keeping the status message up to date meanwhile."""
        status = {"chat_id": chat_id, "message_id": status_id}

        def show(text: str):
            if status_id:
                try_telegram("editMessageText", {**status, "text": text})

        prompt, size, change, kind = order.prompt, order.size, order.change, order.kind
        motion = ""
        seed = random.getrandbits(48) if order.seed is None else order.seed
        try:
            if not self.running():
                show("☕ Waking up, this takes about a minute…")
            self.start()
            if kind == "video":
                show("🎬 Filming, about a minute…")
                motion = self.write(MOTION.format(prompt=prompt, action=change or ACTION))
                motion = f"{prompt}. {motion or change}"
            elif change:
                show("✏️ Working in your change…")
                rewritten = self.write(REWRITE.format(prompt=prompt, change=change))
                prompt, change = rewritten or trim(f"{prompt}, {change}"), ""
            if BLOCKED.search(f"{prompt} {motion}"):
                telegram("sendMessage", {"chat_id": chat_id, "text": REPLIES["blocked"]})
                return
            if kind != "video":
                show("🎨 Drawing…")
            result = self.render(prompt, size, seed, motion)
            buttons = (video_buttons if kind == "video" else picture_buttons)(size, seed)
            fields = {"chat_id": chat_id, "caption": prompt, "reply_markup": json.dumps(buttons)}
            if kind == "video":
                fields["caption"] = join_action(prompt, change)
                width, height = VIDEO_SIZES[size]
                fields |= {"width": width, "height": height, "supports_streaming": "true"}
                telegram("sendVideo", fields, ("video", result))
            elif kind == "file":
                telegram("sendDocument", fields, ("document", result))
            else:
                telegram("sendPhoto", fields, ("photo", result))
        except Exception:
            # ComfyUI may be hung or still busy, so the next picture gets a fresh one.
            self.stop()
            if kind == "video":
                prompt = join_action(prompt, change)
            elif change:
                prompt = trim(f"{prompt}, {change}")
            retry = button("🔁 Try again", size, seed, kind)
            text = f"{FAILED}\n\n{prompt}"
            markup = {"inline_keyboard": [[retry]]}
            try_telegram("sendMessage", {"chat_id": chat_id, "text": text, "reply_markup": markup})
            raise
        finally:
            if status_id:
                try_telegram("deleteMessage", status)


@app.function(image=web_image, secrets=[secret])
@modal.asgi_app()
def webhook():
    from fastapi import FastAPI, HTTPException, Request

    api = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    allowed = {i.strip() for i in os.environ["ALLOWED_CHAT_IDS"].split(",") if i.strip()}
    expected = os.environ["TELEGRAM_WEBHOOK_SECRET"].encode()

    @api.post("/")
    async def receive(request: Request):
        given = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "").encode()
        # An empty secret would match a request without the header.
        if not expected or not hmac.compare_digest(given, expected):
            raise HTTPException(403)
        update = await request.json()
        parsed = parse_update(update, allowed)
        if parsed is None:
            return {}
        chat_id, order = parsed
        # Returning a method in the reply makes Telegram run it, with no extra request.
        # A tapped button shows a spinner until it is answered.
        query = update.get("callback_query")
        answer = {"method": "answerCallbackQuery", "callback_query_id": query["id"]} if query else {}
        if order.reply:
            text = REPLIES[order.reply]
            if query:
                return {**answer, "text": text, "show_alert": True}
            message = {"method": "sendMessage", "chat_id": chat_id, "text": text}
            return message | ({"reply_markup": KEYBOARD} if order.reply == "help" else {})
        status = {"chat_id": chat_id, "text": "⏳ On it…"}
        sent = await asyncio.to_thread(try_telegram, "sendMessage", status)
        status_id = sent.get("result", {}).get("message_id")
        await Generator().generate.spawn.aio(chat_id, order, status_id)
        return answer

    return api


@app.function(image=web_image, secrets=[secret])
def set_webhook():
    """Point Telegram at the deployed webhook and fill the bot's command menu."""
    url = modal.Function.from_name(APP_NAME, "webhook").get_web_url()
    telegram(
        "setWebhook",
        {
            "url": url,
            "secret_token": os.environ["TELEGRAM_WEBHOOK_SECRET"],
            "allowed_updates": ["message", "callback_query"],
            "drop_pending_updates": True,
        },
    )
    commands = [{"command": name, "description": text} for name, text in COMMANDS.items()]
    telegram("setMyCommands", {"commands": commands})
    print("Webhook set")
