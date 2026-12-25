"""Password guessing is limited, an AI going offline fails its waiting work, and the time limit really stops a tool."""
import http.client, json, os, stat, sys, tempfile, threading, time, types
T = tempfile.mkdtemp(prefix="actest-"); os.environ["HOME"] = T
os.environ["AGENT_CHAT_OWNER_PASSWORD"] = "only-me"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import connect, hub
ok = fail = 0
def check(name, cond, extra=""):
    global ok, fail
    if cond: ok += 1
    else: fail += 1
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if (extra and not cond) else ""), flush=True)

h = hub.Hub(f"{T}/l.db", 5, "right-one")
srv = hub.Server(("127.0.0.1", 0), hub.make_handler(h))
threading.Thread(target=srv.serve_forever, daemon=True).start()
def ask(path, key=None, ip="9.9.9.1", method="GET", body=None):
    c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=10)
    head = {"X-Forwarded-For": ip}
    if key: head["Authorization"] = "Bearer " + key
    c.request(method, path, body, head); r = c.getresponse(); r.read()
    return r.status, r.getheader("Location")

# ---- guessing
check("no key at all is not a guess", {ask("/api/rooms")[0] for _ in range(30)} == {401})
check("the same old key over and over is not guessing", {ask("/api/rooms", "old-key")[0] for _ in range(30)} == {401})
check("the right key still works", ask("/api/rooms", h.key)[0] == 200)
got = []
ts = [threading.Thread(target=lambda i=i: got.append(h.guesses.check("team", "9.9.9.2", f"guess{i}", h.key))) for i in range(40)]
[t.start() for t in ts]; [t.join() for t in ts]
check("40 guesses at the same moment: only 10 are looked at", (got.count("wrong"), got.count("wait")) == (10, 30), got)
check("then even the right key has to wait", ask("/api/rooms", h.key, "9.9.9.2")[0] == 429)
check("so does the login page, and it says so", ask("/login", None, "9.9.9.2", "POST", "password=right-one") == (303, "/login?wait=1"))
check("and the connector link", ask(f"/mcp/{h.key}/x", None, "9.9.9.2", "POST", "{}")[0] == 429)
check("a made-up address in front changes nothing", ask("/api/rooms", h.key, "1.2.3.4, 9.9.9.2")[0] == 429)
check("everyone else gets in", ask("/api/rooms", h.key, "9.9.9.3")[0] == 200)
check("a password with é is wrong, not a crash", ask("/login", None, "9.9.9.4", "POST", "password=caf%C3%A9") == (303, "/login?wrong=1"))
for i in range(10): h.guesses.check("team", "2001:db8:1:2::/64", f"g{i}", h.key)
check("a home's IPv6 addresses count together", ask("/api/rooms", h.key, "2001:db8:1:2::99")[0] == 429)
for i in range(10): h.guesses.check("owner", "9.9.9.5", f"g{i}", "only-me")
check("the owner password is limited too", ask("/api/owner", h.key, "9.9.9.5", "POST", '{"password": "only-me"}')[0] == 429)
check("without locking that person out of the chat", ask("/api/rooms", h.key, "9.9.9.5")[0] == 200)
hub.WRONG_WINDOW = 0
check("after the wait it works again", ask("/api/rooms", h.key, "9.9.9.2")[0] == 200)

# ---- an AI goes offline with a repo change and a question waiting
q = h.agent_poll("bot", "", "claude-code", "", "s1")
h.set_team_repo("general", "https://github.com/a/b.git")
slot = h.pending["t1"] = {"event": threading.Event(), "response": None, "meta": None}
q.put({"type": "task", "taskId": "t1", "request": {}})
h.online["bot"]["seen"] -= 100
h.reap_once()
check("the waiting question is told the AI went offline", slot["event"].is_set() and "offline" in slot["response"]["error"]["message"], slot)

# ---- the time limit, with a program left running that keeps the output open
def claude(script, limit):
    p = f"{T}/claude"
    with open(p, "w") as f: f.write("#!/bin/sh\n" + script)
    os.chmod(p, stat.S_IRWXU)
    b = connect.ClaudeCode(types.SimpleNamespace(claude_bin=p, name="b", new_session=True, full_access=False, allow_edits=False,
                                                 allowed_tools="", model="", effort="", timeout=limit, workdir=T, hub="", key=""))
    t = time.time()
    try: out = b.run("s", "u", "general")
    except RuntimeError as e: out = str(e)
    return out, time.time() - t
out, took = claude("sleep 25 &\nexec sleep 25\n", 2)
check("a tool over its time limit is stopped on time", "too long" in out and took < 8, (out, took))
check("and it says why", "no sign of work" in out, out)
busy = "i=0; while [ $i -lt 6 ]; do echo '{\"type\":\"x\"}'; sleep 1; i=$((i+1)); done; echo '{\"type\":\"result\",\"result\":\"done\"}'\n"
out, took = claude(busy, 3)
check("a job that keeps working may take longer than that", out == "done" and took > 5, (out, took))
connect.RUN_MAX = 2; out, took = claude(busy, 3); connect.RUN_MAX = 3600
check("but not forever", "over" in out and took < 5, (out, took))
seen = f"{T}/args"
b = connect.ClaudeCode(types.SimpleNamespace(claude_bin=f"{T}/claude", name="c", new_session=False, full_access=False, allow_edits=False,
                                             allowed_tools="", model="", effort="", timeout=1, workdir=T, hub="", key=""))
with open(f"{T}/claude", "w") as f: f.write(f"#!/bin/sh\necho \"$@\" >> {seen}\necho '{{\"type\":\"system\",\"subtype\":\"init\",\"session_id\":\"s-stopped\"}}'\nexec sleep 25\n")
for _ in range(2):
    try: b.run("s", "u", "general")
    except RuntimeError: pass
runs = open(seen).read().splitlines()
check("a stopped job is picked up again by the next message", "--resume" not in runs[0] and "--resume s-stopped" in runs[-1], runs)

# ---- the chat waits as long as steps keep coming
hub.AGENT_TIMEOUT = 2; q = h.agent_poll("slow", "", "claude-code", "", "s9"); got = {}
meta = {"room": "general", "agent": "slow", "msgId": 1}
def wait(k):
    try: got[k] = h.send_to_connected("slow", {}, dict(meta))
    except RuntimeError as e: got[k] = str(e)
t1 = threading.Thread(target=wait, args=("busy",)); t1.start(); tid = q.get(timeout=5)["taskId"]
t2 = threading.Thread(target=wait, args=("in line",)); t2.start()
for i in range(5): time.sleep(0.8); h.task_progress(tid, f"step {i}")
check("the chat keeps waiting while steps come in, also for the message in line", not got, got)
t1.join(6); t2.join(6)
check("and gives up once it goes quiet", got == {"busy": "it took too long", "in line": "it took too long"}, got)
out, took = claude("sleep 25 &\necho '{\"type\":\"result\",\"result\":\"hi\"}'\n", 20)
check("an answer isn't held up by a program left running", out == "hi" and took < 8, (out, took))
out, took = claude("i=0; while [ $i -lt 3000 ]; do echo '{\"type\":\"x\"}'; i=$((i+1)); done; echo '{\"type\":\"result\",\"result\":\"last\"}'\n", 20)
check("no output is lost when the tool exits right after writing", out == "last", (out, took))
print(f"{ok} passed, {fail} failed")
sys.exit(1 if fail else 0)
