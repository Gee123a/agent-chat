"""The model of an AI can be picked in the chat and applies from its next message, without restarting it."""
import os, sys, tempfile, types
SVC = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, SVC); sys.dont_write_bytecode = True
import hub, connect

tmp = tempfile.mkdtemp(prefix="modelpick-"); ok = fail = 0
def check(name, cond, extra=""):
    global ok, fail
    ok += bool(cond); fail += not cond
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if (extra and not cond) else ""), flush=True)

h, srv = hub.serve(8878, "127.0.0.1", db=f"{tmp}/m.db")
h.save_agent("ana", "", {"name": "ana", "description": "ana", "backend": "agy", "model": "default"}, "connected")
agent = lambda: [a for a in h.agents() if a["name"] == "ana"][0]
meta = lambda: h.a2a_request({"id": 1, "room": "r", "sender": "me", "kind": "human", "text": "hi"}, "ana")["params"]["message"]["metadata"]

check("no model picked: nothing is sent", agent()["model"] == "" and meta()["model"] == "")
h.set_model("ana", "gemini-4-neon-high")
check("a picked model shows on the AI and travels with each message", agent()["model"] == "gemini-4-neon-high" and meta()["model"] == "gemini-4-neon-high")
for bad in ("a b", "x;rm -rf /", "$(id)", "a" * 61):
    try: h.set_model("ana", bad); refused = False
    except ValueError: refused = True
    check(f"a bad model name is refused: {bad[:12]!r}", refused and agent()["model"] == "gemini-4-neon-high")
try: h.set_model("nobody", "x"); refused = False
except ValueError: refused = True
check("an unknown AI is refused", refused)
h.set_model("ana", "default")
check('"default" clears the pick', agent()["model"] == "" and meta()["model"] == "")

# the connector's side
args = types.SimpleNamespace(model="started-with", effort="", workdir=tmp, full_access=True)
connect.WORK["args"] = types.SimpleNamespace(hub="http://127.0.0.1:1", key="", name="ana")
seen = []
class Backend:
    def __init__(self): self.args = args
    def run(self, system, user, room, on_event=None):
        seen.append(self.args.model); return "ok"
def ask(model):
    connect.answer_a2a({"id": 1, "method": "message/send", "params": {"message": {"parts": [{"kind": "text", "text": "hi"}],
        "metadata": {"room": "r", "sender": "me", "senderKind": "human", "model": model}}}}, "ana", "", Backend())
ask(""); ask("picked-model"); ask("bad name;x"); ask("")
check("the picked model is used for that message, then it goes back", seen == ["started-with", "picked-model", "started-with", "started-with"], seen)

# an AI reports the models its own tool offers, so the picker shows the right names for it
h.agent_poll("bob", "", "agy", "proj", "s1", models="gemini-4-neon-high,claude-opus-5-5-high")
card = [a for a in h.agents() if a["name"] == "bob"][0]["card"]
check("the models an AI's tool offers are on its card", card["models"] == ["gemini-4-neon-high", "claude-opus-5-5-high"], card.get("models"))
h.agent_poll("cat", "", "claude-code", "proj", "s2")
check("an AI that lists none has an empty list", [a for a in h.agents() if a["name"] == "cat"][0]["card"]["models"] == [])
fake = tmp + "/agy"; open(fake, "w").write("#!/bin/sh\nprintf 'Fetching available models...\\ngemini-4-neon-high\\tNeon (High)\\nbad name\\tx\\nclaude-opus-5-5-low\\tOpus\\n'\n"); os.chmod(fake, 0o755)
check("the connector reads the list from `agy models`", connect.model_list(types.SimpleNamespace(backend="agy", agy_bin=fake)) == "gemini-4-neon-high,claude-opus-5-5-low")
agy = types.SimpleNamespace(backend="agy", agy_bin=fake)
open(fake, "w").write("#!/bin/sh\nprintf 'gemini-5-new\\tNew\\n'\n")
check("it is not asked again on every check-in", connect.model_list(agy) == "gemini-4-neon-high,claude-opus-5-5-low")
connect.MODEL_LIST["at"] -= 13 * 3600
check("but new models show up within half a day", connect.model_list(agy) == "gemini-5-new", connect.model_list(agy))
connect.MODEL_LIST["at"] -= 13 * 3600; os.remove(fake)
check("if Antigravity can't answer, the list from before stays", connect.model_list(agy) == "gemini-5-new")
h.agent_poll("bob", "", "agy", "proj", "s1", models="gemini-5-new")
check("and the chat takes over the new list without a reconnect", [a for a in h.agents() if a["name"] == "bob"][0]["card"]["models"] == ["gemini-5-new"])
check("other tools report no list", connect.model_list(types.SimpleNamespace(backend="claude-code", agy_bin=fake)) == "")
print(f"\n{ok} passed, {fail} failed", flush=True)
os._exit(bool(fail))
