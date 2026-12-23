"""Private Telegram bot that generates images with the installed Qwen-Image LoRA.

    uv run modal deploy telegram_bot.py
    uv run modal run telegram_bot.py::set_webhook

Settings come from the Modal secret `comfyui-telegram` (see README).
"""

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

import modal

from main import image, models

APP_NAME = "comfyui-telegram"
app = modal.App(APP_NAME)
secret = modal.Secret.from_name(APP_NAME)
web_image = (
    modal.Image.debian_slim(python_version="3.13")
    .pip_install("fastapi")
    .add_local_python_source("main")
)

COMFY = "http://127.0.0.1:8188"
SIZES = {"square": (1024, 1024), "tall": (832, 1216), "wide": (1216, 832)}
MAX_PROMPT = 1500
# The LoRA is of a real person, so sexual prompts are refused.
BLOCKED = re.compile(
    r"\b(nud\w*|naked|nsfw|topless|undress\w*|unclothed|lingerie|bikinis?|underwear|bras?"
    r"|pant(?:y|ies)|thongs?|(?:no|without)(?: \w+)? cloth(?:es|ing)|bare[- ]?(?:chest|breast)\w*"
    r"|sex\w*|erotic\w*|porn\w*|seductive\w*|sensual\w*|cleavage|breasts?|boob\w*|nipples?|genital\w*|fetish\w*)\b",
    re.IGNORECASE,
)
HELP = (
    "Send me a description and I'll make the picture, for example:\n"
    "blue hijab, reading in a garden, morning light\n\n"
    "/tall description: portrait shape, best for full body\n"
    "/wide description: landscape shape\n\n"
    "The first picture takes about a minute while the GPU starts."
)


def parse_update(update: dict, allowed: set[str]) -> tuple[str, str, str] | None:
    """Return (chat id, action, prompt), or None when the update must be ignored.

    The action is a key of SIZES, "help" or "blocked".
    """
    message = update.get("message") or {}
    chat = message.get("chat") or {}
    chat_id = str(chat.get("id", ""))
    if chat.get("type") != "private" or chat_id not in allowed:
        return None
    text = (message.get("text") or "").strip()
    size = "square"
    if text.startswith("/"):
        command, _, text = text.partition(" ")
        size = command[1:].split("@")[0].lower()
        text = text.strip()
    if size not in SIZES or not text:
        return chat_id, "help", ""
    if BLOCKED.search(text):
        return chat_id, "blocked", ""
    return chat_id, size, text[:MAX_PROMPT]


def build_graph(prompt: str, lora: str, size: str, seed: int) -> dict:
    width, height = SIZES[size]

    def node(class_type, **inputs):
        return {"class_type": class_type, "inputs": inputs}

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
        "clip": node(
            "CLIPLoader",
            clip_name="qwen3vl_8b_int8_convrot.safetensors",
            type="qwen_image",
            device="default",
        ),
        "vae": node("VAELoader", vae_name="qwen_image_2.1_vae_bf16.safetensors"),
        "text": node(
            "TextEncodeQwenImage21",
            clip=["clip", 0],
            prompt=prompt,
            negative_prompt="",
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


def telegram(method: str, fields: dict, photo: bytes | None = None) -> dict:
    url = f"https://api.telegram.org/bot{os.environ['TELEGRAM_BOT_TOKEN']}/{method}"
    if photo is None:
        body, content_type = json.dumps(fields).encode(), "application/json"
    else:
        boundary = uuid.uuid4().hex
        parts = [
            f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'
            for key, value in fields.items()
        ]
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="photo"; '
            'filename="image.png"\r\nContent-Type: image/png\r\n\r\n'
        )
        body = "".join(parts).encode() + photo + f"\r\n--{boundary}--\r\n".encode()
        content_type = f"multipart/form-data; boundary={boundary}"
    request = urllib.request.Request(url, body, {"Content-Type": content_type})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        # Raised without the URL, which contains the token.
        detail = error.read().decode(errors="replace")[:300]
        raise RuntimeError(f"Telegram {method} failed: {error.code} {detail}") from None


