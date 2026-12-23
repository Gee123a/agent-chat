"""Start overnight mode works even when the page sends no hours; Stop still stops."""
import os, sys, tempfile, threading, time, json, queue, urllib.request
SVC = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, SVC); sys.dont_write_bytecode = True
import hub
tmp = tempfile.mkdtemp(prefix="nightstart-"); PORT = 8879; ok = fail = 0
def check(name, cond, extra=""):
    global ok, fail
    ok += bool(cond); fail += not cond
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if (extra and not cond) else ""), flush=True)
h, srv = hub.serve(PORT, "127.0.0.1", db=f"{tmp}/n.db")
threading.Thread(target=srv.serve_forever, daemon=True).start()
for n in ("a-ai", "b-ai"):
    h.save_agent(n, "", {"name": n, "description": n}, "connected"); h.online[n] = {"queue": queue.Queue(), "seen": 9e12, "session": "x"}
h.save_plan("r1", "master", "master", {"title": "t", "size": "normal", "items": [{"text": "do it (a-ai)", "state": "todo", "size": None}]}, "x")
def post(body):
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}/api/overnight", data=json.dumps({"room": "r1", "sender": "me", **body}).encode(), method="POST", headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req) as r: return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e: return e.code, json.loads(e.read())
st, v = post({"stop": False, "hours": 0})
check("Start with an empty hours box still starts it (8 hours)", st == 200 and v["on"] and 7.9 * 3600 < v["until"] - v["now"] <= 8 * 3600 + 5, (st, v))
st, v = post({"stop": True, "hours": 8})
check("Stop stops it, whatever hours says", st == 200 and not v["on"], (st, v))
st, v = post({"stop": False, "hours": 4})
check("Start with 4 hours uses 4", st == 200 and v["on"] and 3.9 * 3600 < v["until"] - v["now"] <= 4 * 3600 + 5, (st, v))
post({"stop": True})
st, v = post({"hours": 0})
check("an older page (no stop flag): hours 0 still means stop and starts nothing", st == 200 and not v["on"], (st, v))
st, v = post({"hours": 6})
check("an older page: hours 6 still starts", st == 200 and v["on"], (st, v))
print(f"\n{ok} passed, {fail} failed", flush=True)
os._exit(bool(fail))
