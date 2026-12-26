"""Overnight mode: the chat keeps the plan, a different AI checks each step, and a failure never counts as done.
The hub and its delivery path are real; only the AIs are played by functions."""
import json, os, re, sys, tempfile, time, threading, urllib.error, urllib.request
SVC = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, SVC); sys.dont_write_bytecode = True
import hub

tmp = tempfile.mkdtemp(prefix="actest-"); PORT = 8872; ok = fail = 0
def check(name, cond, extra=""):
    global ok, fail
    ok += bool(cond); fail += not cond
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if (extra and not cond) else ""), flush=True)

h, srv = hub.serve(PORT, "127.0.0.1", db=f"{tmp}/n.db")
threading.Thread(target=srv.serve_forever, daemon=True).start()
names = ["ana", "bo"]  # registered the way a connector registers them; `names` is which of them exist in a test
for n in ("ana", "bo"): h.save_agent(n, "", {"name": n, "description": n}, "connected")
def only(*who):
    names[:] = who
    for n in ("ana", "bo"):
        if n in who: h.save_agent(n, "", {"name": n, "description": n}, "connected"); h.online[n] = {"seen": time.time() + 1e9}
        else: h.online.pop(n, None)
asked, brain = [], {}
SHA = "abc1234"
def good(name, task):
    """An AI that does what the task says."""
    if m := re.search(r"Do step (\d+):", task): return f"STEP {m[1]} DONE {SHA} work/{m[1]}"
    if m := re.search(r"Check .* work on step (\d+):", task): return f"REVIEW {m[1]} APPROVE {SHA} ran: tests, all passed"
    return "[no reply]"
def answer(name, request, meta=None):
    task = request["params"]["message"]["parts"][0]["text"]
    asked.append((name, task))
    reply = brain.get(name, brain.get("*", good))(name, task)
    if isinstance(reply, Exception): raise reply
    return {"result": {"kind": "message", "role": "agent", "parts": [{"kind": "text", "text": reply}]}}
h.send_to_connected = answer

def api(method, path, body=None):
    r = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}", json.dumps(body).encode() if body is not None else None, {"Content-Type": "application/json"}, method=method)
    try: return 200, json.load(urllib.request.urlopen(r, timeout=10))
    except urllib.error.HTTPError as e: return e.code, json.load(e)
def settle():
    seen, still = -1, 0
    for _ in range(400):
        time.sleep(.05)
        still = still + 1 if seen == len(asked) and not h.thinking_in(ROOM) else 0
        if still > 4: return
        seen = len(asked)
def start(room, steps, **brains):
    global ROOM
    ROOM = room; asked.clear(); brain.clear(); brain.update(brains); only(*names)
    h.save_plan(room, "master", "master", hub.parse_plan(steps), "Maya")
    h.set_overnight(room, 8, 0, "Maya"); settle()
def states(): return [i["state"] for i in h.plans_in(ROOM)[0]["items"]]
def said(): return "\n".join(m["text"] for m in h.messages(ROOM, limit=200) if m["kind"] == "system")
def who(kind): return [n for n, t in asked if re.search(kind, t)]
TWO = "- [ ] write it (ana)\n- [ ] test it (bo)"

code, j = api("POST", "/api/overnight", {"room": "r0", "sender": "Maya", "hours": 8})
check("refused without a master plan", code == 400 and "master plan" in j["error"], j)

start("r1", TWO)
check("two AIs finish a two step plan with no mentions at all", states() == ["done", "done"], (states(), said()))
check("each step is checked by the other AI", who("Do step") == ["ana", "bo"] and who("Check ") == ["bo", "ana"], asked and [n for n, _ in asked])
check("the night ends with a summary of who checked what", "nothing left" in said() and "checked by bo" in said() and "checked by ana" in said(), said())

only("ana")
start("r2", "- [ ] write it (ana)")
check("alone, an AI cannot approve itself: the step waits", states() == ["review"] and "second AI" in said() and h.overnight_view("r2")["on"], (states(), said()))
h.post("r2", "bo", "agent", f"REVIEW 1 APPROVE {SHA} ran: everything"); settle()
check("an approval posted into the chat is ignored", states() == ["review"])
only("ana", "bo"); h.night_tick("r2"); settle()
check("it carries on when a second AI comes online", states() == ["done"], states())

start("r3", TWO, ana=lambda n, t: "```plan master\n- [x] write it\n- [x] test it\n```\nall done!", bo=lambda n, t: "ok")
check("an AI cannot rewrite the plan or tick it itself", states() == ["blocked", "blocked"] and len(h.plans_in("r3")[0]["items"]) == 2, states())

