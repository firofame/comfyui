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
# Added to every prompt. Describes the photo, not the person, whose look comes from the LoRA.
STYLE = (
    ". Polished lifestyle photo, professional full-frame camera, soft flattering light, "
    "sharp focus on the subject, clean uncluttered composition, gentle background blur, "
    "natural skin texture, rich true-to-life colours, magazine-quality editing"
)
NEGATIVE = (
    "blurry, low quality, noisy, harsh flash, washed out, oversaturated, plastic skin, "
    "cluttered background, distorted hands, extra fingers, text, watermark, logo"
)
MAX_PROMPT = 1000  # a caption holds 1024
REWRITE = (
    "Rewrite this photo description so that it includes the change. If they conflict, the change "
    "wins and the old detail goes. Keep every other detail. Reply with only the new description, "
    "in English, on one line.\n\nDescription: {prompt}\nChange: {change}"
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
    "Describe a picture and I'll make it, for example:\n"
    "blue hijab, reading in a garden, morning light\n\n"
    "✏️ To change a picture, reply to it: red hijab, at sunset\n"
    "📐 For another shape, start with /square, /story or /wide\n\n"
    "Or tap an idea:"
)
IDEAS = {
    "📖 Garden": "blue hijab, reading in a garden, morning light",
    "☕ Café": "cream hijab, sitting in a cosy cafe with coffee, smiling",
    "🌅 Beach": "white hijab, flowing dress, walking on a beach at sunset, full body",
    "🏙 City night": "black hijab, on a rooftop, city lights at night",
    "🌸 Blossoms": "pink hijab, under cherry blossom trees, spring",
    "🍂 Autumn": "brown hijab, long beige coat, park with golden autumn leaves",
}
SURPRISE = "🎲 Surprise me"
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
    "help": "Ideas and how to use this bot",
}


class Order(NamedTuple):
    """A picture to make, or only a reply (a key of REPLIES) when `reply` is set."""

    prompt: str = ""
    size: str = DEFAULT_SIZE
    seed: int | None = None  # None: a new random picture
    change: str = ""  # to work into the prompt first
    as_file: bool = False
    reply: str = ""


# The bot stores nothing: a picture's caption is its prompt, and its buttons hold shape and seed.
def button(text: str, size: str, seed: int | None, kind: str = "photo") -> dict:
    return {"text": text, "callback_data": f"{size}:{'new' if seed is None else seed}:{kind}"}


def picture_buttons(size: str, seed: int) -> dict:
    shapes = [button(name, key, seed) for key, name in SHAPE_NAMES.items() if key != size]
    first = [button("🔄 Another", size, None), button("📥 Full size", size, seed, "file")]
    return {"inline_keyboard": [first, shapes]}


def idea_buttons() -> dict:
    ideas = [{"text": name, "callback_data": f"idea:{name}"} for name in (*IDEAS, SURPRISE)]
    return {"inline_keyboard": [ideas[i : i + 2] for i in range(0, len(ideas), 2)]}


def trim(text: str) -> str:
    """Cut to MAX_PROMPT the way Telegram counts, in UTF-16 units."""
    return text.strip().encode("utf-16-le")[: MAX_PROMPT * 2].decode("utf-16-le", "ignore")


def parse_button(data: str, message: dict) -> Order:
    kind, _, name = data.partition(":")
    if kind == "idea":
        prompt = random.choice(list(IDEAS.values())) if name == SURPRISE else IDEAS.get(name)
        return Order(prompt) if prompt else Order(reply="lost")
    # A picture has its prompt as the caption; a failure message has it after a blank line.
    prompt = message.get("caption") or (message.get("text") or "").partition("\n\n")[2]
    match = re.fullmatch(r"(\w+):(new|\d+):(photo|file)", data)
    if not prompt or not match or match[1] not in SIZES:
        return Order(reply="lost")
    seed = None if match[2] == "new" else int(match[2])
    return Order(prompt, match[1], seed, as_file=match[3] == "file")


