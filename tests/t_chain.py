"""How long two AIs can keep answering each other before the chat pauses them: five by day, twenty overnight.
The hub is real; the AIs are functions that always have something new to say."""
import hashlib, itertools, os, sys, tempfile, threading, time
SVC = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, SVC); sys.dont_write_bytecode = True
import hub

tmp = tempfile.mkdtemp(prefix="chain-"); PORT = 8874; ok = fail = 0
def check(name, cond, extra=""):
    global ok, fail
    ok += bool(cond); fail += not cond
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if (extra and not cond) else ""), flush=True)

h, srv = hub.serve(PORT, "127.0.0.1", db=f"{tmp}/c.db")
threading.Thread(target=srv.serve_forever, daemon=True).start()
for n in ("ana", "bo"):
    h.save_agent(n, "", {"name": n, "description": n}, "connected")
    h.online[n] = {"seen": time.time() + 1e9}
asked = []
counter = itertools.count()
def ana(n, t):  # always asks bo something new, but never mentions anyone else
    return "@bo " + hashlib.md5(f"ask {next(counter)}".encode()).hexdigest()
def bo(n, t):  # always answers with something new, mentioning nobody
    return "Idea " + hashlib.md5(f"answer {next(counter)}".encode()).hexdigest() + " for the plan."
brain = {"ana": ana, "bo": bo}
def answer(name, request, meta=None):
    asked.append(name)
    return {"result": {"kind": "message", "role": "agent", "parts": [{"kind": "text", "text": brain[name](name, "")}]}}
h.send_to_connected = answer

def run(room, expect, label, overnight):
    if overnight:
        h.add_message(room, "ana", "agent", "```plan master\n- [ ] Brainstorm the idea\n```")
        h.set_overnight(room, 8, 0, "Maya")
    h.post(room, "me", "human", "@ana start brainstorming with @bo")
    end = time.time() + 480
    while time.time() < end:
        if any("Agents paused after" in m["text"] for m in h.messages(room, limit=500) if m["kind"] == "system"):
            break
        time.sleep(0.5)
    time.sleep(3)
    msgs = h.messages(room, limit=500)
    agent_before_pause = 0
    for m in msgs:
        if m["kind"] == "system" and m["text"].startswith("Agents paused after"):
            break
        if m["kind"] == "human":
            agent_before_pause = 0  # the hub counts from the last person's message
        if m["kind"] == "agent":
            agent_before_pause += 1
    paused = any(m["kind"] == "system" and m["text"].startswith("Agents paused after") for m in msgs)
    check(f"{label}: the chat pauses", paused, f"agent messages so far {agent_before_pause}")
    # never early; answers that were already being written when the limit was reached still land
    check(f"{label}: the pause comes at {expect} AI messages", expect <= agent_before_pause <= expect + 4, f"got {agent_before_pause}")

run("day", 5, "daytime", overnight=False)
run("night", 20, "overnight", overnight=True)
print(f"\n{ok} passed, {fail} failed", flush=True)
os._exit(bool(fail))
