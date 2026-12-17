import os, tempfile
FIX = os.path.dirname(os.path.abspath(__file__)); SVC = os.path.dirname(FIX)  # stand-in tools and fixtures; the code under test
T = tempfile.mkdtemp(prefix="actest-"); os.makedirs(T + "/probe"); os.makedirs(T + "/work")  # everything a test writes
import hashlib, http.client, json, os, shutil, subprocess, sys, time


PW = "files-pass"; KEY = hashlib.sha256(("agent-chat|" + PW).encode()).hexdigest()[:32]
MB = 1024 * 1024
ok = fail = 0
procs = []

def check(name, cond, extra=""):
    global ok, fail
    if cond: ok += 1
    else: fail += 1
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if (extra and not cond) else ""), flush=True)

def hub(port, db, env_extra):
    env = dict(os.environ, **env_extra)
    p = subprocess.Popen(["python3", "hub.py", "--host", "127.0.0.1", "--port", str(port), "--db", db, "--password", PW], cwd=SVC, env=env,
                         stdout=open(f"{T}/hub{port}.log", "w"), stderr=subprocess.STDOUT)
    procs.append(p)
    for _ in range(40):
        try:
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=3); c.request("GET", "/login"); c.getresponse().read(); return p
        except Exception: time.sleep(.25)
    raise SystemExit("hub did not start")

def req(port, method, path, body=None, headers=None, auth=True):
    h = dict(headers or {})
    if auth: h["Authorization"] = "Bearer " + KEY
    if body is not None and not isinstance(body, bytes):
        body = json.dumps(body).encode(); h["Content-Type"] = "application/json"
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    c.request(method, path, body=body, headers=h)
    r = c.getresponse(); data = r.read()
    try: j = json.loads(data)
    except Exception: j = None
    return r.status, dict((k.lower(), v) for k, v in r.getheaders()), data, j

def upload(port, name, blob, ctype="application/octet-stream", room="general"):
    st, _, _, j = req(port, "POST", "/api/upload/start", {"name": name, "size": len(blob), "type": ctype, "room": room})
    assert st == 201, (st, j)
    uid, off = j["id"], 0
    while off < len(blob):
        st, _, _, r = req(port, "PUT", f"/api/upload/{uid}?offset={off}", blob[off:off + j["chunk"]])
        assert st == 200, (st, r); off = r["size"]
    return uid

