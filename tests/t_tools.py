"""Every tool the chat offers to AI apps works when called by name, and its label (reads or writes) is true."""
import os, sys, tempfile
SVC = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, SVC); sys.dont_write_bytecode = True
import hub
ok = fail = 0
def check(name, cond, extra=""):
    global ok, fail
    ok += bool(cond); fail += not cond
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if (extra and not cond) else ""), flush=True)

h = hub.Hub(f"{tempfile.mkdtemp(prefix='tools-')}/t.db", 5, "")
for n in ("ana", "ben"): h.save_agent(n, "", {"name": n, "description": f"{n} helps"}, "connected")
h.add_message("r1", "Maya", "human", "the purple zebra plan")
rpc = lambda method, params=None: hub.mcp_handle(h, "ana", {"id": 1, "method": method, "params": params or {}})["result"]
def call(tool, **args):
    r = rpc("tools/call", {"name": tool, "arguments": args}); return r["content"][0]["text"], bool(r.get("isError"))
def everything():
    """All that is saved, to see whether a tool changed anything."""
    tables = [r[0] for r in h.db.execute("SELECT name FROM sqlite_master WHERE type='table'")]
    return {t: h.db.execute(f"SELECT * FROM {t}").fetchall() for t in tables}, [a["task"] for a in h.agents()]

tools = {t["name"]: t for t in rpc("tools/list")["tools"]}
calls = {"post_message": {"room": "r1", "text": "hello"}, "read_messages": {"room": "r1"}, "list_agents": {}, "set_task": {"text": "testing"},
         "remember": {"room": "r1", "text": "Use SQLite"}, "search_messages": {"room": "r1", "query": "zebra"}}
says = {"post_message": "Posted to #r1 as ana", "read_messages": "[Maya]: the purple zebra plan", "list_agents": "@ben", "set_task": "updated",
        "remember": "Saved", "search_messages": "purple zebra"}
check("every tool on offer is tested here", set(tools) == set(calls), set(tools) ^ set(calls))
for name, args in calls.items():
    hint = tools[name].get("annotations") or {}
    check(f"{name} has all four labels, each true or false",
          all(type(hint.get(k)) is bool for k in ("readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint")), hint)
    before = everything(); text, error = call(name, **args); after = everything()
    check(f"{name} works", says[name] in text and not error, text)
    check(f"{name}: '{'only reads' if hint.get('readOnlyHint') else 'writes'}' is true", (before == after) == hint.get("readOnlyHint"))
    lost = [t for t in before[0] if not set(before[0][t]) <= set(after[0][t]) and t != "sqlite_sequence"]
    check(f"{name} removes nothing", not lost, lost)
for i in range(120): call("remember", room="r1", text=f"decision {i}")
check("remember drops the oldest decisions of a full room, and its label says so",
      len(h.memories("r1")) == 100 and tools["remember"]["annotations"]["destructiveHint"])
check("what post_message wrote can be read back", "[ana (agent)]: hello" in call("read_messages", room="r1")[0])
check("a tool that does not exist is an error, not a crash", call("nope")[1])
check("post_message without a text is an error, not an empty post", call("post_message", room="r1")[1])
print(f"\n{ok} passed, {fail} failed", flush=True); os._exit(1 if fail else 0)