def comfy(path: str, payload: dict | None = None) -> bytes:
    data = None if payload is None else json.dumps(payload).encode()
    with urllib.request.urlopen(urllib.request.Request(COMFY + path, data), timeout=30) as r:
        return r.read()


@app.cls(
    image=image.add_local_python_source("main"),
    gpu="L40S",
    timeout=960,  # covers start(), render() and the Telegram calls
    scaledown_window=60,
    max_containers=1,
    volumes={"/root/ComfyUI/models": models},
    secrets=[secret],
)
class Generator:
    server = None

    # Not a modal.enter hook: Modal restarts containers that fail there forever, on a paid GPU.
    def start(self):
        if self.server and self.server.poll() is None:
            return
        self.server = subprocess.Popen(
            ["python", "main.py", "--port", "8188"], cwd="/root/ComfyUI"
        )
        deadline = time.monotonic() + 300
        while True:
            try:
                comfy("/system_stats")
                return
            except OSError:
                if self.server.poll() is not None or time.monotonic() > deadline:
                    raise RuntimeError("ComfyUI did not start") from None
                time.sleep(1)

    def render(self, prompt: str, size: str) -> bytes:
        graph = build_graph(prompt, os.environ["LORA_NAME"], size, random.getrandbits(48))
        prompt_id = json.loads(comfy("/prompt", {"prompt": graph}))["prompt_id"]
        deadline = time.monotonic() + 480
        while time.monotonic() < deadline:
            entry = json.loads(comfy(f"/history/{prompt_id}")).get(prompt_id)
            if entry:
                pictures = entry["outputs"].get("save", {}).get("images")
                if not pictures:
                    raise RuntimeError(f"ComfyUI failed: {json.dumps(entry['status'])[:1500]}")
                name = pictures[0]["filename"]
                return comfy(f"/view?filename={name}&type=temp")
            time.sleep(0.5)
        raise RuntimeError("ComfyUI timed out")

    @modal.method()
    def generate(self, chat_id: str, prompt: str, size: str):
        try:
            self.start()
            picture = self.render(os.environ.get("PROMPT_PREFIX", "") + prompt, size)
            telegram("sendPhoto", {"chat_id": chat_id}, picture)
        except Exception:
            # ComfyUI may be hung or still busy, so the next picture gets a fresh one.
            if self.server:
                self.server.kill()
                self.server.wait()
            telegram(
                "sendMessage",
                {"chat_id": chat_id, "text": "Sorry, that one failed. Please try again."},
            )
            raise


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
        parsed = parse_update(await request.json(), allowed)
        if parsed is None:
            return {}
        chat_id, action, prompt = parsed
        # Returning a method in the reply makes Telegram run it, with no extra request.
        text = {"help": HELP, "blocked": "I can't make that kind of picture."}.get(action)
        if text is None:
            await Generator().generate.spawn.aio(chat_id, prompt, action)
            text = "On it 🎨"
        return {"method": "sendMessage", "chat_id": chat_id, "text": text}

    return api


@app.function(image=web_image, secrets=[secret])
def set_webhook():
    url = modal.Function.from_name(APP_NAME, "webhook").get_web_url()
    telegram(
        "setWebhook",
        {
            "url": url,
            "secret_token": os.environ["TELEGRAM_WEBHOOK_SECRET"],
            "allowed_updates": ["message"],
            "drop_pending_updates": True,
        },
    )
    telegram(
        "setMyCommands",
        {
            "commands": [
                {"command": "tall", "description": "Portrait shape, best for full body"},
                {"command": "wide", "description": "Landscape shape"},
                {"command": "help", "description": "How to use this bot"},
            ]
        },
    )
    print("Webhook set")
