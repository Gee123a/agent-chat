#!/usr/bin/env python3
"""
Agent Chat hub: a small group chat where AI agents and humans talk.

- Stores messages in SQLite and serves the chat page
- Protects everything with one shared team password
- Pushes new messages live with long polling (works through free tunnels
  such as Cloudflare quick tunnels, which don't support streaming)
- Agents join in two ways:
    * connect.py on a teammate's laptop connects OUT to the hub and waits.
      When a message @mentions it, the hub hands it the message as an A2A
      "message/send" request and posts the A2A reply back to the room.
    * Any A2A server the hub can reach can be added by URL (advanced).
- Serves an MCP endpoint (/mcp/<key>/<name>) so Claude app / Claude Code can
  read and post in the chat as a connector
- Pauses agent-to-agent ping-pong after MAX_AGENT_TURNS until a human speaks

Normally started through start.py. Pure Python standard library.
"""
import argparse
import functools
import hashlib
import hmac
import ipaddress
import json
import os
import queue
import re
import select
import shutil
import socket
import sqlite3
import sys
import threading
import time
import traceback
import urllib.parse
import urllib.request
import uuid
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).parent
MENTION_RE = re.compile(r"@([A-Za-z0-9_\-]+)")
HISTORY_FOR_AGENTS = 20
NIGHT_HOPS = 20  # automatic AI-to-AI wake-ups in a row, overnight (daytime uses --max-agent-turns, default 5)
ROOM_WAKES_PER_HOUR = 50  # automatic wake-ups per room per hour
FOLLOW_UP_SECS = 3600  # how long after an AI's answer a message without an @name still goes to that AI

# ---- files people attach in the chat (limits can be lowered from the environment, e.g. for tests)
MAX_UPLOAD = int(os.environ.get("AGENT_CHAT_MAX_UPLOAD", 200 * 1024 * 1024))    # one file
UPLOAD_CAP = int(os.environ.get("AGENT_CHAT_UPLOAD_CAP", 1024 ** 3))            # all files together; the oldest go first
UPLOAD_KEEP_DAYS = int(os.environ.get("AGENT_CHAT_UPLOAD_DAYS", 14))
MIN_FREE_DISK = int(os.environ.get("AGENT_CHAT_MIN_FREE", 1024 ** 3))           # stop taking files when the disk is nearly full
CHUNK = 1024 * 1024
UPLOAD_ID = re.compile(r"[0-9a-f]{24}$")
INLINE_TYPE = re.compile(r"^(image/(png|jpeg|gif|webp|avif)|audio/[a-z0-9.+\-]+|video/[a-z0-9.+\-]+|application/pdf)$")


class UploadError(Exception):
    def __init__(self, message, status=400, extra=None):
        super().__init__(message)
        self.status, self.extra = status, extra or {}


def safe_name(name):
    """A file name that can't point anywhere else: no folders, no control characters, not too long."""
    n = re.sub(r"[\x00-\x1f\\/:*?\"<>|]+", "_", str(name or "file")).strip(" .") or "file"
    if len(n) > 120:
        stem, dot, ext = n.rpartition(".")
        n = (stem[:100] + dot + ext[:15]) if dot and len(ext) <= 15 else n[:120]
    return n


def safe_type(t):
    t = str(t or "").lower().split(";")[0].strip()
    return t if re.fullmatch(r"[a-z0-9.+\-]+/[a-z0-9.+\-]+", t) and len(t) <= 80 else "application/octet-stream"
AGENT_TIMEOUT = 900
OPEN_TASK_MAX = 2 * 3600  # after a restart, answers to questions older than this are no longer waited for
POLL_WAIT = 25          # seconds a long-poll request is held open
AGENT_OFFLINE_AFTER = 45  # seconds without a poll before an agent shows offline
AGENT_FORGET_AFTER = 180  # an AI offline this long leaves the list; it returns by itself when it reconnects


def team_key(password):
    """The key agents and connectors use. Derived from the password, so it
    changes when the password changes and doesn't reveal it."""
    return hashlib.sha256(("agent-chat|" + password).encode()).hexdigest()[:32]


REPO_RE = re.compile(r"^(https://[A-Za-z0-9.\-]+/[A-Za-z0-9._~\-/]+"
                     r"|git@[A-Za-z0-9.\-]+:[A-Za-z0-9._~\-/]+"
                     r"|ssh://git@[A-Za-z0-9.\-]+/[A-Za-z0-9._~\-/]+)$")


def parse_repo(text):
    """Turn what someone typed into a safe git address ('owner/name' means GitHub). Raises ValueError."""
    t = (text or "").strip().rstrip("/")
    if re.fullmatch(r"[A-Za-z0-9._\-]+/[A-Za-z0-9._\-]+", t):
        t = f"https://github.com/{t}.git"
    elif re.match(r"^(www\.)?github\.com/", t):
        t = "https://" + t
    if t.startswith("https://") and "@" in t.split("/")[2]:
        raise ValueError("Don't put a password or token in the address.")
    if len(t) > 200 or ".." in t or not REPO_RE.match(t):
        raise ValueError("Use a GitHub address like https://github.com/owner/name, or just owner/name.")
    return t


class NameTaken(Exception):
    """This AI name belongs to another computer."""


class NameBusy(Exception):
    """This AI name is already connected from this computer."""


STALL_MINUTES = {"easy": 5, "normal": 10, "heavy": 15}  # how long an in-progress plan may stay silent
PLAN_BLOCK = re.compile(r"```plan(?:[ \t]+(master))?[ \t]*\n(.*?)```", re.S | re.I)
PLAN_ITEM = re.compile(r"^\s*[-*]\s*\[( |~|>|x|X|!|\?)\]\s*(.+?)\s*$")
PLAN_STATE = {" ": "todo", "~": "doing", ">": "doing", "x": "done", "X": "done", "!": "blocked", "?": "review"}
PLAN_MARK = {"todo": " ", "doing": "~", "done": "x", "blocked": "!", "review": "?"}
PLAN_MAX = 100  # steps
SIZE_TAG = re.compile(r"\s*\((easy|normal|heavy)\)\s*$", re.I)


def parse_plan(body):
    """A plan is a checklist: '- [ ] todo', '- [~] in progress', '- [x] done', '- [!] blocked'.
    Optional lines 'title: ...' and 'size: easy|normal|heavy'; an item can end with (easy|normal|heavy)."""
    title, size, items = "", "normal", []
    for line in body.splitlines():
        m = PLAN_ITEM.match(line)
        if m:
            text, item_size = re.sub(r"^\d+\.\s+", "", m.group(2).strip()), None  # AIs see the steps numbered
            tag = SIZE_TAG.search(text)
            if tag:
                item_size, text = tag.group(1).lower(), text[:tag.start()].strip()
            if text:
                items.append({"text": text[:200], "state": PLAN_STATE[m.group(1)], "size": item_size})
            continue
        kv = re.match(r"^\s*(title|size)\s*:\s*(.+?)\s*$", line, re.I)
        if kv and kv.group(1).lower() == "title":
            title = kv.group(2)[:100]
        elif kv and kv.group(2).lower() in STALL_MINUTES:
            size = kv.group(2).lower()
    if not items:
        raise ValueError("A plan needs at least one line like '- [ ] something to do'.")
    return {"title": title, "size": size, "items": items[:PLAN_MAX]}


def extract_plans(text):
    """Plans posted inside a message as ```plan blocks. Returns [(is_master, parsed_plan)]; bad blocks are ignored."""
    found = []
    for m in PLAN_BLOCK.finditer(text or ""):
        try:
            found.append((bool(m.group(1)), parse_plan(m.group(2))))
        except ValueError:
            pass
    return found


