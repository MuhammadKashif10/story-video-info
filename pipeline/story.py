#!/usr/bin/env python3
"""Story video controller. Runs in the Antigravity remote environment.

  doctor                      check every credential and API
  validate  FILE              check a storyboard
  voice     FILE              make narration (cached, so repeats are free)
  render    FILE --quality stills|preview|final [--approve-units N]
  wait      JOB               follow a render; exit 0 done, 3 still going, 1 failed
  status    JOB | stop JOB
"""
import argparse, base64, hashlib, io, json, math, os, re, sys, time, uuid, zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "pipeline"))
import gapi

ROOT_NAME = os.environ.get("STORY_ROOT", "StoryPipeline")
ELEVEN = os.environ.get("GP_ELEVEN_URL", "https://api.elevenlabs.io")
# Measured by third parties; Google publishes no official rate. Check your own balance.
UNITS_PER_HOUR = {"T4": 1.15, "L4": 1.94}
QUALITY = {  # short side px, fps, samples, assumed seconds/frame until calibrated
    "stills": (720, 0, 48, 3.0), "preview": (360, 12, 16, 0.6), "final": (1080, 24, 64, 3.0)}
AUTO_LIMIT = float(os.environ.get("AUTO_APPROVE_UNITS", "1"))
SETTINGS = {"meadow", "forest", "desert", "snow", "village", "shore", "room", "river"}
WEATHER = {"clear", "rain", "storm"}
MOODS = {"neutral", "happy", "angry", "sad", "scared"}
TIMES = {"day", "sunset", "night"}
PROPS = {"tree", "pine", "palm", "bush", "rock", "flower", "house", "fence", "campfire", "lamp", "well",
         "table", "chair", "chest", "boat", "cloud", "glb",
         "wood_bridge", "stone_bridge", "stone_pile", "plank_pile"}
ACTIONS = {"idle", "walk", "run", "talk", "wave", "jump", "sit", "angry", "cheer", "build",
           "reach", "hang"}
SHOTS, MOVES = {"epic", "wide", "medium", "close"}, {"static", "push", "pull", "orbit", "pan", "crane"}


def die(msg, code=1):
    print("ERROR: " + msg)
    sys.exit(code)


def slug(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:40] or "story"


