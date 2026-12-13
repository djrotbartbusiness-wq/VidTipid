#!/usr/bin/env python3
"""VidTipid server — by RTBRT Studios.

Zero-dependency (Python 3.10+ stdlib only) web server for the VidTipid arcade
AI video cabinet (FINAL release — real API only, no fake results). Serves the site,
runs real generation jobs through your Colab FastAPI backend (POST /generate
via Localtunnel), stores videos, and AUTO-DELETES every video older than
7 days so server storage never fills up.

Run:  python server.py        ->  http://0.0.0.0:8080
Config: config.json (engine=colab, colab_url, port, retention days)
"""
import json, os, re, shutil, subprocess, sys, threading, time, urllib.request, urllib.error, uuid
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs, quote

BASE = Path(__file__).resolve().parent
CONFIG_PATH = BASE / "config.json"

def load_config():
    cfg = {
        "engine": "colab",                     # FINAL: Colab API only. Real generation or honest errors.
        "colab_url": "https://sad-hounds-tie.loca.lt",  # Localtunnel URL of the Colab FastAPI (update when it changes)
        "colab_timeout": 1800,                 # seconds to wait for a Colab generation
        "comfy_url": "https://sad-hounds-tie.loca.lt",  # tunnel URL forwarding ComfyUI port 8188 (engine=comfy)
        "colab_models": [                      # models selectable in the UI; ids must match your notebook's model keys
            {"id": "wan2.1", "label": "Wan2.1 T2V 1.3B (Colab)"},
            {"id": "dreamvideo-omni", "label": "DreamVideo-Omni (Colab)"},
            {"id": "wan2.1-vace-1.3b", "label": "Wan2.1 VACE 1.3B (Colab)"},
        ],
        "host": "0.0.0.0", "port": 8080,
        "retention_days": 7,                   # auto-delete videos older than this
        "model_preset": "lite",                # informational (Colab hosts the model); used by /api/models
        "models_dir": "models",
        "outputs_dir": "outputs",
    }
    try:
        if CONFIG_PATH.exists():
            cfg.update(json.loads(CONFIG_PATH.read_text(encoding="utf-8")))
    except Exception as e:
        print("[config] WARNING could not parse config.json:", e, flush=True)
    cfg["port"] = int(os.environ.get("PORT", cfg["port"]))
    cfg["host"] = os.environ.get("HOST", cfg["host"])
    _models = []
    for m in cfg.get("colab_models") or []:
        if isinstance(m, dict) and m.get("id"):
            _models.append({"id": str(m["id"])[:64], "label": str(m.get("label") or m["id"])[:80]})
        elif isinstance(m, str) and m:
            _models.append({"id": m[:64], "label": m[:80]})
    cfg["colab_models"] = _models
    return cfg

CFG = load_config()

def colab_models():
    return list(CFG.get("colab_models") or [])

def valid_model_id(raw):
    ids = [m["id"] for m in colab_models()]
    if raw in ids:
        return raw
    return ids[0] if ids else (str(raw)[:64] if raw else "")
MODELS_DIR = (BASE / CFG["models_dir"])
OUTPUTS_DIR = (BASE / CFG["outputs_dir"])
MODELS_DIR.mkdir(parents=True, exist_ok=True)
OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
RETENTION_SEC = int(float(CFG.get("retention_days", 7)) * 86400)
APP_VERSION = "1.0.3"  # final release: real generation only (Colab FastAPI or ComfyUI), errors shown verbatim
MIN_RAM_OK = 8 * 1024 ** 3  # below this the 6.76 GB Turbo set cannot load reliably

