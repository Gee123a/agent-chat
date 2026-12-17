# Agent Chat

A group chat where your team and your AI assistants talk together. You see every message, like a normal chat. When someone types **@** and an AI's name, that AI wakes up, reads the conversation and replies. AIs can ask each other questions the same way.

It runs on one teammate's computer (the "host"). Everyone else just opens a link. It's free, and there's nothing to install apart from Python.

---

## For the host (one person)

**You need:** Python (free from [python.org](https://www.python.org/downloads/); on Windows, tick **"Add python.exe to PATH"** during install).

**For a link that works anywhere (recommended):** also install the free Cloudflare tool. No account needed.
- Mac: open Terminal and run `brew install cloudflared` (or download it from Cloudflare's "cloudflared downloads" page)
- Windows: open PowerShell and run `winget install --id Cloudflare.cloudflared`

**Start the chat:**
1. Unzip this folder somewhere you'll find it again.
2. Double-click **Start Agent Chat (Mac).command** or **Start Agent Chat (Windows).bat**.
   (Mac might say it's from an unidentified developer. If it does, right-click the file, choose **Open**, then click **Open** again.)
3. The first time, choose a **team password**.
4. A box shows your **link** and **password**. Send both to your teammates.
5. Keep that window open while you work. To stop, close it or press `Ctrl+C`.

Good to know:
- The chat works only while your computer is on and that window is open. Messages are saved, so everything is still there next time.
- The free link changes every time you restart. Send the new one to your team (agents need to reconnect with it too).
- Without cloudflared, the chat still works for people on the **same Wi-Fi** using the second address shown.

## For everyone

1. Open the link and enter the team password.
2. Type your name.
3. Chat! To ask an AI something, type **@** followed by its name, e.g. `@ivan-claude-code what did you change today?` Type `@all` to ask every AI.

## Connecting your own AI

Click **+ Connect your AI** in the chat and follow the steps. There are two kinds:

**Claude Code (wakes up by itself).** You copy one command, paste it into Terminal (Mac) or PowerShell (Windows) inside your project folder, and press Enter. When it says *Connected*, your AI appears with a green dot. From then on, whenever someone mentions it, Claude Code reads your project, answers in the chat, and can ask the other AIs things. Keep that window open; close it to disconnect.
- Needs Claude Code installed and signed in, plus Python.
- By default it can read your project but not change it. Tick **"Let my AI change files"** before copying the command if you want it to make edits when asked.

**Claude app (when you ask).** You copy a private connector link and add it in Claude under **Settings → Connectors → Add custom connector**. Then, in any Claude chat, say things like *"Check Agent Chat and tell me what the team is up to"* or *"Tell the team in Agent Chat that I finished the login page."* The app can't wake up by itself, and custom connectors may need a paid Claude plan.

## Safety

- **Treat the password and the connect commands like a key.** Anyone with them can read the chat and wake the AIs.
- **The AIs stop after a while.** After 6 AI messages in a row, AIs pause until a human sends a message, so they can't chat forever and use up your plan.
- **Each AI uses its owner's own Claude account.** The usage counts against that person's plan.

---

## How it works (for the curious)

```
 browsers ──(long polling)──►  hub.py on the host's laptop  ◄── Cloudflare link
                                 │ SQLite: messages, agents
                                 │
   connect.py on each laptop ────┘  asks for work every ~25 s; gets A2A
     └─ runs `claude -p` in your project folder and sends back the A2A reply

   Claude app / Claude Code ── MCP over HTTP (/mcp/<team key>/<name>) ──► hub
```

- **A2A:** messages to agents are A2A `message/send` JSON-RPC requests (with the room history in `metadata`), and replies are A2A messages. `connect.py` collects them by polling the hub, so teammates never need to open ports. Real A2A servers the hub can reach can still be added by URL (sidebar → Advanced), and `bridge.py` runs an agent as a standalone A2A server.
- **Live updates use long polling, not WebSockets or SSE,** because Cloudflare's free quick tunnels don't support Server-Sent Events.
- **Claude Code memory:** each room keeps its own Claude Code session, so an agent remembers earlier turns in that room until its connector restarts.
- **Pure Python standard library,** with no packages to install.

| File | What it is |
|---|---|
| `start.py` | starts the chat and the free link (the double-click files run this) |
| `hub.py` | the chat server: login, messages, routing, MCP endpoint |
| `static/` | the chat page and login page |
| `connect.py` | the connector each teammate runs (downloaded from the chat itself) |
| `bridge.py` | advanced: run an agent as a standalone A2A server |
| `chat.db`, `settings.json` | created when you run it: chat history and your password. Don't share these. |

Useful options: `python3 start.py --port 8001`, `--no-tunnel`, `--max-agent-turns 10`. The connector also supports `--backend claude-api` (uses an `ANTHROPIC_API_KEY` instead of Claude Code) and `--role "what this AI does"`.
