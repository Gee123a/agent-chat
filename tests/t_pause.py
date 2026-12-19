"""Pausing a room stops the AIs from talking to each other but not from answering people; Resume carries on.
Also the list of files in a room, and a status line with the answer below it. The hub is real; the AIs are functions."""
import json, os, sys, tempfile, threading, time, urllib.error, urllib.request
SVC = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, SVC); sys.dont_write_bytecode = True
import hub

tmp = tempfile.mkdtemp(prefix="pause-"); PORT = 8876; ok = fail = 0
def check(name, cond, extra=""):
    global ok, fail
    ok += bool(cond); fail += not cond
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if (extra and not cond) else ""), flush=True)
def wait_for(fn, timeout=8):
    end = time.time() + timeout
    while time.time() < end and not fn(): time.sleep(0.1)
    return fn()
def api(path, body=None):
    r = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}", json.dumps(body).encode() if body is not None else None, {"Content-Type": "application/json"})
    try: return 200, json.load(urllib.request.urlopen(r, timeout=30))
    except urllib.error.HTTPError as e: return e.code, json.load(e)

h, srv = hub.serve(PORT, "127.0.0.1", db=f"{tmp}/p.db")
threading.Thread(target=srv.serve_forever, daemon=True).start()
for n in ("ana", "bo"):
    h.save_agent(n, "", {"name": n, "description": n}, "connected"); h.online[n] = {"seen": time.time() + 1e9}
asked, brain = [], {}
def answer(name, request, meta=None):
    text = request["params"]["message"]["parts"][0]["text"]; asked.append((name, text))
    return {"result": {"kind": "message", "role": "agent", "parts": [{"kind": "text", "text": brain.get(name, lambda t: "[no reply]")(text)}]}}
h.send_to_connected = answer
woken = lambda name: [t for n, t in asked if n == name]

# pause
check("a room starts unpaused", api("/api/poll?room=r1&after=-1")[1]["paused"] is False)
check("pausing works", api("/api/rooms/pause", {"room": "r1", "paused": True, "sender": "Maya"})[0] == 200 and api("/api/poll?room=r1&after=-1")[1]["paused"] is True)
api("/api/rooms/pause", {"room": "r1", "paused": True, "sender": "Maya"})
check("the room is told once", sum("paused the AIs" in m["text"] for m in h.messages("r1")) == 1)
brain["ana"] = lambda t: "@bo what do you think?" if "start" in t else "[no reply]"
brain["bo"] = lambda t: "Looks fine to me."
h.post("r1", "Maya", "human", "@ana start")
check("a paused AI still answers a person", wait_for(lambda: any(m["sender"] == "ana" for m in h.messages("r1"))))
time.sleep(1)
check("but does not wake another AI", not woken("bo"), asked)
check("a pause survives a restart of the chat", "r1" in hub.Hub(f"{tmp}/p.db", 5, "").paused)
check("other rooms are not paused", "r2" not in h.paused)
api("/api/rooms/pause", {"room": "r1", "paused": False, "sender": "Maya"})
check("Resume delivers what was waiting", wait_for(lambda: len(woken("bo")) == 1), asked)
check("and the conversation goes on from there", wait_for(lambda: any("Automatic reply" in t for t in woken("ana"))), asked)

# Resume also lifts the pause that comes after five AI messages in a row
for i in range(5): h.add_message("r3", "bo", "agent", f"update {i}")
asked.clear(); h.post("r3", "ana", "agent", "@bo hello"); time.sleep(0.6)
check("five in a row still stops the AIs", not woken("bo"))
h.set_paused("r3", True, "Maya"); h.set_paused("r3", False, "Maya")
h.post("r3", "ana", "agent", "@bo hello again")
check("after Resume they can talk again", wait_for(lambda: woken("bo")), asked)

# overnight mode and pausing don't mix
h.add_message("n", "Maya", "human", "```plan master\n- [ ] one\n```")
h.set_paused("n", True, "Maya"); h.set_overnight("n", 8, 0, "Maya")
check("starting overnight mode lifts a pause", "n" not in h.paused)
code, j = api("/api/rooms/pause", {"room": "n", "paused": True, "sender": "Maya"})
check("pausing during overnight mode points to Stop", code == 400 and "Plans" in j["error"], j)
h.set_overnight("n", 0, 0, "Maya")

# a status line alone wakes nobody; with the answer below it, it is an answer
for room, text, wakes in (("s1", "[status] Looking now.", False), ("s2", "[status] Looking now.\n\nIt is 42.", True)):
    asked.clear(); brain["bo"] = lambda t, text=text: text; brain["ana"] = lambda t: "[no reply]"
    h.post(room, "ana", "agent", "@bo what is it?")
    wait_for(lambda: any(m["sender"] == "bo" for m in h.messages(room))); got = wait_for(lambda: woken("ana"), 2)
    check(f"{'an answer under a status line wakes the asker' if wakes else 'a status line alone wakes nobody'}", bool(got) == wakes, asked)
    check("the marker is never shown", not any("[status]" in m["text"] for m in h.messages(room)))

# files in a room
def upload(name, data, kind, room):
    uid = h.upload_start(name, len(data), kind, room)["id"]; h.upload_chunk(uid, 0, data); return uid
one, two = upload("a.txt", b"first", "text/plain", "f"), upload("b.pdf", b"second", "application/pdf", "f")
h.add_message("f", "Maya", "human", "no file here")
h.post("f", "Maya", "human", "", attach_ids=[one]); h.post("f", "ana", "agent", "here", attach_ids=[two])
files = api("/api/room-files?room=f")[1]
check("a room lists its files, newest first", [(f["name"], f["sender"]) for f in files] == [("b.pdf", "ana"), ("a.txt", "Maya")], files)
(h.upload_dir / one / "data").unlink()
check("cleared files drop off the list", [f["name"] for f in api("/api/room-files?room=f")[1]] == ["b.pdf"])
check("another room's list is empty", api("/api/room-files?room=r1")[1] == [])

print(f"\n{ok} passed, {fail} failed", flush=True)
os._exit(bool(fail))
