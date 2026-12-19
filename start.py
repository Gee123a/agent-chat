#!/usr/bin/env python3
"""
Start Agent Chat on your computer and get a free public link for your team.

    python3 start.py          (Mac)
    python start.py           (Windows)

It asks for a team password the first time, starts the chat, and, if
cloudflared is installed, opens a free Cloudflare link (no account needed)
that anyone can use. The link is watched: if it dies or stops answering it is
restarted automatically (the new link is printed and saved to current-link.txt).
Keep this window open while you work; press Ctrl+C to stop.
"""
import argparse
import json
import re
import shutil
import socket
import ssl
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

import hub

ROOT = Path(__file__).parent
CONFIG = ROOT / "settings.json"
LINK_FILE = ROOT / "current-link.txt"
LINK_RE = re.compile(r"https://[a-z0-9\-]+\.trycloudflare\.com")


def load_settings():
    try:
        return json.loads(CONFIG.read_text())
    except Exception:
        return {}


def ask_password(settings):
    current = settings.get("password", "")
    if current:
        answer = input(f"  Team password [press Enter to keep \"{current}\"]: ").strip()
        return answer or current
    print("  Choose a team password. Your teammates type it to enter the chat.")
    while True:
        pw = input("  Team password: ").strip()
        if len(pw) >= 6:
            return pw
        print("  Please use at least 6 characters.")


def lan_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return None


def internet_up():
    try:
        socket.create_connection(("1.1.1.1", 443), 3).close()
        return True
    except OSError:
        return False


def link_works(link):
    """Can the public link reach the chat? (certificate not checked: it only fetches the public login page)"""
    try:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        with urllib.request.urlopen(link + "/login", timeout=10, context=ctx) as r:
            return r.status == 200
    except Exception:
        return False


def start_tunnel(port):
    """Start a Cloudflare quick tunnel. Returns (process, link) or (None, None)."""
    exe = shutil.which("cloudflared")
    if not exe:
        return None, None
    proc = subprocess.Popen([exe, "tunnel", "--no-autoupdate", "--url", f"http://localhost:{port}"],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    found = {}

    def read():
        for line in proc.stdout:  # keep draining so the pipe never fills up
            m = LINK_RE.search(line)
            if m and "link" not in found:
                found["link"] = m.group(0)

    threading.Thread(target=read, daemon=True).start()
    for _ in range(60):
        if "link" in found or proc.poll() is not None:
            break
        time.sleep(0.5)
    if "link" not in found:
        stop(proc)
        return None, None
    time.sleep(3)  # give the new link a moment to start working
    return proc, found["link"]


def stop(proc):
    try:
        proc.terminate()
        proc.wait(timeout=5)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def box(lines):
    w = max(len(x) for x in lines) + 4
    print("\n  +" + "-" * w + "+")
    for x in lines:
        print("  |  " + x.ljust(w - 2) + "|")
    print("  +" + "-" * w + "+\n", flush=True)


class Tunnel(threading.Thread):
    """Keeps a public link alive: restarts it if it dies or stops answering."""

    def __init__(self, port, password):
        super().__init__(daemon=True)
        self.port, self.password = port, password
        self.proc = None

    def watch(self, proc, link):
        """Block until the tunnel needs restarting. Returns True if the link was ever seen working."""
        started, worked, fails = time.time(), False, 0
        while True:
            time.sleep(15)
            if proc.poll() is not None:
                print("  ! The public link process stopped. Restarting it.", flush=True)
                return worked
            if time.time() - started < 45:
                continue
            if not internet_up():  # our own internet is down: cloudflared reconnects by itself
                fails = 0
                continue
            if link_works(link):
                worked, fails = True, 0
            else:
                fails += 1
                if fails >= 4:
                    print("  ! The public link stopped answering. Restarting it.", flush=True)
                    return worked

    def run(self):
        delay = 0
        while True:
            proc, link = start_tunnel(self.port)
            if link:
                self.proc = proc
                try:
                    LINK_FILE.write_text(link + "\n")
                except OSError:
                    pass
                box(["Your team chat is live!", "",
                     f"Link:      {link}", f"Password:  {self.password}", "",
                     "Send both to your teammates. The link changes each time",
                     "it restarts; the newest one is always in current-link.txt."])
                worked = self.watch(proc, link)
                stop(proc)
                try:
                    LINK_FILE.write_text("")
                except OSError:
                    pass
                delay = 5 if worked else min(max(delay * 2, 30), 600)
            else:
                delay = min(max(delay * 2, 30), 600)
                print(f"  ! Couldn't open a public link (Cloudflare may be busy). Trying again in {delay}s.",
                      flush=True)
            time.sleep(delay)


def main():
    p = argparse.ArgumentParser(description="Start Agent Chat")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--password", help="team password (otherwise you'll be asked)")
    p.add_argument("--no-tunnel", action="store_true", help="only on this computer / Wi-Fi")
    p.add_argument("--public-url", help="a permanent address you already set up (e.g. Tailscale Funnel); skips the temporary link")
    p.add_argument("--no-browser", action="store_true")
    p.add_argument("--max-agent-turns", type=int, default=5)
    a = p.parse_args()

    print("\n  Agent Chat\n", flush=True)
    settings = load_settings()
    password = a.password or ask_password(settings)
    settings["password"] = password
    CONFIG.write_text(json.dumps(settings, indent=2))

    try:
        _, srv = hub.serve(a.port, "0.0.0.0", str(ROOT / "chat.db"), password, a.max_agent_turns)
    except OSError:
        sys.exit(f"\n  Port {a.port} is busy. Is Agent Chat already running? "
                 f"Close it, or use: start.py --port {a.port + 1}\n")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    local = f"http://localhost:{a.port}"

    ip = lan_ip()
    lines = ["Agent Chat is running on this computer.", "", f"On this computer:  {local}"]
    if ip:
        lines.append(f"Same Wi-Fi:        http://{ip}:{a.port}")
    lines.append(f"Password:          {password}")
    box(lines)

    if a.public_url:
        url = a.public_url.rstrip("/")
        try:
            LINK_FILE.write_text(url + "\n")
        except OSError:
            pass
        box(["Your team chat is live at its permanent address!", "",
             f"Link:      {url}", f"Password:  {password}", "",
             "This link never changes."])
    elif not a.no_tunnel:
        if shutil.which("cloudflared"):
            print("  Opening a free public link (Cloudflare)...", flush=True)
            Tunnel(a.port, password).start()
        else:
            print("  For a link that works anywhere, install cloudflared (free):\n"
                  "    Mac:      brew install cloudflared\n"
                  "    Windows:  winget install --id Cloudflare.cloudflared\n"
                  "  then run start.py again.\n", flush=True)

    print("  Keep this window open while you work. Press Ctrl+C to stop.\n", flush=True)
    if not a.no_browser:
        webbrowser.open(local)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\n  Stopping Agent Chat. Bye!")


if __name__ == "__main__":
    main()
