# VIDTIPID — AI Video Generator Cabinet

**Developer: RTBRT Studios** · Arcade-style, self-hosted AI text-to-video website.

Type a prompt, pick **portrait (9:16)** or **landscape (16:9)**, watch the arcade
progress rig fill up segment by segment, download your MP4. Videos live on your
server for **7 days**, then auto-delete so storage never fills up.

---

## Quick start (on your server)

```bash
# 1) Download the model — under 7 GB, shows live progress + resume
python download_model.py --preset turbo5b         # 6.76 GB complete set (Wan2.2 Turbo 5B)
python download_model.py --list                   # see all presets/sizes first

# 2) Run the generation backend (ComfyUI + ComfyUI-GGUF) — REQUIRED (FINAL build has no demo mode)
#    ComfyUI: https://github.com/comfyanonymous/ComfyUI
#    ComfyUI-GGUF: https://github.com/city96/ComfyUI-GGUF   (for .gguf models)

# 3) Put the downloaded files where ComfyUI expects them (or symlink):
#    models/diffusion_models/Wan2_2-TI2V-5B-Turbo-Q3_K_S.gguf
#    models/text_encoders/umt5-xxl-encoder-Q3_K_M.gguf
#    models/vae/wan2.2_vae.safetensors
#    -> copy/symlink these three folders into your ComfyUI/models/ folder.

# 4) Point VidTipid at ComfyUI (already the shipped default)
#    config.json:  "engine": "comfyui", "device": "cpu" (or "gpu"), "comfy_url": "http://127.0.0.1:8188"

# 5) Start the cabinet
python server.py                                  # http://YOUR-SERVER:8080
```

