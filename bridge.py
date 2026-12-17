#!/usr/bin/env python3
"""
Advanced: run an agent as a standalone A2A server instead of using connect.py.

Use this only when the hub can reach your computer directly (same network or
Tailscale). It serves an A2A agent card at /.well-known/agent-card.json and
JSON-RPC "message/send" at /, then registers its URL with the hub.
Most people should use connect.py instead, which needs no network setup.

  python3 bridge.py --name ivan-claude-code --port 9001 --hub http://localhost:8000 --key TEAMKEY
"""
import argparse
import json
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from connect import BACKENDS, answer_a2a


def agent_card(args):
    return {
        "name": args.name,
        "description": args.role or f"{args.name} ({args.backend})",
        "url": args.public_url,
        "version": "0.2.0",
        "protocolVersion": "0.3.0",
        "preferredTransport": "JSONRPC",
        "capabilities": {"streaming": False, "pushNotifications": False},
        "defaultInputModes": ["text/plain"],
        "defaultOutputModes": ["text/plain"],
        "skills": [{"id": "chat", "name": "Group chat teammate",
                    "description": args.role or "Answers and acts on messages from the shared room",
                    "tags": ["chat", args.backend]}],
    }


def make_handler(args, backend):
    card = agent_card(args)

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *a):
            pass

        def send_json(self, obj, status=200):
            body = json.dumps(obj).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path in ("/.well-known/agent-card.json", "/.well-known/agent.json"):
                self.send_json(card)
            else:
                self.send_json({"error": "not found"}, 404)

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            try:
                req = json.loads(self.rfile.read(n))
            except Exception:
                return self.send_json({"jsonrpc": "2.0", "id": None,
                                       "error": {"code": -32700, "message": "Parse error"}})
            self.send_json(answer_a2a(req, args.name, args.role, backend))

    return Handler


def register(args):
    err = None
    for _ in range(30):
        try:
            req = urllib.request.Request(
                args.hub + "/api/agents", data=json.dumps({"url": args.public_url}).encode(),
                headers={"Content-Type": "application/json", "Authorization": f"Bearer {args.key}"})
            with urllib.request.urlopen(req, timeout=10) as r:
                print(f"Registered with hub as @{json.loads(r.read())['name']}")
                return
        except Exception as e:
            err = e
            time.sleep(2)
    print(f"Could not register with hub at {args.hub}: {err}")


def main():
    p = argparse.ArgumentParser(description="A2A server for a Claude agent (advanced)")
    p.add_argument("--name", required=True)
    p.add_argument("--backend", choices=list(BACKENDS), default="claude-code")
    p.add_argument("--port", type=int, default=9001)
    p.add_argument("--host", default="0.0.0.0")
    p.add_argument("--public-url", help="URL the hub uses to reach this bridge")
    p.add_argument("--hub", default="http://localhost:8000")
    p.add_argument("--key", default="", help="team key from the Connect page")
    p.add_argument("--role", default="")
    p.add_argument("--workdir", default=".")
    p.add_argument("--allow-edits", action="store_true")
    p.add_argument("--allowed-tools", default="")
    p.add_argument("--claude-bin", default="claude")
    p.add_argument("--model", default="claude-sonnet-5-5")
    p.add_argument("--timeout", type=int, default=600)
    args = p.parse_args()
    args.hub = args.hub.rstrip("/")
    args.public_url = (args.public_url or f"http://localhost:{args.port}").rstrip("/")
    args.workdir = str(Path(args.workdir).expanduser().resolve())
    backend = BACKENDS[args.backend](args)
    srv = ThreadingHTTPServer((args.host, args.port), make_handler(args, backend))
    srv.daemon_threads = True
    print(f"@{args.name} ({args.backend}) A2A server on {args.public_url}")
    threading.Thread(target=register, args=(args,), daemon=True).start()
    srv.serve_forever()


if __name__ == "__main__":
    main()