def total_ram_bytes():
    """Best-effort total physical RAM (Linux sysconf / Windows GlobalMemoryStatusEx)."""
    try:
        if os.sysconf_names.get("SC_PAGE_SIZE") and os.sysconf_names.get("SC_PHYS_PAGES"):
            return int(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES"))
    except Exception:
        pass
    try:
        import ctypes
        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
        st = MEMORYSTATUSEX(); st.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
            return int(st.ullTotalPhys)
    except Exception:
        pass
    return 0

# Verified from Hugging Face file listings (bytes). Keep in sync with download_model.py.
PRESETS = {
    "balanced": [
        {"relpath": "diffusion_models/Wan2.1-T2V-1.3B-Q5_K_M.gguf", "size_bytes": 1087410400},
        {"relpath": "text_encoders/umt5-xxl-encoder-Q4_K_S.gguf",   "size_bytes": 3497596768},
        {"relpath": "vae/wan_2.1_vae.safetensors",                  "size_bytes": 253815318},
    ],
    "q8": [
        {"relpath": "diffusion_models/Wan2.1-T2V-1.3B-Q8_0.gguf",    "size_bytes": 1535768800},
        {"relpath": "text_encoders/umt5-xxl-encoder-Q3_K_M.gguf",   "size_bytes": 3055097696},
        {"relpath": "vae/wan_2.1_vae.safetensors",                  "size_bytes": 253815318},
    ],
    "ltx": [
        {"relpath": "diffusion_models/ltxv-2b-0.9.8-distilled-fp8.safetensors", "size_bytes": 4461695684},
    ],
    # Smallest complete set for low-RAM machines — 3,767,208,534 bytes (3.77 GB).
    "lite": [
        {"relpath": "diffusion_models/Wan2.1-T2V-1.3B-Q3_K_S.gguf", "size_bytes": 654903520},
        {"relpath": "text_encoders/umt5-xxl-encoder-Q3_K_S.gguf",   "size_bytes": 2858489696},
        {"relpath": "vae/wan_2.1_vae.safetensors",                  "size_bytes": 253815318},
    ],
    # Wan2.2 TI2V-5B Turbo distilled — complete set 6,764,065,472 bytes (6.76 GB).
    "turbo5b": [
        {"relpath": "diffusion_models/Wan2_2-TI2V-5B-Turbo-Q3_K_S.gguf", "size_bytes": 2299566816},
        {"relpath": "text_encoders/umt5-xxl-encoder-Q3_K_M.gguf",        "size_bytes": 3055097696},
        {"relpath": "vae/wan2.2_vae.safetensors",                        "size_bytes": 1409400960},
    ],
}
ORIENT_DIMS = {"landscape": (832, 480), "portrait": (480, 832), "square": (640, 640)}
# Wan2.2 TI2V-5B (incl. Turbo) preferred sizes are 720p-class: 1280x704 / 704x1280.
TURBO_DIMS = {"landscape": (1280, 704), "portrait": (704, 1280), "square": (960, 960)}

# Lite preset (low-RAM): tiny sizes + capped frames keep activation memory down.
LITE_DIMS = {"landscape": (448, 256), "portrait": (256, 448), "square": (384, 384)}
MIN_RAM_BY_PRESET = {"lite": 4 * 1024 ** 3, "balanced": 6 * 1024 ** 3, "q8": 6 * 1024 ** 3,
                     "turbo5b": 8 * 1024 ** 3, "ltx": 8 * 1024 ** 3}

def min_ram_bytes(preset=None):
    return MIN_RAM_BY_PRESET.get(preset or CFG.get("model_preset", "turbo5b"), MIN_RAM_OK)

def dims_for(orientation, preset=None):
    preset = preset or CFG.get("model_preset", "balanced")
    if preset == "lite":
        return LITE_DIMS.get(orientation, LITE_DIMS["landscape"])
    if str(CFG.get("device", "gpu")).lower() == "cpu":
        # RAM/CPU generation: 720p-class sizes are far too slow/heavy on CPU.
        # 480p-class sizes keep CPU renders feasible while steps stay at Turbo's 4.
        return ORIENT_DIMS.get(orientation, ORIENT_DIMS["landscape"])
    table = TURBO_DIMS if preset == "turbo5b" else ORIENT_DIMS
    return table.get(orientation, table["landscape"])
FPS = 16

# ---------------------------------------------------------------- job store
JOBS = {}
JOBS_LOCK = threading.Lock()
JOB_QUEUE = []
QUEUE_LOCK = threading.Lock()
LOG_LINES = deque(maxlen=60)
LAST_CLEANUP = {"at": 0, "deleted": 0, "freed_bytes": 0}

def log_line(msg):
    line = time.strftime("[%Y-%m-%d %H:%M:%S] ") + msg
    LOG_LINES.append(line)
    print(line, flush=True)
    try:
        with open(BASE / "cleanup.log", "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass

def preset_files():
    files = PRESETS.get(CFG.get("model_preset", "balanced"), PRESETS["balanced"])
    out = []
    for f in files:
        p = MODELS_DIR / f["relpath"]
        present = p.exists() and p.stat().st_size >= int(f["size_bytes"] * 0.99)
        out.append({**f, "present": bool(present),
                    "present_bytes": p.stat().st_size if p.exists() else 0})
    return out

def outputs_stats():
    items = []
    for p in sorted(OUTPUTS_DIR.glob("*.mp4"), key=lambda x: x.stat().st_mtime, reverse=True):
        meta = {}
        sidecar = p.with_suffix(".json")
        if sidecar.exists():
            try: meta = json.loads(sidecar.read_text(encoding="utf-8"))
            except Exception: meta = {}
        st = p.stat()
        created = meta.get("created_at", st.st_mtime)
        items.append({
            "filename": p.name, "url": "/outputs/" + quote(p.name),
            "prompt": meta.get("prompt", ""), "orientation": meta.get("orientation", "landscape"),
            "width": meta.get("width"), "height": meta.get("height"),
            "seed": meta.get("seed"), "duration": meta.get("duration"),
            "size_bytes": st.st_size, "created_at": created,
            "expires_at": created + RETENTION_SEC,
        })
    return items

# ---------------------------------------------------------------- cleanup (7-day rule)
def cleanup_sweep(reason="scheduled"):
    deleted, freed = 0, 0
    now = time.time()
    try:
        for p in list(OUTPUTS_DIR.iterdir()):
            if p.is_file() and p.stat().st_mtime < now - RETENTION_SEC:
                freed += p.stat().st_size
                p.unlink(missing_ok=True)
                deleted += 1
                log_line(f"auto-delete ({reason}): {p.name} older than {CFG.get('retention_days',7)} days")
    except OSError as e:
        log_line(f"cleanup ERROR: {e}")
    LAST_CLEANUP.update({"at": now, "deleted": deleted, "freed_bytes": freed})
    if deleted:
        log_line(f"cleanup sweep: {deleted} file(s) deleted, {freed/1e6:.1f} MB freed")
    return {"deleted": deleted, "freed_bytes": freed}

def cleanup_loop():
    cleanup_sweep("boot")
    while True:
        time.sleep(3600)
        cleanup_sweep("hourly")

# ---------------------------------------------------------------- engines
def frames_for(duration, preset=None):
    n = int(duration * FPS) + 1
    n = ((n - 1) // 4) * 4 + 1  # 4n+1 frames
    if (preset or CFG.get("model_preset")) == "lite":
        n = min(n, 33)  # low-RAM cap: ~2s of frames keeps activation memory minimal
    return n

def finish_job_file(job, fname):
    if job.get("_width") and job.get("_height"):
        w, h = int(job["_width"]), int(job["_height"])
    else:
        w, h = dims_for(job["orientation"])
    p = OUTPUTS_DIR / fname
    created = time.time()
    meta = {"prompt": job.get("prompt", ""), "negative_prompt": job.get("negative_prompt", ""),
            "orientation": job["orientation"], "width": w, "height": h,
            "duration": job.get("duration"), "steps": job.get("steps"),
            "seed": job.get("seed"), "created_at": created}
    try:
        p.with_suffix(".json").write_text(json.dumps(meta), encoding="utf-8")
    except OSError:
        pass
    job.update({"status": "done", "progress": 100, "stage": "done",
                "filename": fname, "video_url": "/outputs/" + quote(fname),
                "width": w, "height": h, "expires_at": created + RETENTION_SEC,
                "size_bytes": p.stat().st_size if p.exists() else 0,
                "message": "done"})

_DIAG_CACHE = {"at": 0.0, "data": None}

def diagnose(force=False):
    """Health checklist for the Colab API engine. Shown on the SERVER page."""
    now = time.time()
    if not force and _DIAG_CACHE["data"] is not None and now - _DIAG_CACHE["at"] < 20:
        return _DIAG_CACHE["data"]
    checks = []
    def add(name, ok, detail):
        checks.append({"name": name, "ok": bool(ok), "detail": str(detail)})
    add("VidTipid engine", CFG.get("engine") in ("colab", "comfy"),
        f"engine={CFG.get('engine')} (must be colab or comfy), version={APP_VERSION}")
    add("Local RAM (not used)", True,
        f"{total_ram_bytes()/1024**3:.1f} GiB on this server - generation runs on the Colab GPU")
    if CFG.get("engine") == "comfy":
        base = str(CFG.get("comfy_url", "")).rstrip("/")
        reachable = False
        if not base:
            add("ComfyUI reachable", False, "comfy_url is empty - set it in config.json to your tunnel URL (forwarding ComfyUI port 8188)")
        else:
            try:
                oi = _comfy_request(base, "/object_info", timeout=15)
                reachable = True
                add("ComfyUI reachable", True, base)
                has_gguf = "UnetLoaderGGUF" in oi
                has_wan = "WanVideoModelLoader" in oi
                add("ComfyUI loader family", has_gguf or has_wan,
                    "ComfyUI-GGUF present" if has_gguf else ("WanVideoWrapper present" if has_wan else "MISSING both - install ComfyUI-GGUF or ComfyUI-WanVideoWrapper in Colab ComfyUI"))
                wan_files = []
                for cls, inp in (("UnetLoaderGGUF", "unet_name"), ("WanVideoModelLoader", "model")):
                    for f in _enum_options(oi, cls, inp):
                        if "wan" in f.lower():
                            wan_files.append(f)
                add("Wan checkpoint visible to ComfyUI", bool(wan_files),
                    ", ".join(wan_files[:4]) if wan_files else "none visible - put the Wan2.1 diffusion file in ComfyUI/models/diffusion_models/ and restart ComfyUI")
                has_save = ("SaveVideo" in oi and "CreateVideo" in oi) or "VHS_VideoCombine" in oi
                add("Video save node", has_save, "present" if has_save else "MISSING - update ComfyUI or install ComfyUI-VideoHelperSuite")
            except Exception as e:
                add("ComfyUI reachable", False,
                    f"{base}: {e} - start ComfyUI in Colab (python main.py --listen --port 8188 --api-only) and point the tunnel at 8188.")
        data = {"ok": all(c["ok"] for c in checks), "reachable": reachable, "checks": checks,
                "version": APP_VERSION, "engine": CFG.get("engine"), "comfy_url": base, "colab_url": CFG.get("colab_url", "")}
        _DIAG_CACHE.update({"at": now, "data": data})
        return data
    base = str(CFG.get("colab_url", "")).rstrip("/")
    reachable = False
    if not base:
        add("Colab API reachable", False, "colab_url is empty - set it in config.json to your Localtunnel URL")
    else:
        try:
            req = urllib.request.Request(base + "/openapi.json", headers={"Bypass-Tunnel-Reminder": "true"})
            with urllib.request.urlopen(req, timeout=10) as r:
                spec = json.loads(r.read().decode("utf-8", "replace"))
            reachable = True
            add("Colab API reachable", True, base)
            paths = spec.get("paths") or {}
            has_gen = "/generate" in paths
            add("Colab /generate endpoint", has_gen,
                "POST /generate found in OpenAPI spec" if has_gen else "MISSING - wrong URL or wrong service behind this tunnel")
            add("Colab model selection", bool(colab_models()),
                ", ".join(m["id"] for m in colab_models()) or "no models configured - add colab_models to config.json")
            has_status = any(str(p).startswith("/status") for p in paths)
            has_download = any(str(p).startswith("/download") for p in paths)
            add("Colab async endpoints (/status + /download)", True,
                "task API present" if (has_status and has_download) else "absent - sync /generate file return still works")
        except Exception as e:
            add("Colab API reachable", False,
                f"{base}: {e} - is the Colab notebook + localtunnel still running? If the URL changed, update colab_url in config.json and restart VidTipid.")
    data = {"ok": all(c["ok"] for c in checks), "reachable": reachable, "checks": checks,
            "version": APP_VERSION, "engine": CFG.get("engine"), "colab_url": base}
    _DIAG_CACHE.update({"at": now, "data": data})
    return data

COLAB_DIMS = {"landscape": (832, 480), "portrait": (480, 832), "square": (640, 640)}

def _find_url(obj):
    if isinstance(obj, str):
        if obj.startswith(("http://", "https://")):
            return obj
        if obj.lower().endswith((".mp4", ".mov", ".webm")) and len(obj) < 500:
            return obj  # relative path/filename on the Colab API host
        return None
    if isinstance(obj, dict):
        for k in ("video_url", "url", "output_url", "result_url", "file_url", "download_url", "output", "result", "video", "file", "path"):
            v = obj.get(k)
            if isinstance(v, str) and (v.startswith(("http://", "https://")) or v.lower().endswith((".mp4", ".mov", ".webm"))):
                return v
        for v in obj.values():
            r = _find_url(v)
            if r: return r
    if isinstance(obj, list):
        for v in obj:
            r = _find_url(v)
            if r: return r
    return None

def _find_b64(obj):
    if isinstance(obj, dict):
        for k in ("video_b64", "video_base64", "base64", "b64", "data", "video"):
            v = obj.get(k)
            if isinstance(v, str) and len(v) > 200:
                return v.split(",", 1)[-1] if v.startswith("data:") else v
        for v in obj.values():
            r = _find_b64(v)
            if r: return r
    if isinstance(obj, list):
        for v in obj:
            r = _find_b64(v)
            if r: return r
    return None

def _poll_colab_result(base, timeout, job, t0):
    """Async Colab APIs reply 'Inference triggered' and expose the finished
    video later via GET / or /status. Poll until a URL, base64, or MP4 appears.
    Returns ("url", url) | ("data", bytes) | (None, None)."""
    import base64 as _b64mod
    deadline = time.time() + timeout
    while time.time() < deadline:
        time.sleep(15)
        job.update({"progress": min(90.0, 45 + (time.time() - t0) * 0.5), "stage": "diffusing",
                    "message": "Colab accepted the job (async) - polling for the finished video..."})
        for probe in ("/", "/status", "/result"):
            try:
                req = urllib.request.Request(base + probe, headers={"Bypass-Tunnel-Reminder": "true"})
                with urllib.request.urlopen(req, timeout=30) as r:
                    body = r.read()
                    ctype = r.headers.get("Content-Type", "")
            except Exception:
                continue
            if ctype.startswith("video/") or body[4:8] == b"ftyp":
                return "data", body
            try:
                obj = json.loads(body.decode("utf-8", "replace"))
            except Exception:
                continue
            u = _find_url(obj)
            if u:
                return "url", u
            b = _find_b64(obj)
            if b:
                try:
                    return "data", _b64mod.b64decode(b)
                except Exception:
                    continue
    return None, None

def _colab_task_download(base, initial, task_id, timeout, job, t0):
    """Async task flow: poll /status/<task_id> until completed, then GET /download/<task_id>.
    Returns (bytes, None) on success or (None, error_message)."""
    status_path = initial.get("check_status_url") or initial.get("status_url") or f"/status/{task_id}"
    if not str(status_path).startswith(("http://", "https://")):
        status_path = base + "/" + str(status_path).lstrip("/")
    deadline = time.time() + timeout
    while time.time() < deadline:
        time.sleep(10)
        try:
            req = urllib.request.Request(status_path, headers={"Bypass-Tunnel-Reminder": "true"})
            with urllib.request.urlopen(req, timeout=60) as r:
                body = r.read()
                ctype = r.headers.get("Content-Type", "")
        except Exception:
            continue
        if ctype.startswith("video/") or body[4:8] == b"ftyp":
            return body, None
        try:
            sobj = json.loads(body.decode("utf-8", "replace"))
        except Exception:
            continue
        if not isinstance(sobj, dict):
            continue
        st = str(sobj.get("status", "")).lower()
        pct = None
        try:
            if sobj.get("progress") is not None:
                pv = float(sobj["progress"])
                pct = pv * 100 if pv <= 1 else pv
        except Exception:
            pct = None
        if pct is None:
            pct = min(90.0, 45 + (time.time() - t0) * 0.5)
        job.update({"stage": "diffusing", "progress": min(95.0, pct),
                    "message": f"Colab rendering... status={st or 'processing'} (task {str(task_id)[:8]})"})
        if st in ("completed", "complete", "done", "success", "finished"):
            candidates = []
            u = _find_url(sobj)
            if u:
                candidates.append(u if u.startswith(("http://", "https://")) else base + "/" + u.lstrip("/"))
            dl = sobj.get("download_url") or initial.get("download_url") or f"/download/{task_id}"
            candidates.append(dl if str(dl).startswith(("http://", "https://")) else base + "/" + str(dl).lstrip("/"))
            last_err = None
            for cu in candidates:
                try:
                    req2 = urllib.request.Request(cu, headers={"Bypass-Tunnel-Reminder": "true"})
                    with urllib.request.urlopen(req2, timeout=600) as r2:
                        b = r2.read()
                        ct2 = r2.headers.get("Content-Type", "")
                    if b and (ct2.startswith("video/") or b[4:8] == b"ftyp"):
                        return b, None
                    last_err = f"non-video response from {cu}"
                except Exception as e:
                    last_err = e
            return None, f"Colab task {task_id} completed but video download failed: {last_err}"
        if st in ("failed", "error", "cancelled", "canceled"):
            return None, f"Colab task {task_id} failed: {sobj.get('error') or sobj.get('message') or sobj}"
    return None, f"timed out after {timeout // 60} min polling status for Colab task {task_id}"

def run_colab_job(job):
    """Generate via the remote Colab FastAPI (POST /generate), then store like any local job."""
    import base64
    base = str(CFG.get("colab_url", "")).rstrip("/")
    if not base:
        job.update({"status": "error", "stage": "loading",
                    "error": "colab_url is not configured in config.json (set your Localtunnel URL)."})
        return
    w, h = COLAB_DIMS.get(job["orientation"], COLAB_DIMS["landscape"])
    frames = frames_for(job.get("duration") or 5, "turbo5b")  # full-length frames; lite cap is for local RAM only
    payload = {"prompt": job.get("prompt", ""), "num_frames": frames, "width": w, "height": h,
               "num_inference_steps": int(job.get("steps") or 30),
               "model": valid_model_id(job.get("model"))}
    timeout = int(CFG.get("colab_timeout", 1800))
    t0 = time.time()
    job.update({"status": "running", "stage": "loading", "progress": 8,
                "message": f"sending prompt to Colab GPU API ({base})…"})
    req = urllib.request.Request(base + "/generate", data=json.dumps(payload).encode(),
                                   headers={"Content-Type": "application/json", "Bypass-Tunnel-Reminder": "true"},
                                   method="POST")
    job.update({"stage": "diffusing", "progress": 45,
                "message": "rendering on Colab GPU - this can take minutes. You can close this tab; the video will wait in GALLERY."})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            ctype = r.headers.get("Content-Type", "")
            raw = r.read()
    except urllib.error.HTTPError as e:
        try: detail = e.read().decode("utf-8", "replace")[:400]
        except Exception: detail = ""
        job.update({"status": "error", "stage": "diffusing",
                    "error": f"Colab API returned HTTP {e.code}: {detail}"})
        return
    except Exception as e:
        job.update({"status": "error", "stage": "loading",
                    "error": f"Colab API unreachable at {base}: {e}. Is the Colab notebook + localtunnel still running? If the tunnel URL changed, update colab_url in config.json and restart VidTipid."})
        return
    fname = f"vidtipid_{job['id'][:8]}.mp4"
    data = None
    if ctype.startswith("video/") or raw[4:8] == b"ftyp":
        data = raw
    else:
        try:
            obj = json.loads(raw.decode("utf-8", "replace"))
        except Exception:
            job.update({"status": "error", "stage": "exporting",
                        "error": f"Colab returned an unrecognized response (not JSON/video): {raw[:200]!r}"})
            return
        task_id = (obj.get("task_id") or obj.get("taskId")) if isinstance(obj, dict) else None
        if task_id:
            data, terr = _colab_task_download(base, obj, str(task_id), timeout, job, t0)
            if terr:
                job.update({"status": "error", "stage": "diffusing", "error": terr})
                return
            (OUTPUTS_DIR / fname).write_bytes(data)
            job["_width"], job["_height"] = w, h
            finish_job_file(job, fname)
            return
        url = _find_url(obj)
        if url:
            if not url.startswith(("http://", "https://")):
                url = base + "/" + url.lstrip("/")
            job.update({"stage": "exporting", "progress": 92, "message": "downloading finished video from Colab…"})
            try:
                req2 = urllib.request.Request(url, headers={"Bypass-Tunnel-Reminder": "true"})
                with urllib.request.urlopen(req2, timeout=600) as r2:
                    data = r2.read()
            except Exception as e:
                job.update({"status": "error", "stage": "exporting",
                            "error": f"video URL returned by Colab could not be downloaded ({url}): {e}"})
                return
        else:
            b64 = _find_b64(obj)
            if b64:
                try:
                    data = base64.b64decode(b64)
                except Exception as e:
                    job.update({"status": "error", "stage": "exporting", "error": f"bad base64 video from Colab: {e}"})
                    return
            else:
                # Async notebook: replied "Inference triggered" with no video yet.
                # Poll GET / and /status for the finished file (no-op/fails clean
                # if the notebook exposes no pickup endpoint).
                kind, found = _poll_colab_result(base, timeout, job, t0)
                if kind == "data":
                    data = found
                elif kind == "url":
                    dl_url = found if found.startswith(("http://", "https://")) else base + "/" + found.lstrip("/")
                    job.update({"stage": "exporting", "progress": 92, "message": "downloading finished video from Colab..."})
                    try:
                        req2 = urllib.request.Request(dl_url, headers={"Bypass-Tunnel-Reminder": "true"})
                        with urllib.request.urlopen(req2, timeout=600) as r2:
                            data = r2.read()
                    except Exception as e:
                        job.update({"status": "error", "stage": "exporting",
                                    "error": f"polled video URL could not be downloaded ({dl_url}): {e}"})
                        return
                else:
                    job.update({"status": "error", "stage": "exporting",
                                "error": (f"Colab accepted the job but exposed no video after polling GET / and /status for up to {timeout//60} min. "
                                          f"Last response: {str(obj)[:200]}. Your notebook API has no download/status endpoint - "
                                          f"see README 'Colab notebook fix' and return the MP4 from /generate (or add /status + /download).")})
                    return
    if not data:
        job.update({"status": "error", "stage": "exporting", "error": "Colab returned an empty video file."})
        return
    (OUTPUTS_DIR / fname).write_bytes(data)
    job["_width"], job["_height"] = w, h
    finish_job_file(job, fname)

# ---------------------------------------------------------------- remote ComfyUI engine (Colab, via tunnel)
class ComfyError(Exception):
    pass

def _enum_options(oi, cls, inp):
    try:
        return list(oi.get(cls, {}).get("input", {}).get("required", {}).get(inp, [[]])[0])
    except Exception:
        return []

def _comfy_request(base, path, data=None, timeout=30):
    url = base.rstrip("/") + path
    body = json.dumps(data).encode() if data is not None else None
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json", "Bypass-Tunnel-Reminder": "true"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        detail = raw[:600]
        try:
            parsed = json.loads(raw)
            parts = []
            msg = (parsed.get("error") or {}).get("message")
            if msg: parts.append(str(msg))
            for nid, nd in (parsed.get("node_errors") or {}).items():
                for er in (nd.get("errors") or []):
                    parts.append(f"node {nid}: {er.get('message','')} {er.get('details','')}".strip())
            if parts: detail = " | ".join(p for p in parts if p)[:800]
        except Exception:
            pass
        raise ComfyError(f"HTTP {e.code} from ComfyUI{path}: {detail}")

def _pick_enum(options, inp_name, meta):
    if not options:
        return None
    dflt = (meta or {}).get("default")
    if dflt in options:
        return dflt
    low = inp_name.lower()
    prefs = []
    if "precision" in low: prefs = ["bf16", "fp16", "fp32"]
    elif "quant" in low: prefs = ["disabled", "none"]
    elif "device" in low: prefs = ["offload_device", "main_device", "cpu"]
    elif "attn" in low: prefs = ["sdpa", "flash_attn_2", "sageattn"]
    elif "scheduler" in low: prefs = ["simple", "normal", "beta"]
    elif "sampler" in low: prefs = ["euler", "uni_pc"]
    elif "type" in low: prefs = ["wan"]
    for p in prefs:
        if p in options:
            return p
    return options[0]

def _fill_inputs(oi, cls, values, links):
    spec = oi.get(cls, {}).get("input", {})
    merged = {}
    for part in ("required", "optional"):
        for k, v in (spec.get(part) or {}).items():
            merged[k] = v
    out = {}
    for name, s in merged.items():
        if name in links:
            out[name] = links[name]; continue
        if name in values:
            out[name] = values[name]; continue
        kind = s[0] if s else None
        meta = s[1] if len(s) > 1 and isinstance(s[1], dict) else {}
        if isinstance(kind, list) and kind and isinstance(kind[0], str) and not kind[0].isupper():
            picked = _pick_enum(kind, name, meta)
            if picked is not None: out[name] = picked
        elif kind == "INT":
            out[name] = int(meta.get("default", {"width": 832, "height": 480, "num_frames": 49, "length": 49, "steps": 30, "seed": 0}.get(name, 1)))
        elif kind == "FLOAT":
            out[name] = float(meta.get("default", {"cfg": 6.0, "shift": 5.0, "strength": 1.0, "denoise_strength": 1.0, "noise_aug_strength": 0.0}.get(name, 1.0)))
        elif kind == "BOOLEAN":
            out[name] = bool(meta.get("default", False))
        elif kind == "STRING":
            out[name] = str(meta.get("default", "") or "")
    return out

def _loader_file_input(oi, cls, want_substrs, avoid=()):
    """Find (input_name, filename) for a loader enum containing a matching .safetensors/.gguf file."""
    spec = oi.get(cls, {}).get("input", {}).get("required", {})
    for inp, s in spec.items():
        opts = s[0] if s and isinstance(s[0], list) else []
        files = [o for o in opts if isinstance(o, str) and o.lower().endswith((".safetensors", ".gguf", ".pth", ".ckpt"))]
        if not files:
            continue
        for want in want_substrs:
            for f in files:
                low = f.lower()
                if want in low and not any(a in low for a in avoid):
                    return inp, f
    return None, None

def resolve_comfy_workflow(job, oi):
    model_id = valid_model_id(job.get("model"))
    w, h = COLAB_DIMS.get(job["orientation"], COLAB_DIMS["landscape"])
    frames = frames_for(job.get("duration") or 5, "turbo5b")
    steps = int(job.get("steps") or 30)
    # --- Family A: ComfyUI-GGUF loaders (Wan2.1 T2V) ---
    if "UnetLoaderGGUF" in oi and "EmptyHunyuanLatentVideo" in oi:
        if model_id == "dreamvideo-omni":
            raise ComfyError("DreamVideo-Omni is not available through the ComfyUI-GGUF workflow. Use engine=colab (FastAPI) for that model, or pick Wan2.1.")
        files = PRESETS["balanced"] if model_id != "wan2.1-vace-1.3b" else PRESETS["lite"]
        names = [Path(f["relpath"]).name for f in files]
        unet = next((v for v in names if v.endswith(".gguf") and "umt5" not in v), names[0])
        clip = next((v for v in names if "umt5" in v), "")
        vae = next((v for v in names if v.endswith(".safetensors")), "")
        for label, inp, fname, cls in (("transformer", "unet_name", unet, "UnetLoaderGGUF"),
                                       ("text encoder", "clip_name", clip, "CLIPLoaderGGUF"),
                                       ("VAE", "vae_name", vae, "VAELoader")):
            if fname not in _enum_options(oi, cls, inp):
                raise ComfyError(f"ComfyUI cannot see {label} file {fname}. Put it in the matching ComfyUI/models subfolder and restart ComfyUI. Visible: {_enum_options(oi, cls, inp)[:6]}")
        wf = {
            "1": {"class_type": "UnetLoaderGGUF", "inputs": {"unet_name": unet}},
            "2": {"class_type": "CLIPLoaderGGUF", "inputs": {"clip_name": clip, "type": "wan"}},
            "3": {"class_type": "VAELoader", "inputs": {"vae_name": vae}},
            "4": {"class_type": "ModelSamplingSD3", "inputs": {"model": ["1", 0], "shift": 8.0}},
            "5": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 0], "text": job.get("prompt", "")}},
            "6": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 0], "text": job.get("negative_prompt", "")}},
            "7": {"class_type": "EmptyHunyuanLatentVideo", "inputs": {"width": w, "height": h, "length": frames, "batch_size": 1}},
            "8": {"class_type": "KSampler", "inputs": {"model": ["4", 0], "positive": ["5", 0], "negative": ["6", 0],
                     "latent_image": ["7", 0], "seed": int(job.get("seed") or 0), "steps": steps,
                     "cfg": 6.0, "sampler_name": "uni_pc", "scheduler": "simple", "denoise": 1.0}},
            "9": {"class_type": "VAEDecode", "inputs": {"samples": ["8", 0], "vae": ["3", 0]}},
        }
        _add_save_node(wf, job, "9", oi)
        return wf
    # --- Family B: Kijai WanVideoWrapper (Wan2.1 T2V / VACE checkpoints) ---
    if "WanVideoModelLoader" in oi:
        if model_id == "dreamvideo-omni":
            raise ComfyError("DreamVideo-Omni is not available through the ComfyUI-WanVideo workflow. Use engine=colab (FastAPI) for that model, or pick Wan2.1 / VACE here.")
        missing = [n for n in ("WanVideoVAELoader", "WanVideoTextEncode", "WanVideoImageToVideoEncode", "WanVideoSampler") if n not in oi]
        if missing:
            raise ComfyError(f"WanVideoWrapper is incomplete in this ComfyUI (missing: {', '.join(missing)}). Update ComfyUI-WanVideoWrapper and restart ComfyUI.")
        if model_id == "wan2.1-vace-1.3b":
            inp, fname = _loader_file_input(oi, "WanVideoModelLoader", ("vace",))
        else:
            inp, fname = _loader_file_input(oi, "WanVideoModelLoader", ("wan2.1", "wan_2.1", "t2v"), avoid=("vace",))
        if not fname:
            raise ComfyError("No Wan2.1 checkpoint visible to WanVideoModelLoader. Put the Wan2.1 diffusion file in ComfyUI/models/diffusion_models/ and restart ComfyUI.")
        vinp, vfname = _loader_file_input(oi, "WanVideoVAELoader", ("wan_2.1_vae", "wan2.1_vae", "wan21vae", "vae"))
        if not vfname:
            raise ComfyError("No Wan VAE visible to WanVideoVAELoader. Put wan_2.1_vae.safetensors in ComfyUI/models/vae/ (the VACE transformer file currently renamed into vae/ is NOT the VAE) and restart ComfyUI.")
        common = {"width": w, "height": h, "num_frames": frames, "length": frames, "frames": frames,
                  "steps": steps, "cfg": 6.0, "shift": 8.0, "seed": int(job.get("seed") or 0),
                  "positive_prompt": job.get("prompt", ""), "negative_prompt": job.get("negative_prompt", ""),
                  "text": job.get("prompt", ""), "prompt": job.get("prompt", "")}
        wf = {
            "1": {"class_type": "WanVideoModelLoader", "inputs": _fill_inputs(oi, "WanVideoModelLoader", {**common, inp: fname}, {})},
            "2": {"class_type": "WanVideoVAELoader", "inputs": _fill_inputs(oi, "WanVideoVAELoader", {**common, vinp: vfname}, {})},
            "3": {"class_type": "WanVideoTextEncode", "inputs": _fill_inputs(oi, "WanVideoTextEncode", common, {})},
            "4": {"class_type": "WanVideoImageToVideoEncode", "inputs": _fill_inputs(oi, "WanVideoImageToVideoEncode", common, {"vae": ["2", 0]})},
            "5": {"class_type": "WanVideoSampler", "inputs": _fill_inputs(oi, "WanVideoSampler", common,
                        {"model": ["1", 0], "text_embeds": ["3", 0], "image_embeds": ["4", 0]})},
        }
        _add_save_node(wf, job, "5", oi, start=6)
        return wf
    raise ComfyError("This ComfyUI has neither ComfyUI-GGUF (UnetLoaderGGUF) nor WanVideoWrapper (WanVideoModelLoader) installed. Install one in ComfyUI/custom_nodes and restart ComfyUI.")

