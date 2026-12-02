#!/usr/bin/env python3
"""S1E2 "The Coldest Night" production runner (workflow v2) — runs INSIDE the codespace.

Uses MUSE2API_KEY from the environment (never printed, never written to disk).
Flow: keyframe image -> 6 video clips chained by last-frame reference ->
results.json written after every milestone.
"""
import base64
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
    push_results()


def push_results():
    """Push results.json onto the s1e1-production branch via a temp
    worktree based on the REMOTE branch tip (the codespace checkout sits
    on main, which is behind the branch, so a plain push is rejected as
    non-fast-forward). Best effort only."""
    import shutil
    import subprocess
    repo = os.path.dirname(HERE)
    tmp = "/tmp/prod-wt-s1e2"
    try:
        subprocess.run(["git", "-C", repo, "fetch", "origin",
                        "s1e1-production"], capture_output=True, timeout=60)
        subprocess.run(["git", "-C", repo, "worktree", "remove", "--force",
                        tmp], capture_output=True, timeout=30)
        r = subprocess.run(["git", "-C", repo, "worktree", "add", tmp,
                            "origin/s1e1-production"],
                           capture_output=True, timeout=60)
        if r.returncode != 0:
            log("push_results: worktree add failed")
            return
        dest_dir = os.path.join(tmp, "s1e2")
        os.makedirs(dest_dir, exist_ok=True)
        shutil.copyfile(RESULTS, os.path.join(dest_dir, "results.json"))
        subprocess.run(["git", "-C", tmp, "add", "s1e2/results.json"],
                       capture_output=True, timeout=30)
        subprocess.run(["git", "-C", tmp, "-c", "user.email=room@local",
                        "-c", "user.name=production-room", "commit",
                        "-m", "s1e2 progress", "--only", "s1e2/results.json"],
                       capture_output=True, timeout=30)
        subprocess.run(["git", "-C", tmp, "push", "origin",
                        "HEAD:s1e1-production"],
                       capture_output=True, timeout=60)
    except Exception as e:
        log(f"push_results failed (ignored): {e}")
    finally:
        try:
            subprocess.run(["git", "-C", repo, "worktree", "remove",
                            "--force", tmp], capture_output=True, timeout=30)
        except Exception:
            pass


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


MIME_BY_EXT = {".jpg": "image/jpeg", ".jpeg": "image/jpeg",
               ".png": "image/png", ".webp": "image/webp"}


def media_data_uri(filename):
    """Fetch a media-library file from the local bridge (media GET needs no
    auth) and return it as a base64 data URI. The bridge rejects private/
    localhost reference URLs, so refs must travel as data URIs."""
    req = urllib.request.Request(BASE + "/v1/media/" + filename)
    with urllib.request.urlopen(req, timeout=120) as resp:
        data = resp.read()
    ext = os.path.splitext(filename)[1].lower()
    mime = MIME_BY_EXT.get(ext, "image/jpeg")
    return f"data:{mime};base64," + base64.b64encode(data).decode()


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
    body = {"prompt": prompt, "aspect_ratio": "9:16", "duration": 10}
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


def last_frame_ref(fname):
    out = call("POST", "/v1/frame", {"file": fname, "at": "end"})
    fn = out.get("filename")
    log(f"frame from {fname}: {fn}")
    return media_data_uri(fn)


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

    # Resume support: reuse keyframe / finished clips from a previous run.
    prev = {}
    if os.path.exists(RESULTS):
        try:
            with open(RESULTS) as f:
                prev = json.load(f)
        except Exception:
            prev = {}
    done_clips = {c["n"]: c for c in prev.get("clips", []) if c.get("file")}
    if done_clips:
        results["clips"] = sorted(done_clips.values(), key=lambda c: c["n"])
        log(f"resume: reusing {len(done_clips)} finished clips")

    results["status"] = "keyframe"
    save()
    ref_url = None
    if prev.get("keyframe"):
        results["keyframe"] = prev["keyframe"]
        try:
            ref_url = media_data_uri(filename_from_url(prev["keyframe"]))
            log("resume: reusing existing keyframe")
        except Exception as e:
            log(f"keyframe reuse failed (continuing without): {e}")
    else:
        try:
            kf = gen_keyframe(style + " " + spec["keyframe_prompt"] + " " + neg)
            results["keyframe"] = kf
            ref_url = media_data_uri(filename_from_url(kf))
        except Exception as e:  # keyframe is a bonus anchor; text lock still works
            log(f"keyframe error (continuing without): {e}")
            results["errors"].append(f"keyframe: {e}")
    results["status"] = "videos"
    save()

    for clip in spec["clips"]:
        n = clip["n"]
        if n in done_clips:
            try:
                ref_url = last_frame_ref(done_clips[n]["file"])
            except Exception as e:
                log(f"frame extract error (next clip without ref): {e}")
                ref_url = None
            continue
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
                ref_url = last_frame_ref(entry["file"])
            except Exception as e:
                log(f"frame extract error (next clip without ref): {e}")
                ref_url = None

    done = sum(1 for c in results["clips"] if c.get("file"))
    total = len(spec["clips"])
    results["status"] = "all_done" if done == total else f"partial_{done}_of_{total}"
    save()
    log(f"FINISHED status={results['status']}")


if __name__ == "__main__":
    main()
