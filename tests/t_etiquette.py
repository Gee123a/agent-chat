"""Rounds, memory, search, task lines, owner mode and the command guard."""
import json, os, sys, tempfile, threading, time, urllib.error, urllib.request
from pathlib import Path
from unittest import mock
SVC = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, SVC); sys.dont_write_bytecode = True
os.environ["AGENT_CHAT_OWNER_PASSWORD"] = "only-me"
import hub, connect

tmp = tempfile.mkdtemp(prefix="actest-"); PORT = 8879; ok = fail = 0
def check(name, cond, extra=""):
    global ok, fail
    ok += bool(cond); fail += not cond
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if (extra and not cond) else ""))

# ---- the guard
bash = lambda c: connect.guard("Bash", {"command": c})
for c in ("sudo rm x", "cd /tmp && sudo ls", "ssh me@host", "/usr/bin/ssh host ls", "FOO=1 docker ps", "echo $(sudo id)", "ls | xargs sudo",
          "systemctl restart agent-chat", "cat .env", "cat ~/.ssh/id_rsa", "cat ~/.agent-chat/sessions.json", "printenv", "env | grep KEY",
          "echo $AGENT_CHAT_POST", "rm -rf /", "rm -rf ~", "rm -fr $HOME/", "rm .bridge/locked"):
    check("blocked: " + c, bash(c))
for c in ("rm -rf node_modules", "rm -rf ~/project/build", "git push origin main", "grep -r ssh docs", "git commit -m 'add sudo note'",
          "env FOO=1 python3 app.py", "cat .env.example", "node -e 'console.log(process.env.HOME)'", "npm test",
          "python3 /x/connect.py post general 'hello'"):
    check("allowed: " + c, not bash(c), bash(c))
check("reading a key file is blocked", connect.guard("Read", {"file_path": "/home/a/.ssh/id_ed25519"}))
check("searching code for a word is not", not connect.guard("Grep", {"pattern": "sudo|\\.env", "path": "src"}))
check("Windows paths are blocked too", connect.guard("Read", {"file_path": r"C:\Users\a\.ssh\id_rsa"}) and connect.guard("Read", {"file_path": r"C:\Users\a\.agent-chat\sessions.json"}))
patch = "*** Begin Patch\n*** Update File: %s\n+sudo ls\n*** End Patch"
check("Codex may write text that mentions sudo", not connect.guard("apply_patch", {"command": patch % "notes.md"}))
check("but not edit a password file", connect.guard("apply_patch", {"command": patch % ".env"}))
check("Codex gets the guard for one run", connect.guard_codex()[0] == "--dangerously-bypass-hook-trust" and "PreToolUse" in connect.guard_codex()[-1])
check("the connector can't be rewritten", connect.guard("Edit", {"file_path": "/home/a/.agent-chat/app/connect.py"}))
import subprocess
def cli(stdin):
    return subprocess.run([sys.executable, "-B", os.path.join(SVC, "connect.py"), "guard"], input=stdin, capture_output=True, text=True, timeout=30)
r = cli(json.dumps({"tool_name": "Bash", "tool_input": {"command": "sudo ls"}}))
check("the hook refuses with exit 2 and says why", r.returncode == 2 and "Blocked by Agent Chat" in r.stderr, r)
check("and if it can't read the call, it refuses", cli("not json").returncode == 2)
r = cli(json.dumps({"tool_name": "Bash", "tool_input": {"command": "ls"}}))
check("and stays quiet for a normal one", r.returncode == 0 and not r.stdout and not r.stderr, r)

# every command the Claude app session is told to use must get past the guard, installed where the button puts it
import shutil, app_hook
installed = Path(tmp) / ".agent-chat" / "app"; installed.mkdir(parents=True)
for f in ("app_hook.py", "connect.py"):
    shutil.copy(os.path.join(SVC, f), installed / f)
with mock.patch.object(app_hook, "__file__", str(installed / "app_hook.py")):
    session = app_hook.setup("http://x/mcp/key/bo", "Maya", "general", str(Path(tmp) / "agent-chat-app" / "bo"))
told = [c.split("`")[0] for c in (session / "CLAUDE.md").read_text(encoding="utf-8").split("`")[1::2]]
check("the session is told four commands", len(told) == 4, told)
for c in told:
    check("allowed: " + c[-60:], not connect.guard("Bash", {"command": c + " general 'hi'"}), connect.guard("Bash", {"command": c}))

# the Claude app session: guarded only while a chat request that isn't the owner's is being worked on
folder = Path(tmp) / "app"; (folder / ".bridge").mkdir(parents=True)
(folder / ".bridge" / "config.json").write_text(json.dumps({"hub": "http://127.0.0.1:1", "key": "", "name": "a", "sender": "M", "room": "general"}))
def app(mode, event):
    with mock.patch.dict(os.environ, {"AGENT_CHAT_NO_OPEN": "1"}):
        r = subprocess.run([sys.executable, "-B", os.path.join(SVC, "app_hook.py"), mode, str(folder)], input=json.dumps(event),
                       capture_output=True, text=True, timeout=30)
        return f"{r.returncode} {r.stderr}"
risky = {"tool_name": "Bash", "tool_input": {"command": "sudo ls"}}
with open(folder / ".bridge" / "connector.lock", "a") as held:
    app_hook.grab(held)  # so the hooks don't start a real connector
    check("your own typing is never guarded", app("guard", risky).startswith("0"))
    (folder / ".bridge" / "locked").touch()
    check("a chat request is", app("guard", risky).startswith("2"))
    app("prompt", {"prompt": "my own words"})
    check("typing in the app lifts it", not (folder / ".bridge" / "locked").exists())