def load(path):
    try:
        sb = json.loads(Path(path).read_text("utf-8"))
    except (OSError, ValueError) as e:
        die(f"cannot read {path}: {e}")
    if sb.get("series"):      # shared cast, voices and defaults live in one file for all parts
        try:
            sb = {**json.loads((REPO / sb["series"]).read_text("utf-8")), **sb}
        except (OSError, ValueError) as e:
            die(f"cannot read series file: {e}")
    sb["voices"] = dict(sb.get("voices", {}))
    default_voice = sb.get("voice_id") or sb["voices"].get("narrator") or os.environ.get("DEFAULT_VOICE_ID")
    if default_voice:
        sb["voices"].setdefault("narrator", default_voice)
    for s in sb.get("scenes", []):
        if "lines" not in s:
            s["lines"] = [{"who": "narrator", "text": s.get("narration", "")}]
            if s.get("voice_id"):
                s["lines"][0]["voice_id"] = s["voice_id"]
    errs = []
    need = lambda c, m: None if c else errs.append(m)
    num2 = lambda p: isinstance(p, list) and len(p) == 2 and all(isinstance(v, (int, float)) for v in p)
    need(re.fullmatch(r"[a-z][a-z0-9-]{1,38}[a-z0-9]", sb.get("job", "")), "job: lowercase letters, digits, hyphens; 3-40 chars")
    need(sb.get("title"), "title is missing")
    need(default_voice, "no narrator voice: set voices.narrator, voice_id or DEFAULT_VOICE_ID")
    need(sb.get("aspect", "16:9") in ("16:9", "9:16", "1:1"), "aspect must be 16:9, 9:16 or 1:1")
    chars, ids = sb.get("characters", {}), set()
    for name, c in chars.items():
        need(c.get("type", "person") in ("person", "animal"), f"character {name}: type must be person or animal")
        for k in ("color", "hair", "skin"):
            need(k not in c or re.fullmatch(r"#[0-9a-fA-F]{6}", str(c[k])), f"character {name}: {k} must look like #aabbcc")
    need(sb.get("scenes"), "scenes is empty")
    for i, s in enumerate(sb.get("scenes", [])):
        w = f"scene {s.get('id', i + 1)}"
        need(re.fullmatch(r"[a-z0-9]{1,12}", str(s.get("id", ""))) and s.get("id") not in ids, f"{w}: id must be unique, a-z0-9")
        ids.add(s.get("id"))
        need(s["lines"], f"{w}: lines is empty")
        for ln in s["lines"]:
            n = str(ln.get("text", "")).strip()
            need(0 < len(n) <= 2500, f"{w}: every line needs text of 1-2500 characters")
            need(ln.get("who") == "narrator" or ln.get("who") in chars, f"{w}: speaker {ln.get('who')!r} is not in characters")
        need(s.get("weather", "clear") in WEATHER, f"{w}: weather must be one of {sorted(WEATHER)}")
        need(s.get("setting") in SETTINGS, f"{w}: setting must be one of {sorted(SETTINGS)}")
        need(s.get("time", "day") in TIMES, f"{w}: time must be one of {sorted(TIMES)}")
        for c in s.get("cast", []):
            need(c.get("who") in chars, f"{w}: cast member {c.get('who')!r} is not in characters")
            need(c.get("action", "idle") in ACTIONS, f"{w}: action must be one of {sorted(ACTIONS)}")
            need(c.get("mood", "neutral") in MOODS, f"{w}: mood must be one of {sorted(MOODS)}")
            need(num2(c.get("from", [0, 0])) and num2(c.get("to", [0, 0])), f"{w}: from/to must be [x, y]")
        for p in s.get("props", []):
            need(p.get("type") in PROPS, f"{w}: prop type must be one of {sorted(PROPS)}")
            need(num2(p.get("at")), f"{w}: prop {p.get('type')} needs at: [x, y]")
            if p.get("type") == "glb":
                f = str(p.get("file", ""))
                need(".." not in f and (REPO / "assets" / f).is_file(), f"{w}: assets/{f} does not exist")
        cam = s.get("camera", {})
        need(cam.get("shot", "medium") in SHOTS, f"{w}: camera.shot must be one of {sorted(SHOTS)}")
        need(cam.get("move", "push") in MOVES, f"{w}: camera.move must be one of {sorted(MOVES)}")
        t = cam.get("target")
        need(t is None or num2(t) or t in [c.get("who") for c in s.get("cast", [])], f"{w}: camera.target must be a cast name or [x, y]")
    if errs:
        die("storyboard problems:\n  - " + "\n  - ".join(errs))
    return sb


def folders(job):
    root = gapi.ensure_folder(ROOT_NAME)
    return root, gapi.ensure_folder(job, root)


# ---------------------------------------------------------------- voice

def eleven(method, path, body=None):
    h = {"Content-Type": "application/json"}
    if os.environ.get("ELEVENLABS_API_KEY"):   # normally absent: the network secret adds the header
        h["xi-api-key"] = os.environ["ELEVENLABS_API_KEY"]
    _, out = gapi.http(method, ELEVEN + path, h, json.dumps(body).encode() if body else None, timeout=300, tries=3)
    return json.loads(out)


