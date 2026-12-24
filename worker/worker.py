"""Runs on the Colab GPU, detached from the kernel. Renders scene by scene, saves
each finished scene to Drive, joins the video, then deletes its own runtime."""
import hashlib, json, os, random, subprocess, sys, threading, time, traceback
from pathlib import Path

W = Path(os.environ.get("JOB_DIR", "/content/job"))
os.chdir(W)
sys.path.insert(0, str(W))
import gapi

C = json.load(open("config.json"))
SB, VOICE = json.load(open("storyboard.json")), json.load(open("voice.json"))
START, LEAD, TAIL = time.time(), 0.4, 0.6
JOBDIR, STILLS = C["job_folder"], C["quality"] == "stills"
BPY_VERSION = "5.2.6"          # LTS; needs Python 3.13, which uv installs separately
PY = os.environ.get("BLENDER_PYTHON", str(W / "bl/bin/python"))
lock, finished = threading.Lock(), False
st = {"state": "running", "step": "setup", "scenes_done": 0, "scenes_total": len(SB["scenes"]),
      "quality": C["quality"], "runtime": C["runtime"], "gpu": C["gpu"]}


def status(**kw):
    with lock:
        st.update(kw)
        m = (time.time() - START) / 60
        st.update(updated=time.time(), minutes=round(m, 1), units_used=round(m / 60 * C["units_per_hour"], 2))
        try:
            gapi.write_json(st, "status.json", JOBDIR)
        except Exception as e:
            print("status write failed:", e)


def release():
    """Delete this runtime, which ends billing. Everything worth keeping is on Drive."""
    for _ in range(3):
        try:
            gapi.colab("delete_runtime", {"name": C["runtime"], "allowMissing": True})
            return
        except Exception as e:
            print("delete failed:", e)
            time.sleep(10)


def watchdog():
    while not finished:
        time.sleep(45)
        if (time.time() - START) / 60 > C["max_minutes"]:
            status(state="failed", error="Reached the approved compute limit. Finished scenes are saved; approve more units to resume.")
            save_log()
            release()
            os._exit(1)
        if not finished:
            status()


def save_log():
    try:
        gapi.upload(Path("worker.log").read_bytes()[-200000:] or b"-", "worker.log", JOBDIR, "text/plain")
    except Exception as e:
        print("log upload failed:", e)


def run(*cmd, **kw):
    print("+", " ".join(map(str, cmd))[:300], flush=True)
    r = subprocess.run([str(c) for c in cmd], text=True, capture_output=True, **kw)
    print((r.stdout or "")[-3000:], (r.stderr or "")[-3000:], flush=True)
    if r.returncode:
        raise RuntimeError(f"{Path(str(cmd[0])).name} failed: {((r.stderr or '') + (r.stdout or ''))[-500:]}")
    return r.stdout


def setup():
    if Path(PY).exists():
        return
    run("apt-get", "update", "-qq")
    run("apt-get", "install", "-y", "-qq", "ffmpeg", "libxi6", "libxxf86vm1", "libxfixes3", "libxrender1", "libgl1",
        "libegl1", "libxkbcommon0", "libsm6", "libice6")
    run(sys.executable, "-m", "pip", "install", "-q", "uv")
    run(sys.executable, "-m", "uv", "venv", "--python", "3.13", W / "bl")
    run(sys.executable, "-m", "uv", "pip", "install", "--python", PY, f"bpy=={BPY_VERSION}")


def size():
    s = C["short"]
    even = lambda v: int(round(v / 2) * 2)
    return {"16:9": (even(s * 16 / 9), s), "9:16": (s, even(s * 16 / 9)), "1:1": (s, s)}[SB.get("aspect", "16:9")]


