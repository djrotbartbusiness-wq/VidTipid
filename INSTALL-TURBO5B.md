# Install the VidTipid Turbo 5B model (Wan2.2 TI2V-5B Turbo)

Your chosen model: **Wan2.2 TI2V-5B Turbo GGUF (Q3_K_S) complete set — 6.76 GB**
License: **Apache-2.0** (free commercial self-hosting, no revenue cap. Turbo GGUF repo: `license: apache-2.0`).

---

## 1) Direct download links (the 3 files)

| # | File | Size (verify after download!) | Download link |
|---|---|---|---|
| 1 | `Wan2_2-TI2V-5B-Turbo-Q3_K_S.gguf` (transformer) | 2,299,566,816 bytes | https://huggingface.co/hum-ma/Wan2.2-TI2V-5B-Turbo-GGUF/resolve/main/Wan2_2-TI2V-5B-Turbo-Q3_K_S.gguf |
| 2 | `umt5-xxl-encoder-Q3_K_M.gguf` (text encoder) | 3,055,097,696 bytes | https://huggingface.co/city96/umt5-xxl-encoder-gguf/resolve/main/umt5-xxl-encoder-Q3_K_M.gguf |
| 3 | `wan2.2_vae.safetensors` (VAE) | 1,409,400,960 bytes | https://huggingface.co/QuantStack/Wan2.2-TI2V-5B-GGUF/resolve/main/VAE/Wan2.2_VAE.safetensors |

Total: **6,764,065,472 bytes (6.76 GB)**. If a file's size differs from the table, re-download it — it is incomplete/corrupt.

Repo pages (for reference):
- Transformer: https://huggingface.co/hum-ma/Wan2.2-TI2V-5B-Turbo-GGUF
- Text encoder: https://huggingface.co/city96/umt5-xxl-encoder-gguf
- VAE: https://huggingface.co/QuantStack/Wan2.2-TI2V-5B-GGUF/tree/main/VAE

Easier alternative — one command with progress bar + resume (from the VidTipid repo folder):
```bash
python download_model.py --preset turbo5b
```

---

## 2) Detailed install prompt (copy-paste to your server / AI agent)

```
You are setting up the VidTipid AI video cabinet (RTBRT Studios) on this Linux/Windows server.

GOAL: Install ComfyUI with GGUF support and the Wan2.2 TI2V-5B Turbo model set,
then run the VidTipid website against it.

STEP 1 — Clone VidTipid:
  git clone https://github.com/djrotbartbusiness-wq/VidTipid.git
  cd VidTipid

STEP 2 — Download the model (6.76 GB total, Apache-2.0):
  python download_model.py --preset turbo5b
  This creates:
    models/diffusion_models/Wan2_2-TI2V-5B-Turbo-Q3_K_S.gguf   (2,299,566,816 bytes)
    models/text_encoders/umt5-xxl-encoder-Q3_K_M.gguf          (3,055,097,696 bytes)
    models/vae/wan2.2_vae.safetensors                          (1,409,400,960 bytes)
  Verify each file size matches exactly. If a download stalls, re-run the same
  command — it resumes automatically.

STEP 3 — Install ComfyUI + ComfyUI-GGUF:
  git clone https://github.com/comfyanonymous/ComfyUI.git
  cd ComfyUI/custom_nodes
  git clone https://github.com/city96/ComfyUI-GGUF.git
  cd ../.. and install ComfyUI's Python requirements (pip install -r requirements.txt)
  in a venv with a recent PyTorch + CUDA build for this server's GPU.
  ComfyUI-GGUF is REQUIRED because the transformer and text encoder are .gguf files.

STEP 4 — Give ComfyUI the model files (copy or symlink):
  ComfyUI/models/diffusion_models/Wan2_2-TI2V-5B-Turbo-Q3_K_S.gguf
  ComfyUI/models/text_encoders/umt5-xxl-encoder-Q3_K_M.gguf
  ComfyUI/models/vae/wan2.2_vae.safetensors

STEP 5 — Start ComfyUI (must be reachable by VidTipid):
  GPU server:        python main.py --listen 127.0.0.1 --port 8188
  NO-GPU / RAM only: python main.py --cpu --lowvram --listen 127.0.0.1 --port 8188
  RAM minimum for the 6.76 GB model set: 8 GB (16 GB recommended).
  A machine with ~1 GB RAM cannot load the model — upgrade RAM first.

STEP 6 — Point VidTipid at it:
  In VidTipid/config.json (already the shipped default for no-GPU machines):
    "engine": "comfyui",
    "device": "cpu",          (use "gpu" on GPU servers for 720p-class sizes)
    "comfy_url": "http://127.0.0.1:8188",
    "model_preset": "turbo5b"

STEP 7 — Start VidTipid:
  cd VidTipid && python server.py
  Open http://127.0.0.1:8080 — the GENERATE page should say engine COMFYUI.

TROUBLESHOOTING:
- "ComfyUI unreachable": ComfyUI is not running on port 8188, or comfy_url is wrong.
- Node errors mentioning UnetLoaderGGUF/CLIPLoaderGGUF: ComfyUI-GGUF is not installed.
- Node errors mentioning CreateVideo/SaveVideo: update ComfyUI to a recent version.
- Out of VRAM: this is normal on small GPUs — enable ComfyUI low-VRAM mode
  (--lowvram) or reduce resolution in VidTipid settings later. 8 GB+ VRAM recommended.
- Oversaturated colors: known Turbo trait; a 0.8x latent multiplier node helps.
```

---

## 3) Generation settings (already wired into VidTipid `server.py`)

- Steps: **4** (Turbo is distilled — more steps waste time and can oversaturate)
- CFG: **1.0** · Sampler: **euler** · Scheduler: **simple** · Shift: **5.0**
- Sizes: landscape **1280×704**, portrait **704×1280**, square 960×960
- FPS 16 · Frames: 49 (3s) / 81 (5s) / 161 (10s)
- Negative prompt: keep VidTipid's default (`blurry, distorted, watermark, low quality`)

## 4) Example prompts (copy into VidTipid GENERATE)

Landscape:
```
A cute robot drinking coffee inside a neon arcade, glowing screens reflecting on metal, steam rising, slow cinematic camera drift, dramatic pink and cyan light
```

Portrait (9:16):
```
A young woman in a yellow raincoat dancing in Bangkok night market rain, neon signs reflecting on wet pavement, handheld camera, joyful expression, vertical composition
```

Turbo prompt tips: one clear subject + one clear motion per clip; re-roll the SEED
when hands/faces look off; TURBO steps in the UI are ignored for this model (fixed 4).

© 2026 RTBRT Studios — VidTipid. Weights under Apache-2.0 (see INSTALL notes above).
