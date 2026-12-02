#!/usr/bin/env python3
"""S1E1 'The Bite' production runner — runs INSIDE the codespace.

Uses MUSE2API_KEY from the environment (never printed, never written to disk).
Flow: keyframe image -> 6 video clips chained by last-frame reference ->
results.json written after every milestone.
"""
import json
import os
import sys
import time
import urllib.request
import urllib.error

BASE = "http://localhost:18610"
KEY = os.environ.get("MUSE2API_KEY", "")
HERE = os.path.dirname(os.path.abspath(__file__))
RESULTS = os.path.join(HERE, "results.json")

results = {"status": "starting", "keyframe": None, "clips": [], "errors": []}


def save():
    with open(RESULTS, "w") as f:
        json.dump(results, f, indent=1)


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def call(method, path, body=None, timeout=120):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    req.add_header("Authorization", "Bearer " + KEY)
    if data:
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode())


def find_media_url(obj):
    """Recursively find the first /v1/media/ URL string in a response."""
    if isinstance(obj, str):
        if "/v1/media/" in obj:
            return obj
        return None
    if isinstance(obj, dict):
        for v in obj.values():
            r = find_media_url(v)
            if r:
                return r
    if isinstance(obj, list):
        for v in obj:
            r = find_media_url(v)
            if r:
                return r
    return None


def filename_from_url(url):
    return url.split("/v1/media/")[-1].split("?")[0]


def gen_keyframe(prompt):
    task = call("POST", "/v1/images/tasks",
                {"prompt": prompt, "aspect_ratio": "9:16", "response_format": "url"})
    tid = task.get("id") or task.get("task_id")
    log(f"keyframe task {tid}")
    deadline = time.time() + 900
    while time.time() < deadline:
        time.sleep(15)
        out = call("GET", f"/v1/images/tasks/{tid}")
        st = out.get("status")
        if st == "completed":
            url = find_media_url(out)
            log(f"keyframe done: {url}")
            return url
        if st in ("failed", "error"):
            raise RuntimeError(f"keyframe failed: {out.get('error')}")
    raise RuntimeError("keyframe timeout")


def gen_video(n, prompt, ref_url):
    body = {"prompt": prompt, "aspect_ratio": "9:16"}
    if ref_url:
        body["image"] = ref_url
    task = call("POST", "/v1/videos", body)
    tid = task.get("id") or task.get("task_id")
    log(f"clip {n} task {tid}")
    deadline = time.time() + 1500
    while time.time() < deadline:
        time.sleep(20)
        out = call("GET", f"/v1/videos/{tid}")
        st = out.get("status")
        if st == "completed":
            res = out.get("result") or {}
            fname = res.get("filename") or filename_from_url(out.get("url", ""))
            log(f"clip {n} done: {fname}")
            return fname
        if st in ("failed", "error"):
            raise RuntimeError(f"clip {n} failed: {out.get('error')}")
    raise RuntimeError(f"clip {n} timeout")


def last_frame(fname):
    out = call("POST", "/v1/frame", {"file": fname, "at": "end"})
    fn = out.get("filename")
    log(f"frame from {fname}: {fn}")
    return f"{BASE}/v1/media/{fn}"


def main():
    if not KEY:
        log("FATAL: MUSE2API_KEY not in env")
        results["status"] = "fatal_no_key"
        save()
        sys.exit(1)
    with open(os.path.join(HERE, "prompts.json")) as f:
        spec = json.load(f)
    style = spec["style_block"]
    neg = spec["negative"]

    results["status"] = "keyframe"
    save()
    ref_url = None
    try:
        kf = gen_keyframe(style + " " + spec["keyframe_prompt"] + " " + neg)
        results["keyframe"] = kf
        ref_url = kf if kf.startswith("http") else BASE + kf
        if ref_url.startswith(BASE + "http"):
            ref_url = kf
    except Exception as e:  # keyframe is a bonus anchor; text lock still works
        log(f"keyframe error (continuing without): {e}")
        results["errors"].append(f"keyframe: {e}")
    results["status"] = "videos"
    save()

    for clip in spec["clips"]:
        n = clip["n"]
        full_prompt = f"{style} {clip['prompt']} {clip['audio']} {neg}"
        entry = {"n": n, "file": None, "attempts": 0}
        last_err = None
        for attempt in (1, 2):
            entry["attempts"] = attempt
            try:
                fname = gen_video(n, full_prompt, ref_url)
                entry["file"] = fname
                last_err = None
                break
            except Exception as e:
                last_err = str(e)
                log(f"clip {n} attempt {attempt} error: {e}")
                time.sleep(30)
        if last_err:
            entry["error"] = last_err
            results["errors"].append(f"clip {n}: {last_err}")
        results["clips"] = [c for c in results["clips"] if c["n"] != n] + [entry]
        results["clips"].sort(key=lambda c: c["n"])
        save()
        if entry.get("file"):
            try:
                ref_url = last_frame(entry["file"])
            except Exception as e:
                log(f"frame extract error (next clip without ref): {e}")
                ref_url = None

    done = sum(1 for c in results["clips"] if c.get("file"))
    results["status"] = "all_done" if done == 6 else f"partial_{done}_of_6"
    save()
    log(f"FINISHED status={results['status']}")


if __name__ == "__main__":
    main()
