"""The model name travels tool -> connector -> hub -> stored message. Throwaway hub on 8861, temp HOME and DB."""
import os, tempfile
FIX = os.path.dirname(os.path.abspath(__file__)); SVC = os.path.dirname(FIX)  # stand-in tools and fixtures; the code under test
T = tempfile.mkdtemp(prefix="actest-"); os.makedirs(T + "/probe"); os.makedirs(T + "/work")  # everything a test writes
import json, os, shutil, sqlite3, subprocess, sys, tempfile, time, urllib.request

PORT = 8861
HUB = f"http://127.0.0.1:{PORT}"
sys.dont_write_bytecode = True
tmp = tempfile.mkdtemp(prefix="acmodel-")
procs = []
ok = fail = 0

def check(name, cond, extra=""):
    global ok, fail
    if cond: ok += 1
    else: fail += 1
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if (extra and not cond) else ""), flush=True)

def get(path): return json.loads(urllib.request.urlopen(HUB + path, timeout=10).read())
def post(text, cid=None):
    r = urllib.request.Request(HUB + "/api/messages", json.dumps({"sender": "Wesley", "text": text, "room": "general", "cid": cid, "model": "spoofed"}).encode(),
                               {"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=10).read())
def start(args, env=None):
    p = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT, cwd=SVC, env=env); procs.append(p); return p
def hub(code, db):
    p = start(["python3", "-B", code, "--host", "127.0.0.1", "--port", str(PORT), "--db", db])
    for _ in range(40):
        try: get("/api/info"); return p
        except Exception: time.sleep(.25)
    raise SystemExit("hub did not start")
def stop(p): p.terminate(); p.wait(timeout=10)

try:
    # ---- an existing database (made by the old hub) gains the column and keeps its messages
    db = f"{tmp}/m.db"
    old = sqlite3.connect(db)  # the messages table as it was before the model column
    old.execute("CREATE TABLE messages(id INTEGER PRIMARY KEY AUTOINCREMENT, room TEXT NOT NULL, sender TEXT NOT NULL, kind TEXT NOT NULL, text TEXT NOT NULL, ts INTEGER NOT NULL, cid TEXT UNIQUE, reply_to INTEGER, attachments TEXT)")
    old.execute("INSERT INTO messages(room,sender,kind,text,ts,cid) VALUES('general','Wesley','human','from before the update',1,'old1')"); old.commit(); old.close()
    h = hub(f"{SVC}/hub.py", "--host", "127.0.0.1", db)
    m = get("/api/messages?room=general")[0]
    check("old database migrates and old messages have no model", m["text"] == "from before the update" and m["model"] is None, m)
    check("a repeated send (same cid) carries the model field", "model" in post("from before the update", cid="old1"))
    check("a person cannot set the model", post("hello", cid="h1")["model"] is None)

    # ---- connectors with stand-in tools that report models the way the real ones do
    env = dict(os.environ, HOME=f"{tmp}/home")
    os.makedirs(f"{tmp}/home"); os.makedirs(f"{tmp}/work")
    def conn(name, *extra, code=f"{SVC}/connect.py"):
        start(["python3", "-B", code, "--hub", HUB, "--key", "x", "--full-access", "--workdir", f"{tmp}/work", "--no-git-sync", "--name", name, *extra], env)
    conn("t-claude", "--claude-bin", f"{FIX}/fake_model/claude")
    conn("t-agy", "--backend", "agy", "--agy-bin", f"{FIX}/fake_model/agy")
    conn("t-codex", "--backend", "codex", "--codex-bin", f"{FIX}/fake_model/codex")
    conn("t-silent", "--claude-bin", f"{FIX}/fake/claude")                       # tool names no model
    conn("t-flag", "--claude-bin", f"{FIX}/fake/claude", "--model", "opus")      # ... but --model was given
    names = ["t-claude", "t-agy", "t-codex", "t-silent", "t-flag"]
    for _ in range(60):
        if sum(1 for x in get("/api/agents") if x["online"]) == len(names): break
        time.sleep(.5)
    check("five AIs online", sum(1 for x in get("/api/agents") if x["online"]) == len(names))
    for n in names: post(f"@{n} hi")
    for _ in range(80):
        got = {x["sender"]: x for x in get("/api/messages?room=general") if x["kind"] == "agent"}
        if len(got) == len(names): break
        time.sleep(.5)
    check("all five answered", len(got) == len(names), list(got))
    want = {"t-claude": "claude-sonnet-5-5", "t-agy": "gemini-4-hydrogen-medium", "t-codex": "gpt-6.2-sol", "t-silent": None, "t-flag": "opus"}
    for n, w in want.items():
        check(f"{n} reply model is {w}", n in got and got[n]["model"] == w, got.get(n, {}).get("model"))

    # ---- live update and reload see the same thing
    live = get("/api/messages?room=general")
    stop(h); h = hub(f"{SVC}/hub.py", "--host", "127.0.0.1", db)
    check("models survive a hub restart", [x["model"] for x in get("/api/messages?room=general")] == [x["model"] for x in live])

    # ---- the pieces on their own
    sys.path.insert(0, SVC)
    import hub as H, connect as C
    check("hub keeps display names", H.clean_model("Gemini 4 Hydrogen (Medium)") == "Gemini 4 Hydrogen (Medium)" and H.clean_model("claude-opus-5-5[1m]") == "claude-opus-5-5[1m]")
    check("hub clamps to 60 characters", len(H.clean_model("a" * 200)) == 60)
    check("hub drops markup, newlines and non-strings", all(H.clean_model(v) is None for v in ("<img onerror=1>", "a\nb", 5, None, ["x"], "", {"m": 1})))
    os.environ["HOME"] = f"{tmp}/home"
    check("agy: an earlier run's model is not reused", C.model_agy("c-fake", "2999-01-01T00:00:00Z") == "")
    check("agy: missing or odd conversation id gives nothing", C.model_agy("nope", "") == "" and C.model_agy("../x", "") == "" and C.model_agy(None, "") == "")
    check("codex: unknown thread gives nothing", C.model_codex("nope") == "" and C.model_codex(None) == "")
    check("no model leaves the usage dict alone", "model" not in C.with_model({}, ""))
finally:
    for p in procs:
        if p.poll() is None: p.terminate()
    for p in procs:
        try: p.wait(timeout=10)
        except Exception: p.kill()
    shutil.rmtree(tmp, ignore_errors=True)
print(f"\n{ok} passed, {fail} failed")
sys.exit(1 if fail else 0)
