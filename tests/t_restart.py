"""The chat restarts while AIs are working: their answers still arrive, once, and questions nobody picked up are handed out again."""
import json, os, re, subprocess, sys, tempfile, threading, time, urllib.error, urllib.parse, urllib.request
SVC = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, SVC); sys.dont_write_bytecode = True
import hub
T = tempfile.mkdtemp(prefix="actest-"); PORT = 8851; HUB = f"http://127.0.0.1:{PORT}"; ok = fail = 0
def check(name, cond, extra=""):
    global ok, fail
    ok += bool(cond); fail += not cond
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if (extra and not cond) else ""), flush=True)
def api(path, body=None, timeout=40):
    r = urllib.request.Request(HUB + path, json.dumps(body).encode() if body is not None else None, {"Content-Type": "application/json"})
    try: return 200, json.load(urllib.request.urlopen(r, timeout=timeout))
    except urllib.error.HTTPError as e: return e.code, json.load(e)
def start():
    p = subprocess.Popen([sys.executable, "hub.py", "--host", "127.0.0.1", "--port", str(PORT), "--db", f"{T}/c.db"], cwd=SVC, stdout=open(f"{T}/hub.log", "a"), stderr=subprocess.STDOUT)
    for _ in range(80):
        try: api("/api/info", timeout=2); return p
        except OSError: time.sleep(.1)
def restart():
    global server
    server.terminate(); server.wait(10); server = start()
def poll(name): return [t for t in api("/api/agent/poll?" + urllib.parse.urlencode({"name": name, "backend": "claude-code", "session": "s-" + name, "device": "d"}))[1]["tasks"] if t.get("taskId")]
def polled(name):
    got = []; t = threading.Thread(target=lambda: got.extend(poll(name))); t.start(); time.sleep(.5); return t, got
def ask(text): return api("/api/messages", {"sender": "Maya", "text": text, "room": "general"})
def answer(tid, text): return api("/api/agent/reply", {"taskId": tid, "response": {"result": {"kind": "message", "role": "agent", "parts": [{"kind": "text", "text": text}], "usage": {"in": 7, "out": 3}}}})[0]
def said(who=None): return [m["text"] for m in api("/api/messages?room=general")[1] if who in (None, m["sender"])]
def until(f):
    for _ in range(50):
        if f(): return True
        time.sleep(.1)

server = start()
try:
    t, got = polled("ana"); ask("@ana a long job"); t.join(30); tid = got[0]["taskId"]
    ask("@ana and a second one")  # she is busy and not asking for work, so this one is still waiting in line
    time.sleep(.5); restart()
    check("a step reported after the restart is accepted", api("/api/agent/progress", {"taskId": tid, "text": "Search more"})[0] == 200)
    check("so is the answer", answer(tid, "the long answer") == 200 and until(lambda: "the long answer" in said("ana")), said())
    again = [x for x in poll("ana")]
    check("the question still in line is handed out, the first one not again",
          len(again) == 1 and again[0]["taskId"] != tid and "second one" in json.dumps(again[0]["request"]["params"]["message"]["parts"]), again)
    check("and its answer arrives", answer(again[0]["taskId"], "the second answer") == 200 and until(lambda: "the second answer" in said("ana")))
    check("an answer counts once", answer(tid, "the long answer") == 404 and said("ana").count("the long answer") == 1)
    check("nothing is left open and nobody was told of a problem", not said("hub") and hub.sqlite3.connect(f"{T}/c.db").execute("SELECT COUNT(*) FROM open_tasks").fetchone()[0] == 0, said("hub"))

    # an AI asked by another AI: the one who asked is still woken by the answer after a restart
    t, got = polled("ana"); t2, got2 = polled("bo"); ask("@ana please ask bo"); t.join(30); answer(got[0]["taskId"], "@bo what is 1+1?"); t2.join(30)
    restart(); t, got = polled("ana"); check("the answer to another AI is accepted", answer(got2[0]["taskId"], "it is 2") == 200); t.join(30)
    check("and wakes the AI that asked", got and "it is 2" in json.dumps(got[0]["request"]), got)
    if got: answer(got[0]["taskId"], "[no reply]")

    t, got = polled("ana"); ask("@ana an old one"); t.join(30); server.terminate(); server.wait(10)
    db = hub.sqlite3.connect(f"{T}/c.db"); db.execute("UPDATE open_tasks SET ts=ts-9000"); db.commit(); db.close(); server = start()
    check("a question from hours ago is not waited for", answer(got[0]["taskId"], "far too late") == 404)
finally:
    server.kill()

# overnight: the step that was out still counts, and is not given out a second time
h = hub.Hub(f"{T}/n.db", 5, ""); out = []
def online(h):
    for n in ("ana", "bo"): h.save_agent(n, "", {"name": n, "description": n}, "connected"); h.online[n] = {"seen": time.time() + 1e9, "queue": hub.queue.Queue(), "session": "x"}
online(h); h.save_plan("n", "master", "master", hub.parse_plan("- [ ] write it (ana)"), "Maya"); h.set_overnight("n", 8, 0, "Maya")
task = h.online["ana"]["queue"].get(timeout=5); h.task_fetched(task["taskId"])
h2 = hub.Hub(f"{T}/n.db", 5, ""); h2.resume_tasks(); online(h2); h2.night_tick("n")
check("overnight: the step is not given out twice", h2.online["ana"]["queue"].empty() and h2.flight["n"]["agent"] == "ana")
h2.task_done(task["taskId"], {"result": {"kind": "message", "parts": [{"kind": "text", "text": "STEP 1 DONE abc1234 work"}]}})
check("and its result counts: the other AI checks it", until(lambda: not h2.online["bo"]["queue"].empty()) and h2.overnight["n"]["steps"][0]["state"] == "review", h2.overnight["n"]["steps"])
print(f"\n{ok} passed, {fail} failed", flush=True); os._exit(1 if fail else 0)
