"""An AI can send files back: they are attached to its reply, and a missing file still lets the reply post."""
import os, sys, tempfile, threading, time
SVC = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, SVC); sys.dont_write_bytecode = True
import hub

tmp = tempfile.mkdtemp(prefix="filesout-"); PORT = 8875; ok = fail = 0
def check(name, cond, extra=""):
    global ok, fail
    ok += bool(cond); fail += not cond
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if (extra and not cond) else ""), flush=True)

h, srv = hub.serve(PORT, "127.0.0.1", db=f"{tmp}/f.db")
threading.Thread(target=srv.serve_forever, daemon=True).start()
h.save_agent("ana", "", {"name": "ana", "description": "ana"}, "connected")
h.online["ana"] = {"seen": time.time() + 1e9}
send = {"ids": []}
def answer(name, request, meta=None):
    res = {"kind": "message", "role": "agent", "parts": [{"kind": "text", "text": "Here is the file."}]}
    if send["ids"]:
        res["attachments"] = list(send["ids"])
    return {"result": res}
h.send_to_connected = answer

def ana_messages(room):
    return [m for m in h.messages(room, limit=50) if m["sender"] == "ana" and m["kind"] == "agent"]

first = h.upload_start("note.txt", 5, "text/plain", "r9")
uid = first["id"]
h.upload_chunk(uid, 0, b"hello")
send["ids"] = [uid]
h.post("r9", "me", "human", "@ana send me the file")
time.sleep(3)
got = ana_messages("r9")
check("the reply carries the file", got and any(a.get("name") == "note.txt" for a in (got[-1].get("attachments") or [])), str(got[-1:])[:200] if got else "no reply")

send["ids"] = ["doesnotexist"]
h.post("r9", "me", "human", "@ana send another")
time.sleep(3)
got = ana_messages("r9")
notes = [m["text"] for m in h.messages("r9", limit=50) if m["kind"] == "system"]
check("a missing file still posts the reply", len(got) >= 2 and got[-1]["text"] == "Here is the file.", str(len(got)))
check("the room is told a file could not be attached", any("could not be attached" in t for t in notes), str(notes)[:200])

print(f"\n{ok} passed, {fail} failed")
srv.shutdown()