# ---- the chat
hub.ROUND_WAIT = 30
h, srv = hub.serve(PORT, "127.0.0.1", db=f"{tmp}/e.db")
threading.Thread(target=srv.serve_forever, daemon=True).start()
def call(path, body=None, method=None):
    r = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}", json.dumps(body).encode() if body is not None else None,
                               {"Content-Type": "application/json"}, method=method)
    try: return 200, json.load(urllib.request.urlopen(r, timeout=10))
    except urllib.error.HTTPError as e: return e.code, json.load(e)
def wait(cond, s=5):
    end = time.time() + s
    while time.time() < end:
        if cond(): return True
        time.sleep(0.05)
    return False

for n in ("ana", "ben", "cy"):
    h.save_agent(n, "", {"name": n, "description": ""}, "connected")
    h.online[n] = {"queue": None, "seen": time.time()}
woke = []
def fake_deliver(agent, msg):
    woke.append((agent["name"], msg))
h.deliver = fake_deliver

h.post("general", "Maya", "human", "@ana @ben hi")
wait(lambda: len(woke) == 2)
woke.clear()
h.route(h.add_message("general", "ana", "agent", "@cy mine first"))
check("while another AI is still answering, a mention waits", not woke and h.held["general"])
h.set_thinking("general", "ana", False)
h.route(h.add_message("general", "ben", "agent", "@cy and mine"))
check("the last one's mention joins the round", not woke)
h.set_thinking("general", "ben", False)
check("then the mentioned AI is woken once", wait(lambda: len(woke) == 1) and not (time.sleep(0.2) or len(woke) != 1), woke)
if woke:
    req = h.a2a_request(woke[0][1], "cy")["params"]["message"]
    check("on the newest message, told about the earlier one", "and mine" in req["parts"][0]["text"] and "ana" in req["parts"][0]["text"])
    check("with that message last in the history", req["metadata"]["history"][-1]["text"] == "@cy and mine")
h.set_thinking("general", "cy", False)
woke.clear()
h.set_thinking("general", "ana", True)
h.route(h.add_message("general", "Maya", "human", "@ben now"))
check("a person's message never waits", wait(lambda: len(woke) == 1))
h.set_thinking("general", "ben", False)
hub.ROUND_WAIT = 0.3
woke.clear()
h.route(h.add_message("general", "ben", "agent", "@cy stuck"))
check("a round gives up waiting after a while", wait(lambda: len(woke) == 1))
h.set_thinking("general", "ana", False); h.set_thinking("general", "cy", False)

# owner mode
woke.clear()
check("a wrong owner password gives no token", call("/api/owner", {"password": "guess"})[0] == 403)
token = call("/api/owner", {"password": "only-me"})[1]["token"]
for extra, want in (({}, False), ({"ownerToken": "forged"}, False), ({"ownerToken": token}, True)):
    woke.clear()
    call("/api/messages", {"sender": "Maya", "kind": "human", "room": "general", "text": "@ana go", **extra})
    wait(lambda: woke)
    check(f"admin is {want} with {list(extra.values())[:1] and ('a real' if want else 'a forged') or 'no'} token",
          woke and h.a2a_request(woke[0][1], "ana")["params"]["message"]["metadata"]["admin"] is want)
    h.set_thinking("general", "ana", False)
woke.clear()
call("/api/messages", {"sender": "ben", "kind": "agent", "room": "general", "text": "@ana go", "ownerToken": token})
wait(lambda: woke)
check("an AI's message is never the owner's", woke and not woke[0][1].get("admin"))
h.set_thinking("general", "ana", False)

# memory, search, task line
h.remember("general", "Use SQLite", "it is already there", "ana")
check("a decision is saved and sent along", "Use SQLite" in h.a2a_request(h.add_message("general", "Maya", "human", "x"), "ben")["params"]["message"]["metadata"]["memory"])
mid = call("/api/memory?room=general")[1][0]["id"]
call(f"/api/memory?id={mid}", method="DELETE")
check("a person can remove it", not call("/api/memory?room=general")[1])
os.environ["X"] = ""
say = lambda cmd, *a: connect.chat_command(f"http://127.0.0.1:{PORT}", "", "ana", cmd, list(a))
say("remember", "general", "Ship on Friday", "demo")
check("the command line can save", h.memories("general")[0]["text"] == "Ship on Friday")
h.add_message("general", "Maya", "human", "the 100% purple zebra plan")
check("search finds past chat", "zebra" in say("search", "general", "purple", "zebra") and "Nothing" in say("search", "general", "1_0%"))
say("task", "writing", "tests")
check("the task line shows", h.agent("ana")["task"] == "writing tests" and h.agent_states("general", "ben")["ana"].endswith("task: writing tests"))
say("task", "")
check("and clears", h.agent("ana")["task"] == "")
mcp = lambda tool, args: hub.mcp_handle(h, "ana", {"id": 1, "method": "tools/call", "params": {"name": tool, "arguments": args}})["result"]
check("the MCP tools work", all(not mcp(*t).get("isError") for t in (("set_task", {"text": "a"}), ("remember", {"text": "b"}),
                                                                     ("search_messages", {"query": "zebra"}), ("list_agents", {}))))

print(f"\n{ok} passed, {fail} failed", flush=True); os._exit(1 if fail else 0)