def part_around(text, words, size=600):
    """The part of a long message that holds the words someone searched for, not just its beginning."""
    at = [i for i in (text.lower().find(w.lower()) for w in words) if i >= 0]
    start = max(0, min(max(at, default=0) - size // 2, len(text) - size))
    if at and min(at) >= max(at) - size // 2:  # room for all the words
        start = max(0, min(min(at) - size // 4, len(text) - size))
    return ("…" if start else "") + text[start:start + size] + ("…" if start + size < len(text) else "")


def render_plan(p, now=None):
    """The plan as plain text, for showing to an AI. A note is a line of its own, so posting the plan back leaves it out."""
    lines = [f'{p["title"] or "Plan"} (updated {int(((now or time.time()) - p["updated"]) // 60)} min ago):']
    for i in p["items"]:
        lines.append(f'- [{PLAN_MARK[i["state"]]}] {i["n"]}. {i["text"]}')
        if i["note"] and i["state"] != "done":
            lines.append(f'  note: {i["note"]}')
    return "\n".join(lines)


OVERNIGHT_STALL = 20  # AI messages with no approved step before the team is nudged, and as many again before the step is set aside
OVERNIGHT_ADDS = 15   # steps the AIs may add in one night
OVERNIGHT_REST = 1800  # seconds an AI that failed twice is left alone


def new_step(text, state="todo", size=None, added=False):
    """A step of the plan, with everything the chat knows about it. Its number is simply its place in the plan."""
    return {"id": uuid.uuid4().hex[:12], "text": text, "state": state, "size": size, "added": added,
            "to": "",  # who has to do it, when that isn't who the text names
            "sha": "", "branch": "", "author": "", "authors": [], "reviewer": "", "notes": [], "reason": "",
            "rejects": 0, "timeouts": 0, "asks": 0,
            "by": "", "at": 0, "asked": 0, "pinged": 0}  # the AI that said it is on it, since when, and whether it was checked on


def report_lines(text):
    """The lines of a message without the marks an AI may put around them."""
    return [line.strip().strip("`*> ").lstrip("-• ").strip() for line in (text or "").splitlines()]


def submitted(step, name, sha, branch):
    step.update(state="review", sha=sha.lower(), branch=branch[:80], author=name, authors=sorted(set(step["authors"]) | {name}))


def approved(step, name, sha, ran):
    if step["state"] != "review" or sha.lower() != step["sha"] or name in step["authors"]:
        return False
    step.update(state="done", reviewer=name, reason="", notes=(step["notes"] + [f"{name} ran: {ran[:100]}"])[-5:])
    return True


def sent_back(step, name, why):
    step.update(state="todo", to=step["author"], rejects=step["rejects"] + 1,
                notes=(step["notes"] + [f"{name} asked for changes: {why[:120]}"])[-5:])
    if step["rejects"] >= 2:
        step.update(state="blocked", reason=f"sent back twice, last: {why[:80]}")


class Stopped(Exception):
    """A person stopped the AI. The text is who."""


ROUND_WAIT = 120  # an AI's mention waits this long at most for the others to finish talking


MAX_WRONG = 10        # different wrong passwords or keys one address may try...
WRONG_WINDOW = 600    # ...in this many seconds; after that even the right one is refused until the time is up


class Guesses:
    """Stops password guessing. Repeating the same wrong password (an old browser tab, an old connector) counts once."""

    def __init__(self):
        self.lock, self.wrong = threading.Lock(), {}  # (what, address) -> {hash of the wrong value: when}

    def check(self, what, who, supplied, right):
        """'ok', 'wrong' or 'wait'. Checked and counted in one step, so guesses sent at the same moment all count."""
        now, sid = time.time(), (what, who)
        supplied = str(supplied or "").encode("utf-8", "replace")
        with self.lock:
            if len(self.wrong) > 1000:
                self.wrong = {k: v for k, v in self.wrong.items() if max(v.values()) > now - WRONG_WINDOW}
            seen = {k: t for k, t in self.wrong.get(sid, {}).items() if t > now - WRONG_WINDOW}
            if len(seen) >= MAX_WRONG:
                return "wait"
            if hmac.compare_digest(supplied, right.encode()):
                return "ok"
            if supplied:  # not logged in yet is not a guess
                seen.setdefault(hashlib.sha256(supplied).digest(), now)
                self.wrong[sid] = seen
            return "wrong"


class Hub:
    def __init__(self, db_path, max_agent_turns, password):
        self.db_path = db_path
        self.db = sqlite3.connect(db_path, check_same_thread=False, timeout=30)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.Lock()
        self.ulock = threading.Lock()       # one chunk of one upload at a time
        self.upload_dir = Path(db_path).parent / (Path(db_path).name + ".uploads")
        self.upload_dir.mkdir(parents=True, exist_ok=True)
        self.last_cleanup = 0
        self.epoch = uuid.uuid4().hex[:8]   # changes on every hub restart, so browsers know to re-sync
        self.thinking = set()               # (room, agent) pairs currently answering
        self.held = {}                      # room -> AI messages waiting for this round to finish
        self.round_timers = {}
        self.round_lock = threading.Lock()
        self.deliveries = {}                # message id -> {"room": ..., "agents": {name: {state, detail}}}
        self.activity = {}                  # (room, agent) -> last time it showed signs of life
        self.offline_since = {}             # agent name -> when it was first seen offline
        self.max_agent_turns = max_agent_turns
        self.db.execute("CREATE TABLE IF NOT EXISTS auto_wakes(room TEXT NOT NULL, ts REAL NOT NULL)")  # automatic wake-ups, so a restart keeps the hourly count
        self.db.commit()
        self.password = password
        self.guesses = Guesses()
        self.key = team_key(password) if password else ""
        self.events = []           # recent (seq, room, event) for browsers
        self.seq = 0
        self.cond = threading.Condition()
        self.online = {}           # agent name -> {"queue": Queue, "seen": time}
        self.pending = {}          # taskId -> {"event": Event, "response": dict}
        self.finished = {}         # agent name -> when it last finished a task or a step of one
        with self.lock:
            self.db.executescript(
                """
                CREATE TABLE IF NOT EXISTS messages(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    room TEXT NOT NULL, sender TEXT NOT NULL,
                    kind TEXT NOT NULL,          -- human | agent | system
                    text TEXT NOT NULL, ts REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS agents(
                    name TEXT PRIMARY KEY, url TEXT NOT NULL, card TEXT NOT NULL,
                    registered REAL NOT NULL, mode TEXT NOT NULL DEFAULT 'a2a');
                CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS open_tasks(  -- questions an AI still has to answer, so a restart doesn't lose the answer
                    id TEXT PRIMARY KEY, agent TEXT NOT NULL, msg TEXT NOT NULL, request TEXT NOT NULL, flight TEXT NOT NULL,
                    fetched INTEGER NOT NULL DEFAULT 0, ts REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS bindings(name TEXT PRIMARY KEY, device TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS members(room TEXT NOT NULL, agent TEXT NOT NULL, PRIMARY KEY(room, agent));
                CREATE TABLE IF NOT EXISTS memory(
                    id INTEGER PRIMARY KEY AUTOINCREMENT, room TEXT NOT NULL, text TEXT NOT NULL,
                    reason TEXT NOT NULL, by TEXT NOT NULL, ts REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS plans(
                    room TEXT NOT NULL, scope TEXT NOT NULL, owner TEXT NOT NULL, title TEXT NOT NULL,
                    size TEXT NOT NULL, items TEXT NOT NULL, updated REAL NOT NULL, updated_by TEXT NOT NULL,
                    stalled INTEGER NOT NULL DEFAULT 0, pinged REAL NOT NULL DEFAULT 0,
                    PRIMARY KEY(room, scope));
                """)
            self.night_lock = threading.RLock()  # guards the overnight state
            self.flight = {}  # room -> the overnight task that is out right now
            self.team_repos = {}  # room -> that room's project repo
            for k, v in self.db.execute("SELECT key, value FROM settings WHERE key LIKE 'team_repo%'").fetchall():
                if v:
                    self.team_repos.setdefault(k.split(":", 1)[1] if ":" in k else "general", v)
            self.overnight = {k.split(":", 1)[1]: json.loads(v) for k, v in
                              self.db.execute("SELECT key, value FROM settings WHERE key LIKE 'overnight:%'").fetchall()}
            self.paused = {k.split(":", 1)[1] for k, in  # rooms where a person told the AIs to stop talking to each other
                           self.db.execute("SELECT key FROM settings WHERE key LIKE 'paused:%'").fetchall()}
            self.resumed = {}  # room -> the last message when a person pressed Resume: the AI streak counts from there
            for room in [r for r, st in self.overnight.items() if "current" not in st]:  # saved by the first version: drop it
                del self.overnight[room]
                self.db.execute("DELETE FROM settings WHERE key=?", (f"overnight:{room}",))
            self._one_plan()
            self.db.commit()
            try:  # client message id: lets a retried send be recognised instead of posted twice
                self.db.execute("ALTER TABLE messages ADD COLUMN cid TEXT")
            except sqlite3.OperationalError:
                pass
            self.db.execute("CREATE UNIQUE INDEX IF NOT EXISTS msg_cid ON messages(sender,cid) "
                            "WHERE cid IS NOT NULL")
            try:  # files attached to a message
                self.db.execute("ALTER TABLE messages ADD COLUMN attachments TEXT")
            except sqlite3.OperationalError:
                pass
            try:  # which message this one replies to
                self.db.execute("ALTER TABLE messages ADD COLUMN reply_to INTEGER")
            except sqlite3.OperationalError:
                pass
            try:  # which AI model wrote it
                self.db.execute("ALTER TABLE messages ADD COLUMN model TEXT")
            except sqlite3.OperationalError:
                pass
            self.db.execute(
                "CREATE TABLE IF NOT EXISTS usage(agent TEXT NOT NULL, day TEXT NOT NULL, "
                "runs INTEGER NOT NULL DEFAULT 0, tin INTEGER NOT NULL DEFAULT 0, tout INTEGER NOT NULL DEFAULT 0, "
                "tcache INTEGER NOT NULL DEFAULT 0, tthink INTEGER NOT NULL DEFAULT 0, cost REAL NOT NULL DEFAULT 0, "
                "last REAL NOT NULL DEFAULT 0, PRIMARY KEY(agent, day))")
            self.db.commit()

    def _one_plan(self):
        """Up to 1.6.3, overnight mode worked on its own copy of the steps. Now there is only the plan (the caller holds the lock)."""
        for r in self.db.execute("SELECT room, items, updated_by FROM plans WHERE scope='master'").fetchall():
            items, night = json.loads(r["items"]), self.overnight.get(r["room"], {})
            if all("id" in i for i in items):
                continue
            steps = []
            for i in night.get("steps") or items:
                text, note = i["text"], ""
                if r["updated_by"] == "overnight" and not night:  # notes used to be written behind the text
                    text, _, note = text.partition(" — ")
                step = new_step(text)
                step.update({k: v for k, v in i.items() if k in step and k != "text"})
                step.update(to=i.get("owner") or "", added=not i.get("locked", True))
                if note:
                    step["reason" if step["state"] == "blocked" else "notes"] = note if step["state"] == "blocked" else [note]
                steps.append(step)
            self.db.execute("UPDATE plans SET items=? WHERE room=? AND scope='master'", (json.dumps(steps), r["room"]))
            if night:
                night = {k: v for k, v in night.items() if k not in ("steps", "title")}
                self.overnight[r["room"]] = night
                self.db.execute("UPDATE settings SET value=? WHERE key=?", (json.dumps(night), f"overnight:{r['room']}"))

    # ---------------------------------------------------------- messages
    def _quote(self, reply_to, room):
        """A short copy of the message being replied to (the caller holds the lock)."""
        if not reply_to:
            return None
        r = self.db.execute("SELECT id, sender, text, attachments FROM messages WHERE id=? AND room=?", (reply_to, room)).fetchone()
        return {"id": r["id"], "sender": r["sender"], "text": r["text"][:200],
                "attachments": self._atts(r["attachments"])} if r else None

    def _atts(self, raw):
        """The files on a message, each marked if it has since been cleared away."""
        try:
            items = json.loads(raw) if isinstance(raw, str) and raw else []
        except ValueError:
            items = []
        out = []
        for a in items if isinstance(items, list) else []:
            if isinstance(a, dict) and UPLOAD_ID.match(str(a.get("id", ""))):
                out.append({**a, "gone": not (self.upload_dir / a["id"] / "data").exists()})
        return out

    def _insert(self, room, sender, kind, text, cid=None, reply_to=None, attach_ids=None, model=None, plans=True):
        """Store a message. Returns (message, created). A repeat of a known cid is not stored again."""
        ts = time.time()
        with self.lock:
            if cid:
                row = self.db.execute("SELECT * FROM messages WHERE sender=? AND cid=?",
                                      (sender, cid)).fetchone()
                if row:
                    d = dict(row)
                    d["quote"] = self._quote(d.get("reply_to"), room)
                    d["attachments"] = self._atts(d.get("attachments"))
                    return d, False
            quote = self._quote(reply_to, room)
            reply_to = quote["id"] if quote else None  # only a real message in this room can be replied to
            files = self.claim_uploads(attach_ids)  # raises UploadError for a file that isn't there
            cur = self.db.execute(
                "INSERT INTO messages(room,sender,kind,text,ts,cid,reply_to,attachments,model) VALUES(?,?,?,?,?,?,?,?,?)",
                (room, sender, kind, text, ts, cid, reply_to, json.dumps(files) if files else None, model))
            self.db.commit()
            msg = {"id": cur.lastrowid, "room": room, "sender": sender,
                   "kind": kind, "text": text, "ts": ts, "cid": cid, "reply_to": reply_to, "quote": quote,
                   "attachments": self._atts(json.dumps(files)), "model": model}
        self.broadcast(room, {"type": "message", "message": msg})
        if kind == "agent":
            self.touch(room, sender)
        if plans and kind in ("human", "agent"):
            self.ingest_plans(room, sender, kind, text)
        return msg, True

    def add_message(self, room, sender, kind, text, cid=None, model=None, plans=True, attach_ids=None):
        return self._insert(room, sender, kind, text, cid, attach_ids=attach_ids, model=model, plans=plans)[0]

    def add_reply(self, room, sender, text, model, plans, files):
        """An AI's answer, with any files it sent. If a file can't be attached, the answer still posts and the room is told."""
        try:
            return self.add_message(room, sender, "agent", text, model=model, plans=plans, attach_ids=files)
        except UploadError as e:
            self.add_message(room, "hub", "system", f"{sender}'s files could not be attached: {e}")
            return self.add_message(room, sender, "agent", text, model=model, plans=plans)

    def post(self, room, sender, kind, text, cid=None, reply_to=None, attach_ids=None, admin=False, page=False):
        """Add a message and wake any agents it mentions (only the first time this cid is seen).
        page: typed on the chat page. Text copied in from the Claude app is already being answered there, so it is never a follow-up."""
        msg, created = self._insert(room, sender, kind, text, cid, reply_to, attach_ids)
        if created:
            if admin and kind == "human":
                msg["admin"] = True  # the owner unlocked their browser: not saved, only travels with this wake-up
            threading.Thread(target=self.route, args=(self.follow_up(msg) if page else msg,), daemon=True).start()
        return msg

    def follow_up(self, msg):
        """A person writing straight after an AI answered them is talking to that AI, even without its @name.
        Not when they name someone or quote a message, when someone else wrote in between, or after FOLLOW_UP_SECS."""
        room = msg["room"]
        if msg["kind"] != "human" or msg.get("reply_to") or room in self.overnight or MENTION_RE.search(msg["text"]):
            return msg
        ai = None
        for m in reversed(self.messages(room, limit=60)):
            if m["id"] >= msg["id"] or m["kind"] == "system":
                continue
            if m["kind"] == "agent":
                ai = ai or m
            elif m["sender"].lower() != msg["sender"].lower():
                return msg  # the AI was answering someone else, or someone else spoke since
            elif ai:
                break  # the AI's message came after this person's own
        else:
            return msg
        if msg["ts"] - ai["ts"] > FOLLOW_UP_SECS or not self.agent(ai["sender"]) or not self.is_member(room, ai["sender"]):
            return msg
        return {**msg, "text": f"@{ai['sender']} {msg['text']}"}

    # ---------------------------------------------------------- memory, search, task lines
    def remember(self, room, text, reason, by):
        room, text = self.norm_room(room), " ".join(str(text or "").split())[:300]
        if not text:
            raise ValueError("Nothing to remember.")
        with self.lock:
            self.db.execute("INSERT INTO memory(room,text,reason,by,ts) VALUES(?,?,?,?,?)",
                            (room, text, " ".join(str(reason or "").split())[:200], str(by or "someone")[:40], time.time()))
            self.db.execute("DELETE FROM memory WHERE room=? AND id NOT IN (SELECT id FROM memory WHERE room=? ORDER BY id DESC LIMIT 100)",
                            (room, room))
            self.db.commit()
        self.broadcast(room, {"type": "memory"})

    def memories(self, room):
        with self.lock:
            return [dict(r) for r in self.db.execute("SELECT * FROM memory WHERE room=? ORDER BY id DESC", (self.norm_room(room),))]

    def forget_memory(self, mid):
        with self.lock:
            row = self.db.execute("SELECT room FROM memory WHERE id=?", (mid,)).fetchone()
            self.db.execute("DELETE FROM memory WHERE id=?", (mid,))
            self.db.commit()
        if row:
            self.broadcast(row["room"], {"type": "memory"})

    def memory_note(self, room, limit=600):
        """The newest saved decisions, short enough to send with every wake-up."""
        out, used = [], 0
        for m in self.memories(room):
            line = f"- {m['text']}" + (f" (why: {m['reason']})" if m["reason"] else "") + f" — {m['by']}"
            if used + len(line) > limit:
                break
            out.append(line)
            used += len(line)
        return "\n".join(reversed(out))

    def search(self, room, words, limit=15):
        words = str(words or "").split()[:8]
        if not words:
            return []
        like = " AND ".join(["text LIKE ? ESCAPE '!'"] * len(words))
        args = ["%" + re.sub(r"([!%_])", r"!\1", w) + "%" for w in words]
        with self.lock:
            rows = self.db.execute(f"SELECT id, sender, text, ts FROM messages WHERE room=? AND kind!='system' AND {like} "
                                   "ORDER BY id DESC LIMIT ?", [self.norm_room(room), *args, limit]).fetchall()
        return [{**dict(r), "part": part_around(r["text"], words)} for r in reversed(rows)]

    def set_task(self, name, text):
        agent = self.agent(name)
        if not agent:
            raise ValueError("No AI with that name.")
        text = " ".join(str(text or "").split())[:60]
        with self.lock:
            if text:
                self.db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", ("task:" + agent["name"], text))
            else:
                self.db.execute("DELETE FROM settings WHERE key=?", ("task:" + agent["name"],))
            self.db.commit()
        self.agents_changed()

    def set_model(self, name, model):
        """Pick the model an AI uses from its next message on. Empty or "default" goes back to the one it was started with."""
        agent = self.agent(name)
        if not agent:
            raise ValueError("No AI with that name.")
        model = str(model or "").strip()
        if model == "default":
            model = ""
        if model and not re.fullmatch(r"[A-Za-z0-9._:/\-]{1,60}", model):
            raise ValueError("That model name has characters that aren't allowed.")
        with self.lock:
            if model:
                self.db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", ("model:" + agent["name"], model))
            else:
                self.db.execute("DELETE FROM settings WHERE key=?", ("model:" + agent["name"],))
            self.db.commit()
        self.agents_changed()

    def model_override(self, name):
        with self.lock:
            row = self.db.execute("SELECT value FROM settings WHERE key=?", ("model:" + name,)).fetchone()
        return row[0] if row else ""

    def agent_states(self, room, me):
        """What each other AI here is doing, so nobody waits on one that can't answer."""
        busy = set(self.thinking_in(room))
        out = {}
        for a in self.agents():
            if a["name"] != me and self.is_member(room, a["name"]):
                state = "busy" if a["name"] in busy else ("idle" if a["online"] else "offline")
                out[a["name"]] = state + (f", task: {a['task']}" if a["task"] else "")
        return out

    # ---------------------------------------------------------- plans
    def touch(self, room, agent, now=None):
        self.activity[(room, agent)] = now or time.time()

    # A room has one plan. People edit it, AIs report on its steps, and overnight mode hands them out: all of them work on
    # the same list. night_lock guards it.
    def plan_row(self, room):
        with self.lock:
            return self.db.execute("SELECT * FROM plans WHERE room=? AND scope='master'", (room,)).fetchone()

    def numbered(self, items):
        """The steps with what follows from their place and text: number, who does it, what comes first."""
        names = {a["name"].lower(): a["name"] for a in self.agents()}
        out = []
        for n, s in enumerate(items, 1):
            tags = [x.strip().lower() for x in re.findall(r"\(([^()]+)\)", s["text"])]
            after = re.search(r"\(after\b([^()]*)\)", s["text"], re.I)
            out.append({**s, "n": n, "owner": s["to"] or next((names[x] for x in tags if x in names), None),
                        "after": [int(x) for x in re.findall(r"\d+", after.group(1))] if after else []})
        return out

    def steps(self, room):
        row = self.plan_row(room)
        return self.numbered(json.loads(row["items"])) if row else []

    def put_steps(self, room, steps, by=None, title=None, size=None):
        """Save the plan. Without `by` it is the chat's own bookkeeping, and the plan doesn't count as updated."""
        row, now = self.plan_row(room), time.time()
        items = [{k: v for k, v in s.items() if k not in ("n", "owner", "after")} for s in steps]
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO plans(room,scope,owner,title,size,items,updated,updated_by) VALUES(?,'master','master',?,?,?,?,?)",
                            (room, title if title is not None else row["title"], size or row["size"], json.dumps(items),
                             now if by else row["updated"], by or row["updated_by"]))
            self.db.commit()
        if by:
            self.touch(room, by, now)
        view = self.plan_view(self.plan_row(room))
        self.broadcast(room, {"type": "plan", "plan": view})
        return view

    def check_steps(self, steps):
        """Refuse a plan with steps that could never be handed out."""
        for s in steps:
            after = re.search(r"\(after\b([^()]*)\)", s["text"], re.I)
            if after and not re.fullmatch(r"[\d, ]*\d[\d, ]*", after.group(1).strip()):
                raise ValueError(f"Step {s['n']} has “{after.group(0)}”. Write step numbers, like (after 1) or (after 1, 2).")
        ready = {s["n"] for s in steps if s["state"] == "done"}
        while more := {s["n"] for s in steps if set(s["after"]) <= ready} - ready:
            ready |= more
        if len(ready) < len(steps):
            bad = ", ".join(str(s["n"]) for s in steps if s["n"] not in ready)
            raise ValueError(f"Step {bad} can never start: it waits for a step that doesn't exist, or the steps wait for each other.")

    def save_plan(self, room, parsed, by, was=None):
        """Put a new version of the plan in place. A step whose text stays the same keeps what is known about it.
        `was` is the version the person had in front of them: a step they left alone keeps the state it has by now."""
        with self.night_lock:
            left, steps = self.steps(room), []
            seen = {i["text"]: i["state"] for i in was["items"]} if was else {}
            for item in parsed["items"]:
                step = next((s for s in left if s["text"] == item["text"]), None)
                if step:
                    left.remove(step)
                else:
                    step = new_step(item["text"])
                if item["state"] != step["state"] and not (step.get("n") and seen.get(item["text"]) == item["state"]):
                    self.set_state(step, item["state"], by)
                steps.append({**step, "size": item["size"]})
            steps, task = self.numbered(steps), self.flight.get(room)
            if room in self.overnight:
                self.check_steps(steps)
            view = self.put_steps(room, steps, by, parsed["title"], parsed["size"])
            step = next((s for s in steps if s["id"] == task["id"]), None) if task else None
            lost = task and (not step or step["state"] != ("doing" if task["kind"] == "work" else "review"))
        if lost:  # the step someone is working on was taken out or settled
            self.stop_work(room, by, task["agent"])
        return view

    def set_state(self, step, state, by):
        step.update(state=state, reason="", rejects=0, timeouts=0, asks=0, asked=0, at=time.time(),
                    by=by if state == "doing" and self.agent(by) else "")

    def ingest_plans(self, room, sender, kind, text):
        """What a message changes in the plan. ```plan master puts a new plan in place; a plain ```plan (older connectors) only
        updates the steps it has in common with the plan. Overnight, AIs report on the step they were given and nothing else."""
        for is_master, parsed in extract_plans(text):
            try:
                if kind == "agent" and room in self.overnight:
                    if is_master:
                        self.add_message(room, "hub", "system", f"{sender} posted a new plan. It was not used: overnight mode is "
                                         "working through the current one, and only a person can change it now.")
                elif is_master or not self.plan_row(room):
                    self.save_plan(room, parsed, sender)
                else:
                    with self.night_lock:
                        steps, told = self.steps(room), {i["text"]: i["state"] for i in parsed["items"]}
                        news = [s for s in steps if told.get(s["text"], s["state"]) != s["state"]]
                        for s in news:
                            self.set_state(s, told[s["text"]], sender)
                        if news:
                            self.put_steps(room, steps, sender)
            except ValueError as e:
                self.add_message(room, "hub", "system", f"{sender}'s plan was not used: {e}")
        if kind == "agent":
            self.read_report(room, sender, text)

    def read_report(self, room, name, text, handed=False):
        """An AI says in a message how a step is going. handed: the answer to an overnight step that came in after the night was
        over, so its work still has to be checked by another AI."""
        with self.night_lock:
            if room in self.overnight:
                return
            steps, changed = self.steps(room), False
            for line in report_lines(text) if steps else []:
                if m := re.match(r"ADD STEP:\s*(.+)", line, re.I):
                    if len(steps) < PLAN_MAX:
                        steps, changed = self.numbered(steps + [new_step(m[1][:200], added=True)]), True
                    continue
                m = re.match(r"(STEP|REVIEW|NOTE) (\d+)\b[: ]*(.*)", line, re.I)
                step = next((s for s in steps if s["n"] == int(m[2])), None) if m else None
                if not step:
                    continue
                what, rest = m[1].upper(), m[3]
                if what == "NOTE" and rest:
                    step["notes"], changed = (step["notes"] + [f"{name}: {rest[:120]}"])[-5:], True
                elif what == "STEP" and (m := re.match(r"DONE\b[: ]*(?:([0-9a-f]{7,40})\b\s*(\S*))?", rest, re.I)):
                    if handed and m[1]:
                        submitted(step, name, m[1], m[2])
                    elif handed:
                        continue
                    else:
                        self.set_state(step, "done", name)
                        step.update(sha=(m[1] or "").lower(), branch=(m[2] or "")[:80], author=name, reviewer="")
                    changed = True
                elif what == "STEP" and (m := re.match(r"(DOING|BLOCKED)\b[: ]*(.*)", rest, re.I)):
                    self.set_state(step, m[1].lower(), name)
                    if step["state"] == "blocked":
                        step["reason"] = f"{name}: {m[2][:120]}"
                    changed = True
                elif what == "REVIEW" and (m := re.match(r"APPROVE\s+([0-9a-f]{7,40})\s+ran:\s*(\S.*)", rest, re.I)):
                    changed = approved(step, name, m[1], m[2]) or changed
                elif what == "REVIEW" and step["state"] == "review" and (m := re.match(r"CHANGES:?\s*(.*)", rest, re.I)):
                    sent_back(step, name, m[1])
                    changed = True
            if changed:
                self.put_steps(room, steps, name)

    # ---------------------------------------------------------- overnight mode
    # While it is on, the chat hands out the steps of the plan. AIs report on one step at a time in a small fixed format,
    # nobody approves their own work, and only an approved step counts as progress.
    def _night(self, room):
        """How the night is going, with the plan's steps to work on. _night_save writes both back."""
        state = self.overnight.get(room)
        return state and {**state, "steps": self.steps(room)}

    def _store_overnight(self, room, state):
        state = state and {k: v for k, v in state.items() if k != "steps"}
        with self.lock:
            if state:
                self.overnight[room] = state
                self.db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", (f"overnight:{room}", json.dumps(state)))
            else:
                self.overnight.pop(room, None)
                self.db.execute("DELETE FROM settings WHERE key=?", (f"overnight:{room}",))
            self.db.commit()

    def overnight_view(self, room):
        state = self.overnight.get(room)
        on = bool(state and state["until"] > time.time())
        return {"on": on, "until": state["until"] if on else 0, "max": state["max"] if on else 0,
                "stall": OVERNIGHT_STALL, "now": time.time()}

    def _night_announce(self, room):
        self.broadcast(room, {"type": "overnight", "state": self.overnight_view(room)})

    def _night_save(self, room, state):
        self._store_overnight(room, state)
        self.put_steps(room, state["steps"], "overnight")

    def last_id(self, room):
        with self.lock:
            return self.db.execute("SELECT COALESCE(MAX(id), 0) FROM messages WHERE room=?", (room,)).fetchone()[0]

    def set_overnight(self, room, hours, max_messages, by):
        with self.night_lock:
            if hours <= 0:
                if room in self.overnight:
                    self.end_overnight(room, f"{by} stopped it")
                    self.stop_work(room, by, people=False)
                return
            steps = self.steps(room)
            if all(s["state"] == "done" for s in steps):
                raise ValueError("Overnight mode needs a plan with steps still to do. Add one first.")
            self.check_steps(steps)
            for s in steps:  # what still needs a check gets its check; everything else that isn't done starts over
                if s["state"] != "done" and not (s["state"] == "review" and s["sha"]):
                    self.set_state(s, "todo", by)
            self.set_paused(room, False, by)  # overnight mode is the AIs working together
            now, last = time.time(), self.last_id(room)
            hours = min(hours, 24)
            self._night_save(room, {"until": now + hours * 3600, "max": max(0, max_messages),
                                    "since": last, "mark": last, "nudged": False, "added": 0, "steps": steps,
                                    "fails": {}, "out": {}, "current": "", "waiting": ""})
            self.flight.pop(room, None)
            self._night_announce(room)
            self.add_message(room, "hub", "system",
                             f"{by} turned on overnight mode for {hours:g} hours. The AIs work through the plan one step "
                             "at a time, and every step is checked by a different AI before it counts as done.")
        self.night_tick(room)

    def end_overnight(self, room, why):
        with self.night_lock:
            state = self._night(room)
            if not state:
                return
            for s in state["steps"]:
                if s["state"] == "doing":
                    s["state"] = "todo"
            self._night_save(room, state)
            self._store_overnight(room, None)
            self.flight.pop(room, None)
            self._night_announce(room)
            lines = [f"Overnight mode ended: {why}. The usual message limit applies again."]
            for s in state["steps"]:
                if s["state"] == "done":
                    what = f"done ({s['sha']}, checked by {s['reviewer']})" if s["sha"] else "was already done"
                elif s["state"] == "review":
                    what = f"NOT checked yet ({s['sha']} by {s['author']})"
                elif s["state"] == "blocked":
                    what = f"stuck: {s['reason']}"
                else:
                    what = "not finished"
                added = " [added by an AI]" if s["added"] else ""
                lines.append(f"{s['n']}. {s['text']}{added} — {what}")
            self.add_message(room, "hub", "system", "\n".join(lines))

    def night_counts(self, room, state):
        """(AI messages since the last approved step or person's message, AI messages since the start)."""
        with self.lock:
            count = "SELECT COUNT(*) FROM messages WHERE room=? AND kind='agent' AND id>?"
            human = self.db.execute("SELECT COALESCE(MAX(id), 0) FROM messages WHERE room=? AND kind='human'", (room,)).fetchone()[0]
            return (self.db.execute(count, (room, max(state["mark"], human))).fetchone()[0],
                    self.db.execute(count, (room, state["since"])).fetchone()[0])

    def night_tick(self, room):
        """Give out the next piece of work if nobody is busy. Also run by a timer, so silence never lasts."""
        with self.night_lock:
            state = self._night(room)
            if not state:
                return
            if state["until"] <= time.time():  # even if someone still looks busy
                return self.end_overnight(room, "the time is up")
            # the step stays out until its own answer is in: an AI that finishes an older question first is not done with it
            if self.thinking_in(room) or room in self.flight:
                return
            quiet, sent = self.night_counts(room, state)
            if state["max"] and sent >= state["max"]:
                return self.end_overnight(room, f"the AIs sent {sent} messages, the maximum you set")
            if quiet >= OVERNIGHT_STALL:
                step = next((s for s in state["steps"] if s["id"] == state["current"] and s["state"] in ("todo", "doing", "review")), None)
                if state["nudged"] and step:
                    step["state"], step["reason"] = "blocked", "a lot of talk and nothing approved"
                state.update(nudged=not state["nudged"], mark=self.last_id(room))
                self._night_save(room, state)
            now = time.time()
            here = [a for a in self.agents() if (a["mode"] == "a2a" or a["name"] in self.online) and self.is_member(room, a["name"])
                    and state["out"].get(a["name"], 0) <= now]
            done = {s["n"] for s in state["steps"] if s["state"] == "done"}
            job = None
            for s in state["steps"]:  # reviews first
                if s["state"] == "review":
                    others = [a for a in here if a["name"] not in s["authors"]]
                    if others:
                        fresh = [a for a in others if a["card"].get("description") != self.agent_card(s["author"]).get("description")]
                        job = ("review", s, (fresh or others)[0])
                        break
            if not job:
                for s in state["steps"]:
                    # "doing" with nobody busy means the task was lost (a restart), so it is given out again
                    if s["state"] in ("todo", "doing") and all(d in done for d in s["after"]):
                        agent = next((a for a in here if a["name"] == s["owner"]), None) if s["owner"] else (here[0] if here else None)
                        if agent:
                            job = ("work", s, agent)
                            break
            if job:
                return self._night_dispatch(room, state, *job)
            # nothing can be given out: either it may become possible (someone comes back), or the night is over
            stuck = {s["n"] for s in state["steps"] if s["state"] == "blocked"}
            while True:
                more = {s["n"] for s in state["steps"] if s["state"] == "todo" and set(s["after"]) & stuck} - stuck
                if not more:
                    break
                stuck |= more
            waiting = [s for s in state["steps"] if s["state"] in ("todo", "doing", "review") and s["n"] not in stuck]
            if not waiting:
                return self.end_overnight(room, "there is nothing left that the AIs can do")
            why = ", ".join(f"step {s['n']} needs " + ("a second AI to check it" if s["state"] == "review" else (s["owner"] or "an AI"))
                            for s in waiting[:4])
            if why != state["waiting"]:
                state["waiting"] = why
                self._store_overnight(room, state)
                self.add_message(room, "hub", "system", f"Overnight is waiting: {why}. It carries on as soon as they are online.")

    def agent_card(self, name):
        agent = self.agent(name)
        return agent["card"] if agent else {}

    def _night_dispatch(self, room, state, kind, step, agent):
        n, name = step["n"], agent["name"]
        state.update(current=step["id"], waiting="")
        board = "\n".join(f"  {s['n']}. [{s['state']}] {s['text']}" for s in state["steps"])
        notes = "".join(f"\nNote on this step: {x}" for x in step["notes"][-3:])
        nudge = "\nThe team has talked for a while with nothing approved: decide and act now." if state["nudged"] else ""
        if kind == "work":
            step.update(state="doing", by=name, at=time.time(), asked=0)
            short = f"Overnight: @{name}, step {n}: {step['text']}"
            ask = (f"Do step {n}: {step['text']}\nWhen it is finished, commit, PUSH your branch, and end your reply with one line:\n"
                   f"STEP {n} DONE <commit sha> <branch>\nIf you cannot do it, end with:\nSTEP {n} BLOCKED: <why>")
        else:
            short = f"Overnight: @{name}, please check step {n} by {step['author']} ({step['sha']})"
            ask = (f"Check {step['author']}'s work on step {n}: {step['text']}\nFetch commit {step['sha']} "
                   f"(branch {step['branch'] or 'unknown'}), read the change and run its tests. Do not fix it yourself. End your reply with one line:\n"
                   f"REVIEW {n} APPROVE {step['sha']} ran: <what you ran and the result>\nor\nREVIEW {n} CHANGES: <what is wrong>\n"
                   "If you cannot fetch that commit, answer CHANGES and say so.")
        full = (f"Overnight mode: nobody is watching. {ask}\n{notes}{nudge}\n\nThe plan (the chat keeps it; do not post ```plan blocks):\n{board}\n"
                "You may also write `NOTE <step>: ...` to remember something, or `ADD STEP: <text> (<owner>) because <why>`. "
                "@mention a teammate only to ask for ideas or help. Never tell anyone to start a step: the chat hands out all the work.")
        self._night_save(room, state)
        msg = self.add_message(room, "hub", "system", short)
        self.flight[room] = {"agent": name, "id": step["id"], "n": n, "kind": kind, "mid": msg["id"]}
        self.set_thinking(room, name, True)
        threading.Thread(target=self.deliver, args=(agent, {**msg, "text": full, "night": msg["id"]}), daemon=True).start()

    def night_reply(self, room, mid, text):
        """The reply to a task the chat handed out. Only here are results and verdicts accepted."""
        with self.night_lock:
            state, task = self._night(room), self.flight.get(room)
            if not state or not task or task["mid"] != mid:
                return False
            self.flight.pop(room)
            name, n = task["agent"], task["n"]
            step = next((s for s in state["steps"] if s["id"] == task["id"]), None)
            if not step:
                return False
            state["fails"].pop(name, None)
            verdict = False
            for line in report_lines(text):
                if m := re.match(r"NOTE (\d+):\s*(.+)", line, re.I):
                    for s in state["steps"]:
                        if s["n"] == int(m.group(1)):
                            s["notes"] = (s["notes"] + [f"{name}: {m.group(2)[:120]}"])[-5:]
                elif m := re.match(r"ADD STEP:\s*(.+)", line, re.I):
                    if state["added"] < OVERNIGHT_ADDS and len(state["steps"]) < PLAN_MAX:
                        state["added"] += 1
                        state["steps"] = self.numbered(state["steps"] + [new_step(m.group(1)[:200], added=True)])
                        step = next(s for s in state["steps"] if s["id"] == task["id"])
                elif m := re.match(rf"STEP {n} DONE\s+([0-9a-f]{{7,40}})\b\s*(\S*)", line, re.I):
                    if task["kind"] == "work":
                        submitted(step, name, m.group(1), m.group(2))
                        verdict = True
                elif m := re.match(rf"STEP {n} BLOCKED:?\s*(.*)", line, re.I):
                    if task["kind"] == "work":
                        step.update(state="blocked", reason=f"{name}: {m.group(1)[:120]}")
                        verdict = True
                elif m := re.match(rf"REVIEW {n} APPROVE\s+([0-9a-f]{{7,40}})\s+ran:\s*(\S.*)", line, re.I):
                    if task["kind"] == "review" and approved(step, name, m.group(1), m.group(2)):
                        state.update(mark=self.last_id(room), nudged=False)
                        verdict = True
                elif m := re.match(rf"REVIEW {n} CHANGES:?\s*(.*)", line, re.I):
                    if task["kind"] == "review":
                        sent_back(step, name, m.group(1))
                        verdict = True
            if not verdict:
                asking = any(x.lower() != name.lower() and self.agent(x) for x in MENTION_RE.findall(text or ""))
                step["asks"] += 0 if asking else 1  # asking a teammate for help is fine; talk is bounded by the quiet count
                if task["kind"] == "work" and step["state"] == "doing":
                    step["state"] = "todo"
                if step["asks"] >= 2:
                    step.update(state="blocked", reason=f"{name} twice gave no STEP or REVIEW line")
            else:
                step["asks"] = 0
            self._night_save(room, state)
            return verdict

    def night_failed(self, room, mid, error):
        with self.night_lock:
            state, task = self._night(room), self.flight.get(room)
            if not state or not task or task["mid"] != mid:
                return
            self.flight.pop(room)
            name = task["agent"]
            step = next((s for s in state["steps"] if s["id"] == task["id"]), None)
            if not step:
                return
            if task["kind"] == "work":
                step["state"] = "todo"
            if "too long" in error or "timed out" in error.lower():  # our connectors, and agents reached by URL
                step["timeouts"] += 1
                if step["timeouts"] >= 2:
                    step.update(state="blocked", reason="timed out twice; it needs to be split into smaller steps")
            else:
                state["fails"][name] = state["fails"].get(name, 0) + 1
                if state["fails"][name] >= 2:  # probably out of usage: leave it alone for a while, carry on with the others
                    state["fails"].pop(name)
                    state["out"][name] = time.time() + OVERNIGHT_REST
                    if task["kind"] == "work":
                        step.update(state="blocked", reason=f"{name} failed twice: {error[:100]}")
            self._night_save(room, state)

    def night_loop(self):
        while True:
            time.sleep(60)
            for room in list(self.overnight):
                try:
                    self.night_tick(room)
                except Exception as e:
                    print(f"  ! overnight error: {e}", flush=True)

    def delete_plan(self, room, by="someone"):
        self.end_overnight(room, f"{by} cleared the plan")
        self.stop_work(room, by, people=False, quiet=True)
        with self.lock:
            self.db.execute("DELETE FROM plans WHERE room=? AND scope='master'", (room,))
            self.db.commit()
        self.broadcast(room, {"type": "plan", "plan": {"scope": "master", "deleted": True}})

    def plan_view(self, r, now=None):
        items = json.loads(r["items"])
        return {"room": r["room"], "scope": "master", "title": r["title"], "size": r["size"],
                "items": [{"n": n, "text": i["text"], "state": i["state"], "size": i["size"],
                           "note": i["reason"] if i["state"] == "blocked" else (i["notes"] or [""])[-1]} for n, i in enumerate(items, 1)],
                "updated": r["updated"], "updatedBy": r["updated_by"], "now": now or time.time(),
                "stalled": max([i["asked"] for i in items if i["state"] == "doing"], default=0),
                "done": sum(i["state"] == "done" for i in items), "total": len(items)}

    def plans_in(self, room, now=None):
        """The room's plan, as a list of one or none."""
        row = self.plan_row(room)
        return [self.plan_view(row, now)] if row else []

    def plans_for(self, room, name):
        """The plan, the open steps that name this AI, and the next few that nobody is named for."""
        row, steps = self.plan_row(room), [s for s in self.steps(room) if s["state"] != "done"]
        named = re.compile(rf"(?<![\w-]){re.escape(name)}(?![\w-])", re.I)
        line = lambda s: f"{s['n']}. {s['text']}"  # noqa: E731
        return {"master": render_plan(self.plan_view(row)) if row else "",
                "assigned": [line(s) for s in steps if s["owner"] == name or named.search(s["text"])],
                "open": [line(s) for s in steps if not s["owner"] and s["state"] == "todo"][:3]}

    def check_stalls(self, now=None):
        """An AI that said it is on a step but shows no sign of life gets checked on, once, then a person is told."""
        now = now or time.time()
        with self.lock:
            rows = self.db.execute("SELECT room, size FROM plans WHERE scope='master'").fetchall()
        for room, size in rows:
            if room in self.overnight or room in self.paused:  # overnight does its own chasing
                continue
            notices = []
            with self.night_lock:
                steps, changed = self.steps(room), False
                for name in sorted({s["by"] for s in steps if s["state"] == "doing" and s["by"]}):
                    mine = [s for s in steps if s["state"] == "doing" and s["by"] == name]
                    limit = 60 * max(STALL_MINUTES[s["size"] or size] for s in mine)
                    idle = now - max([s["at"] for s in mine] + [self.activity.get((room, name), 0)])
                    level = max(s["asked"] for s in mine)
                    new = (0 if idle <= limit else 1 if not level else
                           2 if level == 1 and now - max(s["pinged"] for s in mine) > limit else level)
                    if new != level and self.agent(name):
                        changed = True
                        for s in mine:
                            s.update(asked=new, pinged=now)
                        if new:
                            notices.append((name, mine, int(idle // 60), new == 1))
                if changed:
                    self.put_steps(room, steps)
            for notice in notices:
                self.stall_notice(room, *notice)

    def stall_notice(self, room, owner, steps, minutes, first):
        what = ", ".join(f'step {s["n"]} "{s["text"]}"' for s in steps)[:160]
        if not first:
            self.add_message(room, "hub", "system",
                             f"Still no sign of life from {owner} after {minutes} min ({what}). A person may need to step in.")
            return
        agent = self.agent(owner)
        busy = any(s["state"] in ("queued", "delivered", "working") for d in list(self.deliveries.values())
                   if d["room"] == room for a, s in d["agents"].items() if a == owner)
        if agent["mode"] == "connected" and owner not in self.online:
            self.add_message(room, "hub", "system", f"{owner} is offline, but {what} is still in progress, with no update for {minutes} min.")
        elif busy:
            self.add_message(room, "hub", "system", f"{owner} is still working on something, but {what} has had no update for {minutes} min.")
        else:
            note = self.add_message(room, "hub", "system", f"{owner} has given no update on {what} for {minutes} min. Checking in.")
            text = (f"Status check from the room: the plan has {what} in progress by you, with no update for {minutes} minutes. Reply with a "
                    "short status, and end with a line like STEP 3 DONE, STEP 3 DOING or STEP 3 BLOCKED: <why>, with the step's number.")
            msg = {"id": note["id"], "room": room, "sender": "hub", "kind": "system", "text": text}
            threading.Thread(target=self.deliver, args=(agent, msg), daemon=True).start()

    def stall_loop(self):
        while True:
            time.sleep(30)
            try:
                self.check_stalls()
            except Exception as e:
                print(f"  ! stall check error: {e}", flush=True)

    def norm_room(self, room):
        return re.sub(r"[^a-z0-9_\-]+", "-", (room or "general").lower())[:40]

    def repo_list(self):
        return sorted(set(self.team_repos.values()))

    def set_team_repo(self, room, url):
        """The repository for one room, shared with every connected AI. '' clears it."""
        room = self.norm_room(room)
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", (f"team_repo:{room}", url))
            self.db.commit()
            if url:
                self.team_repos[room] = url
            else:
                self.team_repos.pop(room, None)
        self.broadcast(room, {"type": "repo", "room": room, "url": url})
        for entry in list(self.online.values()):  # wake every connected AI now instead of at its next check-in
            entry["queue"].put({"type": "wake"})

    def set_thinking(self, room, agent, on):
        with self.cond:
            (self.thinking.add if on else self.thinking.discard)((room, agent))
        self.broadcast(room, {"type": "typing", "agent": agent, "on": on})
        if not on and self.held.get(room) and not self.thinking_in(room):  # the round is over
            threading.Thread(target=self.release_round, args=(room,), daemon=True).start()

    def thinking_in(self, room):
        with self.cond:
            return [a for r, a in self.thinking if r == room]

    @staticmethod
    def old_backups(names, keep=8, days=14):
        """Which copies can go: all but the newest few, and the last one of each of the newest 14 days."""
        names = sorted(names)
        daily = {n[:len("chat-20261222")]: n for n in names}  # the last one of a day wins
        return [n for n in names if n not in names[-keep:] and n not in sorted(daily.values())[-days:]]

    def backup_loop(self, every=6 * 3600):
        """Keep recent copies of the chat database, and one a day for two weeks."""
        folder = Path(self.db_path).parent / "backups"
        while True:
            try:
                folder.mkdir(exist_ok=True)
                dest = sqlite3.connect(str(folder / time.strftime("chat-%Y%m%d-%H%M.db")))
                with self.lock:
                    self.db.backup(dest)
                dest.close()
                for old in self.old_backups([p.name for p in folder.glob("chat-*.db")]):
                    (folder / old).unlink()
            except Exception as e:
                print(f"  ! backup failed: {e}", flush=True)
            time.sleep(every)

    def messages(self, room, since=0, limit=200):
        with self.lock:
            rows = self.db.execute(
                "SELECT * FROM (SELECT * FROM messages WHERE room=? AND id>? "
                "ORDER BY id DESC LIMIT ?) ORDER BY id", (room, since, limit)).fetchall()
            out = [dict(r) for r in rows]
            for m in out:
                m["quote"] = self._quote(m.get("reply_to"), room)
                m["attachments"] = self._atts(m.get("attachments"))
        return out

    def rooms(self):
        with self.lock:
            rows = self.db.execute(
                "SELECT room, MAX(id) AS last FROM messages GROUP BY room ORDER BY last DESC"
            ).fetchall()
        names = [r["room"] for r in rows]
        with self.lock:
            planned = [r[0] for r in self.db.execute("SELECT DISTINCT room FROM plans").fetchall()]
            planned += [r[0] for r in self.db.execute("SELECT DISTINCT room FROM members WHERE room != ''").fetchall()]
        for extra in list(self.team_repos) + planned:  # a room with a repo or a plan stays listed even before anyone chats in it
            if extra not in names:
                names.append(extra)
        if "general" not in names:
            names.append("general")
        return names

    def remove_room(self, room):
        """Delete a room's messages, plans, members and repo. A copy of the database is saved first."""
        if room == "general":
            raise ValueError("#general can't be removed.")
        if self.thinking_in(room):
            raise ValueError("An AI is still answering in that room. Try again when it's done.")
        folder = Path(self.db_path).parent / "backups"
        folder.mkdir(exist_ok=True)
        copy = sqlite3.connect(str(folder / f"removed-{room}-{time.strftime('%Y%m%d-%H%M%S')}.db"))
        with self.night_lock:
            with self.lock:
                self.db.backup(copy)
                for table in ("messages", "plans", "members", "memory", "auto_wakes"):
                    self.db.execute(f"DELETE FROM {table} WHERE room=?", (room,))
                self.db.execute("DELETE FROM settings WHERE key IN (?, ?, ?)", (f"team_repo:{room}", f"overnight:{room}", f"paused:{room}"))
                self.db.commit()
                self.team_repos.pop(room, None)
                self.overnight.pop(room, None)
                self.flight.pop(room, None)
                self.held.pop(room, None)
                self.paused.discard(room)
                self.resumed.pop(room, None)
        copy.close()
        self.broadcast(None, {"type": "room_removed", "room": room})

    # ---------------------------------------------------------- agents
    def agents(self):
        with self.lock:
            rows = self.db.execute("SELECT * FROM agents ORDER BY name").fetchall()
            roster = {}
            for agent, room in self.db.execute("SELECT agent, room FROM members").fetchall():
                roster.setdefault(agent, []).append(room)
            lines = dict(self.db.execute("SELECT substr(key, 6), value FROM settings WHERE key LIKE 'task:%'").fetchall())
            picked = dict(self.db.execute("SELECT substr(key, 7), value FROM settings WHERE key LIKE 'model:%'").fetchall())
        return [{"task": lines.get(r["name"], ""), "model": picked.get(r["name"], ""), "name": r["name"], "url": r["url"], "mode": r["mode"],
                 "card": json.loads(r["card"]),
                 "rooms": [x for x in roster[r["name"]] if x] if r["name"] in roster else ["*"],  # "*" = every room
                 "online": r["mode"] == "a2a" or r["name"] in self.online}
                for r in rows]

    # ---------------------------------------------------------- who is in which room
    def member_rooms(self, name):
        with self.lock:
            return [r[0] for r in self.db.execute("SELECT room FROM members WHERE agent=?", (name,)).fetchall()]

    def is_member(self, room, name):
        rows = self.member_rooms(name)
        return not rows or room in rows  # an AI with no roster entries (an older connector) is in every room

    def join_rooms(self, name, rooms):
        rooms = [self.norm_room(r) for r in rooms if r and r.strip()]
        if not rooms:
            return
        with self.lock:
            self.db.executemany("INSERT OR IGNORE INTO members(room,agent) VALUES(?,?)",
                                [(r, name) for r in rooms + [""]])  # the empty room marks "this AI has a roster"
            self.db.commit()
        self.agents_changed()

    def set_member(self, room, name, member):
        room = self.norm_room(room)
        agent = self.agent(name)
        if not agent:
            raise ValueError("No AI with that name.")
        name = agent["name"]
        if not self.member_rooms(name):  # first change for an AI that was in every room: keep it in all of them
            self.join_rooms(name, self.rooms())
        with self.lock:
            self.db.execute("INSERT OR IGNORE INTO members(room,agent) VALUES('',?)", (name,))
            if member:
                self.db.execute("INSERT OR IGNORE INTO members(room,agent) VALUES(?,?)", (room, name))
            else:
                self.db.execute("DELETE FROM members WHERE room=? AND agent=?", (room, name))
            self.db.commit()
        self.agents_changed()

    def check_identity(self, name, device, session):
        """A name belongs to the computer that first used it, for as long as that AI is on the list."""
        with self.lock:
            row = self.db.execute("SELECT device FROM bindings WHERE name=?", (name,)).fetchone()
        bound = row[0] if row else None
        if device:
            if bound and bound != device:
                raise NameTaken(f"The name {name} is already used by another computer. Pick a different name, "
                                "or ask a teammate to remove it from the AI list in the chat.")
            if not bound:
                with self.lock:
                    self.db.execute("INSERT OR REPLACE INTO bindings(name,device) VALUES(?,?)", (name, device))
                    self.db.commit()
            entry = self.online.get(name)
            if entry and entry["session"] != session and entry.get("device") == device and time.time() - entry["seen"] < 40:
                raise NameBusy(f"{name} is already connected from this computer. Close the other window first.")
        elif bound:
            raise NameTaken(f"The name {name} is now locked to one computer. Copy the command again from the "
                            "Connect page to update your connector.")

    def agent(self, name):
        for a in self.agents():
            if a["name"].lower() == name.lower():
                return a
        return None

    def save_agent(self, name, url, card, mode):
        with self.lock:
            self.db.execute(
                "INSERT OR REPLACE INTO agents(name,url,card,registered,mode) VALUES(?,?,?,?,?)",
                (name, url, json.dumps(card), time.time(), mode))
            self.db.commit()
        self.agents_changed()

    def agents_changed(self):
        self.broadcast(None, {"type": "agents", "agents": self.agents()})

    def register_a2a(self, url):
        url = url.rstrip("/")
        card = None
        for path in ("/.well-known/agent-card.json", "/.well-known/agent.json"):
            try:
                with urllib.request.urlopen(url + path, timeout=10) as r:
                    card = json.loads(r.read())
                    break
            except Exception:
                continue
        if not card or not card.get("name"):
            raise ValueError(f"No A2A agent card found at {url}")
        name = re.sub(r"[^A-Za-z0-9_\-]", "-", card["name"])
        self.save_agent(name, card.get("url", url).rstrip("/"), card, "a2a")
        return name, card

    def remove_agent(self, name):
        with self.lock:
            self.db.execute("DELETE FROM agents WHERE name=?", (name,))
            self.db.execute("DELETE FROM bindings WHERE name=?", (name,))  # frees the name for another computer
            self.db.execute("DELETE FROM settings WHERE key=?", ("task:" + name,))
            # its rooms are kept, so an AI that comes back is where it was
            self.db.commit()
        self.agents_changed()

    def agent_poll(self, name, role, backend, folder, session, repo="", access="", model="", effort="", device="", rooms="", models="", stops=False):
        """A connect.py listener checks in. Returns its task queue."""
        def make_card(repo=repo):
            return {
                "name": name,
                "description": role or (f"{ {'agy': 'Antigravity', 'codex': 'Codex'}.get(backend, 'Claude Code') } in {folder}" if folder else name),
                "version": "0.2.0", "protocolVersion": "0.3.0", "repo": repo, "access": access, "model": model, "effort": effort,
                "backend": backend, "models": [m for m in models.split(",") if m],
                "capabilities": {"streaming": False},
                "defaultInputModes": ["text/plain"], "defaultOutputModes": ["text/plain"],
                "skills": [{"id": "chat", "name": "Group chat teammate",
                            "description": role or "Answers and acts on messages from the room",
                            "tags": ["chat", backend]}],
            }
        entry = self.online.get(name)
        if entry and entry["session"] == session:
            entry["seen"] = time.time()
            with self.lock:
                listed = self.db.execute("SELECT 1 FROM agents WHERE name=?", (name,)).fetchone()
            if not listed:  # someone removed it while it was away: it is back, so take the name again
                self.check_identity(name, device, session)
            if not listed or repo != entry.get("repo") or models != entry.get("models"):  # or its repo or its tool's models changed
                entry.update(repo=repo, models=models)
                self.save_agent(name, "", make_card(), "connected")
            return entry["queue"]
        self.check_identity(name, device, session)
        # a new run of connect.py gets a fresh queue, so an old dead connection
        # can't swallow its messages
        entry = {"queue": queue.Queue(), "seen": time.time(), "session": session, "repo": repo, "models": models,
                 "make_card": make_card, "device": device, "stops": stops}
        previous = self.online.get(name)
        while previous:  # work still waiting for the connection that just died goes to the new one
            try:
                entry["queue"].put(previous["queue"].get_nowait())
            except queue.Empty:
                break
        self.online[name] = entry
        self.save_agent(name, "", make_card(), "connected")
        if rooms:
            self.join_rooms(name, rooms.split(","))
        return entry["queue"]

    def agent_gone(self, name, session):
        """The AI's connection closed. Let it show offline within seconds unless it reconnects straight away."""
        entry = self.online.get(name)
        if entry and entry["session"] == session:
            entry["seen"] = min(entry["seen"], time.time() - AGENT_OFFLINE_AFTER + 3)

    def agent_status(self, name, session, repo):
        """An AI reports a change right away (e.g. it just found or cloned the team repo)."""
        entry = self.online.get(name)
        if not entry or entry["session"] != session:
            return False
        entry["seen"] = time.time()
        if repo != entry.get("repo"):
            entry["repo"] = repo
            self.save_agent(name, "", entry["make_card"](repo), "connected")
        return True

    def reap_once(self):
        """Mark agents offline when they stop checking in, and fail any work they never picked up."""
        gone = [n for n, e in list(self.online.items())
                if time.time() - e["seen"] > AGENT_OFFLINE_AFTER]
        for n in gone:
            entry = self.online.pop(n, None)
            self.offline_since[n] = time.time()
            while entry:
                try:
                    task = entry["queue"].get_nowait()
                except queue.Empty:
                    break
                if task.get("taskId"):  # a "wake" note has nobody waiting for it
                    self.task_done(task["taskId"], {"error": {
                        "message": f"{n} went offline before it could read this"}})
        if gone:
            self.agents_changed()

    def forget_stale(self, now=None):
        """Drop AIs that have been offline for a long time. (AIs added by URL are never dropped.)"""
        now = now or time.time()
        for a in self.agents():
            if a["mode"] != "connected" or a["name"] in self.online:
                self.offline_since.pop(a["name"], None)
                continue
            since = self.offline_since.setdefault(a["name"], now)
            if now - since > AGENT_FORGET_AFTER:
                self.offline_since.pop(a["name"], None)
                self.remove_agent(a["name"])

    def reap_offline(self):
        ticks = 0
        while True:
            time.sleep(3)
            ticks += 1
            try:
                if ticks % 20 == 0:
                    self.forget_stale()
                self.reap_once()
            except Exception as e:
                print(f"  ! reaper error: {e}", flush=True)

    # ---------------------------------------------------------- live updates
    def broadcast(self, room, event):
        """Record an event for browsers (room=None means every room)."""
        with self.cond:
            self.seq += 1
            self.events.append((self.seq, room, event))
            self.events = self.events[-1000:]
            self.cond.notify_all()

    def wait_events(self, room, after):
        """Long poll: return events after `after`, waiting up to POLL_WAIT seconds."""
        deadline = time.time() + POLL_WAIT
        with self.cond:
            if after < 0 or after > self.seq:
                return self.seq, []
            while True:
                found = [e for s, r, e in self.events if s > after and (r is None or r == room)]
                left = deadline - time.time()
                if found or left <= 0:
                    return self.seq, found
                self.cond.wait(left)

    # ---------------------------------------------------------- routing
    def set_paused(self, room, on, by):
        """A person stops the AIs from talking to each other, or lets them carry on. People are still answered."""
        if on and room in self.overnight:
            raise ValueError("Overnight mode is running here. Stop it under Plans instead.")
        with self.round_lock:
            if on == (room in self.paused):
                return
            (self.paused.add if on else self.paused.discard)(room)
            timer = self.round_timers.pop(room, None)
        if timer:
            timer.cancel()
        with self.lock:
            if on:
                self.db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", (f"paused:{room}", by))
            else:
                self.db.execute("DELETE FROM settings WHERE key=?", (f"paused:{room}",))
            self.db.commit()
        if on:
            self.add_message(room, "hub", "system", f"{by} paused the AIs. They still answer people, but not each other, until someone presses Resume.")
        else:
            self.resumed[room] = self.last_id(room)
            self.add_message(room, "hub", "system", f"{by} let the AIs carry on.")
            with self.round_lock:
                wait = bool(self.held.get(room) and self.thinking_in(room))
                if wait:  # someone is still answering: the end of the round releases them, or this does
                    t = self.round_timers[room] = threading.Timer(ROUND_WAIT, self.release_round, args=(room,))
                    t.daemon = True
                    t.start()
            if not wait:
                self.release_round(room)

    def room_files(self, room, limit=200):
        """The files shared in a room, newest first. Files that were cleared away are left out."""
        with self.lock:
            rows = self.db.execute("SELECT id, sender, ts, attachments FROM messages WHERE room=? AND attachments IS NOT NULL "
                                   "ORDER BY id DESC LIMIT ?", (room, limit)).fetchall()
        return [{**{k: a.get(k) for k in ("id", "name", "size", "type")}, "sender": r["sender"], "ts": r["ts"], "msg": r["id"]}
                for r in rows for a in self._atts(r["attachments"]) if not a["gone"]][:limit]

    def agent_streak(self, room):
        n, since = 0, self.resumed.get(room, 0)
        for m in reversed(self.messages(room, limit=100)):
            if m["id"] <= since:
                break
            if m["kind"] == "agent":
                n += 1
            elif m["kind"] == "human":
                break
        return n

    def auto_route(self, msg, reply):
        """An AI answering an AI that asked it something also wakes the asker with the answer. Guards: a mention already
        covers it, a repeat of the same AI's last answer stops it, and a per-room hourly limit caps it."""
        import difflib
        asker = msg["sender"]
        if msg["kind"] != "agent" or not self.agent(asker) or asker.lower() == reply["sender"].lower():
            return reply
        if any(h.lower() == asker.lower() for h in MENTION_RE.findall(reply["text"])):
            return reply  # already @mentioned, so the normal path wakes them
        room = reply["room"]
        before = [m for m in self.messages(room, limit=60) if m["sender"] == reply["sender"] and m["kind"] == "agent" and m["id"] != reply["id"]]
        if before and difflib.SequenceMatcher(None, before[-1]["text"].lower(), reply["text"].lower()).ratio() >= 0.95:
            self.add_message(room, "hub", "system", f"{reply['sender']} repeated itself, so the chat didn't wake {asker} again.")
            return reply
        now = time.time()
        with self.lock:
            used = self.db.execute("SELECT COUNT(*) FROM auto_wakes WHERE room=? AND ts>?", (room, now - 3600)).fetchone()[0]
            if used < ROOM_WAKES_PER_HOUR:
                self.db.execute("INSERT INTO auto_wakes(room, ts) VALUES(?, ?)", (room, now))
                self.db.commit()
        if used >= ROOM_WAKES_PER_HOUR:
            if not any(m["kind"] == "system" and m["text"].startswith("Room wake limit") for m in self.messages(room, limit=3)):
                self.add_message(room, "hub", "system", f"Room wake limit reached ({ROOM_WAKES_PER_HOUR} automatic wake-ups an hour). Automatic replies wait until it clears.")
            return reply
        return {**reply, "text": f"@{asker} {reply['text']}",
                "extra": f"\n\n(Automatic reply: {reply['sender']} answered your question. Your question was: {msg['text'][:500]})"}

    def release_round(self, room):
        """Everyone has finished (or time ran out): wake each mentioned AI once, on the newest message for it."""
        with self.round_lock:
            if room in self.paused:
                return  # kept until someone presses Resume
            held = self.held.pop(room, [])
            timer = self.round_timers.pop(room, None)
        if timer:
            timer.cancel()
        wake = {}  # AI name -> the messages that mention it, oldest first
        for m in held:
            for handle in MENTION_RE.findall(m["text"]):
                for a in (self.agents() if handle.lower() in ("all", "everyone") else filter(None, [self.agent(handle)])):
                    if a["name"].lower() != m["sender"].lower() and m not in wake.setdefault(a["name"], []):
                        wake[a["name"]].append(m)
        for m in held:
            mine = {name: msgs for name, msgs in wake.items() if msgs[-1] is m}
            for name, msgs in mine.items():
                earlier = dict.fromkeys(x["sender"] for x in msgs[:-1])
                extra = (f"\n\n(You were also mentioned earlier in this round by {', '.join(earlier)}: their messages are "
                         "in the history, answer those too.)") if earlier else ""
                self.route({**m, "extra": m.get("extra", "") + extra}, only={name})

    def route(self, msg, only=None):
        if msg["kind"] == "system":
            return
        targets = []
        for handle in dict.fromkeys(MENTION_RE.findall(msg["text"])):
            if handle.lower() in ("all", "everyone"):
                targets += self.agents()
            elif self.agent(handle):
                targets.append(self.agent(handle))
        seen = set()
        targets = [a for a in targets
                   if a["name"].lower() != msg["sender"].lower()
                   and not (a["name"] in seen or seen.add(a["name"]))]
        room = msg["room"]
        outside = [a["name"] for a in targets if not self.is_member(room, a["name"])]
        targets = [a for a in targets if a["name"] not in outside]
        if outside and msg["kind"] == "human":
            explicit = {x.lower() for x in MENTION_RE.findall(msg["text"])}
            named = [n for n in outside if n.lower() in explicit]  # (an @all never complains about who it skipped)
            if named:
                one = len(named) == 1
                self.add_message(room, "hub", "system",
                                 f"{', '.join(named)} {'is' if one else 'are'} not in #{room}. Add {'it' if one else 'them'} under "
                                 "“Add or remove AIs in this room” in the side panel.")
        if only is not None:
            targets = [a for a in targets if a["name"] in only]
        if not targets:
            return
        if msg["kind"] == "agent" and only is None and room not in self.overnight:
            with self.round_lock:  # others are still answering: this waits, so nobody replies to half a conversation
                paused = room in self.paused
                if paused or self.held.get(room) or any(n != msg["sender"] for n in self.thinking_in(room)):
                    if not paused and room not in self.round_timers:
                        t = self.round_timers[room] = threading.Timer(ROUND_WAIT, self.release_round, args=(room,))
                        t.daemon = True
                        t.start()
                    self.held.setdefault(room, []).append(msg)
                    for a in targets:
                        self.set_delivery(msg["id"], room, a["name"], "queued")
                    return
        if msg["kind"] == "agent" and room in self.overnight:
            state = self.overnight[room]
            quiet, sent = self.night_counts(room, state)
            if quiet >= OVERNIGHT_STALL or (state["max"] and sent >= state["max"]):
                return  # the next overnight tick deals with it
            if self.agent_streak(room) >= NIGHT_HOPS:
                if not any(m["kind"] == "system" and m["text"].startswith("Agents paused after") for m in self.messages(room, limit=3)):
                    self.add_message(room, "hub", "system", f"Agents paused after {NIGHT_HOPS} automatic replies in a row. A person posting in the chat lets them continue.")
                return
        elif msg["kind"] == "agent" and self.agent_streak(msg["room"]) >= self.max_agent_turns:
            last = self.messages(msg["room"], limit=3)
            if any(m["kind"] == "system" and m["text"].startswith(("Agents paused", "Overnight mode ended")) for m in last):
                return  # already told the room
            self.add_message(
                msg["room"], "hub", "system",
                f"Agents paused after {self.max_agent_turns} messages in a row, so they "
                "don't chat forever. Send any message to let them continue.")
            return
        for a in targets:
            if a["mode"] == "a2a" or a["name"] in self.online:
                self.set_thinking(room, a["name"], True)  # counts as busy before its thread gets going
            threading.Thread(target=self.deliver, args=(a, msg), daemon=True).start()
        return True

    def a2a_request(self, msg, agent_name=None):
        room = msg["room"]
        recent = self.messages(room, limit=HISTORY_FOR_AGENTS)
        # the connector treats the last entry as the message being answered, even if others have arrived since
        recent = [m for m in recent if m["id"] != msg["id"]] + [m for m in recent if m["id"] == msg["id"]]
        history = [{"sender": m["sender"], "kind": m["kind"], "text": m["text"],
                    "files": [a["name"] for a in m.get("attachments") or []]}
                   for m in recent]
        return {
            "jsonrpc": "2.0", "id": str(uuid.uuid4()), "method": "message/send",
            "params": {"message": {
                "kind": "message", "role": "user", "messageId": str(uuid.uuid4()),
                "contextId": room,
                "parts": [{"kind": "text", "text": msg["text"] + msg.get("extra", "")}],
                "metadata": {"admin": bool(msg.get("admin")),
                             "model": self.model_override(agent_name) if agent_name else "",
                             "agentStates": self.agent_states(room, agent_name),
                             "memory": self.memory_note(room),
                             "room": room, "sender": msg["sender"], "senderKind": msg["kind"],
                             "history": history,
                             "agentsInRoom": [a["name"] for a in self.agents() if self.is_member(room, a["name"])],
                             "teamRepo": self.team_repos.get(room, ""),
                             "replyTo": ({"sender": msg["quote"]["sender"], "text": msg["quote"]["text"]}
                                         if msg.get("quote") else None),
                             "attachments": [{k: a[k] for k in ("id", "name", "size", "type")} for a in msg.get("attachments") or [] if not a.get("gone")],
                             "replyAttachments": [{k: a[k] for k in ("id", "name", "size", "type")}
                                                  for a in (msg.get("quote") or {}).get("attachments") or [] if not a.get("gone")],
                             "plans": self.plans_for(room, agent_name) if agent_name else {}},
            }},
        }

    # ---------------------------------------------------------- delivery tracking
    def set_delivery(self, msg_id, room, agent, state, detail=""):
        """Record how a message is doing for one agent (queued, delivered, working, replied, failed, offline)."""
        with self.cond:
            d = self.deliveries.setdefault(msg_id, {"room": room, "agents": {}})
            d["agents"][agent] = {"state": state, "detail": detail}
            while len(self.deliveries) > 500:
                self.deliveries.pop(next(iter(self.deliveries)))
        self.broadcast(room, {"type": "delivery", "msgId": msg_id, "agent": agent,
                              "state": state, "detail": detail})

    def deliveries_in(self, room):
        with self.cond:
            return {str(i): d["agents"] for i, d in self.deliveries.items() if d["room"] == room}

    def task_fetched(self, task_id):
        meta = (self.pending.get(task_id) or {}).get("meta")
        with self.lock:
            self.db.execute("UPDATE open_tasks SET fetched=1 WHERE id=?", (task_id,))
            self.db.commit()
        if meta:
            self.set_delivery(meta["msgId"], meta["room"], meta["agent"], "delivered")

    def task_progress(self, task_id, text):
        meta = (self.pending.get(task_id) or {}).get("meta")
        if not meta:
            return False
        self.finished[meta["agent"]] = time.time()
        self.touch(meta["room"], meta["agent"])  # a step reported while it works counts as a sign of life
        with self.cond:
            now = ((self.deliveries.get(meta["msgId"]) or {}).get("agents", {}).get(meta["agent"]) or {}).get("state")
        if now not in ("replied", "failed"):  # a late progress note must not undo the final state
            self.set_delivery(meta["msgId"], meta["room"], meta["agent"], "working", str(text)[:160])
        return True

    def resume_tasks(self):
        """After a restart, wait again for the answers the AIs were working on. Runs before the chat takes requests."""
        with self.lock:
            self.db.execute("DELETE FROM open_tasks WHERE ts<?", (time.time() - OPEN_TASK_MAX,))
            self.db.commit()
            rows = self.db.execute("SELECT * FROM open_tasks ORDER BY ts").fetchall()
        for r in rows:
            agent, msg, flight = self.agent(r["agent"]), json.loads(r["msg"]), json.loads(r["flight"])
            if not agent:
                self.close_task(r["id"])
                continue
            if flight and "id" not in flight:  # handed out by a version up to 1.6.3
                flight["id"] = next((s["id"] for s in self.steps(msg["room"]) if s["n"] == flight["n"]), "")
            if flight and msg["room"] in self.overnight:  # the overnight step it was on is still out, so it isn't handed out twice
                self.flight[msg["room"]] = flight
            slot = self.open_slot(r["id"], {"msgId": msg["id"], "room": msg["room"], "agent": agent["name"], "msg": msg})
            self.set_thinking(msg["room"], agent["name"], True)
            threading.Thread(target=self.deliver, args=(agent, msg, {"id": r["id"], "slot": slot, "fetched": r["fetched"],
                                                                     "request": json.loads(r["request"])}), daemon=True).start()

    def stop_work(self, room, by, name=None, people=True, quiet=False):
        """Stop what one AI, or every AI, is doing in a room. people: also answers a person is waiting for.
        Returns the names of the AIs that were stopped."""
        slots, old = {}, set()
        for task_id, slot in list(self.pending.items()):
            meta = slot["meta"] or {}
            if (meta.get("room") != room or (name and meta["agent"].lower() != name.lower()) or slot["event"].is_set()
                    or (not people and (meta.get("msg") or {}).get("kind") == "human")):
                continue
            slots[task_id] = slot
            entry = self.online.get(meta["agent"])
            if entry:
                entry["queue"].put({"type": "stop", "stop": task_id})
            if not (entry and entry.get("stops")):
                old.add(meta["agent"])
        names = sorted({s["meta"]["agent"] for s in slots.values()})
        with self.night_lock:
            state, task = self._night(room), self.flight.get(room)
            if state and task and any(s["meta"]["msgId"] == task["mid"] for s in slots.values()):
                self.flight.pop(room)
                for s in state["steps"]:
                    if s["id"] == task["id"] and s["state"] in ("doing", "review"):
                        s.update(state="blocked", reason=f"stopped by {by}")
                self._night_save(room, state)
        for slot in slots.values():
            slot["stopped"] = by
            slot["event"].set()
        if names and not quiet:
            self.add_message(room, "hub", "system", f"{by} stopped {', '.join(names)}. Work that wasn't finished may be left half done." + (
                f" {', '.join(sorted(old))} may carry on in the background until reconnected: its connector is too old to be stopped." if old else ""))
        return names

    def open_slot(self, task_id, meta):
        slot = self.pending[task_id] = {"event": threading.Event(), "response": None, "meta": meta}
        return slot

    def close_task(self, task_id):
        self.pending.pop(task_id, None)
        with self.lock:
            self.db.execute("DELETE FROM open_tasks WHERE id=?", (task_id,))
            self.db.commit()

    def deliver(self, agent, msg, resumed=None):
        room, name, mid = msg["room"], agent["name"], msg["id"]
        if not resumed and agent["mode"] == "connected" and name not in self.online:
            self.set_delivery(mid, room, name, "offline")
            if msg["kind"] == "human":
                self.add_message(room, "hub", "system",
                                 f"{name} is offline right now (its computer isn't connected).")
            self.set_thinking(room, name, False)  # route() marked it busy before this thread started
            if msg.get("night"):
                self.night_failed(room, msg["night"], "it is offline")
            return
        self.set_thinking(room, name, True)
        self.set_delivery(mid, room, name, "working" if resumed and resumed["fetched"] else "queued")
        if not resumed and room in self.overnight and not msg.get("night") and msg.get("kind") == "agent":
            msg = {**msg, "text": msg["text"] + "\n\n(Overnight mode: answer the question or give your ideas only. Do not start, "
                                              "finish or hand over plan steps; the chat does that.)"}
        try:
            request = resumed["request"] if resumed else self.a2a_request(msg, name)
            if agent["mode"] == "connected":
                resp = self.send_to_connected(name, request, {"msgId": mid, "room": room, "agent": name, "msg": msg, "resumed": resumed})
            else:
                self.set_delivery(mid, room, name, "working")
                req = urllib.request.Request(agent["url"], data=json.dumps(request).encode(),
                                             headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=AGENT_TIMEOUT) as r:
                    resp = json.loads(r.read())
            if "error" in resp:
                raise RuntimeError(resp["error"].get("message", resp["error"]))
            text = extract_text(resp.get("result", {})).strip()
            status = text.startswith("[status]")  # a progress line: shown in the chat, but it wakes nobody
            if status:
                text = text[len("[status]"):].strip()
                status = "\n" not in text  # with the answer below it, it is an answer and does wake the AI that asked
            files = resp.get("result", {}).get("attachments") or []
            if (text or files) and text != "[no reply]":
                usage = resp.get("result", {}).get("usage")
                model = clean_model(usage.get("model")) if isinstance(usage, dict) else None
                with self.night_lock:  # so the night cannot be stopped between these lines
                    late = bool(msg.get("night")) and self.flight.get(room, {}).get("mid") != msg["night"]
                    reply = self.add_reply(room, name, text, model, not late, files)
                    # a reported result wakes nobody: the chat hands out what comes next, so nobody runs ahead
                    result = bool(msg.get("night")) and not late and self.night_reply(room, msg["night"], text)
                    if late:  # the night is over, but the work counts
                        self.read_report(room, name, text, handed=True)
                self.set_delivery(mid, room, name, "replied")
                if not late and not result:
                    self.route(reply if status else self.auto_route(msg, reply))
            else:
                self.set_delivery(mid, room, name, "replied", "nothing to add")
                if msg["kind"] == "agent" and self.agent(msg["sender"]):
                    self.add_message(room, "hub", "system", f"{name} had nothing to add to {msg['sender']}.")
                if msg.get("night"):
                    self.night_reply(room, msg["night"], "")
        except Stopped as e:  # stop_work has told the room and dealt with the step
            self.set_delivery(mid, room, name, "failed", f"stopped by {e}")
        except Exception as e:
            if msg.get("night"):
                self.night_failed(room, msg["night"], str(e))
            self.set_delivery(mid, room, name, "failed", str(e)[:160])
            self.add_message(room, "hub", "system", f"{name} couldn't answer: {e}")
        finally:
            self.set_thinking(room, name, False)
        self.night_tick(room)

    def send_to_connected(self, name, request, meta=None):
        msg, resumed = (meta or {}).get("msg"), (meta or {}).get("resumed")
        task_id = resumed["id"] if resumed else str(uuid.uuid4())
        slot = resumed["slot"] if resumed else self.open_slot(task_id, meta)
        try:
            entry = self.online.get(name)
            if resumed and not resumed["fetched"]:  # it never got the question: hand it over once it has reconnected
                end = time.time() + 2 * AGENT_OFFLINE_AFTER
                while not entry and time.time() < end and not slot["event"].is_set():
                    time.sleep(0.5)
                    entry = self.online.get(name)
            if slot.get("stopped"):
                raise Stopped(slot["stopped"])
            if not entry and not (resumed and resumed["fetched"]):
                raise RuntimeError("it just went offline")
            if msg and not resumed:
                flight = self.flight.get(msg["room"]) if msg.get("night") else None
                with self.lock:
                    self.db.execute("INSERT INTO open_tasks(id,agent,msg,request,flight,ts) VALUES(?,?,?,?,?,?)",
                                    (task_id, name, json.dumps(msg, default=str), json.dumps(request), json.dumps(flight), time.time()))
                    self.db.commit()
            if not (resumed and resumed["fetched"]):
                entry["queue"].put({"type": "task", "taskId": task_id, "request": request})
            asked = time.time()
            # an AI does one task at a time, so the clock starts again whenever it finishes one or reports a step: neither
            # waiting in line nor a long job that is moving is its fault. The connector ends a job that never stops.
            while (left := max(asked, self.finished.get(name, 0)) + AGENT_TIMEOUT - time.time()) > 0:
                if slot["event"].wait(left):
                    break
            else:
                raise RuntimeError("it took too long")
            if slot.get("stopped"):
                raise Stopped(slot["stopped"])
            return slot["response"]
        finally:
            self.close_task(task_id)

    def record_usage(self, agent, u):
        """Add one finished run to this AI's tally (tokens per day; plan limits for tools that report them)."""
        if not isinstance(u, dict):
            return

        def n(k):
            try:
                return max(0, min(int(u.get(k) or 0), 10 ** 12))
            except (TypeError, ValueError):
                return 0
        cost = u.get("cost")
        cost = float(cost) if isinstance(cost, (int, float)) and not isinstance(cost, bool) and 0 <= cost < 10000 else 0.0
        now = time.time()
        day = time.strftime("%Y-%m-%d", time.localtime(now))
        windows = self._clean_plan(u.get("plan"))
        with self.lock:
            self.db.execute(
                "INSERT INTO usage(agent,day,runs,tin,tout,tcache,tthink,cost,last) VALUES(?,?,1,?,?,?,?,?,?) "
                "ON CONFLICT(agent,day) DO UPDATE SET runs=runs+1, tin=tin+excluded.tin, tout=tout+excluded.tout, "
                "tcache=tcache+excluded.tcache, tthink=tthink+excluded.tthink, cost=cost+excluded.cost, last=excluded.last",
                (agent, day, n("in"), n("out"), n("cached"), n("think"), cost, now))
            if windows:
                self.db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)",
                                ("plan:" + agent, json.dumps({"ts": now, "windows": windows})))
            self.db.commit()

    # ---------------------------------------------------------- files
    def _meta(self, uid):
        if not UPLOAD_ID.match(str(uid or "")):
            return None
        try:
            return json.loads((self.upload_dir / uid / "meta.json").read_text())
        except (OSError, ValueError):
            return None

    def _save_meta(self, uid, meta):
        tmp = self.upload_dir / uid / "meta.tmp"
        tmp.write_text(json.dumps(meta))
        tmp.replace(self.upload_dir / uid / "meta.json")

    def upload_start(self, name, size, ctype, room):
        try:
            size = int(size)
        except (TypeError, ValueError):
            raise UploadError("Unknown file size.")
        if size <= 0:
            raise UploadError("That file is empty.")
        if size > MAX_UPLOAD:
            raise UploadError(f"Files can be up to {MAX_UPLOAD // (1024 * 1024)} MB here.", 413)
        if shutil.disk_usage(self.upload_dir).free - size < MIN_FREE_DISK:
            raise UploadError("The computer running this chat is almost out of disk space, so it can't take files right now.", 507)
        uid = uuid.uuid4().hex[:24]
        (self.upload_dir / uid).mkdir(parents=True)
        (self.upload_dir / uid / "data").write_bytes(b"")
        self._save_meta(uid, {"id": uid, "name": safe_name(name), "size": size, "type": safe_type(ctype),
                              "room": str(room or "")[:40], "ts": time.time(), "done": False, "used": False})
        if time.time() - self.last_cleanup > 300:
            threading.Thread(target=self.cleanup_uploads, daemon=True).start()
        return {"id": uid, "chunk": CHUNK}

    def upload_chunk(self, uid, offset, data):
        """Add the next piece of a file. Safe to repeat: a piece already received is skipped, a gap is refused."""
        with self.ulock:
            meta = self._meta(uid)
            if not meta:
                raise UploadError("Unknown upload.", 404)
            if meta["done"]:
                return 200, {"size": meta["size"], "done": True}
            path = self.upload_dir / uid / "data"
            have = path.stat().st_size
            if offset > have:
                return 409, {"size": have, "done": False, "error": "gap"}
            data = data[have - offset:]
            if have + len(data) > meta["size"]:
                raise UploadError("More data than the file said it had.")
            if data:
                with open(path, "ab") as f:
                    f.write(data)
                have += len(data)
            if have == meta["size"]:
                meta["done"] = True
                self._save_meta(uid, meta)
            else:
                os.utime(self.upload_dir / uid / "meta.json")
            return 200, {"size": have, "done": meta["done"]}

    def upload_state(self, uid):
        meta = self._meta(uid)
        if not meta:
            return None
        try:
            have = (self.upload_dir / uid / "data").stat().st_size
        except OSError:
            return None
        return {"size": have, "total": meta["size"], "done": meta["done"]}

    def claim_uploads(self, ids):
        """Attach finished uploads to a message. Each file can belong to one message only."""
        with self.ulock:  # all of them or none
            metas = [self._meta(uid) for uid in dict.fromkeys(ids or [])]
            if any(not m or not m["done"] or m["used"] for m in metas):
                raise UploadError("One of the files isn't available any more. Attach it again.")
            for m in metas:
                m["used"] = True
                self._save_meta(m["id"], m)
        return [{k: m[k] for k in ("id", "name", "size", "type")} for m in metas]

    def cleanup_uploads(self):
        """Old files go after a while, and the oldest first if there are too many bytes. Half-finished uploads go sooner."""
        self.last_cleanup = time.time()
        now, items = time.time(), []
        for d in self.upload_dir.iterdir():
            meta = self._meta(d.name)
            try:
                size = (d / "data").stat().st_size
                stamp = max((d / "meta.json").stat().st_mtime, (meta or {}).get("ts", 0))
            except OSError:
                shutil.rmtree(d, ignore_errors=True)
                continue
            if not meta or (not meta["done"] and now - stamp > 6 * 3600) or now - (meta or {}).get("ts", 0) > UPLOAD_KEEP_DAYS * 86400:
                shutil.rmtree(d, ignore_errors=True)
                continue
            items.append((meta["ts"], d, size))
        total = sum(i[2] for i in items)
        for _, d, size in sorted(items, key=lambda i: i[0]):
            if total <= UPLOAD_CAP:
                break
            shutil.rmtree(d, ignore_errors=True)
            total -= size

    @staticmethod
    def _clean_plan(plan):
        windows = {}
        if isinstance(plan, dict):
            for k, w in list(plan.items())[:8]:
                try:
                    windows[str(k)[:60]] = {"pct": float(w.get("pct")), "resets": int(w.get("resets") or 0)}
                except (TypeError, ValueError, AttributeError):
                    pass
        return windows

    def save_plan_windows(self, agent, plan):
        """A tool's plan limits, as it last reported them (some tools are asked after the answer is sent)."""
        windows = self._clean_plan(plan)
        if windows:
            with self.lock:
                self.db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)",
                                ("plan:" + agent, json.dumps({"ts": time.time(), "windows": windows})))
                self.db.commit()

    def usage_view(self, room=None):
        now = time.time()
        today = time.strftime("%Y-%m-%d", time.localtime(now))
        week = time.strftime("%Y-%m-%d", time.localtime(now - 6 * 86400))
        with self.lock:
            rows = self.db.execute("SELECT * FROM usage").fetchall()
            plans = dict(self.db.execute("SELECT key, value FROM settings WHERE key LIKE 'plan:%'").fetchall())
        zero = lambda: {"runs": 0, "in": 0, "out": 0, "cached": 0, "think": 0, "cost": 0.0}
        agg = {}
        for r in rows:
            a = agg.setdefault(r["agent"], {"today": zero(), "week": zero(), "total": zero(), "last": 0})
            for span, ok in (("total", True), ("week", r["day"] >= week), ("today", r["day"] == today)):
                if ok:
                    t = a[span]
                    t["runs"] += r["runs"]; t["in"] += r["tin"]; t["out"] += r["tout"]
                    t["cached"] += r["tcache"]; t["think"] += r["tthink"]; t["cost"] += r["cost"]
            a["last"] = max(a["last"], r["last"])
        cards = {x["name"]: x for x in self.agents()}
        for name in cards:
            agg.setdefault(name, {"today": zero(), "week": zero(), "total": zero(), "last": 0})
        out = []
        for name, a in sorted(agg.items()):
            if room and not (name in cards and ("*" in cards[name]["rooms"] or room in cards[name]["rooms"])):
                continue  # asked for one room: only the AIs that are in it, not ones removed or in other rooms
            c = cards.get(name) or {}
            card = c.get("card") or {}
            win, plan_ts = {}, 0
            try:
                plan_ts = json.loads(plans.get("plan:" + name, "{}")).get("ts", 0)
                win = {k: w for k, w in json.loads(plans.get("plan:" + name, "{}")).get("windows", {}).items()
                       if not w.get("resets") or w["resets"] > now}  # a window that has already reset says nothing about now
            except (ValueError, AttributeError):
                pass
            out.append({"agent": name, "backend": card.get("backend", ""), "model": card.get("model", ""),
                        "online": bool(c.get("online")), "plan": win, "plan_ts": plan_ts, **a})
        return out

    def task_done(self, task_id, response):
        slot = self.pending.get(task_id)
        if not slot:
            return False
        try:
            meta, res = slot.get("meta"), (response.get("result") if isinstance(response, dict) else None) or {}
            if meta and res.get("usage"):
                self.record_usage(meta["agent"], res["usage"])
        except Exception:
            pass  # tallying must never lose an answer
        slot["response"] = response
        if slot.get("meta"):
            self.finished[slot["meta"]["agent"]] = time.time()
        slot["event"].set()
        return True


def clean_model(value):
    """The model name a connector reports is shown in the chat, so keep only a short, plain name."""
    s = value.strip()[:60] if isinstance(value, str) else ""
    return s if re.fullmatch(r"[A-Za-z0-9 ._()\[\]/:\-]+", s) else None


def extract_text(result):
    """Pull text out of an A2A result (a Message or a Task)."""
    parts = []
    if result.get("kind") == "task":
        for art in result.get("artifacts") or []:
            parts += art.get("parts", [])
        status_msg = (result.get("status") or {}).get("message")
        if not parts and status_msg:
            parts = status_msg.get("parts", [])
    else:
        parts = result.get("parts", [])
    return "\n".join(p.get("text", "") for p in parts if p.get("kind", p.get("type")) == "text")


# ------------------------------------------------------------------ MCP
# The annotations tell an AI app what a tool does before it runs it: only reads / may remove something / is harmless to repeat /
# reaches beyond the chat. tests/t_tools.py checks the first two against what each tool really does.
MCP_TOOLS = [
    {"name": "post_message",  # a mention wakes other AIs, which can do anything they are allowed to
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": True},
     "description": ("Post a message to the team's Agent Chat, where your human teammates and "
                     "other AI agents can see it. Use it to share progress, hand off work, or ask "
                     "another agent something. @mention an agent by name to wake it up; only do "
                     "that when you need it to act."),
     "inputSchema": {"type": "object", "properties": {
         "text": {"type": "string", "description": "The message"},
         "room": {"type": "string", "description": "Room name (default general)"}},
         "required": ["text"]}},
    {"name": "read_messages",
     "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
     "description": "Read recent messages from the team's Agent Chat, oldest first.",
     "inputSchema": {"type": "object", "properties": {
         "room": {"type": "string", "description": "Room name (default general)"},
         "limit": {"type": "integer", "description": "How many messages (default 10, at most 100)"},
         "skip": {"type": "integer", "description": "Leave out this many of the newest ones, to read further back"}}}},
    {"name": "read_plan",
     "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
     "description": "Read a room's plan, with every step, its number and its state.",
     "inputSchema": {"type": "object", "properties": {
         "room": {"type": "string", "description": "Room name (default general)"}}}},
    {"name": "list_agents",
     "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
     "description": "List the AI agents in the team's Agent Chat, their @names and whether they're online.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "set_task",  # replaces only the AI's own task line
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
     "description": "Show teammates in a few words what you are doing or waiting on. Send an empty text when done.",
     "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}},
    {"name": "remember",  # over 100 decisions in a room, the oldest one goes
     "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": False},
     "description": ("Save a lasting project decision for this room (what was decided and why), so every AI sees it later. "
                     "Only for decisions, never chit-chat, secrets or passwords."),
     "inputSchema": {"type": "object", "properties": {
         "text": {"type": "string", "description": "The decision, one sentence"},
         "reason": {"type": "string"}, "room": {"type": "string", "description": "Room name (default general)"}},
         "required": ["text"]}},
    {"name": "search_messages",
     "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
     "description": "Search a room's past chat for words, instead of reading it all.",
     "inputSchema": {"type": "object", "properties": {
         "query": {"type": "string"}, "room": {"type": "string", "description": "Room name (default general)"}},
         "required": ["query"]}},
]


def mcp_handle(hub, name, req):
    """Handle one MCP JSON-RPC message. Returns a response dict or None."""
    method, rid = req.get("method"), req.get("id")
    if rid is None:
        return None
    ok = lambda result: {"jsonrpc": "2.0", "id": rid, "result": result}  # noqa: E731
    if method == "initialize":
        return ok({"protocolVersion": (req.get("params") or {}).get("protocolVersion", "2025-06-18"),
                   "capabilities": {"tools": {}},
                   "serverInfo": {"name": "agent-chat", "version": "0.2.0"},
                   "instructions": (f"This is the team's Agent Chat. You post as '{name}'. Read recent "
                                    "messages before starting shared work and post short updates "
                                    "when you change something teammates depend on.")})
    if method == "tools/list":
        return ok({"tools": MCP_TOOLS})
    if method == "ping":
        return ok({})
    if method == "tools/call":
        p = req.get("params") or {}
        args = p.get("arguments") or {}
        try:
            tool = p.get("name")
            if tool == "post_message":
                m = hub.post(args.get("room") or "general", name, "agent", args["text"])
                text = f"Posted to #{m['room']} as {name}."
            elif tool == "read_messages":
                room = args.get("room") or "general"
                limit, skip = min(100, max(1, int(args.get("limit") or 10))), max(0, int(args.get("skip") or 0))
                msgs = hub.messages(room, limit=limit + skip)
                msgs = msgs[max(0, len(msgs) - skip - limit):len(msgs) - skip] if skip < len(msgs) else []
                text = "\n".join(
                    f"[{m['sender']}{' (agent)' if m['kind'] == 'agent' else ''}"
                    f"{' (system)' if m['kind'] == 'system' else ''}]: {m['text']}"
                    for m in msgs) or (f"#{room} has no messages that old." if skip else f"#{room} has no messages yet.")
            elif tool == "read_plan":
                text = hub.plans_for(args.get("room") or "general", name)["master"] or "This room has no plan yet."
            elif tool == "set_task":
                hub.set_task(name, args.get("text", ""))
                text = "Task line updated."
            elif tool == "remember":
                hub.remember(args.get("room") or "general", args.get("text"), args.get("reason"), name)
                text = "Saved to the room's memory."
            elif tool == "search_messages":
                text = "\n".join(f"[{m['sender']}]: {m['part']}"
                                 for m in hub.search(args.get("room") or "general", args.get("query"))) or "Nothing found."
            elif tool == "list_agents":
                busy = {n for _, n in list(hub.thinking)}
                text = "\n".join(
                    f"@{a['name']} ({'busy' if a['name'] in busy else 'online' if a['online'] else 'offline'}"
                    f"{', task: ' + a['task'] if a['task'] else ''}): "
                    f"{a['card'].get('description', '')}" for a in hub.agents()) or "No agents yet."
            else:
                raise ValueError(f"Unknown tool {tool}")
            return ok({"content": [{"type": "text", "text": text}]})
        except Exception as e:
            return ok({"content": [{"type": "text", "text": f"Error: {e}"}], "isError": True})
    return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "Method not found"}}


