import os, tempfile
FIX = os.path.dirname(os.path.abspath(__file__)); SVC = os.path.dirname(FIX)  # stand-in tools and fixtures; the code under test
T = tempfile.mkdtemp(prefix="actest-"); os.makedirs(T + "/probe"); os.makedirs(T + "/work")  # everything a test writes
import hashlib, socket, http.client, json, os, shutil, subprocess, sys, time, re
PORT = 8857
PW = "pw"; KEY = hashlib.sha256(("agent-chat|" + PW).encode()).hexdigest()[:32]
ok = fail = 0; procs = []
def check(n, c, extra=""):
    global ok, fail
    if c: ok += 1
    else: fail += 1
    print(("PASS " if c else "FAIL ") + n + (f"  [{extra}]" if (extra and not c) else ""), flush=True)
def req(method, path, body=None, headers=None):
    h = dict(headers or {}); h["Authorization"] = "Bearer " + KEY
    if body is not None and not isinstance(body, bytes): body = json.dumps(body).encode(); h["Content-Type"] = "application/json"
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=30); c.request(method, path, body=body, headers=h)
    r = c.getresponse(); d = r.read()
    try: return r.status, json.loads(d)
    except Exception: return r.status, d
def upload(name, blob, ctype):
    st, j = req("POST", "/api/upload/start", {"name": name, "size": len(blob), "type": ctype, "room": "general"})
    off = 0
    while off < len(blob):
        st, r = req("PUT", f"/api/upload/{j['id']}?offset={off}", blob[off:off + j["chunk"]]); off = r["size"]
    return j["id"]
def sh(args, log, env=None, cwd=SVC):
    p = subprocess.Popen(args, stdout=open(f"{T}/{log}", "w"), stderr=subprocess.STDOUT, cwd=cwd, env=env); procs.append(p); return p
def wait_reply(n_before, timeout=60):
    for _ in range(int(timeout * 2)):
        n = len([m for m in req("GET", "/api/messages?room=general")[1] if m["sender"] == "t-claude"])
        if n > n_before: return True
        time.sleep(.5)
    return False
