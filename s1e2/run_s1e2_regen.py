#!/usr/bin/env python3
"""S1E2 regen runner: regenerate clips 4, 5, 7 (QC FAIL in v1: Leo and
the antelope calf merged into one hybrid creature).

Chain: clip 4 starts from clip 3's last frame; clip 5 starts from the
NEW clip 4's last frame; clip 7 starts from clip 6's last frame
(clip 6 passed QC and stays). Prompts 4/5/7 get an extra hard
separation block so Leo and the calf can never merge.
Writes s1e2/results-regen.json and pushes it to s1e1-production.
"""
import base64
import json
import os
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
SPEC = json.load(open(os.path.join(HERE, "prompts.json")))
RESULTS = os.path.join(HERE, "results-regen.json")
LOG = os.path.join(HERE, "run-regen.log")
API = "http://localhost:18610"
KEY = os.environ["MUSE2API_KEY"]
BRIDGE = "https://didactic-potato-5v9px444p6x637p7q-18610.app.github.dev"

# Last frames of the kept clips (from the v1 run log).
FRAME_CLIP3 = "frm_7415c72b72b34b56.jpg"
FRAME_CLIP6 = "frm_37e5eb8578304722.jpg"

SEPARATION = (
    " CRITICAL CHARACTER SEPARATION: Leo the lion cub and the antelope"
    " calf are TWO COMPLETELY SEPARATE animals standing apart from each"
    " other, they NEVER merge, NEVER combine into one creature, there is"
    " NO hybrid animal anywhere. Leo is 100 percent lion: plain golden"
    " lion body, four soft lion paws, a lion tail with a tiny tuft, NO"
    " spots on his body, NO hooves, NO antelope features at all. The"
    " antelope calf is 100 percent antelope: tan fur with a white belly,"
    " thin legs with small dark hooves, long ears, NO mane, NO lion head,"
    " NO lion features at all. Every animal on screen is whole, separate"
    " and clearly itself: exactly one baby elephant, exactly one lion"
    " cub, exactly one adult antelope mother and exactly one antelope"
    " calf, four separate animals, never touching so closely that their"
    " bodies blend together."
)


def log(msg):
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    with open(LOG, "a") as f:
        f.write(line + "\n")


def req(method, path, body=None, timeout=1800):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(API + path, data=data, method=method)
    r.add_header("Authorization", "Bearer " + KEY)
    r.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(r, timeout=timeout) as resp:
        return json.loads(resp.read().decode())


def save(state):
    with open(RESULTS, "w") as f:
        json.dump(state, f, indent=2)
    push_results()