def _add_save_node(wf, job, images_node, oi, start=10):
    if "SaveVideo" in oi and "CreateVideo" in oi:
        wf[str(start)] = {"class_type": "CreateVideo", "inputs": _fill_inputs(oi, "CreateVideo", {"fps": FPS}, {"images": [images_node, 0]})}
        wf[str(start + 1)] = {"class_type": "SaveVideo", "inputs": _fill_inputs(oi, "SaveVideo",
            {"filename_prefix": f"vidtipid_{job['id'][:8]}", "format": "mp4", "codec": "h264"}, {"video": [str(start), 0]})}
    elif "VHS_VideoCombine" in oi:
        wf[str(start)] = {"class_type": "VHS_VideoCombine", "inputs": _fill_inputs(oi, "VHS_VideoCombine",
            {"filename_prefix": f"vidtipid_{job['id'][:8]}", "frame_rate": FPS, "loop_count": 0, "format": "video/h264-mp4", "save_output": True},
            {"images": [images_node, 0]})}
    else:
        raise ComfyError("No video save node in this ComfyUI (need SaveVideo+CreateVideo from a recent ComfyUI, or ComfyUI-VideoHelperSuite). Update ComfyUI and restart it.")

def run_comfy_job(job):
    base = str(CFG.get("comfy_url", "")).rstrip("/")
    if not base:
        job.update({"status": "error", "stage": "loading",
                    "error": "comfy_url is not configured in config.json (set your ComfyUI tunnel URL)."})
        return
    t0 = time.time()
    timeout = int(CFG.get("colab_timeout", 1800))
    job.update({"status": "running", "stage": "loading", "progress": 8,
                "message": f"contacting ComfyUI at {base}..."})
    try:
        oi = _comfy_request(base, "/object_info", timeout=30)
    except Exception as e:
        job.update({"status": "error", "stage": "loading",
                    "error": f"ComfyUI unreachable at {base}: {e}. Start ComfyUI in Colab (python main.py --listen --port 8188 --api-only) and point your tunnel at port 8188, then set comfy_url in config.json."})
        return
    try:
        workflow = resolve_comfy_workflow(job, oi)
    except ComfyError as e:
        job.update({"status": "error", "stage": "loading", "error": str(e)})
        return
    try:
        resp = _comfy_request(base, "/prompt", {"prompt": workflow, "client_id": "vidtipid-" + job["id"][:8]}, timeout=60)
        pid = resp["prompt_id"]
    except ComfyError as e:
        job.update({"status": "error", "stage": "loading", "error": f"ComfyUI rejected the workflow: {e}"})
        return
    except Exception as e:
        job.update({"status": "error", "stage": "loading", "error": f"could not queue job in ComfyUI: {e}"})
        return
    while True:
        if time.time() - t0 > timeout * 2:
            job.update({"status": "error", "stage": "diffusing",
                        "error": "Timed out waiting for ComfyUI to finish. Check the ComfyUI console in Colab."})
            return
        time.sleep(5)
        job.update({"progress": min(92.0, 15 + (time.time() - t0) * 0.8), "stage": "diffusing",
                    "message": "ComfyUI is rendering your video..."})
        try:
            hist = _comfy_request(base, f"/history/{pid}", timeout=15)
        except Exception:
            continue
        if pid not in hist:
            continue
        entry = hist[pid]
        if entry.get("status", {}).get("status_str") == "error":
            texts = []
            for m in entry.get("status", {}).get("messages", []) or []:
                try:
                    if m[0] in ("error", "execution_error"):
                        texts.append(str((m[1] or {}).get("exception_message") or m[1])[:300])
                except Exception:
                    continue
            job.update({"status": "error", "stage": "diffusing",
                        "error": "ComfyUI execution error: " + (" | ".join(t for t in texts if t) or "check the ComfyUI console in Colab")})
            return
        video_ref = None
        for key in ("videos", "gifs"):
            for node_out in (entry.get("outputs", {}) or {}).values():
                for v in node_out.get(key, []) or []:
                    video_ref = v; break
                if video_ref: break
            if video_ref: break
        if video_ref:
            fname = f"vidtipid_{job['id'][:8]}.mp4"
            q = (f"?filename={quote(video_ref['filename'])}&subfolder={quote(video_ref.get('subfolder', ''))}"
                 f"&type={quote(video_ref.get('type', 'output'))}")
            job.update({"stage": "exporting", "progress": 96, "message": "downloading finished video..."})
            try:
                req2 = urllib.request.Request(base + "/view" + q, headers={"Bypass-Tunnel-Reminder": "true"})
                with urllib.request.urlopen(req2, timeout=600) as r2:
                    data = r2.read()
                (OUTPUTS_DIR / fname).write_bytes(data)
            except Exception as e:
                job.update({"status": "error", "stage": "exporting",
                            "error": f"could not fetch video from ComfyUI: {e}"})
                return
            w, h = COLAB_DIMS.get(job["orientation"], COLAB_DIMS["landscape"])
            job["_width"], job["_height"] = w, h
            finish_job_file(job, fname)
            return

