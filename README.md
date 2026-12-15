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
   https://<username>--comfyui-server-comfyui-ui-dev.modal.run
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
https://<username>--comfyui-server-comfyui-ui.modal.run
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
     https://<username>--comfyui-server-comfyui-ui.modal.run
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

### Example: Trained Aaliya LoRA (non-Turbo Z-Image)

The included workflow targets the final 600-step identity LoRA trained on
**Tongyi-MAI/Z-Image**, not Qwen-Image or Z-Image-Turbo. Download its compatible
base files using the generic CPU-only downloader (about 21 GB total):

```bash
uv run modal run main.py::download_model \
  --repo-id "Comfy-Org/Z-Image" \
  --filename "split_files/diffusion_models/z_image_bf16.safetensors" \
  --subfolder "diffusion_models"
uv run modal run main.py::download_model \
  --repo-id "Comfy-Org/Z-Image" \
  --filename "split_files/text_encoders/qwen_3_4b.safetensors" \
  --subfolder "text_encoders"
uv run modal run main.py::download_model \
  --repo-id "Comfy-Org/Z-Image" \
  --filename "split_files/vae/ae.safetensors" \
  --subfolder "vae"
```

Run `prepare_lora` with `--source-volume "aaliya-lora"`, the final weight path
from the training metadata, and
`--filename "aaliya_person_zimage_600.safetensors"`. Downloads reuse the existing
cache; unrelated models are preserved.

Start the UI with `uv run modal serve main.py` (or redeploy with
`uv run modal deploy main.py`), then open **aaliya_zimage_lora.json** in the
workflow browser. The workflow uses built-in nodes, LoRA strength **0.8**,
**768 x 768**, **30 steps**, CFG **4**, and trigger **`aaliya_person`**.
Edit the positive prompt but retain the trigger. Use this workflow rather
than loading the weight into a Qwen workflow.

Preparing files does not start a GPU. Opening the UI/generating images does
use GPU credits; stop an interactive `modal serve` session when finished.
Run the CPU-only setup tests locally with `uv run python -m unittest discover -v`.
These tests verify copying, failure handling, and workflow wiring; they do not
load model weights or validate LoRA keys against a remote ComfyUI installation.

- **Pre-loading Workflows**: Drop any workflow `.json` files into the `workflows/` directory. They will be copied into `/root/ComfyUI/user/default/workflows` at container startup.

---

## Project Structure

```
comfyui/
├── .gitignore
├── .python-version    # 3.12
├── pyproject.toml     # uv project definition
├── README.md          # Guide & documentation
├── main.py            # Modal serverless ComfyUI app & download CLI
└── workflows/         # Saved ComfyUI workflow JSONs
    └── README.md
```
