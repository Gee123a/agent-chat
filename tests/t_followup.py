"""Answering an AI without its @name: the message goes to the AI that just answered you, and to nobody else."""
import os, sys, tempfile, threading, time
SVC = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, SVC); sys.dont_write_bytecode = True
import hub

tmp = tempfile.mkdtemp(prefix="futest-"); ok = fail = 0
def check(name, cond, extra=""):
    global ok, fail
    ok += bool(cond); fail += not cond
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if (extra and not cond) else ""), flush=True)

h, srv = hub.serve(8874, "127.0.0.1", db=f"{tmp}/a.db")
threading.Thread(target=srv.serve_forever, daemon=True).start()
for n in ("ana", "bo"):
    h.save_agent(n, "", {"name": n, "description": n}, "connected")
    h.online[n] = {"seen": time.time() + 1e9}
asked = []
def answer(name, request, meta=None):
    asked.append((name, request["params"]["message"]["parts"][0]["text"]))
    return {"result": {"kind": "message", "role": "agent", "parts": [{"kind": "text", "text": f"Answer {len(asked)}. Show it here?"}]}}
h.send_to_connected = answer

def say(room, who, text, **kw):
    """Post, then return the names of the AIs it woke."""
    asked.clear()
    h.post(room, who, "human", text, **{"page": True, **kw})
    time.sleep(1.2)
    return [n for n, t in asked]

check("a message with no AI before it wakes nobody", say("a", "ivan", "hello") == [])
check("an @name wakes that AI", say("a", "ivan", "@ana where is the picture?") == ["ana"])
check("the answer without an @name goes back to it", say("a", "ivan", "iya disini") == ["ana"], asked)
check("the AI gets the words", "iya disini" in asked[0][1])
check("the saved message stays as typed", any(m["text"] == "iya disini" for m in h.messages("a", limit=20)))
check("it keeps going", say("a", "ivan", "and the other one?") == ["ana"])
check("text copied in from the Claude app is not asked twice", say("a", "ivan", "typed in the app", page=False) == [])
check("naming another AI wakes only that one", say("a", "ivan", "@bo and you?") == ["bo"])
check("then the newest one is the one spoken to", say("a", "ivan", "ok go on") == ["bo"])
check("someone else joining in wakes nobody", say("a", "niki", "nice") == [])
check("after someone else wrote, it needs an @name", say("a", "ivan", "yes right") == [])
say("b", "ivan", "@ana hi")
last = h.messages("b", limit=5)[-1]
check("a quote with the @name taken out wakes nobody", say("b", "ivan", "noted", reply_to=last["id"]) == [])
check("naming a person wakes nobody", say("b", "ivan", "@niki look") == [])
say("c", "ivan", "@ana hi")
with h.lock:
    h.db.execute("UPDATE messages SET ts=ts-? WHERE room='c'", (hub.FOLLOW_UP_SECS + 5,)); h.db.commit()
check("an old answer is not picked up again", say("c", "ivan", "good morning") == [])

print(f"\n{ok} passed, {fail} failed", flush=True)
os._exit(bool(fail))
