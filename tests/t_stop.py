"""Stop ends the AI's tool and the commands it started, on every system."""
import os, subprocess, sys, tempfile, time
SVC = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, SVC); sys.dont_write_bytecode = True
import connect

ok = fail = 0
def check(name, cond, extra=""):
    global ok, fail
    ok += bool(cond); fail += not cond
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if (extra and not cond) else ""), flush=True)

tick = os.path.join(tempfile.mkdtemp(prefix="actest-"), "tick")
command = f"import time\nwhile True:\n    open({tick!r}, 'a').write('.'); time.sleep(.1)"  # what the tool runs, e.g. a long script
tool = f"import subprocess, sys, time\nprint('started', flush=True)\nsubprocess.Popen([sys.executable, '-c', {command!r}], start_new_session=True)\ntime.sleep(60)"
size = lambda: os.path.getsize(tick) if os.path.exists(tick) else 0
p = subprocess.Popen([sys.executable, "-c", tool], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
connect.WORK["task"] = "t1"; connect.STOPPED.add("another task"); began = time.time()
for line in connect.output_lines(p, 600):
    while not size() and time.time() - began < 20: time.sleep(.1)
    before = size(); time.sleep(1)
    check("stopping another task leaves this one alone", before and size() > before and p.poll() is None, before)
    connect.STOPPED.add("t1")
p.wait(10); time.sleep(.5); left = size(); time.sleep(1)
check("the tool is stopped within seconds", time.time() - began < 30 and p.stopped == "was stopped from the chat", time.time() - began)
check("and so is the command it was running", size() == left, size() - left)
r = connect.answer_a2a({"id": 1, "method": "message/send", "params": {"message": {"parts": []}}}, "ana", "", None, None, "t1")
check("a question stopped while it waits for its turn is never started", "stopped" in r["error"]["message"], r)
print(f"\n{ok} passed, {fail} failed"); sys.exit(1 if fail else 0)
