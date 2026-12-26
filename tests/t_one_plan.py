"""A room has one plan: people, AIs and overnight mode all work on it. And a person can stop an AI."""
import json, os, subprocess, sys, tempfile, threading, time, urllib.error, urllib.request
SVC = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, SVC); sys.dont_write_bytecode = True
import hub
T = tempfile.mkdtemp(prefix="actest-"); PORT = 8897; ok = fail = 0
def check(name, cond, extra=""):
    global ok, fail
    ok += bool(cond); fail += not cond
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if (extra and not cond) else ""), flush=True)
def until(f, secs=20):
    end = time.time() + secs
    while time.time() < end:
        if f(): return True
        time.sleep(.1)
def api(method, path, body=None):
    r = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}", json.dumps(body).encode() if body is not None else None, {"Content-Type": "application/json"}, method=method)
    try: return 200, json.load(urllib.request.urlopen(r, timeout=10))
    except urllib.error.HTTPError as e: return e.code, json.load(e)

h, srv = hub.serve(PORT, "127.0.0.1", db=f"{T}/n.db"); threading.Thread(target=srv.serve_forever, daemon=True).start()
def online(*names):
    for n in names:
        h.save_agent(n, "", {"name": n, "description": n}, "connected"); h.online[n] = {"queue": hub.queue.Queue(), "seen": time.time() + 1e9, "session": n}
plan = lambda room, text, by="Maya": h.save_plan(room, hub.parse_plan(text), by)
states = lambda room: [s["state"] for s in h.steps(room)]
said = lambda room: "\n".join(m["text"] for m in h.messages(room, limit=200) if m["sender"] == "hub")
online("ana", "bo")

# ---- by day
plan("d", "- [ ] build (ana)\n- [ ] test (bo) (after 1)\n- [ ] ship")
h.add_message("d", "bo", "agent", "mine\n```plan\n- [x] build (ana)\n- [ ] something of my own\n```")
check("an AI's own list never becomes a second plan, but steps they share are updated", len(h.plans_in("d")) == 1 and states("d") == ["done", "todo", "todo"], h.plans_in("d"))
h.add_message("d", "bo", "agent", "On it.\n**STEP 2 DOING**")
check("STEP 2 DOING", states("d")[1] == "doing" and h.steps("d")[1]["by"] == "bo")
h.add_message("d", "bo", "agent", "STEP 2 BLOCKED: no key\nADD STEP: get a key (ana)\nNOTE 3: tag it")
check("BLOCKED with the reason, a new step and a note", states("d") == ["done", "blocked", "todo", "todo"] and [i["note"] for i in h.plans_in("d")[0]["items"]] == ["", "bo: no key", "bo: tag it", ""], h.plans_in("d"))
h.add_message("d", "bo", "agent", "We talked about STEP 3 DONE earlier. STEP 99 DONE")
check("only a line of its own counts, and only for a step that exists", states("d")[2] == "todo")
h.add_message("d", "bo", "agent", "STEP 2 DONE"); check("STEP 2 DONE", states("d")[1] == "done")
f = h.plans_for("d", "ana"); check("an AI sees the numbered plan, its open steps and the free ones", "- [x] 1. build" in f["master"] and f["assigned"] == ["4. get a key (ana)"] and f["open"] == ["3. ship"], f)
h.add_message("d", "ana", "agent", "```plan master\n" + "\n".join(x for x in f["master"].splitlines() if x.startswith("- ")) + "\n- [ ] party\n```")
check("posting the numbered plan back keeps the steps and their notes", len(states("d")) == 5 and h.steps("d")[2]["notes"] == ["bo: tag it"] and h.steps("d")[0]["text"] == "build (ana)", h.steps("d"))

# ---- check-ins
asked = []; real = h.deliver; h.deliver = lambda a, m, r=None: asked.append((a["name"], m["text"]))
plan("c", "- [ ] one (easy)\n- [~] a person's step"); h.add_message("c", "ana", "agent", "STEP 1 DOING"); now = time.time()
h.check_stalls(now + 200); quiet = not asked; h.check_stalls(now + 400); until(lambda: asked, 3); h.check_stalls(now + 410)
check("an AI that goes quiet on a step is checked on once", quiet and len(asked) == 1 and "STEP 3 DONE" in asked[0][1] and h.plans_in("c")[0]["stalled"] == 1, asked)
h.check_stalls(now + 800); check("then a person is told", "may need to step in" in said("c") and len(asked) == 1)
h.add_message("c", "ana", "agent", "STEP 1 DONE"); h.check_stalls(now + 900); check("and it stops when the step is done", h.plans_in("c")[0]["stalled"] == 0)
h.deliver = real