def parse_text(message: dict) -> Order:
    text = (message.get("text") or "").strip()
    size = None
    if text.startswith("/"):
        command, *rest = text.split(maxsplit=1)
        size = command[1:].split("@")[0].lower()
        if size not in SIZES:
            return Order(reply="help")
        text = rest[0] if rest else ""
    original = message.get("reply_to_message") or {}
    if original.get("caption") and (original.get("from") or {}).get("is_bot") and (text or size):
        old = Order(original["caption"])
        for row in (original.get("reply_markup") or {}).get("inline_keyboard", []):
            for key in row:
                if key.get("callback_data", "").endswith(":file"):
                    old = parse_button(key["callback_data"], original)
        # The same seed keeps the new picture close to the old one.
        return Order(old.prompt, size or old.size, old.seed, change=trim(text))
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


def build_rewrite_graph(prompt: str, change: str) -> dict:
    """Return a workflow in which the picture model's own text encoder edits the prompt."""
    return {
        "clip": text_encoder(),
        "write": node(
            "TextGenerate",
            clip=["clip", 0],
            prompt=REWRITE.format(prompt=prompt, change=change),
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


def encode_file(fields: dict, name: str, data: bytes) -> tuple[bytes, str]:
    """Return a multipart form body with a PNG in the field `name`, and its content type."""
    boundary = uuid.uuid4().hex
    head = "".join(
        f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'
        for key, value in fields.items()
    )
    head += (
        f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; '
        'filename="picture.png"\r\nContent-Type: image/png\r\n\r\n'
    )
    body = head.encode() + data + f"\r\n--{boundary}--\r\n".encode()
    return body, f"multipart/form-data; boundary={boundary}"


def telegram(method: str, fields: dict, file: tuple[str, bytes] | None = None) -> dict:
    """Call a Telegram Bot API method, optionally with a PNG as (field name, data)."""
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
    timeout=960,  # covers start(), render() and the Telegram calls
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

    def rewrite(self, prompt: str, change: str) -> str:
        """Return the prompt with the change worked in."""
        text = self.run(build_rewrite_graph(prompt, change))["show"]["text"][0]
        return trim(" ".join(text.split()).strip('"')) or trim(f"{prompt}, {change}")

    def render(self, prompt: str, size: str, seed: int) -> bytes:
        """Make one picture and return it as PNG."""
        graph = build_graph(prompt, os.environ["LORA_NAME"], size, seed)
        name = self.run(graph)["save"]["images"][0]["filename"]
        return comfy(f"/view?filename={name}&type=temp")

    def stop(self):
        if self.server:
            self.server.kill()
            self.server.wait()

    @modal.method()
    def generate(self, chat_id: str, order: Order, status_id: int | None):
        """Make a picture and send it, keeping the status message up to date meanwhile."""
        status = {"chat_id": chat_id, "message_id": status_id}

        def show(text: str):
            if status_id:
                try_telegram("editMessageText", {**status, "text": text})

        prompt, size, change = order.prompt, order.size, order.change
        seed = random.getrandbits(48) if order.seed is None else order.seed
        try:
            if not self.running():
                show("☕ Waking up, this takes about a minute…")
            self.start()
            if change:
                show("✏️ Working in your change…")
                prompt, change = self.rewrite(prompt, change), ""
            if BLOCKED.search(prompt):
                telegram("sendMessage", {"chat_id": chat_id, "text": REPLIES["blocked"]})
                return
            show("🎨 Drawing…")
            picture = self.render(os.environ.get("PROMPT_PREFIX", "") + prompt, size, seed)
            if order.as_file:
                telegram("sendDocument", {"chat_id": chat_id}, ("document", picture))
            else:
                buttons = json.dumps(picture_buttons(size, seed))
                fields = {"chat_id": chat_id, "caption": prompt, "reply_markup": buttons}
                telegram("sendPhoto", fields, ("photo", picture))
        except Exception:
            # ComfyUI may be hung or still busy, so the next picture gets a fresh one.
            self.stop()
            prompt = trim(f"{prompt}, {change}" if change else prompt)
            retry = button("🔁 Try again", size, seed, "file" if order.as_file else "photo")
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
            return message | ({"reply_markup": idea_buttons()} if order.reply == "help" else {})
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