def push_results():
    """Push results-regen.json onto s1e1-production via a temp worktree
    based on the remote branch tip. Best effort only."""
    import shutil
    import subprocess
    repo = os.path.dirname(HERE)
    tmp = "/tmp/prod-wt-s1e2r"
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
        shutil.copyfile(RESULTS, os.path.join(dest_dir,
                                              "results-regen.json"))
        subprocess.run(["git", "-C", tmp, "add", "s1e2/results-regen.json"],
                       capture_output=True, timeout=30)
        subprocess.run(["git", "-C", tmp, "-c", "user.email=room@local",
                        "-c", "user.name=production-room", "commit",
                        "-m", "s1e2 regen progress", "--only",
                        "s1e2/results-regen.json"],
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


def media_data_uri(path):
    r = urllib.request.Request(BRIDGE + path)
    with urllib.request.urlopen(r, timeout=300) as resp:
        raw = resp.read()
        ctype = resp.headers.get_content_type() or "image/jpeg"
    return f"data:{ctype};base64," + base64.b64encode(raw).decode()


def gen_clip(clip, ref_uri):
    prompt = clip["prompt"] + SEPARATION + " Audio: " + clip["audio"]
    body = {"prompt": prompt, "negative_prompt": SPEC["negative"],
            "aspect_ratio": "9:16", "duration": 10,
            "image_urls": [ref_uri]}
    t = req("POST", "/v1/videos", body)
    tid = t.get("id") or t.get("task_id")
    log(f"clip {clip['n']} task {tid}")
    deadline = time.time() + 1500
    while time.time() < deadline:
        time.sleep(20)
        s = req("GET", f"/v1/videos/{tid}")
        st = s.get("status")
        if st in ("succeeded", "completed", "done"):
            return s.get("url") or (s.get("output") or {}).get("url")
        if st in ("failed", "error"):
            raise RuntimeError(f"clip {clip['n']} failed: "
                               f"{json.dumps(s)[:300]}")
    raise TimeoutError(f"clip {clip['n']} timed out")


def last_frame(url):
    r = req("POST", "/v1/frame", {"file": url, "at": "end"})
    u = r.get("url") or r.get("frame") or r.get("path")
    log(f"frame from {url}: {u}")
    return u


def main():
    state = {"status": "regen", "clips": [], "errors": []}
    if os.path.exists(RESULTS):
        try:
            state = json.load(open(RESULTS))
        except Exception:
            pass
    done = {c["n"]: c for c in state.get("clips", [])}
    by_n = {c["n"]: c for c in SPEC["clips"]}

    # clip 4 <- last frame of clip 3 (kept)
    if 4 not in done:
        ref = media_data_uri("/v1/media/" + FRAME_CLIP3)
        save(state)
        for attempt in range(1, 4):
            try:
                url = gen_clip(by_n[4], ref)
                done[4] = {"n": 4, "file": url.rsplit("/", 1)[-1],
                           "attempts": attempt}
                log(f"clip 4 done: {done[4]['file']}")
                break
            except Exception as e:
                log(f"clip 4 attempt {attempt} error: {e}")
                time.sleep(30)
        else:
            state["status"] = "partial_regen"
            state["errors"].append("clip 4 failed 3 attempts")
            state["clips"] = [done[k] for k in sorted(done)]
            save(state)
            return
        state["clips"] = [done[k] for k in sorted(done)]
        save(state)

    # clip 5 <- last frame of the NEW clip 4
    # /v1/frame takes a bare FILENAME, not a /v1/media/ path (400 otherwise)
    if 5 not in done:
        frame4 = last_frame(done[4]["file"])
        ref = media_data_uri(frame4 if frame4.startswith("/v1/media/")
                             else "/v1/media/" + frame4.rsplit("/", 1)[-1])
        for attempt in range(1, 4):
            try:
                url = gen_clip(by_n[5], ref)
                done[5] = {"n": 5, "file": url.rsplit("/", 1)[-1],
                           "attempts": attempt}
                log(f"clip 5 done: {done[5]['file']}")
                break
            except Exception as e:
                log(f"clip 5 attempt {attempt} error: {e}")
                time.sleep(30)
        else:
            state["status"] = "partial_regen"
            state["errors"].append("clip 5 failed 3 attempts")
            state["clips"] = [done[k] for k in sorted(done)]
            save(state)
            return
        state["clips"] = [done[k] for k in sorted(done)]
        save(state)

    # clip 7 <- last frame of clip 6 (kept, passed QC)
    if 7 not in done:
        ref = media_data_uri("/v1/media/" + FRAME_CLIP6)
        for attempt in range(1, 4):
            try:
                url = gen_clip(by_n[7], ref)
                done[7] = {"n": 7, "file": url.rsplit("/", 1)[-1],
                           "attempts": attempt}
                log(f"clip 7 done: {done[7]['file']}")
                break
            except Exception as e:
                log(f"clip 7 attempt {attempt} error: {e}")
                time.sleep(30)
        else:
            state["status"] = "partial_regen"
            state["errors"].append("clip 7 failed 3 attempts")
            state["clips"] = [done[k] for k in sorted(done)]
            save(state)
            return
        state["clips"] = [done[k] for k in sorted(done)]
        save(state)

    state["status"] = "regen_done" if len(done) == 3 else state["status"]
    save(state)
    log(f"FINISHED status={state['status']}")


if __name__ == "__main__":
    main()
