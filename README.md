# ComfyUI on Modal

A minimal, production-grade project for running **ComfyUI** on [Modal](https://modal.com) with a persistent model volume and proxy authentication.

---

## 1. Quickstart: Launching ComfyUI Interactively

Install dependencies and start ComfyUI in development mode (prints a live HTTPS link in your terminal):

```bash
uv sync
uv run modal serve main.py
```

### What happens when you run this:
1. Modal builds the image. The first build downloads **Qwen-Image 2.1** into the `comfyui-models` volume, which also stores your LoRAs and other models; later runs reuse it.
2. Terminal outputs a secure URL like:
   ```text
   https://<username>--comfyui-ui-dev.modal.run
   ```
3. Open the URL to start a GPU container (**NVIDIA L4**) with the ComfyUI web UI. It needs the proxy auth headers described in section 2.
4. When finished, press `Ctrl+C` in your terminal to shut down the container and stop billing.

---

## 2. Deploying Permanently (Autoscaling Web Service)

To deploy a permanent URL that stays active and automatically scales to zero when idle:

```bash
uv run modal deploy main.py
```

Modal will print your permanent production URL:
```text
https://<username>--comfyui-ui.modal.run
```
Whenever you visit this URL, Modal starts a GPU container. After 60 seconds of inactivity, it automatically scales down to save costs.

### Access (Proxy Auth)

The web endpoint uses `requires_proxy_auth=True`, so requests without valid
Modal proxy auth headers are rejected with HTTP 401 (nobody else can use your GPU).

1. Create a token in the Modal dashboard: **Settings → Proxy Auth Tokens → New Token**.
   You get a `Token ID` (`wk-...`) and `Token Secret` (`ws-...`).
2. Send them as `Modal-Key` and `Modal-Secret` headers on every request:
   ```bash
   curl -H "Modal-Key: $TOKEN_ID" -H "Modal-Secret: $TOKEN_SECRET" \
     https://<username>--comfyui-ui.modal.run
   ```
3. For the browser UI, add the same two headers for `*.modal.run` with a
   header-injection extension (e.g. ModHeader) or a local proxy such as
   `mitmproxy`, then open the URL normally.

---

## 3. Downloading Models into Persistent Storage

Models can be downloaded directly into the persistent volume over Modal's high-speed datacenter connections:

### Custom Hugging Face Model
Download any `.safetensors` or `.ckpt` file into any subfolder (`checkpoints`, `loras`, `vae`, `controlnet`, `diffusion_models`):
```bash
uv run modal run main.py::download_model \
  --repo-id "runwayml/stable-diffusion-v1-5" \
  --filename "v1-5-pruned-emaonly.safetensors" \
  --subfolder "checkpoints"
```

Supported `--subfolder` targets:
- `checkpoints`
- `loras`
- `vae`
- `diffusion_models`
- `text_encoders`
- `controlnet`
- `clip`
- `upscale_models`
- `latent_upscale_models`

---

## 4. Workflows & LoRAs

### Installing a Trained LoRA

Copy a final weight from any Modal training volume into `comfyui-models`.
Use the source volume and final weight path from your training metadata:

```bash
uv run modal run main.py::prepare_lora \
  --source-volume "<training-volume>" \
  --source-path "output/<run>/<run>.safetensors" \
  --filename "my_lora.safetensors"
```

The installer runs on CPU, compares SHA-256 hashes before replacing the
destination, and reuses an already matching weight. The source path is relative
to the training volume; the destination is `loras/<filename>`. It does not
change the default model, existing workflows, or GPU configuration.

Preparing files does not start a GPU. Opening the UI/generating images does
use GPU credits; stop an interactive `modal serve` session when finished.
Run the CPU-only setup tests locally with `uv run python -m unittest discover -v`.
These tests verify copying and failure handling; they do not load model weights
or validate LoRA keys against a remote ComfyUI installation.

- **Pre-loading Workflows**: Drop any workflow `.json` files into the `workflows/` directory. They will be copied into `/root/ComfyUI/user/default/workflows` at container startup.

---

## Telegram Bot (optional)

`telegram_bot.py` is a private bot: send it a description, get a picture made with
an installed Qwen-Image LoRA. It is a separate Modal app, answers only the chat IDs
you list, refuses sexual prompts with a simple English word filter, and runs a GPU
only while making pictures (plus 3 idle minutes, so the next one is quick). Pictures are
not kept on Modal. They come in Instagram shapes, with a polished photo style (`STYLE`)
added to each prompt.

Under each picture are buttons for another version, the uncompressed file and other shapes.
Reply to a picture to change it ("red hijab"): the picture model's own text encoder rewrites
the prompt, and the same seed keeps the result similar.

Two buttons stay at the bottom of the chat, **New picture** and **New video**. Each tap
combines a random scene from the lists in `telegram_bot.py`, so nobody has to write prompts.

**Animate** turns a picture into a 5-second video with sound, using the distilled LTX-2.5.
Reply to the video to choose what happens ("waves hello"). It needs these files once:

```bash
for file in \
  diffusion_models/ltx-2.5-22b-distilled-transformer-comfy-int8-convrot \
  text_encoders/gemma4-12b-with-proj-ltx-2.5-comfy-int8-convrot \
  vae/ltx-2.5-video-vae-bf16 vae/ltx-2.5-audio-vae-bf16 \
  latent_upscale_models/ltx-2.5-latent-spatial-upscaler-x2-bf16-1.0
do
  uv run modal run main.py::download_model --repo-id comfyicu/LTX-2.5 \
    --filename "$file.safetensors" --subfolder "${file%%/*}"
done
```

This is an ungated copy of the official `Lightricks/LTX-2.5`. Its
[licence](https://github.com/Lightricks/LTX-2/blob/main/LICENSE-2_x) allows free use below
$10M in yearly revenue, asks you to say that videos are AI-made, and forbids impersonating
people without their consent.

1. Create a bot with [@BotFather](https://t.me/BotFather) and install the LoRA with
   `prepare_lora`.
2. Create a Modal secret named `comfyui-telegram`:

   | Key | Value |
   |---|---|
   | `TELEGRAM_BOT_TOKEN` | Token from BotFather |
   | `TELEGRAM_WEBHOOK_SECRET` | Any long random string (letters, digits, `_`, `-`) |
   | `ALLOWED_CHAT_IDS` | Comma-separated chat IDs that may use the bot |
   | `LORA_NAME` | Filename in `loras/` |
   | `PROMPT_PREFIX` | Text put before every prompt, such as the LoRA trigger |

3. Deploy it and connect Telegram:

   ```bash
   uv run modal deploy telegram_bot.py
   uv run modal run telegram_bot.py::set_webhook
   ```

To stop it, run `uv run modal app stop comfyui-telegram`.

---

## Project Structure

```
comfyui/
├── .gitignore
├── .python-version    # 3.12
├── pyproject.toml     # uv project definition
├── README.md          # Guide & documentation
├── main.py            # Modal serverless ComfyUI app & download CLI
├── telegram_bot.py    # Optional private Telegram bot
└── workflows/         # Saved ComfyUI workflow JSONs
    └── README.md
```