def make_voice(sb, jobdir):
    """One clip per spoken line. Returns scene id -> lines with timing inside the scene."""
    adir = gapi.ensure_folder("audio", jobdir)
    model = sb.get("model_id", "eleven_v4")
    out, chars = {}, 0
    for s in sb["scenes"]:
        t, lines = 0.0, []
        for i, ln in enumerate(s["lines"]):
            body = {"text": ln["text"].strip(), "model_id": model}
            for k in ("language_code", "voice_settings"):
                if ln.get(k) or sb.get(k):
                    body[k] = ln.get(k) or sb[k]
            who = ln["who"]
            voice = ln.get("voice_id") or sb["voices"].get(who) or sb["voices"]["narrator"]
            key = hashlib.sha256(json.dumps([voice, body], sort_keys=True).encode()).hexdigest()[:12]
            base = f"{s['id']}-{i + 1}-{key}"
            meta, new = gapi.read_json(base + ".json", adir), False
            if not meta:
                new = True
                r = eleven("POST", f"/v1/text-to-speech/{voice}/with-timestamps?output_format=mp3_44100_128", body)
                mp3 = base64.b64decode(r["audio_base64"])
                f = gapi.upload(mp3, base + ".mp3", adir, "audio/mpeg")
                meta = {"file_id": f["id"], "seconds": round(len(mp3) * 8 / 128000, 3), "alignment": r.get("alignment")}
                gapi.write_json(meta, base + ".json", adir)   # written last: marks the clip complete
                chars += len(body["text"])
            t += (float(ln.get("pause", .3)) if i else 0)
            lines.append(dict(meta, who=who, pause=float(ln.get("pause", .3)) if i else 0))
            t += meta["seconds"]
            print(f"  {s['id']} line {i + 1} ({who}): {meta['seconds']:.1f}s ({'new' if new else 'cached'})")
        out[s["id"]] = {"lines": lines, "seconds": t}
    total = sum(v["seconds"] + 1.0 for v in out.values())
    print(f"Video length: about {total:.0f}s in {len(out)} scenes; {chars} new characters sent to ElevenLabs.")
    return out


# ---------------------------------------------------------------- render

def runtimes(job=None):
    rts = gapi.colab("list_runtimes").get("runtimes", [])
    return [r for r in rts if r["name"].startswith("runtimes/sv-" + (job + "-" if job else ""))]


BOOT = '''
import os, sys, json, subprocess, zipfile
os.makedirs("/content/job", exist_ok=True); os.chmod("/content/job", 0o700); os.chdir("/content/job")
cfg = json.loads({cfg!r})
os.environ.update(cfg.pop("env"))
open("gapi.py", "w").write({gapi_src!r})
sys.path.insert(0, "/content/job")
import gapi
gapi.download(cfg["bundle_id"], "bundle.zip")
zipfile.ZipFile("bundle.zip").extractall(".")
json.dump(cfg, open("config.json", "w"))
if not os.path.exists("started"):
    open("started", "w").close()
    subprocess.Popen([sys.executable, "-u", "worker/worker.py"], stdout=open("worker.log", "a"),
                     stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)
print("WORKER_STARTED")
'''


