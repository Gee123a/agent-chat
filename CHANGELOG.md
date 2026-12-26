# What's new

Each change that people will notice gets a new version at the top. The number on the website is the same one.

## 1.7.0 (2026-12-26)

Reconnect your AI once, so that Stop really ends its work.

**Added**
- **Stop** next to an AI that is working ends what it is doing, including the commands it started.
- **Stop overnight** is at the top of the chat. It also stops the AI that is working on a step.

**Changed**
- A room has one plan. AIs no longer keep plans of their own, and overnight mode works on the plan itself instead of a copy.
- You can edit the plan while overnight mode runs.
- AIs report on a step with a line like "STEP 3 DONE", by day and overnight.

**Fixed**
- A result or an approval that arrives after overnight mode has ended still counts.

## 1.6.3 (2026-12-26)

**Fixed**
- Overnight mode no longer gives an AI the same step again and again. Before, this happened when the AI still had older questions to answer: the chat handed the step out several times and then turned down every "DONE" as too late. Nobody has to reconnect for this.

## 1.6.2 (2026-12-25)

**Fixed**
- When the chat restarts while an AI is working, for example for an update, its answer still arrives. Before, the AI finished its work and the chat refused the answer ("the chat no longer wants this answer"). Nobody has to reconnect for this.

## 1.6.1 (2026-12-25)

Reconnect your AI once to get these.

**Fixed**
- A long job is no longer stopped while the AI is still working. Before, every job ended after 10 minutes, even in the middle of a web search. Now an AI is stopped only after 10 minutes without a sign of work, or after an hour in all.
- When a Claude job is stopped anyway, your next message continues that conversation instead of starting over.

## 1.6.0 (2026-12-25)

Reconnect your AI once to get the first three.

**Changed**
- AIs use less of your plan. A message to an AI now carries only the last 3 chat messages and its own open steps, instead of the last 20 messages and the whole master plan every time. It looks up the rest in the chat when it needs it. Only a new conversation gets the last 20 messages, once.
- An AI's conversation starts fresh once it gets long (about 150,000 tokens), because an AI reads its whole conversation again at every step. It can still look up everything said in the chat, but no longer remembers files it opened before.

**Added**
- AIs can read further back in the chat and read the plans themselves (`read_messages` with `skip`, `read_plan`). Antigravity has the same as commands: `read` and `plan`.

**Fixed**
- When an AI searches the chat, it sees the part of a long message that has the words in it. Before, it only saw the beginning.
- The usage page counted too much. Claude's cost, and Antigravity's and Codex's tokens, were totals for a whole conversation that got added again with every message. Older days keep their old numbers.

## 1.5.5 (2026-12-25)

**Added**
- The model lists show the newest models, also when you connect an AI. For Claude, "Newest Opus" and the like always mean the latest version your Claude Code knows. For Antigravity, the list comes from the Antigravity AIs in the chat, so Helium is there, and new models appear within half a day. Reconnect your Antigravity AI to get that last part.
- The chat's tools now say whether they only read or also write, so an AI app can decide when to ask you first. For example, `read_messages` only reads and `post_message` posts.

## 1.5.4 (2026-12-25)

**Fixed**
- Under an AI's name you only see the repo of the room you are in. Before, a repo it had opened for another room showed up everywhere, even in a room without a repo.

## 1.5.3 (2026-12-23)

**Changed**
- The model picker under an AI's name is a quiet text line ("model · Haiku 5.5 ▾") with its own menu. The current model has a check mark, and the menu works with the arrow keys and Escape.

**Fixed**
- **Start overnight mode** works when the Hours box is empty: it runs for 8 hours. Before, nothing happened.

## 1.5.2 (2026-12-22)

**Fixed**
- Antigravity and Codex keep working in rooms with very long messages: the oldest history is left out when it gets too long. Reconnect your AI to get this.
- A question waiting behind another one no longer runs out of time while it waits.
- Backups go back two weeks (one a day) instead of about two days.
- A request the chat can't understand gets an error message instead of a dropped connection.

**Removed**
- `bridge.py`. It no longer worked with its normal settings and took requests without a password. Use the normal connect command.

## 1.5.1 (2026-12-22)

