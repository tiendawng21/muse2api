#!/usr/bin/env python3
"""One-off test: does the bridge honor duration=10? Text-to-video, 9:16."""
import json, os, subprocess, sys, time, urllib.request

BASE = "http://localhost:18610"
KEY = os.environ.get("MUSE2API_KEY", "")
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "test10_result.json")


def call(method, path, body=None, timeout=120):
    req = urllib.request.Request(BASE + path, method=method)
    req.add_header("Authorization", "Bearer " + KEY)
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, data=data, timeout=timeout) as r:
        return json.loads(r.read().decode())


def save(res):
    with open(OUT, "w") as f:
        json.dump(res, f, indent=1)
    repo = os.path.dirname(HERE)
    for args in (["git", "-C", repo, "add", "s1e1/test10_result.json"],
                 ["git", "-C", repo, "-c", "user.email=room@local", "-c",
                  "user.name=production-room", "commit", "-m", "test10 result",
                  "--only", "s1e1/test10_result.json"],
                 ["git", "-C", repo, "push", "origin", "HEAD:s1e1-production"]):
        try:
            subprocess.run(args, capture_output=True, timeout=60)
        except Exception:
            pass


def main():
    res = {"started": time.strftime("%H:%M:%S")}
    save(res)
    r = call("POST", "/v1/videos", {
        "prompt": "Photorealistic wildlife cinematic, warm golden savanna light, "
                  "smooth slow camera, no text, no watermark. A small grey baby "
                  "elephant with big floppy ears walks slowly across the savanna "
                  "toward a big acacia tree, ears flapping gently.",
        "duration": 10,
        "aspect_ratio": "9:16",
    }, timeout=180)
    tid = r.get("id") or r.get("task_id") or ""
    res["task_id"] = tid
    res["submit_response"] = r
    save(res)
    deadline = time.time() + 900
    while time.time() < deadline:
        time.sleep(15)
        s = call("GET", "/v1/videos/" + tid, timeout=60)
        res["last_status"] = s
        st = str(s.get("status", "")).lower()
        if st in ("succeeded", "success", "completed", "done", "finished"):
            res["final"] = s
            break
        if st in ("failed", "error", "cancelled"):
            res["final"] = s
            break
        save(res)
    save(res)
    print("TEST10 DONE", json.dumps(res.get("final", res.get("last_status"))))


if __name__ == "__main__":
    main()