def cmd_render(a):
    sb = load(a.file)
    job, (short, fps, samples, spf) = sb["job"], QUALITY[a.quality]
    if runtimes(job):
        die(f"a runtime for '{job}' is already active. Use: wait {job}   or: stop {job}")
    root, jobdir = folders(job)
    print("Checking narration")
    voice = make_voice(sb, jobdir)
    secs = sum(v["seconds"] + 1.0 for v in voice.values())
    frames = len(voice) if a.quality == "stills" else math.ceil(secs * fps)
    calib = gapi.read_json("calibration.json", root, {})
    known = calib.get(f"{a.gpu}-{a.quality}")
    mins = 8 + frames * (known or spf) / 60
    units = mins / 60 * UNITS_PER_HOUR[a.gpu]
    print(f"Estimate: {frames} frames, about {mins:.0f} min on {a.gpu}, about {units:.1f} compute units "
          f"({'from your last render' if known else 'first-run guess; can be well off'}).")
    budget = a.approve_units if a.approve_units is not None else AUTO_LIMIT
    if units > budget:
        print(f"APPROVAL NEEDED: estimate is above the {budget:g}-unit limit. Ask the user, then rerun "
              f"with --approve-units {math.ceil(units * 1.3)}")
        sys.exit(4)
    max_min = min(600, budget / UNITS_PER_HOUR[a.gpu] * 60)

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for d in ("worker", "assets"):
            for p in sorted((REPO / d).rglob("*")):
                if p.is_file() and "__pycache__" not in p.parts:
                    z.write(p, p.relative_to(REPO))
        z.writestr("storyboard.json", json.dumps(sb, ensure_ascii=False))
        z.writestr("voice.json", json.dumps(voice))
    bundle = gapi.upload(buf.getvalue(), "bundle.zip", jobdir, "application/zip")
    gapi.write_json(sb, "storyboard.json", jobdir)

    rt = None
    for gpu in dict.fromkeys([a.gpu, "L4", "T4"]):
        args = {"runtimeId": f"sv-{job}-{uuid.uuid4().hex[:6]}", "requestId": str(uuid.uuid4()),
                "runtime": {"runtimeSpec": {"variant": "VARIANT_GPU", "accelerator": gpu, "shape": "SHAPE_STANDARD"}}}
        try:
            rt = gapi.colab("create_runtime", args)["name"]
            break
        except gapi.ColabError as e:
            if "FAILED_PRECONDITION" not in str(e):
                raise
            print(f"No {gpu} available right now.")
    if not rt:
        die("Colab has no GPU for you right now (capacity, or no compute units left). Try later.")
    print(f"Runtime ready: {rt} ({gpu})")
    max_min = min(max_min, budget / UNITS_PER_HOUR[gpu] * 60)
    cfg = {"env": {k: os.environ[k] for k in gapi.CRED_KEYS}, "bundle_id": bundle["id"], "runtime": rt, "gpu": gpu,
           "job": job, "job_folder": jobdir, "root_folder": root, "quality": a.quality, "short": short, "fps": fps,
           "samples": samples, "max_minutes": max_min, "units_per_hour": UNITS_PER_HOUR[gpu]}
    cfg["env"].update({k: v for k, v in os.environ.items() if k.startswith("GP_")})
    try:
        gapi.write_json({"state": "starting", "updated": time.time(), "runtime": rt, "quality": a.quality}, "status.json", jobdir)
        code = BOOT.format(cfg=json.dumps(cfg), gapi_src=(REPO / "pipeline/gapi.py").read_text())
        r = gapi.colab("execute_code", {"session": rt + "/sessions/boot", "code": code, "executionId": str(uuid.uuid4())})
        if "WORKER_STARTED" not in r.get("stdout", ""):
            err = r.get("executionError") or {}
            raise gapi.ColabError(f"{err.get('name')}: {err.get('value')}")
    except BaseException:
        print("Startup failed; deleting the runtime so it stops costing units.")
        gapi.colab("delete_runtime", {"name": rt, "allowMissing": True})
        raise
    print(f"Render started. It stops itself after {max_min:.0f} min at most. Next: wait {job}")


def show(st):
    keys = ("state", "step", "scenes_done", "scenes_total", "minutes", "units_used", "eta_minutes", "error", "video", "preview_sheet")
    print(" | ".join(f"{k}={st[k]}" for k in keys if st.get(k) not in (None, "")))


def cmd_wait(a, once=False):
    _, jobdir = folders(a.job)
    end, last_ping, last = time.time() + a.minutes * 60 if not once else 0, 0, None
    while True:
        st = gapi.read_json("status.json", jobdir) or die(f"no render found for '{a.job}'")
        line = (st.get("state"), st.get("step"), st.get("scenes_done"))
        if line != last or once:
            show(st)
            last = line
        if st["state"] in ("done", "failed", "stopped"):
            for r in runtimes(a.job):   # normally the worker already deleted it
                gapi.colab("delete_runtime", {"name": r["name"], "allowMissing": True})
            sys.exit(0 if st["state"] == "done" else 1)
        if time.time() - last_ping > 240:
            last_ping, live = time.time(), runtimes(a.job)
            if not live and time.time() - st["updated"] > 180:
                die("the runtime disappeared. Finished scenes are saved: run the same render command to resume.")
            if time.time() - st["updated"] > 420:   # the worker reports every 45 s
                for r in live:
                    gapi.colab("delete_runtime", {"name": r["name"], "allowMissing": True})
                die("the worker stopped reporting, so its runtime was deleted. Finished scenes are saved: "
                    "run the same render command to resume.")
            for r in live[:1]:   # light activity so the runtime is not seen as idle
                try:
                    gapi.colab("execute_code", {"session": r["name"] + "/sessions/ping", "code": "print('ok')",
                                                "executionId": str(uuid.uuid4())}, tries=1, timeout=90)
                except gapi.ColabError as e:
                    print("note: ping failed:", str(e)[:120])
        if time.time() >= end:
            print(f"STILL RUNNING. Run again: wait {a.job}")
            sys.exit(3)
        time.sleep(float(os.environ.get("POLL_SECONDS", "30")))


