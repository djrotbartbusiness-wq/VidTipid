#!/usr/bin/env python3
"""VidTipid model downloader — by RTBRT Studios.

Downloads a verified under-5GB Wan2.1 GGUF set (or LTX checkpoint) from
Hugging Face into ./models with live progress (GB done, %, speed, ETA),
resume support, and size verification. Run this ON YOUR SERVER.

Usage:
  python download_model.py --list
  python download_model.py --preset turbo5b      # 6.76 GB complete set (recommended)
  python download_model.py --preset balanced     # 4.84 GB complete set (lighter alt)
  python download_model.py --preset q8           # 4.85 GB complete set
  python download_model.py --preset ltx          # 4.46 GB checkpoint only (see warning)
  python download_model.py --preset balanced --dest ./models
"""
import argparse, json, os, sys, time, urllib.request, urllib.error
from pathlib import Path

HF = "https://huggingface.co"

# repo, path-on-repo, local relpath under models/, exact bytes (verified on HF)
PRESETS = {
    "balanced": [
        ("samuelchristlie/Wan2.1-T2V-1.3B-GGUF", "Wan2.1-T2V-1.3B-Q5_K_M.gguf",
         "diffusion_models/Wan2.1-T2V-1.3B-Q5_K_M.gguf", 1087410400),
        ("city96/umt5-xxl-encoder-gguf", "umt5-xxl-encoder-Q4_K_S.gguf",
         "text_encoders/umt5-xxl-encoder-Q4_K_S.gguf", 3497596768),
        ("Comfy-Org/Wan_2.1_ComfyUI_repackaged", "split_files/vae/wan_2.1_vae.safetensors",
         "vae/wan_2.1_vae.safetensors", 253815318),
    ],
    "q8": [
        ("samuelchristlie/Wan2.1-T2V-1.3B-GGUF", "Wan2.1-T2V-1.3B-Q8_0.gguf",
         "diffusion_models/Wan2.1-T2V-1.3B-Q8_0.gguf", 1535768800),
        ("city96/umt5-xxl-encoder-gguf", "umt5-xxl-encoder-Q3_K_M.gguf",
         "text_encoders/umt5-xxl-encoder-Q3_K_M.gguf", 3055097696),
        ("Comfy-Org/Wan_2.1_ComfyUI_repackaged", "split_files/vae/wan_2.1_vae.safetensors",
         "vae/wan_2.1_vae.safetensors", 253815318),
    ],
    "ltx": [
        ("Lightricks/LTX-Video", "ltxv-2b-0.9.8-distilled-fp8.safetensors",
         "diffusion_models/ltxv-2b-0.9.8-distilled-fp8.safetensors", 4461695684),
    ],
    # Smallest complete Wan2.1 set for low-RAM/CPU machines: transformer file 0.65 GB,
    # complete set 3.77 GB. Still needs ~4 GB+ RAM (no T2V model runs in 1 GB RAM).
    "lite": [
        ("samuelchristlie/Wan2.1-T2V-1.3B-GGUF", "Wan2.1-T2V-1.3B-Q3_K_S.gguf",
         "diffusion_models/Wan2.1-T2V-1.3B-Q3_K_S.gguf", 654903520),
        ("city96/umt5-xxl-encoder-gguf", "umt5-xxl-encoder-Q3_K_S.gguf",
         "text_encoders/umt5-xxl-encoder-Q3_K_S.gguf", 2858489696),
        ("Comfy-Org/Wan_2.1_ComfyUI_repackaged", "split_files/vae/wan_2.1_vae.safetensors",
         "vae/wan_2.1_vae.safetensors", 253815318),
    ],
    # Wan2.2 TI2V-5B Turbo (distilled, 4-step/CFG1) — complete set 6.76 GB, under 7 GB.
    "turbo5b": [
        ("hum-ma/Wan2.2-TI2V-5B-Turbo-GGUF", "Wan2_2-TI2V-5B-Turbo-Q3_K_S.gguf",
         "diffusion_models/Wan2_2-TI2V-5B-Turbo-Q3_K_S.gguf", 2299566816),
        ("city96/umt5-xxl-encoder-gguf", "umt5-xxl-encoder-Q3_K_M.gguf",
         "text_encoders/umt5-xxl-encoder-Q3_K_M.gguf", 3055097696),
        ("QuantStack/Wan2.2-TI2V-5B-GGUF", "VAE/Wan2.2_VAE.safetensors",
         "vae/wan2.2_vae.safetensors", 1409400960),
    ],
}
LICENSES = {
    "balanced": "Apache-2.0 (Wan2.1 base) — free commercial self-hosting, no revenue cap",
    "q8": "Apache-2.0 (Wan2.1 base) — free commercial self-hosting, no revenue cap",
    "ltx": "Lightricks Open Weights — free only under $10M annual revenue; checkpoint only, needs a separate text encoder (complete set ~11 GB, over your 5 GB rule)",
    "turbo5b": "Apache-2.0 (Wan2.2 TI2V-5B Turbo GGUF) — free commercial self-hosting; 720p-class, 4-step CFG1 distilled, text+image-to-video",
    "lite": "Apache-2.0 (Wan2.1 base) — smallest complete set (3.77 GB); transformer file 0.65 GB; for low-RAM CPU machines (needs ~4 GB+ RAM)",
}

