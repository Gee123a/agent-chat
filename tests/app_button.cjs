// The "Connect my Claude app" button: what it asks Claude to run really works. STAGE = folder holding the hub to test.
const { chromium } = require("playwright-core");
const { spawn, execFileSync } = require("child_process");
const fs = require("fs"), os = require("os"), path = require("path");
const CODE = process.env.STAGE || path.join(__dirname, "..");
const PORT = 8865, PW = "button-pass", BASE = `http://127.0.0.1:${PORT}`;
const win = process.platform === "win32", python = win ? "python" : "python3";
const tmp = fs.mkdtempSync(path.join(os.homedir(), "acbt-"));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let ok = 0, bad = 0, hub, browser;
const check = (n, c, x) => { c ? ok++ : bad++; console.log((c ? "PASS " : "FAIL ") + n + (!c && x !== undefined ? "  [" + JSON.stringify(x) + "]" : "")); };
(async () => {
  hub = spawn(python, ["-B", `${CODE}/hub.py`, "--host", "127.0.0.1", "--port", String(PORT), "--db", `${tmp}/h.db`, "--password", PW], { stdio: "ignore" });
  for (let i = 0; i < 50; i++) { try { if ((await fetch(BASE + "/login")).ok) break; } catch {} await sleep(200); }
  browser = await chromium.launch({ executablePath: process.env.CHROME || "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", headless: true });
  const p = await browser.newPage({ viewport: { width: 900, height: 800 } }); const errors = []; p.on("pageerror", (e) => errors.push(e.message));
  await p.goto(BASE); await p.fill("input[type=password]", PW); await p.keyboard.press("Enter");
  await p.waitForSelector("#welcome.open"); await p.fill("#meInput", "O'Brien Ivan"); await p.click("#welcomeForm button[type=submit]"); await p.waitForTimeout(1500);
  await p.evaluate(() => { document.getElementById("openConnect").click(); document.querySelector('[data-pick="app"]').click(); });
  await p.waitForSelector("#appCmd", { state: "visible" });
  const pasted = await p.textContent("#appCmd");
  await p.evaluate(() => document.getElementById("appConnect").closest("details").open = true);
  const href = await p.getAttribute("#appConnect", "href"); const u = new URL(href); const ask = u.searchParams.get("q");
  check("button opens a new Claude app session in a folder every computer of this kind has", href.startsWith("claude://code/new?") && u.searchParams.get("folder") === (win ? "C:\\Users\\Public" : "/Users/Shared"), href.slice(0, 80));
  check("the old connector steps are folded away", !(await p.locator("#appUrl").isVisible()));
  await p.screenshot({ path: `${os.tmpdir()}/connect-button.png` });
  const cmd = ask.split("\n\n")[1];
  check("the pasted command asks for full access, the button's does not", !pasted.includes("--ask") && cmd.includes("--ask"), pasted.slice(-80));
  const env = { ...process.env, HOME: tmp, USERPROFILE: tmp, AGENT_CHAT_NO_OPEN: "1" }, run = (file, args) => execFileSync(file, args, { env, timeout: 60000 });
  const shell = (cmd) => {
    if (win) {  // the two shells Claude uses on Windows: PowerShell, or Git Bash when it is installed
      run("powershell", ["-NoProfile", "-EncodedCommand", Buffer.from(cmd + "; exit $LASTEXITCODE", "utf16le").toString("base64")]);  // the text exactly as written
      run("C:\\Program Files\\Git\\bin\\bash.exe", ["-c", cmd]);
      check("the command runs in PowerShell and in Git Bash", true);
    } else run("/bin/zsh", ["-c", cmd]);
  };
  const allowed = () => JSON.parse(fs.readFileSync(`${tmp}/agent-chat-app/o-brien-ivan-claude/.claude/settings.json`)).permissions.allow;
  shell(cmd);
  check("after the button, commands and edits still need your OK", !allowed().some((r) => r === "Bash" || r === "Edit"), allowed());
  shell(pasted);
  check("after the pasted command, they don't", allowed().includes("Bash") && allowed().includes("Edit"), allowed());
  const cfg = JSON.parse(fs.readFileSync(`${tmp}/agent-chat-app/o-brien-ivan-claude/.bridge/config.json`));
  check("running the message's command sets everything up, apostrophe in the name included", cfg.sender === "O'Brien Ivan" && cfg.hub === BASE, cfg);
  let on = false; for (let i = 0; i < 40 && !on; i++) { await sleep(300); on = await p.evaluate(async () => (await (await fetch("/api/agents")).json()).some((a) => a.name === "o-brien-ivan-claude" && a.online)); }
  check("the AI shows up online", on);
  check("no page errors", !errors.length, errors);
})().catch((e) => { bad++; console.log("FAIL crashed: " + e.message); }).finally(async () => {
  try { process.kill(+fs.readFileSync(`${tmp}/agent-chat-app/o-brien-ivan-claude/.bridge/connector.pid`)); } catch {}
  if (browser) await browser.close(); if (hub) hub.kill(); await sleep(500); try { fs.rmSync(tmp, { recursive: true, force: true }); } catch {}  // Windows may still hold a log file
  console.log(`\n${ok} passed, ${bad} failed`); process.exit(bad ? 1 : 0);
});
