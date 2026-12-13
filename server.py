#!/usr/bin/env python3
"""VidTipid server — by RTBRT Studios.

Zero-dependency (Python 3.10+ stdlib only) web server for the VidTipid arcade
AI video cabinet (FINAL release — no demo mode). Serves the site, runs real
generation jobs through a ComfyUI backend on the same server, stores videos, and AUTO-DELETES every
video older than 7 days so server storage never fills up.

Run:  python server.py        ->  http://0.0.0.0:8080
Config: config.json (engine, ComfyUI URL, port, retention days, model preset)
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
        "engine": "comfyui",                   # FINAL: real models only ("comfyui" local | "colab" remote API). Demo mode removed.
        "colab_url": "https://sad-hounds-tie.loca.lt",  # Localtunnel URL of the Colab FastAPI (update when it changes)
        "colab_timeout": 1800,                 # seconds to wait for a Colab generation
        "device": "cpu",                       # "cpu" = RAM/CPU generation (no GPU) | "gpu"
        "comfy_launch": "python main.py --cpu --lowvram --listen 127.0.0.1 --port 8188",
        "comfy_url": "http://127.0.0.1:8188",  # ComfyUI running on this server
        "host": "0.0.0.0", "port": 8080,
        "retention_days": 7,                   # auto-delete videos older than this
        "model_preset": "turbo5b",             # turbo5b | balanced | q8 | ltx
        "comfy_clip_type": "wan",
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
    return cfg

CFG = load_config()
MODELS_DIR = (BASE / CFG["models_dir"])
OUTPUTS_DIR = (BASE / CFG["outputs_dir"])
MODELS_DIR.mkdir(parents=True, exist_ok=True)
OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
RETENTION_SEC = int(float(CFG.get("retention_days", 7)) * 86400)
APP_VERSION = "1.0.0"  # final release: no demo/test mode — real ComfyUI generation only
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

class ComfyError(Exception):
    """ComfyUI-side problem with a user-readable explanation (never a silent fallback)."""
    pass

def _enum_options(oi, cls, inp):
    try:
        return list(oi.get(cls, {}).get("input", {}).get("required", {}).get(inp, [[]])[0])
    except Exception:
        return []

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

def comfy_request(path, data=None, timeout=30):
    url = CFG["comfy_url"].rstrip("/") + path
    body = json.dumps(data).encode() if data is not None else None
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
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

def comfy_reachable(timeout=2.5):
    try:
        comfy_request("/system_stats", timeout=timeout); return True
    except Exception:
        return False

_DIAG_CACHE = {"at": 0.0, "data": None}

def diagnose(force=False):
    """One-shot health checklist: engine, RAM, ComfyUI reachability, GGUF nodes,
    and whether ComfyUI can actually SEE each model file. Shown on the SERVER page."""
    now = time.time()
    if not force and _DIAG_CACHE["data"] is not None and now - _DIAG_CACHE["at"] < 20:
        return _DIAG_CACHE["data"]
    checks = []
    def add(name, ok, detail):
        checks.append({"name": name, "ok": bool(ok), "detail": str(detail)})
    add("VidTipid engine", CFG.get("engine") in ("comfyui", "colab"),
        f"engine={CFG.get('engine')} (must be comfyui or colab), version={APP_VERSION}, device={CFG.get('device')}")
    ram = total_ram_bytes()
    _min = min_ram_bytes()
    if CFG.get("engine") == "colab":
        add("RAM (local)", True, "not used - generation runs on the remote Colab GPU")
    else:
        add("RAM", ram >= _min, f"{ram/1024**3:.1f} GiB detected ({_min/1024**3:.0f} GiB minimum for preset {CFG.get('model_preset')})")
    if CFG.get("engine") == "colab":
        base = str(CFG.get("colab_url", "")).rstrip("/")
        reachable = False
        try:
            req = urllib.request.Request(base + "/openapi.json", headers={"Bypass-Tunnel-Reminder": "true"})
            with urllib.request.urlopen(req, timeout=10) as r:
                spec = json.loads(r.read().decode("utf-8", "replace"))
            reachable = True
            add("Colab API reachable", True, base)
            has_gen = "/generate" in (spec.get("paths") or {})
            add("Colab /generate endpoint", has_gen,
                "POST /generate found in OpenAPI spec" if has_gen else "MISSING - wrong URL or wrong service behind this tunnel")
        except Exception as e:
            add("Colab API reachable", False,
                f"{base}: {e} - is the Colab notebook + localtunnel still running? If the tunnel URL changed, update colab_url in config.json and restart VidTipid.")
        data = {"ok": all(c["ok"] for c in checks), "reachable": reachable, "checks": checks,
                "version": APP_VERSION, "engine": CFG.get("engine"), "device": CFG.get("device"),
                "comfy_url": CFG.get("comfy_url"), "colab_url": base}
        _DIAG_CACHE.update({"at": now, "data": data})
        return data
    names = [Path(f["relpath"]).name for f in PRESETS.get(CFG.get("model_preset", "turbo5b"), PRESETS["turbo5b"])]
    unet = next((v for v in names if v.endswith(".gguf") and "umt5" not in v), names[0] if names else "")
    clip = next((v for v in names if "umt5" in v), "")
    vae = next((v for v in names if v.endswith(".safetensors")), "")
    reachable, oi = False, {}
    try:
        oi = comfy_request("/object_info", timeout=8)
        reachable = True
    except Exception as e:
        add("ComfyUI reachable", False,
            f"{CFG.get('comfy_url')}: {e}. Start it with: {CFG.get('comfy_launch', 'python main.py --cpu --lowvram')}")
    if reachable:
        add("ComfyUI reachable", True, str(CFG.get("comfy_url")))
        add("ComfyUI-GGUF node (UnetLoaderGGUF)", "UnetLoaderGGUF" in oi,
            "present" if "UnetLoaderGGUF" in oi else "MISSING - clone city96/ComfyUI-GGUF into ComfyUI/custom_nodes, restart ComfyUI")
        add("CLIPLoaderGGUF node", "CLIPLoaderGGUF" in oi,
            "present" if "CLIPLoaderGGUF" in oi else "MISSING - ComfyUI-GGUF not loaded in ComfyUI")
        add("Transformer visible to ComfyUI", unet in _enum_options(oi, "UnetLoaderGGUF", "unet_name"),
            f"{unet} must be in ComfyUI/models/diffusion_models/")
        add("Text encoder visible to ComfyUI", clip in _enum_options(oi, "CLIPLoaderGGUF", "clip_name"),
            f"{clip} must be in ComfyUI/models/text_encoders/")
        add("VAE visible to ComfyUI", vae in _enum_options(oi, "VAELoader", "vae_name"),
            f"{vae} must be in ComfyUI/models/vae/")
        add("EmptyHunyuanLatentVideo node", "EmptyHunyuanLatentVideo" in oi,
            "present" if "EmptyHunyuanLatentVideo" in oi else "MISSING - update ComfyUI (git pull) and restart it")
        has_save = ("SaveVideo" in oi and "CreateVideo" in oi) or "VHS_VideoCombine" in oi
        add("Video save node", has_save,
            "present" if has_save else "MISSING - update ComfyUI or install ComfyUI-VideoHelperSuite")
    data = {"ok": all(c["ok"] for c in checks), "reachable": reachable, "checks": checks,
            "version": APP_VERSION, "engine": CFG.get("engine"), "device": CFG.get("device"),
            "comfy_url": CFG.get("comfy_url")}
    _DIAG_CACHE.update({"at": now, "data": data})
    return data

def resolve_workflow(job, oi):
    """Build the ComfyUI workflow verified against THIS ComfyUI's /object_info.

    Raises ComfyError with an exact, actionable message when a node or model
    file is missing — the final build never falls back to a fake demo result.
    """
    preset = CFG.get("model_preset", "balanced")
    w, h = dims_for(job["orientation"], preset)
    # Wan2.2 Turbo is distilled: 4 steps, CFG 1, Euler/simple (per Turbo GGUF repo guidance).
    # Wan2.1 presets use the model-card recipe: shift 8, CFG 6, UniPC/simple, requested steps.
    if preset == "turbo5b":
        shift, cfg, steps, sampler, scheduler = 5.0, 1.0, 4, "euler", "simple"
    else:
        shift, cfg, steps, sampler, scheduler = 8.0, 6.0, int(job.get("steps") or 24), "uni_pc", "simple"
    files = [Path(f["relpath"]).name for f in PRESETS.get(preset, PRESETS["balanced"])]
    unet = next((v for v in files if v.endswith(".gguf") and "umt5" not in v), files[0])
    clip = next((v for v in files if "umt5" in v), "")
    vae = next((v for v in files if v.endswith(".safetensors")), "wan2.2_vae.safetensors")

    unet_opts = _enum_options(oi, "UnetLoaderGGUF", "unet_name")
    if not unet_opts:
        raise ComfyError("ComfyUI-GGUF is not installed (UnetLoaderGGUF node missing). Clone city96/ComfyUI-GGUF into ComfyUI/custom_nodes, then restart ComfyUI.")
    if unet not in unet_opts:
        raise ComfyError(f"ComfyUI cannot see {unet}. Put it in ComfyUI/models/diffusion_models/ and restart ComfyUI. Visible UNET files: {unet_opts[:6]}")
    clip_opts = _enum_options(oi, "CLIPLoaderGGUF", "clip_name")
    if not clip_opts:
        raise ComfyError("CLIPLoaderGGUF node missing — ComfyUI-GGUF is not installed. Clone city96/ComfyUI-GGUF into ComfyUI/custom_nodes and restart ComfyUI.")
    if clip not in clip_opts:
        raise ComfyError(f"ComfyUI cannot see text encoder {clip}. Put it in ComfyUI/models/text_encoders/ and restart ComfyUI. Visible: {clip_opts[:6]}")
    type_opts = _enum_options(oi, "CLIPLoaderGGUF", "type")
    clip_type = CFG.get("comfy_clip_type", "wan")
    if type_opts and clip_type not in type_opts:
        wan_opts = [o for o in type_opts if "wan" in str(o).lower()]
        if wan_opts:
            clip_type = wan_opts[0]
        else:
            raise ComfyError(f"CLIPLoaderGGUF type '{clip_type}' is not available. Valid types: {type_opts}")
    vae_opts = _enum_options(oi, "VAELoader", "vae_name")
    if vae not in vae_opts:
        raise ComfyError(f"ComfyUI cannot see VAE {vae}. Put it in ComfyUI/models/vae/ and restart ComfyUI. Visible: {vae_opts[:6]}")
    if "EmptyHunyuanLatentVideo" not in oi:
        raise ComfyError("EmptyHunyuanLatentVideo node missing — this ComfyUI is too old for Wan video. Update ComfyUI (git pull in the ComfyUI folder) and restart it.")
    sampler_opts = _enum_options(oi, "KSampler", "sampler_name")
    if sampler_opts and sampler not in sampler_opts:
        sampler = "euler" if "euler" in sampler_opts else sampler_opts[0]
    sched_opts = _enum_options(oi, "KSampler", "scheduler")
    if sched_opts and scheduler not in sched_opts:
        scheduler = "simple" if "simple" in sched_opts else sched_opts[0]

    wf = {
        "1":  {"class_type": "UnetLoaderGGUF", "inputs": {"unet_name": unet}},
        "2":  {"class_type": "CLIPLoaderGGUF", "inputs": {"clip_name": clip, "type": clip_type}},
        "3":  {"class_type": "VAELoader", "inputs": {"vae_name": vae}},
        "5":  {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 0], "text": job.get("prompt", "")}},
        "6":  {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 0], "text": job.get("negative_prompt", "")}},
        "7":  {"class_type": "EmptyHunyuanLatentVideo", "inputs": {"width": w, "height": h, "length": frames_for(job.get("duration") or 5, preset), "batch_size": 1}},
        "9":  {"class_type": "VAEDecode", "inputs": {"samples": ["8", 0], "vae": ["3", 0]}},
    }
    if "ModelSamplingSD3" in oi:
        wf["4"] = {"class_type": "ModelSamplingSD3", "inputs": {"model": ["1", 0], "shift": shift}}
        model_link = ["4", 0]
    else:
        model_link = ["1", 0]
    wf["8"] = {"class_type": "KSampler", "inputs": {"model": model_link, "positive": ["5", 0], "negative": ["6", 0],
             "latent_image": ["7", 0], "seed": int(job.get("seed") or 0), "steps": steps,
             "cfg": cfg, "sampler_name": sampler, "scheduler": scheduler, "denoise": 1.0}}
    if "SaveVideo" in oi and "CreateVideo" in oi:
        wf["10"] = {"class_type": "CreateVideo", "inputs": {"images": ["9", 0], "fps": FPS, "bit_depth": 8}}
        wf["11"] = {"class_type": "SaveVideo", "inputs": {"video": ["10", 0], "filename_prefix": f"vidtipid_{job['id'][:8]}", "format": "mp4", "codec": "h264"}}
    elif "VHS_VideoCombine" in oi:
        wf["10"] = {"class_type": "VHS_VideoCombine", "inputs": {"images": ["9", 0], "frame_rate": FPS, "loop_count": 0,
                    "filename_prefix": f"vidtipid_{job['id'][:8]}", "format": "video/h264-mp4", "save_output": True}}
    else:
        raise ComfyError("No video save node in ComfyUI. Update ComfyUI to a recent version (needs SaveVideo + CreateVideo), or install ComfyUI-VideoHelperSuite — then restart ComfyUI.")
    return wf

def run_comfy_job(job):
    t0 = time.time()
    job.update({"status": "running", "stage": "loading", "progress": 6,
                "message": "contacting ComfyUI on this server…"})
    try:
        oi = comfy_request("/object_info", timeout=15)
    except Exception as e:
        hint = f" Start ComfyUI with: {CFG.get('comfy_launch', 'python main.py --cpu --lowvram')}" if str(CFG.get("device", "")).lower() == "cpu" else ""
        job.update({"status": "error", "error": f"ComfyUI unreachable at {CFG['comfy_url']}: {e}.{hint}", "stage": "loading"})
        return
    try:
        workflow = resolve_workflow(job, oi)
    except ComfyError as e:
        job.update({"status": "error", "error": str(e), "stage": "loading"})
        return
    try:
        resp = comfy_request("/prompt", {"prompt": workflow, "client_id": "vidtipid-" + job["id"][:8]})
        pid = resp["prompt_id"]
    except ComfyError as e:
        job.update({"status": "error", "error": f"ComfyUI rejected the workflow: {e}", "stage": "loading"})
        return
    except Exception as e:
        job.update({"status": "error", "error": f"could not queue job in ComfyUI: {e}", "stage": "loading"})
        return
    while True:
        if time.time() - t0 > 6 * 3600:
            job.update({"status": "error", "error": "Timed out after 6 hours waiting for ComfyUI. Check the ComfyUI console — on CPU-only machines a render can be extremely slow or run out of memory.", "stage": "diffusing"})
            return
        time.sleep(1.0)
        elapsed = time.time() - t0
        job.update({"progress": min(92.0, 10 + elapsed * 1.6), "stage": "diffusing",
                    "message": "ComfyUI is rendering frames with your model… (progress estimated until done)"})
        try:
            hist = comfy_request(f"/history/{pid}", timeout=5)
        except Exception:
            continue
        if pid not in hist:
            continue
        entry = hist[pid]
        if entry.get("status", {}).get("status_str") == "error":
            texts = []
            for m in entry.get("status", {}).get("messages", []) or []:
                try:
                    mtype, mdata = m[0], m[1]
                    if mtype in ("error", "execution_error"):
                        texts.append(str((mdata or {}).get("exception_message") or mdata)[:300])
                except Exception:
                    continue
            detail = " | ".join(t for t in texts if t) or "check the ComfyUI console"
            job.update({"status": "error", "error": f"ComfyUI execution error: {detail}", "stage": "diffusing"})
            return
        outputs = entry.get("outputs", {})
        video_ref = None
        for key in ("videos", "gifs"):
            for node_out in outputs.values():
                for v in node_out.get(key, []) or []:
                    video_ref = v; break
                if video_ref: break
            if video_ref: break
        if video_ref:
            fname = f"vidtipid_{job['id'][:8]}.mp4"
            q = (f"?filename={quote(video_ref['filename'])}&subfolder={quote(video_ref.get('subfolder',''))}"
                 f"&type={quote(video_ref.get('type', 'output'))}")
            job.update({"stage": "exporting", "progress": 96, "message": "copying finished video to VidTipid gallery…"})
            try:
                with urllib.request.urlopen(CFG["comfy_url"].rstrip("/") + "/view" + q, timeout=300) as r:
                    data = r.read()
                (OUTPUTS_DIR / fname).write_bytes(data)
            except Exception as e:
                job.update({"status": "error", "error": f"could not fetch video from ComfyUI: {e}", "stage": "exporting"})
                return
            finish_job_file(job, fname)
            return

COLAB_DIMS = {"landscape": (832, 480), "portrait": (480, 832), "square": (640, 640)}

def _find_url(obj):
    if isinstance(obj, str):
        return obj if obj.startswith(("http://", "https://")) else None
    if isinstance(obj, dict):
        for k in ("video_url", "url", "output_url", "result_url", "file_url", "download_url", "output", "result", "file", "path"):
            v = obj.get(k)
            if isinstance(v, str) and v.startswith(("http://", "https://")):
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
        for k in ("video_b64", "video_base64", "base64", "b64", "data"):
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
    payload = {"prompt": job.get("prompt", ""), "num_frames": frames, "width": w, "height": h}
    timeout = int(CFG.get("colab_timeout", 1800))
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
        url = _find_url(obj)
        if url:
            if url.startswith("/"):
                url = base + url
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
                job.update({"status": "error", "stage": "exporting",
                            "error": f"Colab response contained no video URL or base64 data: {str(obj)[:300]}"})
                return
    if not data:
        job.update({"status": "error", "stage": "exporting", "error": "Colab returned an empty video file."})
        return
    (OUTPUTS_DIR / fname).write_bytes(data)
    job["_width"], job["_height"] = w, h
    finish_job_file(job, fname)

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
            if CFG.get("engine") == "comfyui":
                run_comfy_job(job)
            elif CFG.get("engine") == "colab":
                run_colab_job(job)
            else:
                job.update({"status": "error", "stage": "loading",
                            "error": "VidTipid FINAL has no demo mode. Set \"engine\": \"comfyui\" (local ComfyUI) or \"colab\" (remote Colab API) in config.json, then restart VidTipid."})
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
        # users to see a removed demo mode after updating the server.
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
            return self.send_json({"ok": True, "engine": CFG.get("engine", "comfyui"),
                                   "version": APP_VERSION, "device": CFG.get("device", "gpu"),
                                   "colab_url": CFG.get("colab_url", ""),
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
                "engine": CFG.get("engine", "comfyui"),
                "version": APP_VERSION,
                "device": CFG.get("device", "gpu"),
                "ram_total_bytes": total_ram_bytes(),
                "ram_ok": total_ram_bytes() >= min_ram_bytes(),
                "ram_min_bytes": min_ram_bytes(),
                "comfy_launch": CFG.get("comfy_launch", ""),
                "colab_url": CFG.get("colab_url", ""),
                "colab_reachable": bool(diagnose().get("reachable")) if CFG.get("engine") == "colab" else False,
                "comfy_url": CFG.get("comfy_url"), "comfy_reachable": comfy_reachable() if CFG.get("engine") == "comfyui" else False,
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
                 "width","height","seed","filename","video_url","expires_at","size_bytes")})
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
            job_id = str(uuid.uuid4())
            job = {"id": job_id, "status": "queued", "stage": "queued", "progress": 0,
                   "prompt": prompt[:600], "negative_prompt": (data.get("negative_prompt") or "")[:400],
                   "orientation": orient, "duration": duration, "steps": steps, "seed": seed,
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
    print(f"  VIDTIPID v{APP_VERSION} FINAL cabinet starting — RTBRT Studios (no demo mode)", flush=True)
    if CFG.get("engine") != "comfyui":
        print("  WARNING: engine is not 'comfyui' — generation is DISABLED in the final build.", flush=True)
        print("  WARNING: set \"engine\": \"comfyui\" in config.json and restart.", flush=True)
    print(f"  engine={CFG.get('engine')}  device={CFG.get('device')}  preset={CFG.get('model_preset')}  "
          f"retention={CFG.get('retention_days')}d  port={CFG['port']}", flush=True)
    _ram = total_ram_bytes()
    print(f"  RAM detected: {_ram/1024**3:.1f} GiB", flush=True)
    _minram = min_ram_bytes()
    if CFG.get("engine") == "colab":
        print(f"  Colab mode: generation runs remotely at {CFG.get('colab_url')} (local RAM/GPU not used)", flush=True)
    if 0 < _ram < _minram and CFG.get("engine") == "comfyui":
        print(f"  WARNING: RAM {_ram/1024**3:.1f} GiB is under the {_minram/1024**3:.0f} GiB minimum for preset {CFG.get('model_preset')}.", flush=True)
        print("  WARNING: generation will likely run out of memory. No T2V model fits in ~1 GiB RAM.", flush=True)
        print("  WARNING: use the 'lite' preset on 4 GiB+ machines, 'turbo5b' needs 8 GiB RAM or GPU.", flush=True)
    if str(CFG.get("device", "")).lower() == "cpu" and CFG.get("engine") == "comfyui":
        print(f"  CPU/RAM mode: start ComfyUI with: {CFG.get('comfy_launch')}", flush=True)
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
