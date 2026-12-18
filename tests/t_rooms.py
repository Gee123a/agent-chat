"""Removing a room needs the owner password, saves a copy first, and leaves other rooms alone."""
import glob, json, os, sqlite3, sys, tempfile, threading, urllib.error, urllib.request
SVC = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, SVC); sys.dont_write_bytecode = True
os.environ.pop("AGENT_CHAT_OWNER_PASSWORD", None)
import hub

tmp = tempfile.mkdtemp(prefix="actest-"); PORT = 8875; ok = fail = 0
def check(name, cond, extra=""):
    global ok, fail
    ok += bool(cond); fail += not cond
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if (extra and not cond) else ""))
h, srv = hub.serve(PORT, "127.0.0.1", db=f"{tmp}/r.db")
threading.Thread(target=srv.serve_forever, daemon=True).start()
def remove(room, password):
    r = urllib.request.Request(f"http://127.0.0.1:{PORT}/api/rooms/remove", json.dumps({"room": room, "password": password}).encode(), {"Content-Type": "application/json"})
    try: return 200, json.load(urllib.request.urlopen(r, timeout=10))
    except urllib.error.HTTPError as e: return e.code, json.load(e)
for room in ("old", "keep", "general"):
    h.add_message(room, "Maya", "human", "hello " + room)
h.save_plan("old", "master", "master", hub.parse_plan("- [ ] x"), "Maya")

code, j = remove("old", "anything")
check("without an owner password set, nothing can be removed", code == 403 and "isn't set up" in j["error"] and "old" in h.rooms(), j)
os.environ["AGENT_CHAT_OWNER_PASSWORD"] = "only-me"
check("a wrong password is refused", remove("old", "guess")[0] == 403 and "old" in h.rooms())
check("odd characters are refused, not a crash", remove("old", "pässword")[0] == 403)
check("#general cannot be removed", remove("general", "only-me")[0] == 400 and h.messages("general"))
h.set_thinking("old", "ana", True)
check("not while an AI is answering there", remove("old", "only-me")[0] == 400)
h.set_thinking("old", "ana", False)
check("the owner removes it", remove("old", "only-me")[0] == 200)
check("its messages and plan are gone", "old" not in h.rooms() and not h.messages("old") and not h.plans_in("old"))
check("other rooms are untouched", h.messages("keep") and h.messages("general"))
copy = glob.glob(f"{tmp}/backups/removed-old-*.db")
check("a copy was saved first", copy and sqlite3.connect(copy[0]).execute("select count(*) from messages where room='old'").fetchone()[0] == 1)
# an AI removed while it was briefly away comes back by itself, in the same rooms
listed = lambda: {a["name"]: a for a in h.agents()}
h.agent_poll("ana", "", "claude", "f", "run-1", device="mac")
h.set_member("keep", "ana", False)
rooms = sorted(h.member_rooms("ana"))
h.remove_agent("ana")
check("removing takes it off the list", "ana" not in listed())
h.agent_poll("ana", "", "claude", "f", "run-1", device="mac")
check("the same connector coming back is listed again", "ana" in listed())
check("in the same rooms", rooms and sorted(h.member_rooms("ana")) == rooms, h.member_rooms("ana"))
try:
    h.agent_poll("ana", "", "claude", "f", "run-2", device="other"); taken = False
except hub.NameTaken:
    taken = True
check("and the name belongs to its computer again", taken)

print(f"\n{ok} passed, {fail} failed", flush=True); os._exit(1 if fail else 0)
