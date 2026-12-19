"""Automatic replies between AIs: an answer wakes the AI that asked, repeats stop, "nothing to add" is said,
five in a row pauses the chat, and a person's message starts it again. The hub is real; the AIs are functions."""
import json, os, sys, tempfile, threading, time
SVC = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, SVC); sys.dont_write_bytecode = True
import hub

tmp = tempfile.mkdtemp(prefix="awtest-"); PORT = 8873; ok = fail = 0
def check(name, cond, extra=""):
    global ok, fail
    ok += bool(cond); fail += not cond
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if (extra and not cond) else ""), flush=True)

h, srv = hub.serve(PORT, "127.0.0.1", db=f"{tmp}/a.db")
threading.Thread(target=srv.serve_forever, daemon=True).start()
for n in ("ana", "bo"):
    h.save_agent(n, "", {"name": n, "description": n}, "connected")
    h.online[n] = {"seen": time.time() + 1e9}
asked, brain = [], {}
def answer(name, request, meta=None):
    task = request["params"]["message"]["parts"][0]["text"]
    asked.append((name, task))
    reply = brain.get(name, lambda n, t: "[no reply]")(name, task)
    return {"result": {"kind": "message", "role": "agent", "parts": [{"kind": "text", "text": reply}]}}
h.send_to_connected = answer

def wait_for(fn, timeout=12):
    end = time.time() + timeout
    while time.time() < end:
        if fn(): return True
        time.sleep(0.2)
    return fn()
def system_lines(room):
    return [m["text"] for m in h.messages(room, limit=200) if m["kind"] == "system"]

# 1. ana asks bo; bo answers without mentioning ana -> ana is woken with the answer
brain["ana"] = lambda n, t: "@bo what ideas do you have?" if "brainstorm" in t else "[no reply]"
brain["bo"] = lambda n, t: "Idea one: short notes." if "brainstorm" in t else "Idea two: a shared list."
h.post("r1", "me", "human", "@ana brainstorm with @bo")
check("an answer wakes the AI that asked", wait_for(lambda: any(n == "ana" and "Automatic reply" in t for n, t in asked)), str(asked[-3:])[:200])

# 2. the same AI repeating its last answer does not wake the asker again
before = len([1 for n, t in asked if n == "ana" and "Automatic reply" in t])
h.post("r2", "ana", "agent", "@bo any more ideas?")
wait_for(lambda: any(n == "bo" for n, t in asked if False) or len([1 for n, t in asked if n == "ana"]) >= 0)
time.sleep(4)
h.post("r2", "ana", "agent", "@bo any more ideas?")
time.sleep(4)
check("a repeat of the same answer is not sent back", any("repeated itself" in s for s in system_lines("r2")) or
      len([1 for n, t in asked if n == "ana" and "Automatic reply" in t]) == before + 1, str(system_lines("r2"))[:200])

# 2b. a [status] line from the AI that was asked does not wake the asker
brain["bo"] = lambda n, t: "[status] Checking the repo now." if "status please" in t else "[no reply]"
asked.clear()
h.post("r5", "ana", "agent", "@bo status please")
time.sleep(4)
check("a status line wakes nobody", not any(n == "ana" for n, t in asked), str(asked)[:200])
check("a status line is shown without its marker", any(m["text"] == "Checking the repo now." for m in h.messages("r5", limit=20)))

# 2c. an answer that only differs in one sentence is not a repeat, so the asker is still woken
base = "Here is a longer answer about the plan: " + " ".join(f"point {i} about the schedule and the people" for i in range(6)) + "."
brain["bo"] = lambda n, t: base if "near" not in t else base.replace("point 3 about the schedule and the people", "a new point three about budgets and travel")
asked.clear()
h.post("r6", "ana", "agent", "@bo first")
time.sleep(3)
h.post("r6", "ana", "agent", "@bo near")
time.sleep(4)
check("a near-identical answer is not blocked", sum(1 for n, t in asked if n == "ana" and "Automatic reply" in t) >= 2, str(asked)[:200])

# 3. "nothing to add" is said in the room
brain["bo"] = lambda n, t: "[no reply]"
h.post("r3", "ana", "agent", "@bo quick question")
check("nothing to add is said in the room", wait_for(lambda: any("had nothing to add to ana" in s for s in system_lines("r3"))), str(system_lines("r3"))[:200])

# 4. five AI messages in a row pause the chat; a person's message starts it again
brain["bo"] = lambda n, t: "[no reply]"
for i in range(5):
    h.add_message("r4", "bo", "agent", f"status update {i}")
asked.clear()
h.post("r4", "ana", "agent", "@bo are you there")
check("five in a row pauses the chat", wait_for(lambda: any("Agents paused after 5" in s for s in system_lines("r4"))))
check("a paused chat wakes nobody", not any(n == "bo" for n, t in asked))
h.post("r4", "me", "human", "carry on")
asked.clear()
h.post("r4", "ana", "agent", "@bo carry on please")
check("a person's message starts it again", wait_for(lambda: any(n == "bo" for n, t in asked)))

# 6. the hourly limit survives a restart of the chat
msg = {"sender": "ana", "kind": "agent", "text": "a question", "room": "r7", "id": 1}
reply = {"sender": "bo", "kind": "agent", "text": "an answer that names nobody", "room": "r7", "id": 2, "quote": None}
with h.lock:
    h.db.executemany("INSERT INTO auto_wakes(room, ts) VALUES(?, ?)", [("r7", time.time())] * hub.ROOM_WAKES_PER_HOUR)
    h.db.commit()
check("a full hour blocks the automatic wake", h.auto_route(msg, reply) is reply)
h2 = hub.Hub(f"{tmp}/a.db", 5, "")
check("the limit still holds after a restart", h2.auto_route(msg, reply) is reply)
check("another room is not affected", h2.auto_route(dict(msg, room="r8"), dict(reply, room="r8")) is not reply)

print(f"\n{ok} passed, {fail} failed", flush=True)
os._exit(bool(fail))
