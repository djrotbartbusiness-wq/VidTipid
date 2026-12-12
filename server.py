#!/usr/bin/env python3
"""VidTipid server — by RTBRT Studios.

Zero-dependency (Python 3.10+ stdlib only) web server for the VidTipid arcade
AI video cabinet. Serves the site, runs generation jobs (demo engine or a real
ComfyUI backend on the same server), stores videos, and AUTO-DELETES every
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
        "engine": "demo",                      # "demo" | "comfyui"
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

def dims_for(orientation, preset=None):
    preset = preset or CFG.get("model_preset", "balanced")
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
def frames_for(duration):
    n = int(duration * FPS) + 1
    return ((n - 1) // 4) * 4 + 1  # 4n+1 frames

def run_demo_job(job):
    steps = int(job.get("steps") or 24)
    duration = int(job.get("duration") or 5)
    total = 3.0 + steps * 0.22 + duration * 0.8
    t0 = time.time()
    while True:
        p = min(100.0, (time.time() - t0) / total * 100)
        stage = "queued" if p < 8 else "loading" if p < 20 else "diffusing" if p < 82 else "decoding" if p < 94 else "exporting"
        job.update({"status": "running", "progress": p, "stage": stage,
                    "message": f"demo engine rendering… {stage}"})
        if p >= 100: break
        time.sleep(0.15)
    # If ffmpeg exists, render an honest procedural sample file; else frontend canvas preview.
    w, h = dims_for(job["orientation"])
    fname = f"vidtipid_{job['id'][:8]}.mp4"
    made = False
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg:
        prompt = re.sub(r"[^A-Za-z0-9 ]+", " ", (job.get("prompt") or ""))[:64].strip()
        text = prompt.replace("'", "").replace(":", " ")
        try:
            cmd = [ffmpeg, "-y", "-f", "lavfi",
                   "-i", f"color=c=0x2a0066:s={w}x{h}:r={FPS}:d={duration}",
                   "-vf", f"drawtext=text='{text}':fontcolor=white:fontsize=28:x=(w-text_w)/2:y=(h-text_h)-40:box=1:boxcolor=black@0.6",
                   "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
                   "-movflags", "+faststart", str(OUTPUTS_DIR / fname)]
            subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)
            made = (OUTPUTS_DIR / fname).exists()
        except Exception as e:
            log_line(f"demo ffmpeg sample failed ({e}); falling back to canvas preview")
    if made:
        finish_job_file(job, fname, demo=True)
    else:
        job.update({"status": "done", "progress": 100, "stage": "done", "demo": True,
                    "width": w, "height": h, "message": "demo complete (install a model for real AI video)"})

def finish_job_file(job, fname, demo=False):
    w, h = dims_for(job["orientation"])
    p = OUTPUTS_DIR / fname
    created = time.time()
    meta = {"prompt": job.get("prompt", ""), "negative_prompt": job.get("negative_prompt", ""),
            "orientation": job["orientation"], "width": w, "height": h,
            "duration": job.get("duration"), "steps": job.get("steps"),
            "seed": job.get("seed"), "created_at": created, "demo": demo}
    try:
        p.with_suffix(".json").write_text(json.dumps(meta), encoding="utf-8")
    except OSError:
        pass
    job.update({"status": "done", "progress": 100, "stage": "done", "demo": demo,
                "filename": fname, "video_url": "/outputs/" + quote(fname),
                "width": w, "height": h, "expires_at": created + RETENTION_SEC,
                "size_bytes": p.stat().st_size if p.exists() else 0,
                "message": "done"})

def comfy_request(path, data=None, timeout=30):
    url = CFG["comfy_url"].rstrip("/") + path
    body = json.dumps(data).encode() if data is not None else None
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))

def comfy_reachable(timeout=2.5):
    try:
        comfy_request("/system_stats", timeout=timeout); return True
    except Exception:
        return False

def build_wan_workflow(job):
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
    return {
        "1":  {"class_type": "UnetLoaderGGUF", "inputs": {"unet_name": unet}},
        "2":  {"class_type": "CLIPLoaderGGUF", "inputs": {"clip_name": clip, "type": CFG.get("comfy_clip_type", "wan")}},
        "3":  {"class_type": "VAELoader", "inputs": {"vae_name": vae}},
        "4":  {"class_type": "ModelSamplingSD3", "inputs": {"model": ["1", 0], "shift": shift}},
        "5":  {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 0], "text": job.get("prompt", "")}},
        "6":  {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 0], "text": job.get("negative_prompt", "")}},
        "7":  {"class_type": "EmptyHunyuanLatentVideo", "inputs": {"width": w, "height": h, "length": frames_for(job.get("duration") or 5), "batch_size": 1}},
        "8":  {"class_type": "KSampler", "inputs": {"model": ["4", 0], "positive": ["5", 0], "negative": ["6", 0],
                 "latent_image": ["7", 0], "seed": int(job.get("seed") or 0), "steps": steps,
                 "cfg": cfg, "sampler_name": sampler, "scheduler": scheduler, "denoise": 1.0}},
        "9":  {"class_type": "VAEDecode", "inputs": {"samples": ["8", 0], "vae": ["3", 0]}},
        "10": {"class_type": "CreateVideo", "inputs": {"images": ["9", 0], "fps": FPS, "bit_depth": 8}},
        "11": {"class_type": "SaveVideo", "inputs": {"video": ["10", 0], "filename_prefix": f"vidtipid_{job['id'][:8]}", "format": "mp4", "codec": "h264"}},
    }

def run_comfy_job(job):
    t0 = time.time()
    job.update({"status": "running", "stage": "loading", "progress": 6,
                "message": "sending job to ComfyUI on this server…"})
    try:
        resp = comfy_request("/prompt", {"prompt": build_wan_workflow(job), "client_id": "vidtipid-" + job["id"][:8]})
        pid = resp["prompt_id"]
    except Exception as e:
        hint = f" Start ComfyUI with: {CFG.get('comfy_launch', 'python main.py --cpu --lowvram')}" if str(CFG.get("device", "")).lower() == "cpu" else ""
        job.update({"status": "error", "error": f"ComfyUI unreachable at {CFG['comfy_url']}: {e}.{hint}", "stage": "loading"})
        return
    while True:
        time.sleep(1.0)
        elapsed = time.time() - t0
        job.update({"progress": min(92.0, 10 + elapsed * 1.6), "stage": "diffusing",
                    "message": "ComfyUI is rendering frames… (progress estimated until done)"})
        try:
            hist = comfy_request(f"/history/{pid}", timeout=5)
        except Exception:
            continue
        if pid not in hist:
            continue
        entry = hist[pid]
        if entry.get("status", {}).get("status_str") == "error":
            job.update({"status": "error", "error": "ComfyUI reported a node error. Check the ComfyUI console.", "stage": "diffusing"})
            return
        outputs = entry.get("outputs", {})
        video_ref = None
        for node_out in outputs.values():
            for v in node_out.get("videos", []) or []:
                video_ref = v; break
            if video_ref: break
        if video_ref:
            fname = f"vidtipid_{job['id'][:8]}.mp4"
            q = f"?filename={quote(video_ref['filename'])}&subfolder={quote(video_ref.get('subfolder',''))}&type=output"
            job.update({"stage": "exporting", "progress": 96, "message": "copying finished video to VidTipid gallery…"})
            try:
                with urllib.request.urlopen(CFG["comfy_url"].rstrip("/") + "/view" + q, timeout=120) as r:
                    data = r.read()
                (OUTPUTS_DIR / fname).write_bytes(data)
            except Exception as e:
                job.update({"status": "error", "error": f"could not fetch video from ComfyUI: {e}", "stage": "exporting"})
                return
            finish_job_file(job, fname, demo=False)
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
            if CFG.get("engine") == "comfyui":
                run_comfy_job(job)
            else:
                run_demo_job(job)
        except Exception as e:
            job.update({"status": "error", "error": str(e)})
        log_line(f"job {job_id[:8]} finished: status={job.get('status')}")

# ---------------------------------------------------------------- HTTP layer
MIME = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
        ".js": "text/javascript; charset=utf-8", ".svg": "image/svg+xml",
        ".png": "image/png", ".jpg": "image/jpeg", ".ico": "image/x-icon",
        ".json": "application/json", ".mp4": "video/mp4", ".log": "text/plain; charset=utf-8"}

class Handler(BaseHTTPRequestHandler):
    server_version = "VidTipid/1.0 (RTBRT Studios)"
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
            return self.send_json({"ok": True, "engine": CFG.get("engine", "demo"),
                                   "app": "VidTipid", "developer": "RTBRT Studios"})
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
                "engine": CFG.get("engine", "demo"),
                "device": CFG.get("device", "gpu"),
                "ram_total_bytes": total_ram_bytes(),
                "ram_ok": total_ram_bytes() >= MIN_RAM_OK,
                "comfy_launch": CFG.get("comfy_launch", ""),
                "comfy_url": CFG.get("comfy_url"), "comfy_reachable": comfy_reachable() if CFG.get("engine") == "comfyui" else False,
                "model_preset": CFG.get("model_preset", "balanced"),
                "model_expected_bytes": sum(f["size_bytes"] for f in files),
                "model_present_bytes": sum(f["present_bytes"] for f in files),
                "model_files": files,
                "outputs_count": len(items), "outputs_bytes": sum(i["size_bytes"] for i in items),
                "retention_days": CFG.get("retention_days", 7),
                "disk_total": du.total if du else 0, "disk_free": du.free if du else 0,
                "last_cleanup_at": LAST_CLEANUP["at"], "cleanup_log": list(LOG_LINES)[-20:],
            })
        m = re.match(r"^/api/status/([A-Za-z0-9\-]+)$", path)
        if m:
            with JOBS_LOCK:
                job = JOBS.get(m.group(1))
            if not job: return self.send_json({"error": "job not found"}, 404)
            return self.send_json({k: job.get(k) for k in
                ("id","status","progress","stage","message","error","prompt","orientation",
                 "width","height","seed","filename","video_url","expires_at","size_bytes","demo")})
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
            return self.send_json({"job_id": job_id, "demo": CFG.get("engine") != "comfyui"})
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
    print("  VIDTIPID cabinet starting — RTBRT Studios", flush=True)
    print(f"  engine={CFG.get('engine')}  device={CFG.get('device')}  preset={CFG.get('model_preset')}  "
          f"retention={CFG.get('retention_days')}d  port={CFG['port']}", flush=True)
    _ram = total_ram_bytes()
    print(f"  RAM detected: {_ram/1024**3:.1f} GiB", flush=True)
    if 0 < _ram < MIN_RAM_OK:
        print("  WARNING: under 8 GiB RAM — the 6.76 GB Turbo model set cannot load reliably.", flush=True)
        print("  WARNING: CPU/RAM generation needs 8 GiB minimum (16 GiB recommended).", flush=True)
        print("  WARNING: with ~1 GiB RAM generation will NOT work; upgrade RAM or use demo mode.", flush=True)
    if str(CFG.get("device", "")).lower() == "cpu":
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