# ---- overnight: changing the plan while it runs, and stopping
def task(name): return h.online[name]["queue"].get(timeout=10)
def reply(t, text): return h.task_done(t["taskId"], {"result": {"kind": "message", "role": "agent", "parts": [{"kind": "text", "text": text}]}})
text = lambda t: t["request"]["params"]["message"]["parts"][0]["text"]
plan("n", "- [ ] one (ana)\n- [ ] two (bo)\n- [ ] three (bo)"); h.set_overnight("n", 8, 0, "Maya"); t = task("ana")
check("there is no second copy of the steps", "steps" not in h.overnight["n"] and states("n")[0] == "doing")
code, j = api("POST", "/api/plans", {"room": "n", "sender": "Maya", "was": "- [ ] one (ana)\n- [ ] two (bo)\n- [ ] three (bo)", "text": "- [ ] zero (bo)\n- [ ] one (ana)\n- [ ] three (bo)"})
check("a person can edit the plan, and the running step stays out", code == 200 and states("n") == ["todo", "doing", "todo"] and "n" in h.flight, (j, states("n")))
check("an edit that can never work is refused", api("POST", "/api/plans", {"room": "n", "text": "- [ ] a (after 9)"})[0] == 400 and len(states("n")) == 3)
h.add_message("n", "bo", "agent", "```plan master\n- [x] all\n```\nSTEP 1 DONE")
check("an AI can't, and is told so", states("n") == ["todo", "doing", "todo"] and "It was not used" in said("n"))
reply(t, "STEP 1 DONE abc1234 x"); t = task("bo")
check("its answer lands on the right step though the numbers moved", h.steps("n")[1]["sha"] == "abc1234" and "work on step 2: one" in text(t), text(t)[:200])
reply(t, "REVIEW 2 APPROVE abc1234 ran: tests"); t = task("bo")
check("then the step that was added is handed out", "Do step 1: zero" in text(t) and states("n") == ["doing", "done", "todo"], text(t)[:100])
code, j = api("POST", "/api/agents/stop", {"room": "n", "name": "bo", "sender": "Maya"})
stop = task("bo"); t2 = task("bo")
check("Stop tells its computer, sets the step aside and the night goes on", code == 200 and stop == {"type": "stop", "stop": t["taskId"]} and "Do step 3" in text(t2)
      and h.steps("n")[0]["reason"] == "stopped by Maya" and "Maya stopped bo" in said("n"), (j, stop, states("n")))
check("it says when the connector is too old to be stopped", "too old" in said("n"))
check("a stopped answer is no longer wanted", not reply(t, "STEP 1 DONE abc1234 x"))
api("POST", "/api/overnight", {"room": "n", "sender": "Maya", "stop": True})
check("stopping overnight mode stops the AI as well", task("bo") == {"type": "stop", "stop": t2["taskId"]} and until(lambda: not h.thinking_in("n")) and states("n") == ["blocked", "done", "todo"], states("n"))
check("nothing to stop is said", api("POST", "/api/agents/stop", {"room": "n", "name": "bo"})[0] == 409)
check("nothing more was handed out", h.online["ana"]["queue"].empty() and h.online["bo"]["queue"].empty() and "couldn't answer" not in said("n"), said("n"))

plan("p", "- [ ] one (ana)"); h.post("p", "Maya", "human", "@bo a question"); q = task("bo"); h.set_overnight("p", 8, 0, "Maya")
h.set_overnight("p", 0, 0, "Maya"); check("an answer a person is waiting for is not stopped with the night", reply(q, "the answer") and until(lambda: any(m["text"] == "the answer" for m in h.messages("p"))))

# ---- the time is up while someone is working: the result and its approval still count
plan("l", "- [ ] one (ana)"); h.set_overnight("l", 8, 0, "Maya"); t = task("ana"); h.end_overnight("l", "the time is up"); reply(t, "STEP 1 DONE abc1234 x")
check("work that comes in late waits for a check", until(lambda: states("l") == ["review"]), states("l"))
h.add_message("l", "ana", "agent", "REVIEW 1 APPROVE abc1234 ran: tests"); own = states("l")
h.add_message("l", "bo", "agent", "REVIEW 1 APPROVE abc1234 ran: tests")
check("another AI's approval completes it, its own doesn't", own == ["review"] and states("l") == ["done"], (own, states("l")))

plan("x", "- [ ] one (ana)"); h.set_overnight("x", 8, 0, "Maya"); t = task("ana")
check("clearing the plan ends the night and stops the work", api("DELETE", "/api/plans?room=x&by=Maya")[0] == 200 and "x" not in h.overnight and not h.plans_in("x") and task("ana")["type"] == "stop")