def cmd_stop(a):
    live = runtimes(a.job)
    for r in live:
        gapi.colab("delete_runtime", {"name": r["name"], "allowMissing": True})
        print("Deleted", r["name"])
    if live:
        _, jobdir = folders(a.job)
        st = gapi.read_json("status.json", jobdir, {})
        gapi.write_json(dict(st, state="stopped", updated=time.time()), "status.json", jobdir)
    print("No story runtime is active for this job." if not live else "Stopped.")


def cmd_doctor(_):
    ok = True

    def check(name, fn):
        nonlocal ok
        try:
            print(f"PASS  {name}: {fn()}")
        except (Exception, SystemExit) as e:
            ok = False
            print(f"FAIL  {name}: {str(e)[:400]}")

    def scopes():
        gapi.token()
        s = gapi._token["scope"]
        miss = [x for x in ("auth/colaboratory", "auth/drive.file") if x not in s]
        if s and miss:
            raise RuntimeError("token lacks scope " + ", ".join(miss))
        return "signed in, both scopes present"

    def drive():
        root = gapi.ensure_folder(ROOT_NAME)
        gapi.write_json({"checked": time.time()}, "doctor.json", root)
        return f"can write to '{ROOT_NAME}'"

    def eleven_check():
        try:
            return f"{len(eleven('GET', '/v1/voices')['voices'])} voices available"
        except gapi.ApiError as e:
            if "missing_permissions" in e.body:
                return "key accepted (it has no voice-list permission, which is fine)"
            raise

    def gpus():
        specs = gapi.colab("list_runtime_specs")
        rows = next((v for v in specs.values() if isinstance(v, list)), [])
        return "; ".join(sorted({json.dumps(r)[:160] for r in rows if "GPU" in json.dumps(r)})) or json.dumps(specs)[:400]

    check("Google sign-in", scopes)
    check("Google Drive", drive)
    check("ElevenLabs", eleven_check)
    check("Colab plan", lambda: json.dumps(gapi.colab("get_subscription"))[:200])
    check("Colab GPUs", gpus)
    check("Active story runtimes", lambda: [r["name"] for r in runtimes()] or "none")
    sys.exit(0 if ok else 1)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s = p.add_subparsers(dest="cmd", required=True)
    s.add_parser("doctor").set_defaults(fn=cmd_doctor)
    x = s.add_parser("validate"); x.add_argument("file")
    x.set_defaults(fn=lambda a: print(f"OK: {len(load(a.file)['scenes'])} scenes"))
    x = s.add_parser("voice"); x.add_argument("file")
    x.set_defaults(fn=lambda a: (lambda sb: make_voice(sb, folders(sb["job"])[1]))(load(a.file)))
    x = s.add_parser("render"); x.add_argument("file")
    x.add_argument("--quality", choices=QUALITY, required=True)
    x.add_argument("--gpu", choices=UNITS_PER_HOUR, default="L4")
    x.add_argument("--approve-units", type=float); x.set_defaults(fn=cmd_render)
    x = s.add_parser("wait"); x.add_argument("job"); x.add_argument("--minutes", type=float, default=8); x.set_defaults(fn=cmd_wait)
    x = s.add_parser("status"); x.add_argument("job"); x.set_defaults(fn=lambda a: cmd_wait(argparse.Namespace(job=a.job, minutes=0), once=True))
    x = s.add_parser("stop"); x.add_argument("job"); x.set_defaults(fn=cmd_stop)
    a = p.parse_args()
    try:
        a.fn(a)
    except (gapi.ApiError, gapi.ColabError) as e:
        die(str(e))


if __name__ == "__main__":
    main()
