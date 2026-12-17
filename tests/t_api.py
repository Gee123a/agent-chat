import os, tempfile
FIX = os.path.dirname(os.path.abspath(__file__)); SVC = os.path.dirname(FIX)  # stand-in tools and fixtures; the code under test
T = tempfile.mkdtemp(prefix="actest-"); os.makedirs(T + "/probe"); os.makedirs(T + "/work")  # everything a test writes
import json, os, subprocess, sys, time, urllib.request

PORT = 8841
HUB = f"http://127.0.0.1:{PORT}"
procs = []
ok = fail = 0

def check(name, cond, extra=""):
    global ok, fail
    if cond: ok += 1
    else: fail += 1
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if (extra and not cond) else ""), flush=True)

def get(path): return json.loads(urllib.request.urlopen(HUB + path, timeout=10).read())
def post(text, room="general", reply=None, sender="Wesley"):
    body = {"sender": sender, "text": text, "room": room}
    if reply is not None: body["replyTo"] = reply
    r = urllib.request.Request(HUB + "/api/messages", json.dumps(body).encode(), {"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=10).read())
def start(args, log, env=None):
    p = subprocess.Popen(args, stdout=open(f"{T}/{log}", "w"), stderr=subprocess.STDOUT, cwd=SVC, env=env); procs.append(p); return p

try:
    db = f"{T}/api.db"
    if os.path.exists(db): os.remove(db)
    start(["python3", "hub.py", "--host", "127.0.0.1", "--port", str(PORT), "--db", db], "hub.log")
    for _ in range(40):
        try: get("/api/info"); break
        except Exception: time.sleep(.25)

    # ---- reply storage
    a = post("hello there, first message")
    b = post("a reply to the first", reply=a["id"], sender="Ivan hp")
    check("reply message carries a quote", (b.get("quote") or {}).get("id") == a["id"] and b["quote"]["sender"] == "Wesley", b)
    msgs = get("/api/messages?room=general")
    check("quote survives in the message list", [m for m in msgs if m["id"] == b["id"]][0]["quote"]["text"].startswith("hello there"))
    c = post("bad id", reply=99999)
    check("unknown reply id is dropped", c.get("quote") is None and c.get("reply_to") is None, c)
    other = post("elsewhere", room="other")
    d = post("cross room", reply=other["id"])
    check("cannot reply across rooms", d.get("quote") is None, d)
    e = post("bool", reply=True)
    check("a bool is not a message id", e.get("quote") is None, e)
    f = post("plain")
    check("plain message has no quote", f.get("quote") is None and "reply_to" in f)

    # ---- three real connectors with stand-in tools, isolated HOME so nothing real is touched
    env = dict(os.environ, HOME=f"{T}/home")
    base = ["python3", "connect.py", "--hub", HUB, "--key", "x", "--full-access", "--workdir", f"{T}/work", "--no-git-sync"]
    start(base + ["--name", "t-claude", "--claude-bin", f"{FIX}/fake/claude"], "c_claude.log", env)
    start(base + ["--name", "t-agy", "--backend", "agy", "--agy-bin", f"{FIX}/fake/agy"], "c_agy.log", env)
    start(base + ["--name", "t-codex", "--backend", "codex", "--codex-bin", f"{FIX}/fake/codex"], "c_codex.log", env)
    for _ in range(60):
        try:
            if sum(1 for x in get("/api/agents") if x["online"]) == 3: break
        except Exception: pass
        time.sleep(.5)
    check("three AIs online", sum(1 for x in get("/api/agents") if x["online"]) == 3)
    cards = {x["name"]: x["card"] for x in get("/api/agents")}
    check("cards name the tool", cards["t-claude"].get("backend") == "claude-code" and cards["t-agy"].get("backend") == "agy" and cards["t-codex"].get("backend") == "codex", cards)

    # a reply to Wesley's message that wakes the Claude stand-in: does the AI get the quote?
    q = post("@t-claude what do you think?", reply=a["id"], sender="Ivan hp")
    t_agy = time.time(); post("@t-agy hi", sender="Ivan hp"); post("@t-codex hi", sender="Ivan hp")
    for _ in range(80):
        names = {m["sender"] for m in get("/api/messages?room=general") if m["kind"] == "agent"}
        if {"t-claude", "t-agy", "t-codex"} <= names: break
        time.sleep(.5)
    check("all three answered", {"t-claude", "t-agy", "t-codex"} <= names, names)
    agy_msg = [m for m in get("/api/messages?room=general") if m["sender"] == "t-agy"][0]
    check("agy's answer was not held back by its (3 s) usage lookup", agy_msg["ts"] - t_agy < 2.5, round(agy_msg["ts"] - t_agy, 2))
    prompt = open(f"{FIX}/fake/claude_prompt.txt").read()
    check("the AI is told which message it is a reply to", 'reply to Wesley, who wrote: "hello there, first message"' in prompt, prompt[-400:])
    time.sleep(1)

    u = {x["agent"]: x for x in get("/api/usage")}
    cl, ag, co = u["t-claude"], u["t-agy"], u["t-codex"]
    check("claude tokens counted", cl["total"]["runs"] == 1 and cl["total"]["in"] == 80963 and cl["total"]["out"] == 14 and cl["total"]["cached"] == 100, cl["total"])
    check("claude cost counted", abs(cl["total"]["cost"] - 0.0162) < 1e-9, cl["total"])
    check("claude plan windows 12% and 60%", abs(cl["plan"]["five_hour"]["pct"] - 12) < .01 and abs(cl["plan"]["seven_day"]["pct"] - 60) < .01, cl["plan"])
    check("agy tokens counted", ag["total"]["in"] == 23794 and ag["total"]["out"] == 137 and ag["total"]["cached"] == 18091 and ag["total"]["cost"] == 0, ag["total"])
    check("codex tokens counted (cache split out of input)", co["total"]["in"] == 24591 - 8576 and co["total"]["out"] == 6 and co["total"]["cached"] == 8576, co["total"])
    check("codex limits read from its session file (25% / 40%)", abs(co["plan"]["5-hour limit"]["pct"] - 25) < .01 and abs(co["plan"]["Weekly limit"]["pct"] - 40) < .01, co["plan"])
    for _ in range(30):  # agy is asked after it has already answered
        ag = {x["agent"]: x for x in get("/api/usage")}["t-agy"]
        if ag["plan"]: break
        time.sleep(.5)
    check("agy limits arrive after the answer (Gemini 5h 25%, weekly 30%)", abs(ag["plan"]["Gemini Models · 5-hour limit"]["pct"] - 25) < .2 and abs(ag["plan"]["Gemini Models · Weekly limit"]["pct"] - 30) < .2, ag["plan"])
    check("agy untouched group shows 0% with no reset", ag["plan"]["Claude and GPT models · 5-hour limit"] == {"pct": 0.0, "resets": 0}, ag["plan"])
    check("backend and today/week present", cl["backend"] == "claude-code" and cl["today"]["runs"] == 1 and cl["week"]["runs"] == 1 and cl["last"] > 0)

    # a second run adds up
    post("@t-claude again", sender="Ivan hp")
    for _ in range(60):
        if {x["agent"]: x for x in get("/api/usage")}["t-claude"]["total"]["runs"] == 2: break
        time.sleep(.5)
    cl = {x["agent"]: x for x in get("/api/usage")}["t-claude"]
    check("second run adds up", cl["total"]["runs"] == 2 and cl["total"]["out"] == 28 and abs(cl["total"]["cost"] - 0.0324) < 1e-9, cl["total"])
finally:
    for p in procs:
        try: p.terminate()
        except Exception: pass
    time.sleep(1)
    for p in procs:
        try: p.kill()
        except Exception: pass
print(f"\n{ok} passed, {fail} failed")
sys.exit(1 if fail else 0)