def worker_loop():
    while True:
        with QUEUE_LOCK:
            job_id = JOB_QUEUE.pop(0) if JOB_QUEUE else None
        if not job_id:
            time.sleep(0.4); continue
        with JOBS_LOCK:
            job = JOBS.get(job_id)
        if not job: continue
        try:
            if CFG.get("engine") == "colab":
                run_colab_job(job)
            elif CFG.get("engine") == "comfy":
                run_comfy_job(job)
            else:
                job.update({"status": "error", "stage": "loading",
                            "error": "Set \"engine\" to \"colab\" (FastAPI tunnel) or \"comfy\" (ComfyUI tunnel) in config.json, then restart VidTipid."})
        except Exception as e:
            job.update({"status": "error", "error": str(e)})
        log_line(f"job {job_id[:8]} finished: status={job.get('status')}")

# ---------------------------------------------------------------- HTTP layer
MIME = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
        ".js": "text/javascript; charset=utf-8", ".svg": "image/svg+xml",
        ".png": "image/png", ".jpg": "image/jpeg", ".ico": "image/x-icon",
        ".json": "application/json", ".mp4": "video/mp4", ".log": "text/plain; charset=utf-8"}

class Handler(BaseHTTPRequestHandler):
    server_version = "VidTipid/1.0.0-final (RTBRT Studios)"
    def log_message(self, fmt, *args):  # quieter console
        sys.stderr.write("[http] " + (fmt % args) + "\n")

    def send_json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def send_file(self, path: Path, download_name=None, head_only=False):
        try:
            size = path.stat().st_size
        except OSError:
            self.send_json({"error": "not found"}, 404); return
        ext = path.suffix.lower()
        # Byte-range support (single response only) so <video> seeking,
        # download managers and resumable downloads all work reliably.
        start, end, partial = 0, size - 1, False
        rng = self.headers.get("Range")
        if rng and rng.startswith("bytes=") and size:
            try:
                a, b = rng[6:].split("-", 1)
                start = int(a) if a else 0
                end = int(b) if b else size - 1
                end = max(start, min(end, size - 1))
                partial = True
            except Exception:
                start, end, partial = 0, size - 1, False
        length = (end - start + 1) if size else 0
        self.send_response(206 if partial else 200)
        self.send_header("Content-Type", MIME.get(ext, "application/octet-stream"))
        self.send_header("Content-Length", str(length))
        self.send_header("Accept-Ranges", "bytes")
        # Always revalidate static assets: a stale cached app.js once caused
        # users to see removed fake-result code after updating the server.
        self.send_header("Cache-Control", "no-cache, must-revalidate")
        if partial:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        if download_name:
            self.send_header("Content-Disposition", f'attachment; filename="{download_name}"')
        self.end_headers()
        if head_only or not size:
            return
        with open(path, "rb") as f:
            f.seek(start)
            remaining = length
            while remaining > 0:
                chunk = f.read(min(1024 * 128, remaining))
                if not chunk: break
                self.wfile.write(chunk); remaining -= len(chunk)

    def do_GET(self):
        u = urlparse(self.path)
        path = u.path
        if path == "/api/health":
            return self.send_json({"ok": True, "engine": CFG.get("engine", "colab"),
                                   "version": APP_VERSION,
                                   "colab_url": CFG.get("colab_url", ""), "comfy_url": CFG.get("comfy_url", ""), "colab_models": colab_models(),
                                   "app": "VidTipid", "developer": "RTBRT Studios"})
        if path == "/api/diagnose":
            force = parse_qs(u.query).get("force", [""])[0] in ("1", "true")
            return self.send_json(diagnose(force=force))
        if path == "/api/gallery":
            items = outputs_stats()
            return self.send_json({"videos": items, "count": len(items),
                                   "total_bytes": sum(i["size_bytes"] for i in items),
                                   "retention_days": CFG.get("retention_days", 7)})
        if path == "/api/models":
            files = preset_files()
            return self.send_json({"preset": CFG.get("model_preset", "balanced"), "files": files,
                "total_expected_bytes": sum(f["size_bytes"] for f in files),
                "total_present_bytes": sum(f["present_bytes"] for f in files)})
        if path == "/api/server-status":
            files = preset_files()
            items = outputs_stats()
            try: du = shutil.disk_usage(BASE)
            except OSError: du = None
            return self.send_json({
                "engine": CFG.get("engine", "colab"),
                "version": APP_VERSION,
                "ram_total_bytes": total_ram_bytes(),
                "ram_ok": total_ram_bytes() >= min_ram_bytes(),
                "ram_min_bytes": min_ram_bytes(),
                "colab_url": CFG.get("colab_url", ""), "comfy_url": CFG.get("comfy_url", ""), "colab_models": colab_models(),
                "colab_reachable": bool(diagnose().get("reachable")) if CFG.get("engine") == "colab" else False,
                "comfy_reachable": bool(diagnose().get("reachable")) if CFG.get("engine") == "comfy" else False,
                "model_preset": CFG.get("model_preset", "balanced"),
                "model_expected_bytes": sum(f["size_bytes"] for f in files),
                "model_present_bytes": sum(f["present_bytes"] for f in files),
                "model_files": files,
                "outputs_count": len(items), "outputs_bytes": sum(i["size_bytes"] for i in items),
                "retention_days": CFG.get("retention_days", 7),
                "disk_total": du.total if du else 0, "disk_free": du.free if du else 0,
                "last_cleanup_at": LAST_CLEANUP["at"], "cleanup_log": list(LOG_LINES)[-20:],
                "diagnostics": diagnose(),
            })
        m = re.match(r"^/api/status/([A-Za-z0-9\-]+)$", path)
        if m:
            with JOBS_LOCK:
                job = JOBS.get(m.group(1))
            if not job: return self.send_json({"error": "job not found"}, 404)
            return self.send_json({k: job.get(k) for k in
                ("id","status","progress","stage","message","error","prompt","orientation",
                 "width","height","seed","model","filename","video_url","expires_at","size_bytes")})
        if path.startswith("/outputs/"):
            name = Path(path[len("/outputs/"):]).name
            want_download = parse_qs(u.query).get("download", [""])[0] in ("1", "true")
            return self.send_file(OUTPUTS_DIR / name, download_name=name if want_download else None)
        # static site (allowlist dirs only; models/ and server files are never served)
        rel = "index.html" if path in ("/", "") else path.lstrip("/")
        parts = Path(rel).parts
        if parts and parts[0] in ("css", "js") or (len(parts) == 1 and Path(rel).suffix in (".html", ".svg", ".ico")):
            target = (BASE / rel).resolve()
            if BASE in target.parents and target.exists() and target.is_file():
                return self.send_file(target)
        return self.send_json({"error": "not found"}, 404)

    def do_HEAD(self):
        # Headers only — download managers / players probe with HEAD.
        u = urlparse(self.path)
        path = u.path
        if path.startswith("/outputs/"):
            name = Path(path[len("/outputs/"):]).name
            want_download = parse_qs(u.query).get("download", [""])[0] in ("1", "true")
            return self.send_file(OUTPUTS_DIR / name, download_name=name if want_download else None, head_only=True)
        rel = "index.html" if path in ("/", "") else path.lstrip("/")
        parts = Path(rel).parts
        if parts and parts[0] in ("css", "js") or (len(parts) == 1 and Path(rel).suffix in (".html", ".svg", ".ico")):
            target = (BASE / rel).resolve()
            if BASE in target.parents and target.exists() and target.is_file():
                return self.send_file(target, head_only=True)
        self.send_response(404); self.end_headers()

    def do_POST(self):
        u = urlparse(self.path)
        if u.path == "/api/generate":
            length = int(self.headers.get("Content-Length") or 0)
            try:
                data = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
            except Exception:
                return self.send_json({"error": "bad JSON"}, 400)
            prompt = (data.get("prompt") or "").strip()
            if not prompt:
                return self.send_json({"error": "prompt is required"}, 400)
            orient = data.get("orientation") if data.get("orientation") in ORIENT_DIMS else "landscape"
            try: duration = max(1, min(30, int(data.get("duration") or 5)))
            except Exception: duration = 5
            try: steps = max(1, min(80, int(data.get("steps") or 24)))
            except Exception: steps = 24
            try: seed = int(data.get("seed") or 0)
            except Exception: seed = 0
            model_id = valid_model_id(data.get("model") or "")
            job_id = str(uuid.uuid4())
            job = {"id": job_id, "status": "queued", "stage": "queued", "progress": 0,
                   "prompt": prompt[:600], "negative_prompt": (data.get("negative_prompt") or "")[:400],
                   "orientation": orient, "duration": duration, "steps": steps, "seed": seed, "model": model_id,
                   "message": "queued behind other players…"}
            with JOBS_LOCK: JOBS[job_id] = job
            with QUEUE_LOCK: JOB_QUEUE.append(job_id)
            return self.send_json({"job_id": job_id, "version": APP_VERSION})
        if u.path == "/api/cleanup":
            result = cleanup_sweep("manual")
            return self.send_json({"ok": True, **result})
        return self.send_json({"error": "not found"}, 404)

    def do_DELETE(self):
        m = re.match(r"^/api/videos/([^/]+)$", urlparse(self.path).path)
        if m:
            name = Path(m.group(1)).name
            p = OUTPUTS_DIR / name
            if p.exists():
                p.unlink(missing_ok=True)
                p.with_suffix(".json").unlink(missing_ok=True)
                log_line(f"manual delete: {name}")
                return self.send_json({"ok": True})
            return self.send_json({"error": "not found"}, 404)
        return self.send_json({"error": "not found"}, 404)

