"""Overnight mode: AIs keep going while the master plan moves, and stop when it doesn't."""
import json, os, sys, tempfile, time, threading, urllib.error, urllib.request
SVC = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, SVC); sys.dont_write_bytecode = True
import hub, connect

tmp = tempfile.mkdtemp(prefix="actest-"); PORT = 8872; ok = fail = 0
def check(name, cond, extra=""):
    global ok, fail
    ok += bool(cond); fail += not cond
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if (extra and not cond) else ""))

h, srv = hub.serve(PORT, "127.0.0.1", db=f"{tmp}/n.db")
threading.Thread(target=srv.serve_forever, daemon=True).start()
woken = []
h.agent = lambda n: {"name": n, "mode": "connected", "card": "{}"} if n in ("a", "b") else None
h.is_member = lambda room, n: True
h.deliver = lambda agent, msg: woken.append(agent["name"])

def api(path, body=None):
    r = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}", json.dumps(body).encode() if body is not None else None, {"Content-Type": "application/json"})
    try: return 200, json.load(urllib.request.urlopen(r, timeout=10))
    except urllib.error.HTTPError as e: return e.code, json.load(e)
def say(who="a", text="@b your turn"):
    """An AI's message, routed at once. True if it woke the other one."""
    before = len(woken); h.route(h.add_message("general", who, "agent", text))
    for _ in range(50):
        if len(woken) > before: return True
        time.sleep(.01)
    return False
def chain(n):
    """Up to n AI messages; like the real chat, it ends as soon as one wakes nobody. How many woke someone."""
    for i in range(n):
        if not say(): return i
    return n
def plan(done, total=40, by="a"):
    body = "\n".join(f"- [{'x' if i < done else ' '}] step {i}" for i in range(total))
    h.save_plan("general", "master", "master", hub.parse_plan(body), by)
def systems(): return [m["text"] for m in h.messages("general", limit=200) if m["kind"] == "system"]
start = lambda **kw: api("/api/overnight", {"room": "general", "sender": "Maya", "hours": 8, **kw})

code, j = start(); check("refused without a master plan", code == 400 and "master plan" in j["error"], j)
h.add_message("general", "Maya", "human", "go")
check("without overnight mode the usual limit of 6 applies", chain(12) == 5)

plan(0, by="Maya"); code, j = start()
check("turns on when there are open steps", code == 200 and j["on"], j)
check("the AI is told it is overnight", h.a2a_request(h.messages("general")[-1], "b")["params"]["message"]["metadata"]["overnight"] is True)
check("its prompt says how to hand over", "Overnight mode is on" in connect.build_prompt("b", "", "x", {"overnight": True})[1])
ran = 0
for step in range(1, 13):
    ran += chain(10); plan(step)
check("120 messages that keep finishing steps all go through", ran == 120, ran)
ran = chain(30)
check("stops after 20 messages with no new step", ran == hub.OVERNIGHT_STALL - 1 and not h.overnight_view("general")["on"], ran)
check("and says why, with no second pause notice", "without a new step" in systems()[-1], systems()[-1])

h.add_message("general", "Maya", "human", "again"); start()
chain(15)
plan(11); plan(12)
check("unticking and ticking a step again does not count", chain(10) == 4)

h.add_message("general", "Maya", "human", "again"); start(max=8)
check("the maximum you set is obeyed", chain(15) == 7 and "maximum" in systems()[-1])

h.add_message("general", "Maya", "human", "again"); start()
plan(40)
check("ends when every step is done", not h.overnight_view("general")["on"] and "every step" in systems()[-1], systems()[-1])

plan(1, by="Maya"); start(); h.overnight["general"]["until"] = time.time() - 1
check("ends when the time is up", not say() and "time is up" in systems()[-1])
start(); code, j = api("/api/overnight", {"room": "general", "sender": "Maya", "hours": 0})
check("a person can stop it", not j["on"] and "Maya stopped it" in systems()[-1])
start(); check("it survives a restart of the chat", hub.Hub(f"{tmp}/n.db", 6, "").overnight_view("general")["on"])
check("rubbish input is refused, not a crash", api("/api/overnight", {"hours": "soon"})[0] == 400)

# ---- the real delivery path, with only the AI itself faked
del h.deliver
names = ("ana", "bo")
h.agents = lambda: [{"name": n, "mode": "connected", "card": "{}"} for n in names]
h.agent = lambda n: next((a for a in h.agents() if a["name"] == n), None)
h.online = {n: {} for n in names}
script, asked = [], []
def answer(name, request, meta=None):
    asked.append(name)
    reply = script.pop(0) if script else "[no reply]"
    if reply == "boom": raise RuntimeError("usage limit")
    return {"result": {"kind": "message", "role": "agent", "parts": [{"kind": "text", "text": reply}]}}
h.send_to_connected = answer
def run(room, steps, *replies, first="@ana go", mode=True):
    """A room with this master plan; Maya starts it; the AIs answer with `replies`. Who was asked, in order."""
    h.save_plan(room, "master", "master", hub.parse_plan(steps), "Maya")
    if mode: h.set_overnight(room, 8, 0, "Maya")
    del asked[:]; script[:] = replies
    h.post(room, "Maya", "human", first)
    seen = -1
    for _ in range(100):
        time.sleep(.1)
        if seen == len(asked) and not h.thinking_in(room): break
        seen = len(asked)
    return list(asked)
def said(room): return [m["text"] for m in h.messages(room, limit=200)]
two = "- [ ] write it (ana)\n- [ ] test it (bo)"
tick = "```plan master\n- [x] write it (ana)\n- [ ] test it (bo)\n```"

got = run("r1", two, tick)
check("a reply that mentions nobody wakes the AI named in the next open step", got[:2] == ["ana", "bo"], got)
check("a plan block in a real reply counts as progress", h.master_progress("r1") == (1, 2))
got = run("r2", "- [ ] write it (ana)", "half way", "nearly")
check("when the next step is its own, it is woken again", got[:3] == ["ana"] * 3, got)
check("a loop that finishes nothing ends", len(got) == hub.OVERNIGHT_STALL + 1 and not h.overnight_view("r2")["on"], len(got))
got = run("r3", two, "boom", "boom", "boom", "boom")
check("three failures in a row end it", len(got) == 3 and "failed to answer" in said("r3")[-1], (got, said("r3")[-1]))
got = run("r4", two, "done talking", mode=False)
check("without overnight mode nobody is woken again", got == ["ana"], got)
h.set_overnight("r4", 8, 0, "Maya"); del asked[:]; h.post("r4", "ana", "agent", "mid-task: still going"); time.sleep(.3)
check("a mid-task update wakes nobody", asked == [])

print(f"\n{ok} passed, {fail} failed"); srv.shutdown(); sys.exit(1 if fail else 0)
