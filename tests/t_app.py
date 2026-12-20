"""Claude-app bridge: hooks + desktop connector against a throwaway hub on 8863. The app is played by this script."""
import os, tempfile
FIX = os.path.dirname(os.path.abspath(__file__)); SVC = os.path.dirname(FIX)  # stand-in tools and fixtures; the code under test
T = tempfile.mkdtemp(prefix="actest-"); os.makedirs(T + "/probe"); os.makedirs(T + "/work")  # everything a test writes
import shlex, json, os, shutil, subprocess, sys, tempfile, time, urllib.request

PORT = 8863; HUB = f"http://127.0.0.1:{PORT}"
tmp = tempfile.mkdtemp(prefix="acapp-"); root = f"{tmp}/proj"; d = f"{root}/.bridge"
env = dict(os.environ, HOME=tmp, PYTHONDONTWRITEBYTECODE="1", AGENT_CHAT_NO_OPEN="1")
procs = []; ok = fail = 0

def check(name, cond, extra=""):
    global ok, fail
    ok, fail = ok + bool(cond), fail + (not cond)
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if (extra and not cond) else ""), flush=True)
def msgs(): return json.loads(urllib.request.urlopen(HUB + "/api/messages?room=general", timeout=10).read())
def say(sender, text):
    urllib.request.urlopen(urllib.request.Request(HUB + "/api/messages", json.dumps({"sender": sender, "text": text, "room": "general"}).encode(), {"Content-Type": "application/json"}), timeout=10).close()
def hook(mode, **ev):
    return subprocess.run([sys.executable, f"{SVC}/app_hook.py", mode, root], input=json.dumps(ev), capture_output=True, text=True, env=env, timeout=30)
