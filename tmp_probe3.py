import json, urllib.request, urllib.error
BASE = "https://sad-hounds-tie.loca.lt"
def get(path, limit=1200):
    req = urllib.request.Request(BASE + path, headers={"Bypass-Tunnel-Reminder": "true"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            body = r.read()
            print(path, "->", r.status, r.headers.get("Content-Type"), "| bytes:", len(body))
            return body
    except urllib.error.HTTPError as e:
        print(path, "-> HTTP", e.code, "|", e.read()[:200])
        return b""
    except Exception as e:
        print(path, "-> ERR", e)
        return b""

body = get("/openapi.json")
if body:
    try:
        spec = json.loads(body.decode("utf-8", "replace"))
        print("OPENAPI PATHS:", list((spec.get("paths") or {}).keys()))
    except Exception as e:
        print("openapi parse:", e)
oi_body = get("/object_info", limit=0)
if oi_body:
    try:
        oi = json.loads(oi_body.decode("utf-8", "replace"))
        keys = [k for k in oi.keys() if "wan" in k.lower() or "gguf" in k.lower() or "unetloader" in k.lower()]
        print("OBJECT_INFO total nodes:", len(oi), "| relevant:", keys[:40])
        for k in keys[:14]:
            req_inputs = oi[k].get("input", {}).get("required", {})
            opt_inputs = oi[k].get("input", {}).get("optional", {})
            print(f"\nNODE {k}\n  required: {list(req_inputs.keys())}\n  optional: {list(opt_inputs.keys())}")
            for inp, spec_i in list(req_inputs.items())[:12]:
                opts = spec_i[0] if spec_i else None
                if isinstance(opts, list):
                    print(f"    {inp}: enum[{len(opts)}] {opts[:4]}")
    except Exception as e:
        print("object_info parse:", e)