try:
    P1 = 8851; db = f"{T}/f.db"
    for f in (db,):
        if os.path.exists(f): os.remove(f)
    shutil.rmtree(db + ".uploads", ignore_errors=True)
    h = hub(P1, db, {"AGENT_CHAT_MAX_UPLOAD": str(3 * MB), "AGENT_CHAT_UPLOAD_CAP": str(4 * MB), "AGENT_CHAT_MIN_FREE": "0"})
    blob = os.urandom(2 * MB + 12345)
    digest = hashlib.sha256(blob).hexdigest()

    # ---- resumable upload
    st, _, _, j = req(P1, "POST", "/api/upload/start", {"name": "../../etc/pass\x01wd photo.png", "size": len(blob), "type": "image/PNG", "room": "general"})
    uid = j["id"]
    check("upload starts, server picks the piece size", st == 201 and j["chunk"] == MB, j)
    st, _, _, r = req(P1, "PUT", f"/api/upload/{uid}?offset={MB}", blob[MB:2 * MB])
    check("a gap is refused and the server says where it is", st == 409 and r["size"] == 0, r)
    st, _, _, r = req(P1, "PUT", f"/api/upload/{uid}?offset=0", blob[:MB])
    check("first piece accepted", st == 200 and r["size"] == MB and not r["done"], r)
    st, _, _, r = req(P1, "PUT", f"/api/upload/{uid}?offset=0", blob[:MB])
    check("the same piece sent again changes nothing", st == 200 and r["size"] == MB, r)
    st, _, _, r = req(P1, "PUT", f"/api/upload/{uid}?offset={MB // 2}", blob[MB // 2:MB + MB // 2])
    check("an overlapping piece only adds the new part", st == 200 and r["size"] == MB + MB // 2, r)
    st, _, _, r = req(P1, "GET", f"/api/upload/{uid}")
    check("status says how much it has (so a dropped phone can resume)", st == 200 and r["size"] == MB + MB // 2 and r["total"] == len(blob) and not r["done"], r)
    st, _, _, r = req(P1, "PUT", f"/api/upload/{uid}?offset={MB + MB // 2}", blob[MB + MB // 2:])
    check("last piece completes it", st == 200 and r["done"] and r["size"] == len(blob), r)

    # ---- serving
    st, hd, data, _ = req(P1, "GET", f"/api/files/{uid}/anything.png")
    check("file comes back byte for byte", st == 200 and hashlib.sha256(data).hexdigest() == digest)
    check("an image is shown inline with safe headers", hd["content-type"] == "image/png" and hd["content-disposition"].startswith("inline") and hd["x-content-type-options"] == "nosniff" and "sandbox" in hd["content-security-policy"], hd)
    st, hd, data, _ = req(P1, "GET", f"/api/files/{uid}/x", headers={"Range": "bytes=10-19"})
    check("range request gives exactly those bytes (video seeking)", st == 206 and data == blob[10:20] and hd["content-range"] == f"bytes 10-19/{len(blob)}", (st, hd.get("content-range")))
    st, hd, data, _ = req(P1, "GET", f"/api/files/{uid}/x", headers={"Range": "bytes=-5"})
    check("suffix range gives the last 5 bytes", st == 206 and data == blob[-5:])
    st, hd, data, _ = req(P1, "GET", f"/api/files/{uid}/x", headers={"Range": f"bytes={len(blob) + 10}-"})
    check("range past the end is refused", st == 416)
    st, *_ = req(P1, "GET", f"/api/files/{uid}/x", auth=False)
    check("files need the login", st == 401)
    st, *_ = req(P1, "GET", "/api/files/..%2f..%2fchat.db/x"); st2, *_ = req(P1, "GET", "/api/files//x"); st3, *_ = req(P1, "PUT", "/api/upload/..?offset=0", b"x")
    check("no way out of the uploads folder", st == 404 and st2 == 404 and st3 == 404, (st, st2, st3))
    ht = upload(P1, "page.html", b"<script>alert(1)</script>", "text/html"); sv = upload(P1, "x.svg", b"<svg onload=alert(1)/>", "image/svg+xml")
    for nm, i in (("html", ht), ("svg", sv)):
        st, hd, _, _ = req(P1, "GET", f"/api/files/{i}/x")
        check(f"{nm} is only ever a download, never rendered", hd["content-type"] == "application/octet-stream" and hd["content-disposition"].startswith("attachment"), hd)

    # ---- limits
    st, _, _, j = req(P1, "POST", "/api/upload/start", {"name": "big.bin", "size": 3 * MB + 1, "type": "x/y"})
    check("too big is refused with 413 and says why", st == 413 and "3 MB" in j["error"], j)
    st, _, _, j = req(P1, "POST", "/api/upload/start", {"name": "e", "size": 0})
    check("an empty file is refused", st == 400, j)
    st, _, _, j = req(P1, "PUT", f"/api/upload/{ht}?offset=0", b"x")
    check("pieces after it is done change nothing", st == 200 and j["done"])
    st, _, _, j = req(P1, "POST", "/api/upload/start", {"name": "n", "size": 10, "type": "x/y"})
    u2 = j["id"]; st, _, _, j = req(P1, "PUT", f"/api/upload/{u2}?offset=0", b"x" * 11)
    check("more data than promised is refused", st == 400, j)

    # ---- messages with files
    a = upload(P1, "a.txt", b"hello", "text/plain"); b = upload(P1, "b.pdf", b"%PDF-1.4 fake", "application/pdf")
    st, _, _, m = req(P1, "POST", "/api/messages", {"sender": "Wesley", "text": "see these", "room": "general", "cid": "m1", "attachments": [a, b]})
    check("message with two files stored", st == 201 and [x["name"] for x in m["attachments"]] == ["a.txt", "b.pdf"], m)
    st, _, _, m2 = req(P1, "POST", "/api/messages", {"sender": "Wesley", "text": "see these", "room": "general", "cid": "m1", "attachments": [a, b]})
    check("a retry of the same message is not an error (flaky network)", st == 201 and m2["id"] == m["id"], (st, m2))
    st, _, _, e = req(P1, "POST", "/api/messages", {"sender": "Wesley", "text": "again", "room": "general", "cid": "m2", "attachments": [a]})
    check("a file can't be attached to a second message", st == 400, e)
    c = upload(P1, "c.txt", b"c"); half = req(P1, "POST", "/api/upload/start", {"name": "h", "size": 50, "type": "x/y"})[3]["id"]
    st, _, _, e = req(P1, "POST", "/api/messages", {"sender": "W", "text": "x", "room": "general", "cid": "m3", "attachments": [c, half]})
    check("an unfinished upload can't be attached", st == 400, e)
    st, _, _, m3 = req(P1, "POST", "/api/messages", {"sender": "W", "text": "", "room": "general", "cid": "m4", "attachments": [c]})
    check("…and failing didn't use up the good file", st == 201 and m3["attachments"][0]["name"] == "c.txt", m3)
    check("a message with only a file is fine", m3["text"] == "")
    st, _, _, e = req(P1, "POST", "/api/messages", {"sender": "W", "text": "", "room": "general", "cid": "m5"})
    check("a message with nothing is refused", st == 400)
    st, _, _, e = req(P1, "POST", "/api/messages", {"sender": "W", "text": "x", "room": "general", "cid": "m6", "attachments": ["0" * 24]})
    check("a made-up file id is refused", st == 400)
    st, _, _, listing = req(P1, "GET", "/api/messages?room=general")
    got = {x["id"]: x for x in listing}[m["id"]]
    check("listing shows the files, not gone", [x["gone"] for x in got["attachments"]] == [False, False] and got["attachments"][0]["size"] == 5)
    st, _, _, r = req(P1, "POST", "/api/messages", {"sender": "Ivan", "text": "what is this?", "room": "general", "cid": "m7", "replyTo": m["id"]})
    check("a reply to a file message carries the file names in its quote", [x["name"] for x in r["quote"]["attachments"]] == ["a.txt", "b.pdf"], r["quote"])
    shutil.rmtree(f"{db}.uploads/{a}")
    st, _, _, listing = req(P1, "GET", "/api/messages?room=general")
    got = {x["id"]: x for x in listing}[m["id"]]
    check("a cleared file shows as gone", [x["gone"] for x in got["attachments"]] == [True, False], got["attachments"])
    st, *_ = req(P1, "GET", f"/api/files/{a}/x")
    check("and asking for it says gone (404)", st == 404)

    # ---- the oldest go first when over the total
    ids = []
    for i in range(3):
        ids.append(upload(P1, f"f{i}.bin", os.urandom(2 * MB))); time.sleep(.05)
    h.terminate(); h.wait(5)
    h = hub(P1, db, {"AGENT_CHAT_MAX_UPLOAD": str(3 * MB), "AGENT_CHAT_UPLOAD_CAP": str(4 * MB), "AGENT_CHAT_MIN_FREE": "0"})
    time.sleep(2)
    left = [i for i in ids if os.path.exists(f"{db}.uploads/{i}/data")]
    check("over the cap: oldest files removed first, newest kept", ids[2] in left and ids[0] not in left, left)
    total = sum(os.path.getsize(os.path.join(dp, f)) for dp, _, fs in os.walk(db + ".uploads") for f in fs if f == "data")
    check("total is back under the cap", total <= 4 * MB, total)
    # half-finished and ancient
    old = req(P1, "POST", "/api/upload/start", {"name": "old", "size": 9, "type": "x/y"})[3]["id"]
    mp = f"{db}.uploads/{old}/meta.json"; meta = json.load(open(mp)); meta["ts"] -= 8 * 3600; json.dump(meta, open(mp, "w")); os.utime(mp, (time.time() - 8 * 3600,) * 2)
    h.terminate(); h.wait(5)
    h = hub(P1, db, {"AGENT_CHAT_MAX_UPLOAD": str(3 * MB), "AGENT_CHAT_UPLOAD_CAP": str(40 * MB), "AGENT_CHAT_MIN_FREE": "0"}); time.sleep(2)
    check("a half-finished upload left for hours is cleared", not os.path.exists(f"{db}.uploads/{old}"))

    # ---- disk nearly full
    P2 = 8852; db2 = f"{T}/f2.db"
    if os.path.exists(db2): os.remove(db2)
    hub(P2, db2, {"AGENT_CHAT_MIN_FREE": str(10 ** 15)})
    st, _, _, j = req(P2, "POST", "/api/upload/start", {"name": "x", "size": 100, "type": "x/y"})
    check("nearly full disk: upload refused with 507 and a plain reason", st == 507 and "disk" in j["error"], j)
finally:
    for p in procs:
        try: p.terminate()
        except Exception: pass
    time.sleep(1)
    for p in procs:
        try: p.kill()
        except Exception: pass
    for f in ("f.db", "f2.db"):
        try: os.remove(f"{T}/{f}")
        except OSError: pass
    shutil.rmtree(f"{T}/f.db.uploads", ignore_errors=True); shutil.rmtree(f"{T}/f2.db.uploads", ignore_errors=True)
print(f"\n{ok} passed, {fail} failed")
sys.exit(1 if fail else 0)
