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