def human(n):
    return f"{n/1e9:.2f} GB" if n >= 1e9 else f"{n/1e6:.1f} MB"

def bar(done, total, width=34):
    frac = 0.0 if total <= 0 else min(1.0, done / total)
    filled = int(frac * width)
    return "[" + "#" * filled + "-" * (width - filled) + "]", frac

def download_file(url, dest: Path, expected: int):
    dest.parent.mkdir(parents=True, exist_ok=True)
    have = dest.stat().st_size if dest.exists() else 0
    if have == expected:
        print(f"  OK already complete: {dest.name} ({human(expected)})")
        return True
    if have > expected:
        print(f"  WARNING {dest.name} is larger than expected ({human(have)} vs {human(expected)}); re-downloading")
        dest.unlink(); have = 0
    part = dest.with_suffix(dest.suffix + ".part")
    if part.exists() and have == 0:
        have = part.stat().st_size
        if have >= expected:
            part.unlink(); have = 0
    headers = {"User-Agent": "VidTipid-Downloader/1.0 (RTBRT Studios)"}
    if have: headers["Range"] = f"bytes={have}-"
    print(f"  {dest.name}: {human(have)} / {human(expected)} ({'resuming' if have else 'starting'})")
    t0 = time.time(); start_have = have
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            if have and r.status != 206:
                have = 0  # server ignored Range; restart cleanly
            mode = "ab" if have else "wb"
            with open(part, mode) as f:
                while True:
                    chunk = r.read(1024 * 512)
                    if not chunk: break
                    f.write(chunk); have += len(chunk)
                    elapsed = max(time.time() - t0, 0.01)
                    speed = (have - start_have) / elapsed
                    b, frac = bar(have, expected)
                    eta = (expected - have) / speed if speed > 0 else 0
                    sys.stdout.write(f"\r  {b} {frac*100:5.1f}%  {human(have)}/{human(expected)}  "
                                     f"{speed/1e6:.1f} MB/s  ETA {int(eta//60)}m{int(eta%60):02d}s   ")
                    sys.stdout.flush()
    except urllib.error.URLError as e:
        print(f"\n  ERROR downloading {dest.name}: {e}\n  Re-run the same command to resume.")
        return False
    print()
    got = part.stat().st_size
    if got != expected:
        print(f"  WARNING size mismatch for {dest.name}: got {human(got)}, expected {human(expected)}")
        return False
    part.replace(dest)
    print(f"  DONE {dest.name} ({human(expected)}) verified ✓")
    return True

def main():
    ap = argparse.ArgumentParser(description="VidTipid model downloader (RTBRT Studios)")
    ap.add_argument("--preset", choices=["balanced", "q8", "ltx", "turbo5b", "lite"], default="turbo5b")
    ap.add_argument("--dest", default=str(Path(__file__).resolve().parent / "models"))
    ap.add_argument("--list", action="store_true", help="list presets/sizes and exit")
    args = ap.parse_args()
    dest_root = Path(args.dest)

    if args.list:
        print("VidTipid model presets (sizes verified from Hugging Face):")
        for name, files in PRESETS.items():
            total = sum(f[3] for f in files)
            print(f"  {name:9s} total {human(total)}  ({total/2**30:.2f} GiB)  — {LICENSES[name]}")
            for repo, rp, local, size in files:
                print(f"      {human(size):>10s}  {repo}/{rp}  ->  models/{local}")
        print("\nNote: 'ltx' total is the checkpoint only; its complete runnable set needs a separate")
        print("text encoder and exceeds 5 GB. 'balanced'/'q8' are COMPLETE sets under 5 GB;")
        print("'turbo5b' is a COMPLETE Wan2.2-5B Turbo set under 7 GB (6.76 GB).")
        return 0

    files = PRESETS[args.preset]
    total = sum(f[3] for f in files)
    print("=" * 68)
    print(f"  VIDTIPID MODEL DOWNLOAD — preset '{args.preset}'")
    print(f"  Total to download: {human(total)} ({total/2**30:.2f} GiB)")
    print(f"  License: {LICENSES[args.preset]}")
    print(f"  Destination: {dest_root}")
    if args.preset == "ltx":
        print("  WARNING: LTX checkpoint alone is 4.46 GB; the complete set with its text encoder")
        print("           is ~11 GB. You will still need the encoder before it can generate.")
    print("=" * 68)
    ok_all = True
    for repo, rp, local, size in files:
        url = f"{HF}/{repo}/resolve/main/{rp}"
        print(f"\n[{repo}] {rp}")
        ok_all = download_file(url, dest_root / local, size) and ok_all
    print("\n" + "=" * 68)
    if ok_all:
        manifest = {"preset": args.preset, "total_bytes": total,
                    "files": [{"repo": r, "path": p, "local": l, "bytes": s} for r, p, l, s in files]}
        (dest_root / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        print(f"  DOWNLOAD COMPLETE ✓  {human(total)} in {dest_root}")
        print("  Next: point ComfyUI (with ComfyUI-GGUF) at these folders, set config.json engine=comfyui,")
        print("        then run: python server.py")
    else:
        print("  DOWNLOAD INCOMPLETE — re-run the same command; completed parts resume automatically.")
    print("=" * 68)
    return 0 if ok_all else 1

if __name__ == "__main__":
    sys.exit(main())
