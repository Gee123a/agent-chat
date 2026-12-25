"""Prompts stay short, AIs can look up the rest, long conversations end, and usage is counted per message."""
import json, os, stat, sys, tempfile, threading, types
SVC = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, SVC); sys.dont_write_bytecode = True
TMP = tempfile.mkdtemp(prefix="lean-"); os.environ["HOME"] = os.environ["USERPROFILE"] = TMP
import connect, hub
ok = fail = 0
def check(name, cond, extra=""):
    global ok, fail
    ok += bool(cond); fail += not cond
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if (extra and not cond) else ""), flush=True)

# ---- the prompt
H = [{"sender": "maya", "kind": "human", "text": f"m{i}. " + "x" * 5000} for i in range(19)]
master = "Big plan (updated 3 min ago):\n" + "\n".join(f"- [{'x' if i < 8 else ' '}] step {i} (bot)" for i in range(10))
def prompt(history=H, lookup="LOOK HERE", plans=None, fresh=False):
    meta = {"room": "r", "sender": "maya", "history": history + [{"sender": "maya", "kind": "human", "text": "the question"}],
            "plans": plans or {"master": master, "mine": "Mine (updated 1 min ago):\n- [x] done thing", "assigned": ["step 8 (bot)", "step 9 (bot)"]}}
    return connect.build_prompt("bot", "", "the question", meta, None, lookup, fresh)
system, user = prompt()
check("only the last 3 messages are in it", all(f"m{i}. " in user for i in (16, 17, 18)) and "m15. " not in user)
check("long ones are cut, the newest least", len(user) < 5000 and user.count("cut here: look it up") == 3, len(user))
check("it says how many it missed", "(16 or more other messages" in user, user[:200])
check("since its own last message when that is known", "(5 other messages since you last wrote" in prompt(H[:10] + [{"sender": "bot", "kind": "agent", "text": "hi"}] + H[11:])[1])
check("the question is whole and last", user.endswith("New message from maya:\nthe question"))
check("the master plan is one line plus its own open steps", "8 of 10 steps done" in system and "step 3" not in system and "step 9 (bot)" in system)
check("its own finished plan is one line, an open one is whole", "every step done" in system and "done thing" not in system
      and "- [~] busy" in prompt(plans={"master": "", "mine": "Mine:\n- [x] a\n- [~] busy"})[0])
check("it says how to look things up", "LOOK HERE" in system)
check("its own earlier message is not sent back to it", "my words" not in prompt(H[:18] + [{"sender": "bot", "kind": "agent", "text": "my words"}])[1])
check("a new conversation gets the recent chat once", "m12. " in prompt(fresh=True)[1] and "LOOK HERE" in prompt(fresh=True)[0])
s2, u2 = prompt(lookup="")
check("an AI that can't look things up still gets everything", "m12. " in u2 and "step 3" in s2 and "LOOK HERE" not in s2)

# ---- the commands, against a real chat
h, srv = hub.serve(0, "127.0.0.1", db=f"{TMP}/c.db", password="pw-for-test"); KEY = h.key; threading.Thread(target=srv.serve_forever, daemon=True).start()
url = f"http://127.0.0.1:{srv.server_address[1]}"
for i in range(12): h.add_message("r", "maya", "human", f"m{i}.")
h.save_agent("bot", "", {"name": "bot"}, "connected")
run = lambda c, *a: connect.chat_command(url, KEY, "bot", c, list(a))
check("`read` gives the last 10", run("read", "r").count("\n") == 9 and "m11." in run("read", "r"), run("read", "r"))
check("`read r 2 4` goes further back", run("read", "r", "2", "4") == "[maya]: m6.\n[maya]: m7.", run("read", "r", "2", "4"))
check("`plan` shows the plans", "Master plan:" in run("plan", "r"))

# ---- long conversations and usage, with stand-ins for the tools
if os.name != "nt":
    def tool(name, body):
        p = f"{TMP}/{name}"; open(p, "w").write("#!/usr/bin/env python3\nimport json, os, sys\nout = lambda o: print(json.dumps(o), flush=True)\n"
            f"n = int(os.path.exists('{TMP}/{name}.n') and open('{TMP}/{name}.n').read() or 0) + 1; open('{TMP}/{name}.n', 'w').write(str(n))\n" + body)
        os.chmod(p, 0o755); return p
    seen = f"{TMP}/seen"
    claude = tool("claude", f"""
p = sys.stdin.read(); r = "--resume" in sys.argv; open('{seen}', 'a').write(json.dumps([r, p]) + "\\n")
big = 200000 if n == 3 else 90000
out({{"type":"assistant","message":{{"model":"claude-x","content":[],"usage":{{"input_tokens":2,"cache_read_input_tokens":big}}}}}})
out({{"type":"assistant","parent_tool_use_id":"t","message":{{"model":"claude-x","content":[],"usage":{{"input_tokens":900000}}}}}})
out({{"type":"result","result":"ok","session_id":"s%d" % (n > 3),"total_cost_usd":[0, 1.0, 1.5, 4.0, 0.25][n],"usage":{{"input_tokens":2,"cache_read_input_tokens":big,"output_tokens":5}}}})""")
    args = lambda **k: types.SimpleNamespace(**{**dict(name="bot", workdir=TMP, hub=url, key=KEY, model="", effort="", timeout=30, full_access=True,
                                                 allow_edits=False, allowed_tools="", new_session=False), **k})
    c = connect.ClaudeCode(args(claude_bin=claude)); costs = []
    for _ in range(4): c.run("sys", "hi", "r"); costs.append(c.last_usage["cost"])
    calls = [json.loads(x) for x in open(seen)]
    check("Claude: a conversation goes on until it is long, then a new one starts", [x[0] for x in calls] == [False, True, True, False], calls)
    check("a new conversation is told that it is new, a running one is not", [x[1].startswith("(This is a new") for x in calls] == [True, False, False, True])
    check("the cost is for each message, not the whole conversation again", costs == [1.0, 0.5, 2.5, 0.25], costs)
    c.store._write(lambda d: [d.pop(k) for k in list(d) if k.endswith("|spent")]); open(f"{TMP}/claude.n", "w").write("1"); c.run("sys", "hi", "r")
    check("a conversation from before this version: no cost rather than a wrong one", c.last_usage["cost"] is None, c.last_usage)
    agy = tool("agy", """
if "models" in sys.argv[1:2] or "usage" in sys.argv[1:2]: sys.exit(1)
out({"event":"init","conversation_id":"c1"})
out({"event":"step_update","step_update":{"step_type":"agent_response","state":"DONE","usage":{"input_tokens":3000,"cache_read_tokens":160000 if n == 2 else 20000}}})
out({"event":"result","result":{"conversation_id":"c1","status":"SUCCESS","response":"ok","usage":{"input_tokens":n * 1000,"output_tokens":n * 10,"cache_read_tokens":n * 5000}}})""")
    a = connect.Agy(args(agy_bin=agy)); a.run("sys", "hi", "r"); a.run("sys", "hi", "r")
    check("Antigravity: tokens are counted per message", (a.last_usage["in"], a.last_usage["out"], a.last_usage["cached"]) == (1000, 10, 5000), a.last_usage)
    check("and its long conversation ends too", a.store.get(TMP, "r") is None and a.context == 163000, a.context)
print(f"\n{ok} passed, {fail} failed", flush=True); os._exit(1 if fail else 0)
