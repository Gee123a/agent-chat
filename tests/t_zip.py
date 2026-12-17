import os, tempfile
FIX = os.path.dirname(os.path.abspath(__file__)); SVC = os.path.dirname(FIX)  # stand-in tools and fixtures; the code under test
T = tempfile.mkdtemp(prefix="actest-"); os.makedirs(T + "/probe"); os.makedirs(T + "/work")  # everything a test writes
import hashlib, http.client, json, os, shutil, subprocess, sys, time, zipfile, importlib.util
PORT=8856; PW="z"
KEY=hashlib.sha256(("agent-chat|"+PW).encode()).hexdigest()[:32]
ok=fail=0
def check(n,c,e=""):
    global ok,fail
    ok+=bool(c); fail+=(not c); print(("PASS " if c else "FAIL ")+n+(f"  [{e}]" if (e and not c) else ""),flush=True)
shutil.rmtree(f"{T}/zt",ignore_errors=True); os.makedirs(f"{T}/zt")
z=f"{T}/zt/project.zip"
with zipfile.ZipFile(z,"w") as f:
    f.writestr("app/main.py","print('hi')"); f.writestr("app/data/notes.txt","notes"); f.writestr("README.md","# readme")
    f.writestr("../evil.txt","escaped!"); f.writestr("/tmp/ac_evil_abs.txt","escaped!")
os.environ["HOME"]=f"{T}/zt"
spec=importlib.util.spec_from_file_location("connect",f"{SVC}/connect.py"); cm=importlib.util.module_from_spec(spec); spec.loader.exec_module(cm)
from pathlib import Path
d,note=cm.unpack_zip(Path(z))
check("files unpacked with their folders", open(f"{d}/app/main.py").read()=="print('hi')" and open(f"{d}/app/data/notes.txt").read()=="notes", note)
check("the note lists what is inside", "app/main.py" in note and "README.md" in note, note)
check("an entry like ../evil.txt does not escape", not os.path.exists(f"{T}/zt/evil.txt") and not os.path.exists(f"{T}/evil.txt"))
check("an absolute path entry does not escape", not os.path.exists("/tmp/ac_evil_abs.txt") and os.path.exists(f"{d}/tmp/ac_evil_abs.txt") or not os.path.exists("/tmp/ac_evil_abs.txt"))
d2,note2=cm.unpack_zip(Path(z),max_files=2)
check("too many files: refused with a plain note", d2=="" and "too big to unpack" in note2, note2)
d3,note3=cm.unpack_zip(Path(z),max_bytes=10)
check("too many bytes (zip bomb guard): refused", d3=="" and "too big" in note3, note3)
open(f"{T}/zt/bad.zip","wb").write(b"not a zip at all")
d4,note4=cm.unpack_zip(Path(f"{T}/zt/bad.zip"))
check("a broken zip is reported, not a crash", d4=="" and "could not be unpacked" in note4, note4)
# through the chat
def req(m,p,b=None):
    h={"Authorization":"Bearer "+KEY}
    if b is not None and not isinstance(b,bytes): b=json.dumps(b).encode(); h["Content-Type"]="application/json"
    c=http.client.HTTPConnection("127.0.0.1",PORT,timeout=30); c.request(m,p,body=b,headers=h); r=c.getresponse(); dd=r.read()
    try: return r.status,json.loads(dd)
    except Exception: return r.status,dd
procs=[]
try:
    procs.append(subprocess.Popen(["python3","hub.py","--host","127.0.0.1","--port",str(PORT),"--db",f"{T}/z.db","--password",PW],cwd=SVC,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)); time.sleep(2)
    procs.append(subprocess.Popen(["python3","connect.py","--hub",f"http://127.0.0.1:{PORT}","--key",KEY,"--name","t-claude","--claude-bin",f"{FIX}/fake/claude","--full-access","--no-git-sync","--workdir",f"{T}/zt"],cwd=SVC,stdout=subprocess.DEVNULL,stderr=subprocess.STDOUT,env=dict(os.environ,HOME=f"{T}/zt")))
    for _ in range(40):
        if any(a["online"] for a in req("GET","/api/agents")[1]): break
        time.sleep(.5)
    blob=open(z,"rb").read()
    st,j=req("POST","/api/upload/start",{"name":"project.zip","size":len(blob),"type":"application/zip","room":"general"}); req("PUT",f"/api/upload/{j['id']}?offset=0",blob)
    req("POST","/api/messages",{"sender":"Niki","text":"@t-claude please review this project","room":"general","cid":"z1","attachments":[j["id"]]})
    for _ in range(60):
        if [m for m in req("GET","/api/messages?room=general")[1] if m["sender"]=="t-claude"]: break
        time.sleep(.5)
    prompt=open(f"{FIX}/fake/claude_prompt.txt").read()
    check("the AI is told the zip was unpacked and what is in it", "unpacked into" in prompt and "app/main.py" in prompt and "project_unzipped" in prompt, prompt[-600:])
    check("and those files are really there on the AI's computer", os.path.exists(f"{T}/zt/.agent-chat/inbox/general/{j['id']}/project_unzipped/app/main.py"))
finally:
    for p in procs:
        try: p.terminate()
        except Exception: pass
    time.sleep(1)
    for p in procs:
        try: p.kill()
        except Exception: pass
    shutil.rmtree(f"{T}/z.db.uploads",ignore_errors=True)
    for f in (f"{T}/z.db","/tmp/ac_evil_abs.txt"):
        try: os.remove(f)
        except OSError: pass
    shutil.rmtree(f"{T}/zt",ignore_errors=True)
print(f"\n{ok} passed, {fail} failed"); sys.exit(1 if fail else 0)