# ---- a database of 1.6.3, saved in the middle of a night
old = hub.Hub(f"{T}/old.db", 5, ""); step = lambda n, text, state, **k: {"n": n, "text": text, "owner": None, "state": state, "after": [], "locked": True, "sha": "", "branch": "", "author": "", "authors": [], "reviewer": "", "notes": [], "reason": "", "rejects": 0, "timeouts": 0, "asks": 0, **k}
row = lambda room, scope, items, by: old.db.execute("INSERT INTO plans(room,scope,owner,title,size,items,updated,updated_by) VALUES(?,?,?,'T','normal',?,1,?)", (room, scope, scope, json.dumps(items), by))
row("a", "master", [{"text": "one — bo ran: x", "state": "done", "size": None}, {"text": "two", "state": "doing", "size": None}], "overnight")
row("a", "ana", [{"text": "her own", "state": "doing", "size": None}], "ana")
row("b", "master", [{"text": "one — no key", "state": "blocked", "size": None}], "overnight"); row("c", "master", [{"text": "a — b", "state": "todo", "size": None}], "Maya")
night = {"title": "T", "until": time.time() + 999, "max": 0, "since": 0, "mark": 0, "nudged": False, "added": 1, "fails": {}, "out": {}, "current": 2, "waiting": "",
         "steps": [step(1, "one", "done", sha="abc1234", reviewer="bo", notes=["bo ran: x"]), step(2, "two", "doing", locked=False)]}
old.db.execute("INSERT INTO settings VALUES('overnight:a',?)", (json.dumps(night),))
old.db.execute("INSERT INTO open_tasks(id,agent,msg,request,flight,ts) VALUES('t','ana',?,'{}',?,?)", (json.dumps({"id": 7, "room": "a", "sender": "hub", "kind": "system", "text": "x", "night": 7}), json.dumps({"agent": "ana", "n": 2, "kind": "work", "mid": 7}), time.time())); old.db.commit()
old.save_agent("ana", "", {"name": "ana"}, "connected")
new = hub.Hub(f"{T}/old.db", 5, ""); s = new.steps("a"); new.db.execute("UPDATE open_tasks SET fetched=1"); new.db.commit(); new.resume_tasks()
check("the night goes on with every step as it was", [x["text"] for x in s] == ["one", "two"] and s[0]["sha"] == "abc1234" and s[1]["added"] and new.overnight_view("a")["on"] and "steps" not in new.overnight["a"], s)
check("and the step that was out is still out", new.flight["a"]["id"] == s[1]["id"], new.flight)
check("notes that were written behind the text are notes again", new.steps("b")[0]["text"] == "one" and new.steps("b")[0]["reason"] == "no key" and new.steps("c")[0]["text"] == "a — b", new.steps("b"))
check("only the room's plan is shown", len(new.plans_in("a")) == 1); ids = [x["id"] for x in s]
check("a second start changes nothing", [x["id"] for x in hub.Hub(f"{T}/old.db", 5, "").steps("a")] == ids)

# ---- the real connector with a stand-in for Claude that works for ever
if os.name != "nt":
    open(f"{T}/claude", "w").write(f"""#!{sys.executable}
import json, subprocess, sys, time
q = sys.stdin.read(); print(json.dumps(dict(type="system", subtype="init", session_id="s")), flush=True)
if "a long job" in q.split("New message")[-1]:
    subprocess.Popen([sys.executable, "-c", "import time\\nwhile True: open({T + '/tick'!r}, 'a').write('.'); time.sleep(.1)"], start_new_session=True); time.sleep(90)
print(json.dumps(dict(type="result", is_error=False, result="hello again", session_id="s")), flush=True)
"""); os.chmod(f"{T}/claude", 0o755)
    c = subprocess.Popen([sys.executable, "-B", f"{SVC}/connect.py", "--hub", f"http://127.0.0.1:{PORT}", "--key", "x", "--name", "cy", "--claude-bin", f"{T}/claude", "--workdir", T, "--no-git-sync"],
                         stdout=open(f"{T}/c.log", "w"), stderr=subprocess.STDOUT, env={**os.environ, "HOME": T})
    try:
        size = lambda: os.path.getsize(f"{T}/tick") if os.path.exists(f"{T}/tick") else 0
        until(lambda: "cy" in h.online); h.post("r", "Maya", "human", "@cy a long job"); started = until(size)
        api("POST", "/api/agents/stop", {"room": "r", "name": "cy", "sender": "Maya"}); until(lambda: "stopped from the chat" in open(f"{T}/c.log").read()); time.sleep(.5); left = size(); time.sleep(1)
        check("Stop ends a real connector's work, with the command it was running", started and left and size() == left and "too old" not in said("r"), (left, size(), said("r")))
        h.post("r", "Maya", "human", "@cy hi")
        check("and it answers the next message", until(lambda: any(m["text"] == "hello again" for m in h.messages("r"))), open(f"{T}/c.log").read()[-600:])
    finally:
        c.kill()
print(f"\n{ok} passed, {fail} failed", flush=True); os._exit(1 if fail else 0)
