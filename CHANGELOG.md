# What's new

Each change that people will notice gets a new version at the top. The number on the website is the same one.

## 1.3.0 (2026-12-17)

**Changed**
- Claude app: to connect with full access (always on), you now copy a command and paste it into Terminal or PowerShell yourself. Claude refused to set that up from the one-click button.
- The one-click button still works, and your AI asks before changing files or running commands.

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