def srt(offsets):
    ts = lambda t: "%02d:%02d:%02d,%03d" % (t // 3600, t % 3600 // 60, t % 60, round(t % 1 * 1000) % 1000)
    out = []
    for s in SB["scenes"]:
      for ln in VOICE[s["id"]]["lines"]:
        al = ln.get("alignment")
        if not al:
            continue
        ch, a, b = al["characters"], al["character_start_times_seconds"], al["character_end_times_seconds"]
        words, cur, tag = [], None, False
        for c, x, y in zip(ch, a, b):
            if c in "[]" or tag:             # emotion tags such as [angry] are not spoken
                tag = c != "]"
            elif c.isspace():
                cur = None
            elif cur is None:
                cur = [c, x, y]
                words.append(cur)
            else:
                cur[0] += c
                cur[2] = y
        line = []
        for i, w in enumerate(words):
            line.append(w)
            if sum(len(q[0]) + 1 for q in line) > 38 or w[0][-1] in ".!?؟۔।" or i == len(words) - 1:
                o = offsets[s["id"]] + ln["start"]
                out.append(f"{len(out) + 1}\n{ts(o + line[0][1])} --> {ts(o + line[-1][2])}\n{' '.join(q[0] for q in line)}\n")
                line = []
    return "\n".join(out)


def mix_audio(s, dur, wav):
    """Speech in full, with quiet generated river, rain, wind and thunder underneath."""
    lines, wx = VOICE[s["id"]]["lines"], s.get("weather", "clear")
    cmd, flt, names = ["ffmpeg", "-y", "-v", "error"], [], []

    def add(args, chain):
        k = len(names)
        cmd.extend(args)
        flt.append(f"[{k}:a]aresample=48000,aformat=channel_layouts=stereo,{chain}[a{k}]")
        names.append(f"[a{k}]")

    for ln in lines:
        add(["-i", ln["path"]], f"adelay={int((LEAD + ln['start']) * 1000)}:all=1")
    noise = lambda color, seed: ["-f", "lavfi", "-t", f"{dur:.3f}", "-i", f"anoisesrc=color={color}:seed={seed}:amplitude=0.5"]
    if s["setting"] in ("river", "shore"):
        add(noise("pink", 1), "highpass=f=250,lowpass=f=1100,volume=%s,tremolo=f=0.3:d=0.4" % (.16 if wx == "storm" else .07))
    if wx != "clear":
        add(noise("white", 2), "highpass=f=1500,lowpass=f=7000,volume=%s" % (.045 if wx == "storm" else .025))
    if wx == "storm":
        add(noise("brown", 3), "lowpass=f=420,volume=.5,tremolo=f=0.15:d=0.7")
        for i, t in enumerate(flashes(s["id"], dur)):
            add(["-f", "lavfi", "-t", "2.6", "-i", f"anoisesrc=color=brown:seed={9 + i}:amplitude=0.9"],
                f"lowpass=f=170,volume=2.2,afade=t=in:d=0.05,afade=t=out:st=0.4:d=2.2,adelay={int((t + .35) * 1000)}:all=1")
    mix = "".join(names) + f"amix=inputs={len(names)}:normalize=0,apad,atrim=end_sample={round(dur * 48000)},alimiter=limit=0.95[out]"
    run(*cmd, "-filter_complex", ";".join(flt + [mix]), "-map", "[out]", "-ac", "2", wav)


def flashes(sid, dur):
    """Lightning times. render_scene.py uses the same rule, so light and thunder agree."""
    r, t, out = random.Random("flash" + sid), .9, []
    while t < dur - .4:
        out.append(round(t, 2))
        t += r.uniform(2.6, 4.6)
    return out


def main():
    status()
    setup()
    w, h = size()
    clips = gapi.ensure_folder("clips", JOBDIR)
    code = hashlib.sha256(Path("worker/render_scene.py").read_bytes()).hexdigest()
    fps, plan, rendered, spent = C["fps"] or 24, [], 0, 0.0
    for i, s in enumerate(SB["scenes"]):
        dur = 0.0
        for j, ln in enumerate(VOICE[s["id"]]["lines"]):
            ln["path"] = str(W / f"{s['id']}-{j}.mp3")
            gapi.download(ln["file_id"], ln["path"])
            ln["start"] = dur + ln["pause"]
            dur = ln["start"] + float(run("ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", ln["path"]))
            ln["end"] = dur
        speech = [[ln["who"], round(LEAD + ln["start"], 2), round(LEAD + ln["end"], 2)] for ln in VOICE[s["id"]]["lines"]]
        n = round((LEAD + dur + TAIL) * fps)      # the picture length follows the real audio length
        look = [s, speech, SB.get("characters"), w, h, fps, n, C["samples"], STILLS, code]
        key = hashlib.sha256(json.dumps(look, sort_keys=True).encode()).hexdigest()[:12]
        plan.append((s, speech, n, f"{s['id']}-{C['quality']}-{key}." + ("jpg" if STILLS else "mp4")))
    total = sum(1 if STILLS else p[2] for p in plan)
    done = 0
    for i, (s, speech, n, name) in enumerate(plan):
        local = W / name
        old = gapi.find(name, clips)
        if old:
            gapi.download(old["id"], local)
        else:
            left = (total - done) * spent / rendered / 60 if rendered else None
            status(step=f"rendering {s['id']}", scenes_done=i, eta_minutes=left and round(left))
            t0, fdir = time.time(), W / ("f_" + s["id"])
            run(PY, "worker/render_scene.py", json.dumps({"scene": s["id"], "w": w, "h": h, "fps": fps, "frames": n,
                "samples": C["samples"], "out": str(fdir), "still": STILLS, "speech": speech,
                "need_gpu": not os.environ.get("ALLOW_CPU")}))
            k = 1 if STILLS else n
            spent, rendered = spent + time.time() - t0, rendered + k
            if STILLS:
                run("ffmpeg", "-y", "-v", "error", "-i", next(fdir.glob("*.png")), "-q:v", "3", local)
            else:
                run("ffmpeg", "-y", "-v", "error", "-framerate", fps, "-i", fdir / "%05d.png", "-c:v", "libx264", "-crf", "18",
                    "-preset", "medium", "-pix_fmt", "yuv420p", local)
            gapi.upload(local, name, clips, "image/jpeg" if STILLS else "video/mp4")
            run("rm", "-rf", fdir)
        done += 1 if STILLS else n
        status(scenes_done=i + 1)
    if rendered:
        cal = gapi.read_json("calibration.json", C["root_folder"], {})
        cal[f"{C['gpu']}-{C['quality']}"] = round(spent / rendered, 3)
        gapi.write_json(cal, "calibration.json", C["root_folder"])

    status(step="joining", eta_minutes=1)
    if STILLS:
        cols = 2 if w > h else 3
        rows = -(-len(plan) // cols)
        tw = 640 if w > h else 400
        for i, p in enumerate(plan):
            run("ffmpeg", "-y", "-v", "error", "-i", W / p[3], "-vf", f"scale={tw}:-2", W / f"t{i:03d}.png")
        run("ffmpeg", "-y", "-v", "error", "-framerate", "1", "-i", W / "t%03d.png", "-vf", f"tile={cols}x{rows}:padding=8",
            "-frames:v", "1", "sheet.jpg")
        f = gapi.upload("sheet.jpg", f"{C['job']}-stills.jpg", JOBDIR, "image/jpeg")
        return {"preview_sheet": f.get("webViewLink", f["id"]), "preview_sheet_id": f["id"]}
    offsets, t, wavs = {}, 0.0, []
    for s, speech, n, name in plan:       # voices and ambience, exactly as long as the picture
        wav = W / f"{s['id']}.wav"
        mix_audio(s, n / fps, wav)
        offsets[s["id"]] = t + LEAD
        t += n / fps
        wavs.append(wav)
    Path("v.txt").write_text("".join(f"file '{W / p[3]}'\n" for p in plan))
    Path("a.txt").write_text("".join(f"file '{x}'\n" for x in wavs))
    out = f"{C['job']}-{C['quality']}.mp4"
    run("ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", "v.txt", "-f", "concat", "-safe", "0", "-i", "a.txt",
        "-c:v", "copy", "-af", "loudnorm=I=-16:TP=-1.5:LRA=11", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart", out)
    f = gapi.upload(out, out, JOBDIR, "video/mp4")
    gapi.upload(srt(offsets).encode() or b"\n", out.replace(".mp4", ".srt"), JOBDIR, "application/x-subrip")
    return {"video": f.get("webViewLink", f["id"]), "seconds": round(t, 1)}


if __name__ == "__main__":
    threading.Thread(target=watchdog, daemon=True).start()
    try:
        res = main()
        finished = True
        status(state="done", step="finished", eta_minutes=0, **res)
    except BaseException as e:
        traceback.print_exc()
        finished = True
        status(state="failed", error=str(e)[-500:])
    finally:
        save_log()
        release()