No pip packages are needed for `server.py` or `download_model.py` (Python 3.10+ stdlib).
If ComfyUI cannot see a model file or node, VidTipid now reports the exact
missing file/node name (checked against ComfyUI's `/object_info`) — fix that
and restart ComfyUI. There is no demo fallback in the final build.

Suggested server specs for the Turbo 5B preset: NVIDIA GPU with **8 GB+ VRAM**
recommended (the Turbo GGUF runs with CPU offload on smaller cards, slower),
**12 GB+ free disk** (6.76 GB model + outputs).

### No-GPU / RAM-only machines (`"device": "cpu"` — the current default config)

This config is set up for machines **without a GPU**: ComfyUI runs on CPU/RAM
and VidTipid submits 480p-class jobs (832×480 / 480×832) at Turbo's 4 steps.

```bash
cd ComfyUI && python main.py --cpu --lowvram --listen 127.0.0.1 --port 8188
cd VidTipid && python server.py     # config.json: engine=comfyui, device=cpu
```

Hard limits — please read before expecting renders:
- The Turbo set is **6.76 GB of weights**. With the text encoder, VAE decode and
  frame buffers, CPU generation needs real RAM headroom: **8 GB RAM is the bare
  minimum, 16 GB recommended.** On a machine with only ~1 GB RAM the model
  **cannot load at all** — no config can fix that; upgrade the RAM/VPS plan first
  (check with `free -h` on Linux, or PowerShell:
  `(Get-CimInstance Win32_PhysicalMemory).Capacity` on Windows).
- CPU renders are slow: expect **tens of minutes per short clip** on a typical
  server CPU (depends on cores; the progress bar shows estimated progress).
- For the fastest possible RAM-only renders, the **lite** preset is the smallest
  complete set (3.77 GB on disk, transformer file only 0.65 GB, tiny 448×256
  frames capped at 33): `python download_model.py --preset lite` +
  `"model_preset": "lite"` (the shipped default for CPU machines). It still
  needs **~4 GB RAM minimum** — no text-to-video model exists that runs in
  1 GB total RAM; weights alone exceed that. Balanced (4.84 GB) needs ~6 GB,
  Turbo 5B needs ~8 GB RAM or an 8 GB GPU.
- `server.py` prints a startup warning when detected RAM is under 8 GiB, and the
  SERVER page shows detected RAM + the exact ComfyUI launch command.

---

## The model — honest numbers (measured from Hugging Face files)

| Preset | Complete runnable set | License | Verdict |
|---|---|---|---|
| **Wan2.2 TI2V-5B Turbo GGUF Q3_K_S** | **6.76 GB** (2.30 transformer + 3.06 text encoder + 1.41 VAE) | Apache-2.0 | ✅ **Recommended — 720p-class, text+image-to-video, distilled 4-step Turbo, free commercial** |
| Wan2.1 T2V 1.3B GGUF Q5 balanced | 4.84 GB (1.09 transformer + 3.50 text encoder + 0.25 VAE) | Apache-2.0 | ✅ Lighter alt — 480p-class |
| Wan2.1 T2V 1.3B LITE Q3_K_S | **3.77 GB** (0.65 transformer + 2.86 text encoder + 0.25 VAE) | Apache-2.0 | ✅ **Lowest-memory real model** — needs ~4 GB RAM min |
| Wan2.1 T2V 1.3B GGUF Q8 set | 4.85 GB (1.54 + 3.06 + 0.25) | Apache-2.0 | ✅ Good alt — sharper transformer |
| LTX-Video 2B distilled FP8 | 4.46 GB checkpoint only; ~11 GB complete | Lightricks (free < $10M revenue) | ⚠️ Fastest drafts, but breaks the under-5GB-complete rule |
| Seedance 1.0/1.5 Pro | **Not downloadable** | Closed paid API | ❌ Cannot self-host. Quality ceiling reference only |
| CogVideoX-2B, Wan2.2-5B, Mochi, Hunyuan | Over 5 GB complete | Mixed | ❌ Skip for this cabinet |

Why GGUF? The *official* Wan2.1-1.3B download is ~17.5 GB because its UMT5-XXL
text encoder is stored in full precision. The GGUF quantizations above are the
standard community quantizations of the same Apache-2.0 weights — that is how a
complete, runnable set legitimately fits under 5 GB.

Generation defaults: Turbo preset uses its distilled recipe — 4 steps, CFG 1,
Euler/simple, shift 5, 16 fps, 49/81/161 frames for 3/5/10 seconds. Sizes:
1280×704 / 704×1280 on GPU (`"device": "gpu"`); in CPU/RAM mode
(`"device": "cpu"`, the shipped default) sizes drop to 832×480 / 480×832 for
feasible CPU render times. Wan2.1 presets use the model-card recipe
(requested steps, CFG 6, UniPC/simple, shift 8, 832×480 / 480×832).
Tip: a 0.8× latent multiplier can reduce Turbo oversaturation (ComfyUI node).

---

## 7-day auto-delete (storage protection)

- Every generated video gets `expires_at = created_at + 7 days`.
- `server.py` sweeps hourly (and on boot): files older than `retention_days`
  (config.json, default 7) are deleted, with a log in `cleanup.log` and on the
  SERVER page of the site.
- The GALLERY page shows a live countdown per video. Download keepers!
- Manual delete buttons remove a video immediately.

## Files

| File | What it does |
|---|---|
| `index.html`, `css/style.css`, `js/app.js`, `js/sound.js` | The arcade site (SPA + WebAudio bleeps + animated logo + progress rig) |
| `logo.svg` / `favicon.svg` | VidTipid symbol: neon V + play button + film perforations + tipid coin |
| `server.py` | Zero-dependency server: site, generation API, ComfyUI client, 7-day cleanup |
| `download_model.py` | Server-side model downloader with live GB/%/ETA progress and resume |
| `config.json` | Engine (`comfyui`), device (`cpu`/`gpu`), port, preset, retention days |
| `models/` | Downloaded weights go here (ComfyUI subfolders) |
| `outputs/` | Generated MP4s + `.json` sidecars (auto-deleted after 7 days) |

## Notes

- **Colab API engine** (`"engine": "colab"`): set `colab_url` to your Localtunnel
  URL (e.g. `https://sad-hounds-tie.loca.lt`). VidTipid POSTs
  `{prompt, num_frames, width, height}` to `/generate` server-side (with the
  `Bypass-Tunnel-Reminder` header), accepts a video URL, raw MP4, or base64 in
  the response, and stores it in GALLERY like any local render. Localtunnel URLs
  change on every restart — update `colab_url` + restart `server.py` when they do.
  Keep the Colab notebook running while generating; switch back with
  `"engine": "comfyui"` anytime.
- **FINAL build — no demo/test mode.** Every generation runs through ComfyUI with
  your downloaded model. If ComfyUI, a node, or a model file is missing, the job
  fails with the exact reason (checked via ComfyUI `/object_info`) instead of a
  fake preview. Open the site from `server.py` itself (port 8080), not as a
  static file — the browser must reach `/api/...` on the same origin.
- ComfyUI needs the **ComfyUI-GGUF** custom nodes for `.gguf` files, and a recent
  ComfyUI with `CreateVideo`/`SaveVideo` nodes (or install ComfyUI-VideoHelperSuite).
- Put the site behind your usual reverse proxy / HTTPS if you expose it publicly.

© 2026 RTBRT Studios. Model weights remain under their respective licenses (Apache-2.0 etc.).
