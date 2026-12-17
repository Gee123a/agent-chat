#!/bin/bash
# Runs on the server every 2 minutes: take what is on main once its tests passed, and go back if the chat won't start.
# Installed by hand as /usr/local/bin/agent-chat-update, so merging a change to this file does not change what runs.
set -euo pipefail
REPO=Gee123a/agent-chat
SRC=$HOME/agent-chat-src
APP=$HOME/agent-chat
FILES="hub.py connect.py app_hook.py start.py bridge.py static/index.html static/login.html"

[ -d "$SRC" ] || git clone -q "https://github.com/$REPO.git" "$SRC"
git -C "$SRC" fetch -q origin main
new=$(git -C "$SRC" rev-parse origin/main)
[ "$new" = "$(cat "$APP/.deployed" 2>/dev/null)" ] && exit 0
[ "$new" = "$(cat "$APP/.failed" 2>/dev/null)" ] && exit 0
passed=$(curl -fsS "https://api.github.com/repos/$REPO/commits/$new/check-runs?check_name=tests" |
  python3 -c 'import json,sys; r=json.load(sys.stdin)["check_runs"]; print("yes" if r and r[0]["conclusion"]=="success" else "no")')
[ "$passed" = yes ] || exit 0

git -C "$SRC" reset -q --hard "$new"
(cd "$SRC" && python3 -c 'import ast; [ast.parse(open(f).read()) for f in ("hub.py","connect.py","app_hook.py","start.py","bridge.py")]')
old=$APP/backups/auto-$(date +%Y%m%d-%H%M%S)
mkdir -p "$old/static"
restart=no
cmp -s "$SRC/hub.py" "$APP/hub.py" || restart=yes
for f in $FILES; do
  [ -f "$APP/$f" ] && cp "$APP/$f" "$old/$f"
  cp "$SRC/$f" "$APP/$f.new" && mv "$APP/$f.new" "$APP/$f"
done
healthy() { sleep 5; systemctl is-active -q agent-chat && curl -fsS -o /dev/null -m 10 http://127.0.0.1:8000/login; }
[ "$restart" = yes ] && sudo systemctl restart agent-chat
if healthy; then
  echo "$new" > "$APP/.deployed"
  echo "now running $new (restarted: $restart)"
else
  for f in $FILES; do [ -f "$old/$f" ] && cp "$old/$f" "$APP/$f"; done
  sudo systemctl restart agent-chat
  echo "$new" > "$APP/.failed"
  echo "$new did not start; went back to the version before"
  exit 1
fi
