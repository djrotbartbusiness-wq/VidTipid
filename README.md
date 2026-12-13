# VIDTIPID — AI Video Generator Cabinet

**Developer: RTBRT Studios** · Arcade-style, self-hosted AI text-to-video website.

Type a prompt, pick **portrait (9:16)** or **landscape (16:9)**, watch the arcade
progress rig fill up segment by segment, download your MP4. Videos live on your
server for **7 days**, then auto-delete so storage never fills up.

---

## Quick start (on your server)

```bash
# 1) Start your Colab notebook (FastAPI video model + localtunnel) and copy its
#    https://....loca.lt URL. The model runs on the Colab GPU — this server
#    needs no GPU and almost no RAM.

# 2) Point VidTipid at it (already shipped):
#    config.json:  "engine": "colab", "colab_url": "https://sad-hounds-tie.loca.lt"
#    (update colab_url whenever the localtunnel URL changes, then restart server.py)

# 3) Start the cabinet
python server.py                                  # http://YOUR-SERVER:8080
```

No pip packages are needed for `server.py` (Python 3.10+ stdlib).
The SERVER page diagnostics show exactly what is wrong if the Colab API is
unreachable (dead tunnel URL, notebook asleep, wrong service) — fix that line
and restart. There is no demo fallback in the final build.

Server specs: almost nothing locally — the Colab GPU does the rendering. This
server only needs Python 3 and disk for output videos (auto-deleted after
7 days). Even a 1–2 GB RAM VPS is plenty for the website itself.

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

Generation via the Colab API: VidTipid sends
`{prompt, num_frames, width, height}` — landscape 832×480, portrait 480×832,
square 640×640; 49/81/161 frames for 3/5/10 seconds. Steps/CFG/sampler are
whatever your Colab notebook uses. The model table below documents the weights
your Colab notebook can host (sizes measured from Hugging Face).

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
| `server.py` | Zero-dependency server: site, Colab-API generation proxy, gallery, 7-day cleanup |
| `download_model.py` | Optional model downloader (for self-hosting the weights yourself) |
| `config.json` | Engine (`colab`), `colab_url`, port, retention days |
| `models/` | Optional locally downloaded weights (not used by the Colab engine) |
| `outputs/` | Generated MP4s + `.json` sidecars (auto-deleted after 7 days) |

## Colab notebook fix (required for real videos)

If your notebook's `/generate` replies `{"message": "Inference triggered"}`
and exposes no download/status endpoint, **no client can ever receive the
video** — the file is generated on Colab but never sent back. Replace that
endpoint with this synchronous version (keep your model-loading cell above it
and adapt the two marked lines to your pipeline variable names):

```python
from fastapi.responses import FileResponse

# 1) Add a model field to your GenerationRequest schema:
#    class GenerationRequest(BaseModel): ... model: str = "wan2.1"
#    (model ids must match "colab_models" in VidTipid's config.json)

# 2) Map ids to your already-loaded pipelines (adapt variable names):
PIPES = {
    "wan2.1": wan_pipe,              # your loaded Wan2.1 T2V pipeline
    "dreamvideo-omni": omni_pipe,    # your loaded DreamVideo-Omni pipeline
    # "wan2.1-vace-1.3b": vace_pipe,  # optional: WanVideoWrapper/VACE pipeline (shared notebook)
}

latest = {"path": None, "done": False, "error": None}

@app.post("/generate")
def generate_video(req: GenerationRequest):
    pipe = PIPES.get(req.model) or PIPES["wan2.1"]
    out_path = "/content/output.mp4"          # <-- your existing output filename
    # >>> your existing generation call on the selected pipe, e.g.:
    # frames = pipe(req.prompt, num_frames=req.num_frames, width=req.width, height=req.height)
    # export_to_video(frames, out_path, fps=16)
    latest.update({"path": out_path, "done": True, "error": None})
    return FileResponse(out_path, media_type="video/mp4")   # THE FIX: return the file

@app.get("/status")
def status():
    return {"done": latest["done"],
            "video_url": "/download" if latest["done"] else None,
            "error": latest["error"]}

@app.get("/download")
def download():
    if latest["path"]:
        return FileResponse(latest["path"], media_type="video/mp4")
    return {"error": "no video yet"}
```

Restart the uvicorn cell after pasting (new localtunnel URL may change —
update `colab_url`). VidTipid also natively supports a task API: if `/generate`
returns a `task_id` + `check_status_url`, it polls `/status/<task_id>` (using
its reported progress) and downloads `/download/<task_id>` when completed.
If your endpoint stays async ("Inference triggered"), it polls `GET /` +
`/status` automatically. Either variant works without VidTipid changes.

## Alternative backend: ComfyUI in Colab (`"engine": "comfy"`)

Your shared notebook sets up ComfyUI + WanVideoWrapper in Colab. VidTipid can
drive that ComfyUI **remotely through the same tunnel** — no local ComfyUI/GPU
needed on the website server:

1. In Colab: `python main.py --listen --port 8188 --api-only` (inside ComfyUI)
2. Restart localtunnel forwarding **port 8188**
3. In VidTipid `config.json`: `"engine": "comfy"`, `"comfy_url": "<tunnel URL>"`, restart `server.py`

VidTipid reads ComfyUI's `/object_info` and builds the workflow from the
installed nodes (ComfyUI-GGUF loaders, or Kijai WanVideoWrapper). The MODEL
selector then chooses the checkpoint: `wan2.1` (T2V) or `wan2.1-vace-1.3b`
(`dreamvideo-omni` needs `"engine": "colab"`). SERVER diagnostics verify the
loader family and that a Wan checkpoint is visible.

Corrections to the shared setup notebook:
- **Wan2.1-T2V-1.3B is public, not gated** (Apache-2.0; the repo id is
  `Wan-AI/Wan2.1-T2V-1.3B`, not "1.4B"). A 401 means the repo id/credentials in
  that cell are wrong — fix the id and no token/agreement is needed.
- The VACE cell downloads the VACE **transformer**
  (`diffusion_pytorch_model.safetensors`) into `models/vae/` renamed as
  `wan2.1_vace_1.3b.safetensors` — that file is not the VAE. Move it to
  `models/diffusion_models/`, and put the real Wan VAE
  (`wan_2.1_vae.safetensors`) plus the umt5 text encoder in `models/vae/` /
  `models/text_encoders/`.

## Notes

- **Colab API engine** (`"engine": "colab"`): set `colab_url` to your Localtunnel
  URL (e.g. `https://sad-hounds-tie.loca.lt`). VidTipid POSTs
  `{prompt, num_frames, width, height}` to `/generate` server-side (with the
  `Bypass-Tunnel-Reminder` header), accepts a video URL, raw MP4, or base64 in
  the response, and stores it in GALLERY like any local render. Localtunnel URLs
  change on every restart — update `colab_url` + restart `server.py` when they do.
  Keep the Colab notebook running while generating.
- **FINAL build — no demo/test mode, no ComfyUI.** Every generation runs through
  your Colab API. If the tunnel is dead or the notebook is asleep, the job
  fails with the exact reason (SERVER page diagnostics) instead of a fake
  preview. Open the site from `server.py` itself (port 8080), not as a static
  file — the browser must reach `/api/...` on the same origin. If you still see
  old text, you are on a stale build: `git pull`, restart `server.py`, hard-refresh.
- Put the site behind your usual reverse proxy / HTTPS if you expose it publicly.

© 2026 RTBRT Studios. Model weights remain under their respective licenses (Apache-2.0 etc.).
