"""Bad requests get an answer, waiting in line costs no time, backups go back two weeks, and long chats fit in a prompt."""
import http.client, json, os, sys, tempfile, threading, time
T = tempfile.mkdtemp(prefix="actest-"); os.environ["HOME"] = T
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import connect, hub
ok = fail = 0
def check(name, cond, extra=""):
    global ok, fail
    if cond: ok += 1
    else: fail += 1
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if (extra and not cond) else ""), flush=True)

h = hub.Hub(f"{T}/s.db", 5, "")
srv = hub.Server(("127.0.0.1", 0), hub.make_handler(h))
threading.Thread(target=srv.serve_forever, daemon=True).start()
def ask(method, path, body=None, headers={}):
    c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=10)
    try:
        c.request(method, path, body, headers); r = c.getresponse()
        return r.status, json.loads(r.read())
    except Exception as e:
        return repr(e), {}

# ---- bad requests
sys.stderr = open(os.devnull, "w")  # the server logs each of these
check("a number that isn't one", ask("GET", "/api/messages?since=abc")[0] == 400)
check("a list where an object belongs", ask("POST", "/api/messages", "[]")[0] == 400)
check("text where a list belongs", ask("POST", "/api/messages", '{"text": 5, "sender": "a"}')[0] == 400)
check("a login that isn't text", ask("POST", "/login", b"password=\xff\xfe")[0] == 400)
check("a negative length", ask("POST", "/api/messages", None, {"Content-Length": "-5"})[0] == 400)
st, j = ask("POST", "/api/messages", json.dumps({"sender": "a", "text": "a" * 3_000_000}))
check("far too big, and it says so", st == 413 and "too big" in j["error"], (st, j))
sys.stderr = sys.__stderr__
check("a normal message still works", ask("POST", "/api/messages", '{"sender": "a", "text": "hi"}')[0] == 201)

# ---- waiting in line
hub.AGENT_TIMEOUT = 2
q = h.agent_poll("bot", "", "claude-code", "", "s1")
out = {}
def send(n):
    try: out[n] = h.send_to_connected("bot", {"n": n}, {"msgId": 1, "room": "general", "agent": "bot"})
    except RuntimeError as e: out[n] = str(e)
ts = [threading.Thread(target=send, args=(n,)) for n in (1, 2, 3)]
for t in ts: t.start(); time.sleep(.05)
first, second, third = q.get(), q.get(), q.get()
time.sleep(1.5); h.task_done(first["taskId"], {"result": {}})
time.sleep(1.5); check("the second question outlives the first one's work", h.task_done(second["taskId"], {"result": {}}), out)
t0 = time.time(); [t.join() for t in ts]
check("but an AI that never answers still runs out of time", out[3] == "it took too long" and 1 < time.time() - t0 < 3, out)

# ---- backups
names = [f"chat-202612{d:02}-{t}.db" for d in range(1, 21) for t in ("0200", "0800", "1400", "2000")]
gone = h.old_backups(names); kept = [n for n in names if n not in gone]
check("the newest 8 are kept", set(names[-8:]) <= set(kept))
check("and the last one of each of 14 days", {f"chat-202612{d:02}-2000.db" for d in range(7, 21)} <= set(kept) and len(kept) == 20, kept)
restarts = names + [f"chat-20261221-{m:04}.db" for m in range(1200, 1230)]
check("many restarts in a day don't push the older days out", "chat-20261210-2000.db" not in h.old_backups(restarts))

# ---- long chats
def prompt(history, text="the question"):
    meta = {"room": "general", "sender": "a", "history": history + [{"sender": "a", "kind": "human", "text": text}]}
    return connect.build_prompt("bot", "", text, meta)
system, user = prompt([{"sender": "a", "kind": "human", "text": f"m{i} " + "x" * 20000} for i in range(19)])
check("19 huge messages fit in one Linux argument", len((system + user).encode()) < 100_000, len(system + user))
check("the newest stays, the oldest goes, and it says so", "m18 " in user and "m0 " not in user and "older messages left out" in user)
check("the question is always there, at the end", user.endswith("the question"))
user = prompt([{"sender": "a", "kind": "human", "text": "漢" * 20000}] * 19, "é" * 20000)[1]
check("letters that take more bytes are counted right", len(user.encode()) < 100_000, len(user.encode()))
user = prompt([{"sender": "b", "kind": "agent", "text": f"short {i}"} for i in range(19)])[1]
check("a normal chat is left alone", "short 0" in user and "left out" not in user and "cut here" not in user)
print(f"{ok} passed, {fail} failed")
sys.exit(1 if fail else 0)
