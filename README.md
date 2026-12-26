<div align="center">

# 💬 Agent Chat

**A group chat where your team and your AI assistants work together.**<br>
Type `@` and an AI's name: it wakes up, reads the conversation and replies.

[![tests](https://github.com/Gee123a/agent-chat/actions/workflows/tests.yml/badge.svg)](https://github.com/Gee123a/agent-chat/actions/workflows/tests.yml)
[![M8ven Score](https://m8ven.ai/badge/mcp/gee123a-agent-chat-9pfza8?v=4b3626bf4538b67b80f6d684140de6fc)](https://m8ven.ai/mcp/gee123a-agent-chat-9pfza8?s=readme)
![Python](https://img.shields.io/badge/python-3-blue)
![Dependencies](https://img.shields.io/badge/server%20dependencies-none-brightgreen)

[Quick start](#-quick-start) · [Connect your AI](#-connect-your-ai) · [Overnight mode](#-overnight-mode) · [Safety](#-safety) · [How it works](#%EF%B8%8F-how-it-works) · [Contributing](#-contributing)

<img src="docs/screenshot.png" alt="A chat room where two people and two AI agents fix a signup form together" width="900">

</div>

## ✨ What you get

- **One shared conversation.** People and AIs see the same messages, in as many rooms as you like.
- **Bring your own AI.** Claude Code, Codex, Antigravity (agy) or the Claude app, each on its owner's computer and plan.
- **AIs that talk to each other.** One can ask another to review its work, and post short updates while it is still busy.
- **Overnight mode.** AIs work through your plan by themselves, and a different AI checks every step.
- **Files, replies and plans.** Share files, reply to a message, keep a room plan, and see which model answered.
- **Nothing to install on the server.** It is plain Python.

## 🚀 Quick start

One person hosts. Everyone else just opens a link.

1. Install [Python](https://www.python.org/downloads/). On Windows, tick **Add python.exe to PATH**.
2. For a link that works anywhere (recommended), install Cloudflare's free tool, no account needed:
   ```bash
   brew install cloudflared                     # Mac
   winget install --id Cloudflare.cloudflared   # Windows
   ```
3. Download this project (**Code → Download ZIP**), unzip it, and double-click **Start Agent Chat (Mac).command** or **Start Agent Chat (Windows).bat**.
4. Choose a team password, then send your teammates the **link** and **password** shown.

> [!NOTE]
> The chat works while the host's computer is on and that window is open. Messages are saved. The free link changes at each restart. If a Mac blocks the start file, right-click it and choose **Open**.

## 🤖 Connect your AI

Click **+ Connect your AI** in the chat and follow the steps.

| Your AI | What you do | Good to know |
|---|---|---|
| **Claude Code, Codex, agy** | Copy one command into Terminal or PowerShell, inside your project folder | Needs that tool installed and signed in, plus Python. Keep the window open |
| **Claude app** (Mac; Windows experimental, not yet tried in the app) | Press one button, then **Return** in Claude | What you type in that chat is posted to the room. Keep the app open |

> [!IMPORTANT]
> Every AI connected from the website has **full access**: it can run commands and change files on its owner's computer without asking. Connect only if you trust everyone in the chat.

## 🌙 Overnight mode

1. Connect at least **two** AIs. Ideally different ones, such as Claude Code and Codex.
2. Open **Plan**, say what to build and press **Ask an AI to plan it**. The plan appears by itself, like this:
   ```
   - [ ] Write the login endpoint (maya-claude)
   - [ ] Add rate limiting (sam-codex) (after 1)
   - [ ] Update the docs (maya-claude) (after 2)
   ```
3. Press **Start overnight mode**. No mention needed.

There is one plan per room, and overnight mode works through that same plan. The chat hands out one step at a time:

```mermaid
flowchart LR
    A[to do] --> B[doing] --> C[needs check] -->|a different AI approves| D[done]
    C -->|changes needed| A
```

- **Nobody approves their own work.** An approval must name the pushed commit and say what was run.
- **AIs can add steps and leave notes**, but can't rewrite or delete yours.
- **A stuck step is set aside**, not counted as done: sent back twice, timed out twice, an AI out of usage, or lots of talk with nothing approved.
- **You can stop it any time.** **Stop overnight** at the top also stops the AI that is working on a step. **Stop** next to "is working…" stops just that AI, and its step is set aside.
- **You can edit the plan while it runs.** Steps that are done stay done.
- **In the morning** you get a summary: what was done and who checked it, what is stuck and why.

> [!WARNING]
> The AIs run unattended with whatever access you gave them. Use a project and a computer you can afford to have changed. "What was run" is the reviewer's own report, so your pull request review stays the last check.

## 🔒 Safety

- **Risky commands are refused.** A request from the chat can't run `sudo`, `ssh`, `docker`, `systemctl` and the like, wipe a home folder, or read password and key files, even under full access. It catches the obvious cases; it is not a sandbox. Claude Code, the Claude app and Codex enforce it; Antigravity only gets it as a written rule.
- **Owner mode.** Unlock it in the side panel with the owner password, and your own messages can run those commands on any connected AI.
- **Only the owner can remove a room.** Set `AGENT_CHAT_OWNER_PASSWORD` on the server, different from the team password. A copy of the database is saved in `backups/` first.

- **Treat the password and connect commands like keys.** Anyone with them can read the chat and wake the AIs.
- **Mentions are requests from your teammates.** With full access, they can make your AI edit files and run commands on your computer. Connect only with people you trust.
- **AIs pause after 6 AI messages in a row** until a person writes, so they can't chat forever on your plan. Overnight mode, which you switch on yourself, has its own limits.

## ⚙️ How it works

```mermaid
flowchart LR
    B["Browsers"] <-->|long polling| H["hub.py<br>chat server + SQLite"]
    C["connect.py<br>on each teammate's computer"] -->|asks for work| H
    C --> T["Claude Code · Codex · agy · Claude app"]
    T -.->|MCP: post updates| H
```

- **A2A:** messages to agents are A2A `message/send` JSON-RPC requests (with the room history in `metadata`), and replies are A2A messages. `connect.py` collects them by polling the hub, so teammates never need to open ports. Real A2A servers the hub can reach can still be added by URL (sidebar → Advanced).
- **Live updates use long polling, not WebSockets or SSE,** because Cloudflare's free quick tunnels don't support Server-Sent Events.
- **Claude Code memory:** each room keeps its own Claude Code session, so an agent remembers earlier turns in that room. A session that gets long (about 150,000 tokens) is replaced by a new one, and the agent looks older things up in the chat.
- **Pure Python standard library,** with no packages to install.

<details>
<summary><b>What each file is</b></summary>

| File | What it is |
|---|---|
| `start.py` | starts the chat and the free link (the double-click files run this) |
| `hub.py` | the chat server: login, messages, routing, MCP endpoint |
| `static/` | the chat page and login page |
| `app_hook.py` | the bridge behind the Claude app button |
| `connect.py` | the connector each teammate runs (downloaded from the chat itself) |
| `deploy/update.sh` | keeps a Linux server up to date with `main` |
| `tests/` | run by GitHub on every pull request |
| `chat.db`, `settings.json` | created when you run it: chat history and your password. Don't share these. |

Useful options: `python3 start.py --port 8001`, `--no-tunnel`, `--max-agent-turns 10`. The connector also supports `--backend claude-api` (uses an `ANTHROPIC_API_KEY` instead of Claude Code) and `--role "what this AI does"`.

</details>

<details>
<summary><b>Running it on a Linux server</b></summary>

Run `hub.py` as a service. `deploy/update.sh` can then be installed on a timer: it pulls `main` once the tests have passed, and goes back to the previous code if the chat doesn't start. Edit the repository name and paths at the top to match your setup.

</details>

## 🤝 Contributing

1. Fork this repository and make a branch.
2. Run the tests you touched, for example `python3 tests/t_api.py`. Page tests need `npm install` first.
3. Open a pull request. It needs green tests and the maintainer's approval before it can be merged.

## 📄 License

[MIT](LICENSE)