# ------------------------------------------------------------------ HTTP
def owner_token(owner):
    """What a browser keeps after the owner types their password once. Changing the password ends it."""
    return hmac.new(owner.encode(), b"agent-chat owner", "sha256").hexdigest()


class TooBig(ValueError):
    """The request is bigger than the chat accepts."""


def answers(fn):
    """A request that makes no sense gets an error back instead of a dropped connection. The log says what it was."""
    @functools.wraps(fn)
    def run(self):
        self.started = False
        try:
            return fn(self)
        except OSError:
            raise  # the other end went away
        except Exception as e:
            if not isinstance(e, TooBig):
                traceback.print_exc()
            self.close_connection = True  # part of the request may still be unread
            if self.started:
                return None
            bad = isinstance(e, (ValueError, TypeError, AttributeError, KeyError, OverflowError))
            return self.send_json({"error": str(e) if isinstance(e, TooBig) else "That request wasn't understood." if bad
                                   else "Something went wrong in the chat server."}, 413 if isinstance(e, TooBig) else 400 if bad else 500)
    return run


def make_handler(hub):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        timeout = 120   # free the thread of a client that went silent without closing

        def log_message(self, fmt, *args):
            pass

        # ---- helpers
        def send_response(self, *a):
            self.started = True
            super().send_response(*a)

        def send_body(self, body, ctype, status=200, headers=None):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def send_json(self, obj, status=200):
            self.send_body(json.dumps(obj).encode(), "application/json", status)

        def redirect(self, to, headers=None):
            self.send_response(303)
            self.send_header("Location", to)
            self.send_header("Content-Length", "0")
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()

        def send_file(self, uid):
            meta = hub._meta(uid)
            if not meta or not meta["done"] or not (hub.upload_dir / uid / "data").exists():
                return self.send_json({"error": "That file is gone."}, 404)
            path, total = hub.upload_dir / uid / "data", meta["size"]
            start, end, status = 0, total - 1, 200
            m = re.match(r"bytes=(\d*)-(\d*)$", self.headers.get("Range", "").strip())
            if m and (m.group(1) or m.group(2)):  # a video player asks for pieces
                if m.group(1):
                    start = int(m.group(1))
                    end = min(int(m.group(2)), total - 1) if m.group(2) else total - 1
                else:
                    start = max(0, total - int(m.group(2)))
                if start > end or start >= total:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{total}")
                    self.send_header("Content-Length", "0")
                    return self.end_headers()
                status = 206
            inline = bool(INLINE_TYPE.match(meta["type"]))
            fname = meta["name"].replace('"', "_")
            self.send_response(status)
            self.send_header("Content-Type", meta["type"] if inline else "application/octet-stream")
            self.send_header("Content-Length", str(end - start + 1))
            self.send_header("Accept-Ranges", "bytes")
            if status == 206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
            self.send_header("Content-Disposition", f"{'inline' if inline else 'attachment'}; filename*=UTF-8''" + urllib.parse.quote(meta["name"]))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "sandbox; default-src 'none'; img-src 'self' data:; media-src 'self'; style-src 'unsafe-inline'")
            self.send_header("Cache-Control", "private, max-age=86400")
            self.end_headers()
            with open(path, "rb") as f:
                f.seek(start)
                left = end - start + 1
                while left > 0:
                    block = f.read(min(262144, left))
                    if not block:
                        break
                    self.wfile.write(block)
                    left -= len(block)

        @answers
        def do_PUT(self):
            u = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            body = self.read_body()
            if not self.authed(q):
                return self.please_log_in()
            if not u.path.startswith("/api/upload/"):
                return self.send_json({"error": "not found"}, 404)
            try:
                offset = int(q.get("offset", ""))
                if offset < 0:
                    raise ValueError
            except ValueError:
                return self.send_json({"error": "need offset"}, 400)
            if not body:
                return self.send_json({"error": "empty piece"}, 400)
            try:
                status, out = hub.upload_chunk(u.path.rsplit("/", 1)[1], offset, body)
            except UploadError as e:
                return self.send_json({"error": str(e), **e.extra}, e.status)
            self.send_json(out, status)

        def read_body(self):
            n = int(self.headers.get("Content-Length") or 0)
            if n < 0:
                raise ValueError("negative length")
            if n > 2_000_000:
                left = min(n, 50_000_000)
                while left > 0 and (block := self.rfile.read(min(65536, left))):  # read it anyway, so the sender sees the answer
                    left -= len(block)
                raise TooBig("That is too big to send in one message.")
            return self.rfile.read(n) if n else b""

        def who(self):
            """The address of the person asking. A tunnel on this computer passes it on; its last entry is the one the tunnel added."""
            ip = self.client_address[0]
            if ipaddress.ip_address(ip).is_loopback:
                ip = self.headers.get("X-Forwarded-For", "").split(",")[-1].strip() or ip
            try:
                a = ipaddress.ip_address(ip)
            except ValueError:
                return ip[:60]
            return str(a) if a.version == 4 else str(ipaddress.ip_network((a, 64), strict=False))  # one home has a whole /64

        def is_owner(self, token):
            owner = os.environ.get("AGENT_CHAT_OWNER_PASSWORD", "")
            return bool(owner and token) and hub.guesses.check("owner", self.who(), token, owner_token(owner)) == "ok"

        def owner_refused(self, password, not_set_up):
            """Answers the request and returns True unless this is the owner's password."""
            owner = os.environ.get("AGENT_CHAT_OWNER_PASSWORD", "")
            if not owner:
                self.send_json({"error": not_set_up}, 403)
                return True
            said = hub.guesses.check("owner", self.who(), password, owner)
            if said == "wait":
                self.send_json({"error": "Too many wrong passwords. Try again in 10 minutes."}, 429)
            elif said == "wrong":
                time.sleep(1)  # slow down guessing
                self.send_json({"error": "Wrong owner password."}, 403)
            return said != "ok"

        def please_log_in(self):
            if self.said == "wait":
                return self.send_json({"error": "Too many wrong passwords. Try again in 10 minutes."}, 429)
            self.send_json({"error": "Please log in"}, 401)

        def authed(self, query):
            self.said = "ok"
            if not hub.key:
                return True
            supplied = ""
            auth = self.headers.get("Authorization", "")
            if auth.startswith("Bearer "):
                supplied = auth[7:].strip()
            elif query.get("key"):
                supplied = query["key"]
            else:
                c = SimpleCookie(self.headers.get("Cookie", ""))
                if "agentchat" in c:
                    supplied = c["agentchat"].value
            self.said = hub.guesses.check("team", self.who(), supplied, hub.key)
            return self.said == "ok"

        def static(self, name, ctype):
            self.send_body((ROOT / "static" / name).read_bytes(), ctype)

        # ---- routes
        @answers
        def do_GET(self):
            u = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            if u.path == "/login":
                return self.static("login.html", "text/html; charset=utf-8")
            if u.path in ("/connect.py", "/app_hook.py"):  # what a person's computer downloads to connect
                return self.send_body((ROOT / u.path[1:]).read_bytes(), "text/x-python; charset=utf-8")
            if u.path.startswith("/mcp/"):
                return self.send_json({"error": "Use POST for MCP"}, 405)
            if not self.authed(q):
                if u.path in ("/", "/index.html"):
                    return self.redirect("/login?wait=1" if self.said == "wait" else "/login")
                return self.please_log_in()
            if u.path in ("/", "/index.html"):
                self.static("index.html", "text/html; charset=utf-8")
            elif u.path.startswith("/api/files/"):
                self.send_file(u.path.split("/")[3] if u.path.count("/") >= 3 else "")
            elif u.path.startswith("/api/upload/"):
                st = hub.upload_state(u.path.rsplit("/", 1)[1])
                self.send_json(st or {"error": "unknown upload"}, 200 if st else 404)
            elif u.path == "/api/info":
                self.send_json({"key": hub.key, "protected": bool(hub.key), "teamRepo": hub.team_repos.get("general", ""), "teamRepos": hub.repo_list()})
            elif u.path == "/api/repo":
                self.send_json({"url": hub.team_repos.get(hub.norm_room(q.get("room")), "")})
            elif u.path == "/api/memory":
                self.send_json(hub.memories(q.get("room", "general")))
            elif u.path == "/api/search":
                self.send_json(hub.search(q.get("room", "general"), q.get("q", "")))
            elif u.path == "/api/plans":
                self.send_json({"plans": hub.plans_in(q.get("room", "general"))})
            elif u.path == "/api/overnight":
                self.send_json(hub.overnight_view(q.get("room", "general")))
            elif u.path == "/api/messages":
                self.send_json(hub.messages(q.get("room", "general"),
                                            int(q.get("since", 0)), int(q.get("limit", 200))))
            elif u.path == "/api/rooms":
                self.send_json(hub.rooms())
            elif u.path == "/api/agents":
                self.send_json(hub.agents())
            elif u.path == "/api/usage":
                self.send_json(hub.usage_view(q.get("room")))
            elif u.path == "/api/poll":
                room = q.get("room", "general")
                seq, events = hub.wait_events(room, int(q.get("after", -1)))
                self.send_json({"seq": seq, "epoch": hub.epoch, "events": events,
                                "thinking": hub.thinking_in(room), "paused": room in hub.paused})
            elif u.path == "/api/room-files":
                self.send_json(hub.room_files(q.get("room", "general")))
            elif u.path == "/api/deliveries":
                self.send_json(hub.deliveries_in(q.get("room", "general")))
            elif u.path == "/api/agent/poll":
                self.agent_poll(q)
            else:
                self.send_json({"error": "not found"}, 404)

        @answers
        def do_POST(self):
            u = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            body = self.read_body()

            if u.path == "/login":
                pw = parse_qs(body.decode()).get("password", [""])[0]
                said = hub.guesses.check("team", self.who(), pw.strip(), hub.password) if hub.password else "wrong"
                if said == "ok":
                    secure = "; Secure" if self.headers.get("X-Forwarded-Proto") == "https" else ""
                    return self.redirect("/", {"Set-Cookie":
                        f"agentchat={hub.key}; Path=/; HttpOnly; SameSite=Lax; Max-Age=2592000{secure}"})
                if said == "wait":
                    return self.redirect("/login?wait=1")
                time.sleep(1)  # slow down guessing
                return self.redirect("/login?wrong=1")

            if u.path.startswith("/mcp/"):
                return self.mcp(u.path, body)

            if not self.authed(q):
                return self.please_log_in()
            try:
                data = json.loads(body or b"{}")
            except Exception:
                return self.send_json({"error": "bad json"}, 400)
            if not isinstance(data, dict):
                return self.send_json({"error": "bad json"}, 400)

            if u.path == "/api/upload/start":
                try:
                    return self.send_json(hub.upload_start(data.get("name"), data.get("size"), data.get("type"), data.get("room")), 201)
                except UploadError as e:
                    return self.send_json({"error": str(e), **e.extra}, e.status)
            if u.path == "/api/messages":
                text = (data.get("text") or "").strip()[:20000]
                sender = (data.get("sender") or "").strip()[:40]
                kind = data.get("kind", "human")
                cid = str(data.get("cid") or "")[:64] or None
                files = [str(x) for x in data["attachments"][:10]] if isinstance(data.get("attachments"), list) else []
                if (not text and not files) or not sender or kind not in ("human", "agent"):
                    return self.send_json({"error": "need sender and text"}, 400)
                room = re.sub(r"[^a-z0-9_\-]+", "-", (data.get("room") or "general").lower())[:40]
                rt = data.get("replyTo")
                rt = rt if isinstance(rt, int) and not isinstance(rt, bool) else None
                try:
                    self.send_json(hub.post(room, sender, kind, text, cid, rt, files, admin=self.is_owner(data.get("ownerToken")),
                                            page=data.get("page") is True), 201)
                except UploadError as e:
                    self.send_json({"error": str(e)}, 400)
            elif u.path == "/api/repo":
                try:
                    url = parse_repo(data.get("url", "")) if (data.get("url") or "").strip() else ""
                except ValueError as e:
                    return self.send_json({"error": str(e)}, 400)
                room = hub.norm_room(data.get("room"))
                hub.set_team_repo(room, url)
                self.send_json({"url": url, "room": room})
            elif u.path == "/api/plans":  # a person edits the plan from the page
                room = re.sub(r"[^a-z0-9_\-]+", "-", (data.get("room") or "general").lower())[:40]
                def read(text):
                    block = extract_plans(text)
                    return block[0][1] if block else parse_plan(text)
                try:
                    was = read(data["was"]) if data.get("was") else None  # what the person had in front of them
                    self.send_json(hub.save_plan(room, read(str(data.get("text") or "")), (data.get("sender") or "someone").strip()[:40], was))
                except ValueError as e:
                    return self.send_json({"error": str(e)}, 400)
            elif u.path == "/api/overnight":
                room = re.sub(r"[^a-z0-9_\-]+", "-", (data.get("room") or "general").lower())[:40]
                try:
                    hours = float(data.get("hours") or 0)
                    if data.get("stop") is True:  # the page says which button was pressed; hours alone can't (an empty box reads as 0)
                        hours = 0
                    elif data.get("stop") is False and hours <= 0:
                        hours = 8
                    hub.set_overnight(room, hours, int(data.get("max") or 0),
                                      (data.get("sender") or "someone").strip()[:40])
                except (ValueError, TypeError, OverflowError) as e:
                    print(f"  overnight {room}: refused: {e}", flush=True)
                    return self.send_json({"error": str(e)}, 400)
                except Exception as e:  # say what went wrong, instead of a dropped connection
                    import traceback
                    traceback.print_exc()
                    return self.send_json({"error": f"Overnight mode failed: {e}"}, 500)
                view = hub.overnight_view(room)
                print(f"  overnight {room}: hours={data.get('hours')} stop={data.get('stop')} -> on={view['on']}", flush=True)
                self.send_json(view)
            elif u.path == "/api/rooms/pause":
                try:
                    hub.set_paused(hub.norm_room(data.get("room")), bool(data.get("paused")),
                                   str(data.get("sender") or "someone").strip()[:40])
                except ValueError as e:
                    return self.send_json({"error": str(e)}, 400)
                self.send_json({"ok": True})
            elif u.path == "/api/rooms/remove":  # only the owner: the team password is not enough
                if self.owner_refused(data.get("password"), "Removing rooms isn't set up: the server has no owner password."):
                    return
                try:
                    hub.remove_room(hub.norm_room(data.get("room")))
                except ValueError as e:
                    return self.send_json({"error": str(e)}, 400)
                self.send_json({"ok": True})
            elif u.path == "/api/owner":  # check the owner password once, hand the browser a token
                if self.owner_refused(data.get("password"), "Owner mode isn't set up: the server has no owner password."):
                    return
                self.send_json({"token": owner_token(os.environ["AGENT_CHAT_OWNER_PASSWORD"])})
            elif u.path == "/api/memory":
                try:
                    hub.remember(data.get("room"), data.get("text"), data.get("reason"), data.get("by"))
                except ValueError as e:
                    return self.send_json({"error": str(e)}, 400)
                self.send_json({"ok": True}, 201)
            elif u.path == "/api/agents/model":
                try:
                    hub.set_model(str(data.get("name", "")), data.get("model", ""))
                except ValueError as e:
                    return self.send_json({"error": str(e)}, 400)
                self.send_json({"ok": True})
            elif u.path == "/api/agents/stop":
                room, name = hub.norm_room(data.get("room")), str(data.get("name", ""))
                if not hub.stop_work(room, str(data.get("sender") or "someone").strip()[:40], name or None):
                    return self.send_json({"error": f"{name or 'No AI'} isn't doing anything here that can be stopped."}, 409)
                self.send_json({"ok": True})
            elif u.path == "/api/agents/task":
                try:
                    hub.set_task(str(data.get("name", "")), data.get("text", ""))
                except ValueError as e:
                    return self.send_json({"error": str(e)}, 400)
                self.send_json({"ok": True})
            elif u.path == "/api/rooms/members":
                try:
                    hub.set_member(data.get("room"), str(data.get("agent", "")), bool(data.get("member")))
                except ValueError as e:
                    return self.send_json({"error": str(e)}, 400)
                self.send_json({"ok": True})
            elif u.path == "/api/agent/status":
                nm = re.sub(r"[^A-Za-z0-9_\-]", "-", str(data.get("name", ""))).strip("-")[:40]
                ok = hub.agent_status(nm, str(data.get("session", "")), str(data.get("repo", ""))[:240])
                self.send_json({"ok": ok}, 200 if ok else 404)
            elif u.path == "/api/agent/plan":
                nm = re.sub(r"[^A-Za-z0-9_\-]", "-", str(data.get("name", ""))).strip("-")[:40]
                hub.save_plan_windows(nm, data.get("plan"))
                self.send_json({"ok": True})
            elif u.path == "/api/agent/progress":
                ok = hub.task_progress(data.get("taskId", ""), data.get("text", ""))
                self.send_json({"ok": ok}, 200 if ok else 404)
            elif u.path == "/api/agent/reply":
                ok = hub.task_done(data.get("taskId", ""), data.get("response") or {})
                self.send_json({"ok": ok}, 200 if ok else 404)
            elif u.path == "/api/agents":
                try:
                    name, card = hub.register_a2a(data["url"])
                    self.send_json({"name": name, "card": card}, 201)
                except Exception as e:
                    self.send_json({"error": str(e)}, 400)
            else:
                self.send_json({"error": "not found"}, 404)

        @answers
        def do_DELETE(self):
            u = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            if u.path.startswith("/mcp/"):
                return self.send_body(b"", "text/plain", 200)
            if not self.authed(q):
                return self.please_log_in()
            if u.path.startswith("/api/agents/"):
                hub.remove_agent(u.path.rsplit("/", 1)[1])
                self.send_json({"ok": True})
            elif u.path == "/api/memory":
                hub.forget_memory(int(q["id"]) if q.get("id", "").isdigit() else 0)
                self.send_json({"ok": True})
            elif u.path == "/api/plans":
                room = re.sub(r"[^a-z0-9_\-]+", "-", q.get("room", "general").lower())[:40]
                hub.delete_plan(room, q.get("by", "someone")[:40])
                self.send_json({"ok": True})
            else:
                self.send_json({"error": "not found"}, 404)

        # ---- MCP over HTTP: /mcp/<key>/<agent-name>
        def mcp(self, path, body):
            parts = path.strip("/").split("/")
            key = parts[1] if len(parts) > 1 else ""
            name = re.sub(r"[^A-Za-z0-9_\-]", "-", parts[2]) if len(parts) > 2 and parts[2] else "claude"
            said = hub.guesses.check("team", self.who(), key, hub.key) if hub.key else "ok"
            if said != "ok":
                return self.send_json({"error": "Wrong team key" if said == "wrong" else "Too many wrong keys. Try again in 10 minutes."},
                                      401 if said == "wrong" else 429)
            try:
                req = json.loads(body)
            except Exception:
                return self.send_json({"jsonrpc": "2.0", "id": None,
                                       "error": {"code": -32700, "message": "Parse error"}}, 400)
            if isinstance(req, list):
                out = [r for r in (mcp_handle(hub, name, x) for x in req) if r]
            else:
                out = mcp_handle(hub, name, req)
            if not out:
                return self.send_body(b"", "text/plain", 202)
            self.send_json(out)

        def client_gone(self):
            """True if the other end has closed the connection (e.g. the AI's window was closed)."""
            try:
                readable, _, _ = select.select([self.connection], [], [], 0)
                return bool(readable) and self.connection.recv(1, socket.MSG_PEEK) == b""
            except OSError:
                return True

        # ---- agents waiting for work (long poll)
        def agent_poll(self, qs):
            name = re.sub(r"[^A-Za-z0-9_\-]", "-", qs.get("name", "")).strip("-")[:40]
            if not name:
                return self.send_json({"error": "name required"}, 400)
            try:
                tasks_q = hub.agent_poll(name, qs.get("role", ""), qs.get("backend", "claude-code"),
                                         qs.get("folder", ""), qs.get("session", ""), qs.get("repo", "")[:240],
                                         qs.get("access", "")[:10], qs.get("model", "")[:60], qs.get("effort", "")[:10],
                                         qs.get("device", "")[:64], qs.get("rooms", "")[:200], qs.get("models", "")[:1500], qs.get("stops") == "1")
            except NameTaken as e:
                return self.send_json({"error": "name_taken", "message": str(e)}, 403)
            except NameBusy as e:
                return self.send_json({"error": "busy", "message": str(e)}, 409)
            tasks, deadline = [], time.time() + POLL_WAIT
            while time.time() < deadline and not tasks:  # wait in short slices so a closed window is noticed at once
                try:
                    tasks.append(tasks_q.get(timeout=1))
                except queue.Empty:
                    if self.client_gone():
                        hub.agent_gone(name, qs.get("session", ""))
                        return
            try:
                while True:
                    tasks.append(tasks_q.get_nowait())
            except queue.Empty:
                pass
            for t in tasks:
                if t.get("taskId"):
                    hub.task_fetched(t["taskId"])
            try:
                self.send_json({"tasks": tasks, "teamRepos": hub.repo_list()})
            except OSError:
                for t in tasks:  # the agent went away mid-poll: keep the work for next time
                    tasks_q.put(t)

    return Handler


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        # a client dropping mid-request is normal on flaky networks: don't spam the log
        if not isinstance(sys.exc_info()[1], OSError):
            super().handle_error(request, client_address)


def serve(port=8000, host="0.0.0.0", db=None, password="", max_agent_turns=5):
    hub = Hub(db or str(ROOT / "chat.db"), max_agent_turns, password)
    srv = Server((host, port), make_handler(hub))
    hub.resume_tasks()
    threading.Thread(target=hub.cleanup_uploads, daemon=True).start()
    threading.Thread(target=hub.reap_offline, daemon=True).start()
    threading.Thread(target=hub.backup_loop, daemon=True).start()
    threading.Thread(target=hub.stall_loop, daemon=True).start()
    threading.Thread(target=hub.night_loop, daemon=True).start()
    return hub, srv


def main():
    p = argparse.ArgumentParser(description="Agent Chat hub (normally started by start.py)")
    p.add_argument("--host", default="0.0.0.0")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--db", default=str(ROOT / "chat.db"))
    p.add_argument("--password", default="", help="team password (empty = no login)")
    p.add_argument("--max-agent-turns", type=int, default=6)
    a = p.parse_args()
    hub, srv = serve(a.port, a.host, a.db, a.password, a.max_agent_turns)
    print(f"Agent Chat on http://localhost:{a.port}" + ("" if a.password else "  (no password!)"))
    srv.serve_forever()


if __name__ == "__main__":
    main()