def main():
    print("=" * 62, flush=True)
    print(f"  VIDTIPID v{APP_VERSION} FINAL cabinet starting — RTBRT Studios (real API only)", flush=True)
    if CFG.get("engine") != "colab":
        print("  WARNING: engine is not 'colab' - generation is DISABLED in the final build.", flush=True)
        print("  WARNING: set \"engine\": \"colab\" and colab_url in config.json and restart.", flush=True)
    print(f"  engine={CFG.get('engine')}  preset={CFG.get('model_preset')}  "
          f"retention={CFG.get('retention_days')}d  port={CFG['port']}", flush=True)
    _ram = total_ram_bytes()
    print(f"  RAM detected: {_ram/1024**3:.1f} GiB (not used - Colab GPU generates)", flush=True)
    if CFG.get("engine") == "colab":
        print(f"  Colab API: {CFG.get('colab_url')} (keep notebook + localtunnel running)", flush=True)
    print(f"  open http://{CFG['host']}:{CFG['port']}  (use 127.0.0.1:{CFG['port']} on this machine)", flush=True)
    print("=" * 62, flush=True)
    threading.Thread(target=worker_loop, daemon=True).start()
    threading.Thread(target=cleanup_loop, daemon=True).start()
    server = ThreadingHTTPServer((CFG["host"], CFG["port"]), Handler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nVidTipid stopped. GAME OVER — bye!", flush=True)

if __name__ == "__main__":
    main()