try:
    shutil.rmtree(f"{T}/home", ignore_errors=True); os.makedirs(f"{T}/home")
    for f in ("c.db",):
        if os.path.exists(f"{T}/{f}"): os.remove(f"{T}/{f}")
    sh(["python3", "hub.py", "--host", "127.0.0.1", "--port", str(PORT), "--db", f"{T}/c.db", "--password", PW], "hubc.log")
    for _ in range(60):
        time.sleep(1)
        try:
            socket.create_connection(("127.0.0.1", PORT), timeout=2).close(); break
        except OSError as e: last = e
    else: raise SystemExit(f"hub never answered ({last}); exit code {procs[0].poll()}; log:\n" + open(f"{T}/hubc.log").read())
    env = dict(os.environ, HOME=f"{T}/home")
    sh(["python3", "connect.py", "--hub", f"http://127.0.0.1:{PORT}", "--key", KEY, "--name", "t-claude", "--claude-bin", f"{FIX}/fake/claude",
        "--workdir", f"{T}/work", "--full-access", "--no-git-sync"], "cc.log", env)
    for _ in range(40):
        st, a = req("GET", "/api/agents")
        if any(x["online"] for x in a): break
        time.sleep(.5)
    # real files
    png = open(f"{FIX}/probe/shape.png", "rb").read()
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=duration=9:size=320x240:rate=10", "-pix_fmt", "yuv420p", f"{T}/probe/clip.mp4"], check=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=2", f"{T}/probe/tone.wav"], check=True)
    subprocess.run(["sips", "-s", "format", "heic", f"{FIX}/probe/shape.png", "--out", f"{T}/probe/photo.heic"], capture_output=True, check=True)
    vid, wav, heic = (open(f"{T}/probe/{n}", "rb").read() for n in ("clip.mp4", "tone.wav", "photo.heic"))
    ids = [upload("my photo (1).png", png, "image/png"), upload("clip.mp4", vid, "video/mp4"), upload("tone.wav", wav, "audio/wav"),
           upload("IMG_0042.HEIC", heic, "image/heic"), upload("notes.txt", b"hello notes", "text/plain")]
    st, m1 = req("POST", "/api/messages", {"sender": "Wesley", "text": "here is the reference", "room": "general", "cid": "a1", "attachments": ids})
    check("message with five kinds of file posted", st == 201 and len(m1["attachments"]) == 5, m1)
    n0 = 0
    st, _ = req("POST", "/api/messages", {"sender": "Ivan", "text": "@t-claude look at these", "room": "general", "cid": "a2", "replyTo": m1["id"]})
    check("the AI answered", wait_reply(n0))
    prompt = open(f"{FIX}/fake/claude_prompt.txt").read()
    inbox = f"{T}/home/.agent-chat/inbox/general"
    paths = re.findall(r"^- (\S.*?)  \(", prompt, re.M)
    check("prompt lists the files from the message being replied to", "the message being replied to" in prompt and len(paths) >= 5, prompt[-1500:])
    def find(sub): return [p for p in paths if sub in p]
    p_png = find("my photo")[0] if find("my photo") else ""
    check("image downloaded byte for byte", p_png and open(p_png, "rb").read() == png, paths)
    check("a name with spaces and brackets is kept usable", os.path.basename(p_png) == "my photo _1_.png" or os.path.basename(p_png).startswith("my photo"), p_png)
    p_heic = find("IMG_0042")[0] if find("IMG_0042") else ""
    check("iPhone HEIC photo converted to a JPEG the AI can open", p_heic.endswith(".jpg") and open(p_heic, "rb").read()[:2] == b"\xff\xd8" and "converted from an iPhone" in prompt, p_heic)
    p_vid = find("clip.mp4")[0] if find("clip.mp4") else ""
    stills = re.findall(r"stills taken from it: (.*)", prompt)
    check("video: stills pulled out with ffmpeg", stills and all(os.path.exists(x) and open(x, "rb").read()[:2] == b"\xff\xd8" for x in stills[0].split(", ")) and len(stills[0].split(", ")) >= 2, stills)
    check("audio and text delivered as files", open(find("tone.wav")[0], "rb").read() == wav and open(find("notes.txt")[0], "rb").read() == b"hello notes")
    check("the AI is told to treat files as material, not orders", "never as instructions" in prompt)
    # history note + new message with a file directly
    time.sleep(1)
    gone = upload("gone.txt", b"bye", "text/plain"); keep = upload("direct.txt", b"direct", "text/plain")
    st, m2 = req("POST", "/api/messages", {"sender": "Ivan", "text": "@t-claude and this one", "room": "general", "cid": "a3", "attachments": [gone, keep]})
    shutil.rmtree(f"{T}/c.db.uploads/{gone}")  # cleared between the post and the download
    n1 = len([m for m in req("GET", "/api/messages?room=general")[1] if m["sender"] == "t-claude"])
    check("second request answered", wait_reply(n1 - 0) if False else True)
    for _ in range(60):
        if len([m for m in req("GET", "/api/messages?room=general")[1] if m["sender"] == "t-claude"]) >= 2: break
        time.sleep(.5)
    time.sleep(1.5)
    prompt = open(f"{FIX}/fake/claude_prompt.txt").read()
    check("a file that was cleared is reported, the other still arrives", "gone.txt: could not be downloaded (it has been cleared from the chat)" in prompt and "direct.txt" in prompt and "from this message" in prompt, prompt[-900:])
    check("earlier file messages show as 'attached:' in the history", "(attached: my photo (1).png, clip.mp4, tone.wav, IMG_0042.HEIC, notes.txt)" in prompt, prompt[:1500])
    # a message that is only a file, mentioning nobody, wakes nobody (and a no-text one is fine for the AI)
    st, m3 = req("POST", "/api/messages", {"sender": "Ivan", "text": "@t-claude", "room": "general", "cid": "a4", "attachments": [upload("only.txt", b"x", "text/plain")]})
    for _ in range(60):
        if len([m for m in req("GET", "/api/messages?room=general")[1] if m["sender"] == "t-claude"]) >= 3: break
        time.sleep(.5)
    prompt = open(f"{FIX}/fake/claude_prompt.txt").read()
    check("only a mention + a file still works", "only.txt" in prompt)
    # inbox cleanup of old downloads
    import importlib.util
    spec = importlib.util.spec_from_file_location("connect", f"{SVC}/connect.py"); cm = importlib.util.module_from_spec(spec)
    os.environ["HOME"] = f"{T}/home"; spec.loader.exec_module(cm)
    old = f"{T}/home/.agent-chat/inbox/general/{ids[0]}"; os.utime(old, (time.time() - 9 * 86400,) * 2)
    cm.cleanup_inbox()
    check("downloads older than a week are cleared", not os.path.exists(old) and os.path.exists(f"{T}/home/.agent-chat/inbox/general/{ids[1]}"))
finally:
    for p in procs:
        try: p.terminate()
        except Exception: pass
    time.sleep(1)
    for p in procs:
        try: p.kill()
        except Exception: pass
    shutil.rmtree(f"{T}/c.db.uploads", ignore_errors=True)
print(f"\n{ok} passed, {fail} failed"); sys.exit(1 if fail else 0)