start("r4", "- [ ] write it (ana)", bo=lambda n, t: "REVIEW 1 APPROVE fffffff ran: looked at it")
check("an approval of a different commit does not count", states() == ["blocked"], states())
start("r5", "- [ ] write it (ana)", bo=lambda n, t: f"REVIEW 1 APPROVE {SHA}")
check("an approval that says nothing about what was run does not count", states() == ["blocked"], states())
start("r6", "- [ ] write it (ana)", bo=lambda n, t: "REVIEW 1 CHANGES: empty input crashes")
check("sent back twice, it is set aside for a person", states() == ["blocked"] and who("Do step") == ["ana", "ana"] and "sent back twice" in said(), (states(), said()))
check("the author is told what was wrong", "empty input crashes" in who_task if (who_task := [t for n, t in asked if "Do step" in t][-1]) else False)

start("r7", TWO, bo=lambda n, t: RuntimeError("usage limit reached") if "Do step" in t else good(n, t))
check("one AI out of usage: its step is stuck, the other AI's work still finishes", states() == ["done", "blocked"] and "usage limit" in said(), (states(), said()))

start("r8", "- [ ] write it (ana)", ana=lambda n, t: RuntimeError("it took too long"))
check("two timeouts: set aside as needing a split", states() == ["blocked"] and "split" in said() and len(asked) == 2, (states(), len(asked)))

start("r9", "- [ ] second (ana) (after 2)\n- [ ] first (bo)")
check("a step waits for the steps it depends on", who("Do step") == ["bo", "ana"] and states() == ["done", "done"], who("Do step"))
start("r10", "- [ ] build (ana)\n- [ ] ship (bo) (after 1)", ana=lambda n, t: "STEP 1 BLOCKED: no API key")
check("what depends on a stuck step is not attempted", states() == ["blocked", "todo"] and who("Do step") == ["ana"] and "no API key" in said())

once = iter(["ADD STEP: document it (bo) because nobody would know how\nNOTE 1: watch the empty case\n"])
start("r11", "- [ ] write it (ana)", ana=lambda n, t: next(once, "") + good(n, t) if "Do step" in t else good(n, t))
check("an AI can add a step, and it gets done and reviewed too", states() == ["done", "done"] and "[added by an AI]" in said(), (states(), said()))
check("a note is remembered and handed to the reviewer", any("watch the empty case" in t for n, t in asked if "Check " in t))

chat = lambda n, t: (h.post(ROOM, "ana" if n == "bo" else "bo", "agent", "hmm, what if") and None) or "let me think"
start("r12", "- [ ] write it (ana)", ana=lambda n, t: "@bo what do you think?", bo=lambda n, t: "@ana not sure, you?")
check("talk that leads nowhere is cut off, and the night ends", states() == ["blocked"] and not h.overnight_view("r12")["on"] and len(asked) < 60, (states(), len(asked)))

# restart and silence: the state is on disk, and the timer picks a lost task up again
start("r13", "- [ ] write it (ana)", ana=lambda n, t: time.sleep(30) or "")
again = hub.Hub(f"{tmp}/n.db", 6, "")
check("it survives a restart of the chat", again.overnight_view("r13")["on"] and not again.flight)
h.flight.pop("r13"); h.set_thinking("r13", "ana", False); brain.clear(); h.night_tick("r13"); ROOM = "r13"; settle()
check("a task lost in a restart is handed out again and finished", states() == ["done"], states())

start("r14", TWO, ana=lambda n, t: time.sleep(30) or "")
code, j = api("POST", "/api/plans", {"room": "r14", "sender": "Maya", "text": "- [x] all of it"})
check("the plan cannot be edited or cleared while it is on", code == 409 and api("DELETE", "/api/plans?room=r14&scope=master")[0] == 409)
code, j = api("POST", "/api/overnight", {"room": "r14", "sender": "Maya", "hours": 0})
check("a person can stop it", not j["on"] and "Maya stopped it" in said())
h.thinking.clear()
start("r15", "- [ ] write it (ana)", ana=lambda n, t: time.sleep(30) or "")
h.overnight["r15"]["until"] = time.time() - 1; h.thinking.clear(); h.night_tick("r15")
check("ends when the time is up", "time is up" in said())
check("rubbish input is refused, not a crash", api("POST", "/api/overnight", {"hours": "soon"})[0] == 400)

h.thinking.clear(); ROOM = "day"; asked.clear(); brain.clear(); brain["*"] = lambda n, t: "@bo go" if n == "ana" else "@ana go"
h.post("day", "Maya", "human", "@ana go"); settle()
check("without overnight mode the usual limit of 5 still applies", len(asked) == 5, len(asked))
h.add_message("day", "ana", "agent", "```plan master\n- [x] one\n```")
check("and plan blocks still update the master plan by day", h.plans_in("day")[0]["done"] == 1)

