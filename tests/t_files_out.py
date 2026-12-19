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

# the connector's side: whatever an AI saves in the folder it is given ends up on its reply
import types, connect
connect.OUTBOX = f"{tmp}/outbox"
connect.WORK["args"] = types.SimpleNamespace(hub=f"http://127.0.0.1:{PORT}", key="", name="ana")
folders = []
class Maker:
    """An AI that saves the given files in its outbox and says one line."""
    def __init__(self, files): self.files = files
    def run(self, system, user, room, on_event=None):
        folder = system.split("save it in this folder: ")[1].split("\n")[0]
        folders.append(folder)
        for name, data in self.files.items(): open(os.path.join(folder, name), "wb").write(data)
        return "Made it."
def ask(files):
    return connect.answer_a2a({"id": 1, "method": "message/send", "params": {"message": {
        "parts": [{"kind": "text", "text": "@ana make a file"}], "metadata": {"room": "r10", "sender": "me", "senderKind": "human"}}}}, "ana", "", Maker(files))
big = os.urandom(300_000)
h.send_to_connected = lambda name, request, meta=None: ask({"chart.png": big, "report.pdf": b"%PDF-1.4 x"})
h.post("r10", "me", "human", "@ana make a file")
end = time.time() + 15
while time.time() < end and not ana_messages("r10"): time.sleep(0.2)
atts = {a["name"]: a for a in (ana_messages("r10") or [{}])[-1].get("attachments") or []}
check("files an AI saves arrive on its reply, with the right types", {n: a["type"] for n, a in atts.items()} == {"chart.png": "image/png", "report.pdf": "application/pdf"}, atts)
check("a file arrives byte for byte", "chart.png" in atts and (h.upload_dir / atts["chart.png"]["id"] / "data").read_bytes() == big)
check("the folder is cleaned up after sending", folders and not os.path.exists(folders[-1]))
res = ask({"empty.txt": b""})["result"]
check("a file that can't be sent is named in the reply and kept", "empty.txt" in res["parts"][0]["text"] and os.path.exists(folders[-1]) and "attachments" not in res, res)

print(f"\n{ok} passed, {fail} failed", flush=True)
os._exit(bool(fail))