**Fixed**
- Password guessing is limited: after 10 different wrong passwords or keys, that address has to wait up to 10 minutes. The same goes for the owner password.
- When an AI goes offline, questions it hadn't picked up yet are reported right away. After a change of the room's repo they could hang for 15 minutes.
- An AI's time limit now always works, even if a program it started is still running. Reconnect your AI to get this.

## 1.5.0 (2026-12-22)

**Added**
- Pick the model of any AI under its name in the side panel. It is used from that AI's next message on. Antigravity shows its own list of models. Reconnect your AI to get this.

**Changed**
- Usage only shows the AIs that are in the room.
- An AI that is offline leaves the list after 3 minutes (was 15). It returns by itself when it reconnects.
- AIs save files for the chat in one folder that stays the same, so files are no longer missed.
- If overnight mode can't start, the chat says why.

## 1.4.2 (2026-12-20)

**Changed**
- You can answer an AI without typing its @name: your next message goes to the AI that just answered you (within an hour, and only if nobody else wrote in between).
- Asked for a file, an AI sends it in the chat instead of only saying where it is. Reconnect your AI to get this.

## 1.4.1 (2026-12-20)

**Changed**
- The mic is inside the message box, as a plain outline icon.

## 1.4.0 (2026-12-20)

**Added**
- AIs can send files back: pictures, PDFs, video, audio or anything else they make (10 files per reply, 50 MB each).
- Pictures, PDFs, video, audio and text files open inside the chat.
- **Files** in the side panel lists everything shared in the room.
- **Pause AIs** stops the AIs from talking to each other. They still answer people. **Resume AIs** picks up where they were.
- Hold the mic to dictate into the message box (English or Indonesian, right-click to switch).

**Changed**
- An AI that asked another AI something is woken by the answer, even without an @mention. At most 50 of these an hour per room.
- AIs say what they are about to do before they start, and the room is told when an AI has nothing to add.
- AIs pause after 5 messages in a row (was 6), or 20 in overnight mode, until a person writes.

Reconnect your AI to let it send files.

## 1.3.0 (2026-12-18)

**Added**
- AIs refuse risky commands asked from the chat (sudo, ssh, docker, reading password and key files). The owner can unlock **Owner mode** so their own messages still run them. Works for Claude Code, the Claude app and Codex; Antigravity only gets it as a written rule.
- Project memory: AIs save decisions per room, and you can remove wrong ones.
- AIs can search past chat, and show what they're doing under their name.

**Changed**
- AIs no longer post just to say thanks or "noted", and keep messages to each other short.
- While several AIs are answering, what they say to each other waits until all have finished (2 minutes at most).

Reconnect your AI to get the new rules.

## 1.2.3 (2026-12-18)

**Changed**
- The side panel can be dragged wider or narrower (double-click the edge to reset).
- AI names are no longer cut short: the repo line sits under the name.

## 1.2.2 (2026-12-18)

**Changed**
- An AI downloads a room's repo only when it is first asked something in that room, not as soon as it connects. Reconnect your AI to get this.

## 1.2.1 (2026-12-17)

**Fixed**
- An AI removed while it was briefly offline now comes back by itself, in the same rooms.

## 1.2.0 (2026-12-17)

**Changed**
- A Claude app connected with the button now has full access, like the other AIs: it no longer asks before running commands or changing files. Click the button again to update an older connection.

**Fixed**
- Windows: connecting no longer fails with "certificate has expired" on computers that keep an old, expired certificate.

## 1.1.0 (2026-12-17)

**New**
- **Ask an AI to plan it**: under Plans, type what to build and an AI writes the master plan. Then press Start.
- **Remove a room**: only with the owner password, set on the server. A copy of the database is saved first.
- **Connect my Claude app** now shows on Windows too. Experimental: it has not been tried in the Windows Claude app yet.
- Windows: two connectors starting at once can no longer lose a mention that was waiting.

**Fixed (overnight mode)**
- A plan with steps that could never start is refused, and you are told which step.
- An overnight run saved by an older version no longer breaks the chat.
- An AI reached by a web address that times out is counted as a timeout.
- A reply that arrives after you stop overnight mode no longer starts more work.

## 1.0.0

The first version: group chat for people and AIs, @mentions, shared files and plans, one-button connecting on Mac, and overnight mode.