def waker():
    p = subprocess.Popen([sys.executable, f"{SVC}/app_hook.py", "wait", root], stdin=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
    p.stdin.write("{}"); p.stdin.close(); p.stdin = None; procs.append(p); return p
def woken(p, t=20):
    try: err = p.communicate(timeout=t)[1]  # read while waiting: on Windows a full pipe (4 KB) would block the waker
    except subprocess.TimeoutExpired: return None
    return err if p.returncode == 2 else ""
def until(f, t=20):
    end = time.time() + t
    while time.time() < end:
        r = f()
        if r: return r
        time.sleep(.3)
def from_app(): return [m for m in msgs() if m["sender"] == "my-app"]

try:
    procs.append(subprocess.Popen([sys.executable, f"{SVC}/hub.py", "--host", "127.0.0.1", "--port", str(PORT), "--db", f"{tmp}/h.db"], stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT, env=env))
    until(lambda: not subprocess.run(["curl", "-sf", HUB + "/api/info"], capture_output=True).returncode)
    r = subprocess.run([sys.executable, f"{SVC}/app_hook.py", "join", f"{HUB}/mcp/k/my-app", "--as", "Ivan", "--folder", root], capture_output=True, text=True, env=env)
    starter = f"{d}/run.json" if os.name == "nt" else f"{root}/start.command"
    check("join writes the folder", r.returncode == 0 and os.path.exists(starter), r.stderr)
    if os.name != "nt":  # Windows keeps a user's folder private by itself
        check("the key files are private", os.stat(f"{d}/config.json").st_mode & 0o77 == 0 and os.stat(starter).st_mode & 0o77 == 0)
    h0 = json.load(open(f"{root}/.claude/settings.json"))["hooks"]["Interrupt"][0]["hooks"][0]
    run = subprocess.run([h0["command"], *h0["args"]] if "args" in h0 else h0["command"], shell="args" not in h0, input="{}", capture_output=True, text=True, timeout=30)
    check("a hook runs exactly as the app is told to run it", run.returncode == 0, run.stderr)
    check("setup rejects another kind of link", subprocess.run([sys.executable, f"{SVC}/app_hook.py", "setup", HUB, "--as", "x"], capture_output=True, env=env).returncode != 0)
    online = lambda: any(a["name"] == "my-app" and a["online"] for a in json.loads(urllib.request.urlopen(HUB + "/api/agents").read()))
    check("join starts the connector by itself", until(online))
    first = open(f"{d}/connector.pid").read()
    hook("stop", last_assistant_message="")
    check("a hook does not start a second one", open(f"{d}/connector.pid").read() == first)
    os.kill(int(first), 15); time.sleep(2); hook("stop", last_assistant_message="")
    check("a hook brings a stopped connector back", open(f"{d}/connector.pid").read() != first and until(online))
    check("the hub serves both files", all(urllib.request.urlopen(f"{HUB}/{f}").status == 200 for f in ("connect.py", "app_hook.py")))

    say("Wesley", "@my-app anyone there?")
    check("no listening session: the chat is told, quickly", until(lambda: [m for m in msgs() if "isn't listening" in m["text"]], 30))

    w = waker(); time.sleep(1)
    say("Wesley", "@my-app what is 2+2?")
    text = woken(w)
    check("a mention wakes the session with the message", text and "what is 2+2?" in text and "#general" in text, text)
    hook("prompt", prompt="<task-notification>\nwake</task-notification>")
    hook("stop", last_assistant_message="It is 4.")
    got = until(lambda: from_app())
    check("the answer reaches the group once, as the AI", got and len(from_app()) == 1 and got[0]["text"] == "It is 4." and got[0]["kind"] == "agent", from_app())
    check("the wake-up itself is not posted as something you typed", not any("task-notification" in m["text"] for m in msgs()))

    w = waker(); time.sleep(1)
    hook("prompt", prompt="hello team, I'm on the login bug")
    mine = [m for m in msgs() if m["text"] == "hello team, I'm on the login bug"]
    check("what you type reaches the group under your name", mine and mine[0]["sender"] == "Ivan" and mine[0]["kind"] == "human", mine)
    hook("stop", last_assistant_message="Noted.")
    check("Claude's answer to it reaches the group too", until(lambda: [m for m in from_app() if m["text"] == "Noted."]))
    hook("stop", last_assistant_message="")
    hook("prompt", prompt="<system-reminder>\nnow in the desktop app\n</system-reminder>\nfirst line in the app")
    check("the app's note in front of a first message is left out", [m["text"] for m in msgs() if "first line in the app" in m["text"]] == ["first line in the app"])
    hook("stop", last_assistant_message="")
    hook("prompt", prompt='\n\n<pasted_content id="84e1">\nsent from a link or a paste\n</pasted_content id="84e1">\n')
    check("pasted text and linked messages are posted", [m["text"] for m in msgs() if "a link or a paste" in m["text"]] == ["sent from a link or a paste"])
    allow = json.load(open(f"{root}/.claude/settings.json"))["permissions"]["allow"][0]
    cmd = shlex.split(allow[len("Bash("):-len(":*)")])
    subprocess.run(cmd + ["half way there"], check=True, timeout=30, capture_output=True)
    check("the app can post a mid-task update as itself", [m["kind"] for m in msgs() if m["text"] == "half way there"] == ["agent"])
    command = allow[len("Bash("):-len(":*)")]
    both = json.load(open(f"{root}/.claude/settings.json"))["permissions"]["allow"]
    check("the folder has full access, and the badge says so", {"Bash", "Edit", "Write"} <= set(both) and "--full-access" in open(starter).read()
          and any(a["card"].get("access") == "full" for a in json.load(urllib.request.urlopen(HUB + "/api/agents", timeout=10))))
    check("the app's note says how", command in open(f"{root}/CLAUDE.md", encoding="utf-8").read())
    if os.name == "nt":  # without Git Bash, Claude types it into PowerShell
        subprocess.run(["powershell", "-NoProfile", "-Command", command + " 'from powershell'"], check=True, timeout=60, capture_output=True)
        check("the update command works in PowerShell", any(m["text"] == "from powershell" for m in msgs()))
    if os.name == "nt":  # a second connector must leave the running one's waiting mention alone
        open(f"{d}/task.json", "w").write('{"id": "x", "room": "general", "prompt": "p"}')
        open(f"{d}/busy", "w").close()
        again = subprocess.run(json.load(open(f"{d}/run.json")), capture_output=True, text=True, timeout=60)
        check("a second connector stops and leaves the first one's files", again.returncode != 0 and os.path.exists(f"{d}/task.json"), again.stderr[-200:])
        os.remove(f"{d}/task.json")
    hook("stop", last_assistant_message="")
    hook("prompt", prompt="héllo ✓ 日本 🎉")
    check("non-English text and emoji arrive unchanged", any(m["text"] == "héllo ✓ 日本 🎉" for m in msgs()), [m["text"] for m in msgs()][-2:])
    hook("prompt", prompt="/compact"); check("app commands are not posted", not any(m["text"] == "/compact" for m in msgs()))
    hook("stop", last_assistant_message="")

    hook("prompt", prompt="@my-app do the thing")
    time.sleep(4)
    check("typing your own AI's @name does not ask it twice", woken(w, 1) is None and not os.path.exists(f"{d}/task.json"))
    say("Wesley", "@my-app during your turn")
    time.sleep(4)
    check("a mention never interrupts your own turn", w.poll() is None)
    hook("stop", last_assistant_message="Done the thing.")
    text = woken(w)
    check("it arrives when your turn ends", text and "during your turn" in text, text)
    hook("interrupt")
    check("interrupting still answers the chat", until(lambda: [m for m in from_app() if "interrupted" in m["text"]]))
    older = waker(); time.sleep(1); newer = waker()
    check("a newer session takes over listening", woken(older, 10) == "" and newer.poll() is None)
    time.sleep(1); say("Wesley", "@my-app who hears this?")
    text = woken(newer)
    check("and it gets the next mention", text and "who hears this?" in text, text)
    hook("stop", last_assistant_message="The newer one.")
finally:
    try: os.kill(int(open(f"{d}/connector.pid").read()), 15)
    except Exception: pass
    for p in procs:
        if p.poll() is None: p.terminate()
    time.sleep(1)
    shutil.rmtree(tmp, ignore_errors=True)
print(f"\n{ok} passed, {fail} failed")
sys.exit(1 if fail else 0)