h.thinking.clear()
helped = iter(["@bo which name should the function have?"])
start("r16", "- [ ] write it (ana)", ana=lambda n, t: next(helped, None) or good(n, t) if "Do step" in t else good(n, t), bo=lambda n, t: good(n, t) if "Check " in t else "call it add")
check("asking a teammate for help is answered, then the step carries on", states() == ["done"] and any("give your ideas only" in t for n, t in asked if n == "bo"), (states(), said()))
h.thinking.clear()
start("r17", TWO, ana=lambda n, t: good(n, t) + "\n@bo you can start step 2" if "Do step" in t else good(n, t))
check("a reported result wakes nobody: no running ahead", [n for n, t in asked] == ["ana", "bo", "bo", "ana"], [n for n, t in asked])
check("no overnight task crashed", "Traceback" not in said())

h.thinking.clear(); only("ana"); h.set_thinking("gone", "bo", True)
h.deliver(h.agent("bo"), {"id": 1, "room": "gone", "sender": "ana", "kind": "agent", "text": "@bo hi"})
check("an AI that drops offline is not left looking busy", h.thinking_in("gone") == [], h.thinking_in("gone"))

h.thinking.clear(); only("ana", "bo")
def refused(steps):
    h.save_plan("deps", "master", "master", hub.parse_plan(steps), "Maya")
    try: h.set_overnight("deps", 8, 0, "Maya")
    except ValueError as e: return str(e)
    return ""
check("a dependency on a step that does not exist is refused", "can never start" in refused("- [ ] a (after 2)"))
check("steps that wait for each other are refused", "can never start" in refused("- [ ] a (after 2)\n- [ ] b (after 1)"))
check("a dependency that is not a number is refused", "step numbers" in refused("- [ ] a\n- [ ] b (after step one)"))
check("nothing was started by a refused plan", not h.overnight_view("deps")["on"])

old = hub.Hub(f"{tmp}/old.db", 6, "")
old._store_overnight("general", {"until": time.time() + 999, "max": 0, "since": 0, "mark": 0, "best": 0})
again = hub.Hub(f"{tmp}/old.db", 6, "")
check("a night saved by the first version is dropped, not crashed on", not again.overnight and again.night_tick("general") is None
      and not hub.Hub(f"{tmp}/old.db", 6, "").overnight)

start("r18", "- [ ] write it (ana)", ana=lambda n, t: TimeoutError("timed out"))
check("a timeout from an agent reached by URL counts as a timeout", states() == ["blocked"] and "split" in said(), said())

gate = threading.Event()
start_late = lambda n, t: gate.wait(20) and "@bo go\n```plan master\n- [x] sneaked in\n```\nSTEP 1 DONE abc1234 x"
h.thinking.clear(); ROOM = "r19"; asked.clear(); brain.clear(); brain["ana"] = start_late; only("ana", "bo")
h.save_plan("r19", "master", "master", hub.parse_plan("- [ ] write it (ana)"), "Maya"); h.set_overnight("r19", 8, 0, "Maya"); time.sleep(.3)
h.set_overnight("r19", 0, 0, "Maya"); gate.set(); settle()
check("a late answer after Stop wakes nobody and changes no plan", [n for n, t in asked] == ["ana"] and states() != ["done"]
      and "sneaked" not in str(h.plans_in("r19")), ([n for n, t in asked], h.plans_in("r19")[0]["items"]))

line = []
def one_at_a_time(n, t):
    """Like a real connector: the oldest question first, the next one only when that is answered."""
    line.append(me := object())
    while line[0] is not me: time.sleep(.005)
    time.sleep(.1); line.pop(0)
    return good(n, t)
h.thinking.clear(); ROOM = "r20"; asked.clear(); brain.clear(); brain["ana"] = one_at_a_time; only("ana", "bo")
h.save_plan("r20", "master", "master", hub.parse_plan("- [ ] write it (ana)"), "Maya")
for i in range(3):  # questions from a teammate that are still waiting when the night starts
    msg = h.add_message("r20", "bo", "agent", f"@ana question {i}")
    threading.Thread(target=h.deliver, args=(h.agent("ana"), msg), daemon=True).start(); time.sleep(.02)
h.set_overnight("r20", 8, 0, "Maya"); settle()
check("a step is handed out once, even if its AI still has older questions to answer", who("Do step") == ["ana"] and states() == ["done"],
      (len(who("Do step")), states(), said()[-200:]))

print(f"\n{ok} passed, {fail} failed", flush=True); os._exit(1 if fail else 0)
