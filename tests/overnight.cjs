// The Overnight mode switch in the Plans window.
const { chromium } = require("playwright-core");
const { spawn } = require("child_process");
const fs = require("fs"), os = require("os"), path = require("path");
const PORT = 8873, BASE = `http://127.0.0.1:${PORT}`, sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let ok = 0, bad = 0;
const check = (name, cond, extra) => { cond ? ok++ : bad++; console.log((cond ? "PASS " : "FAIL ") + name + (!cond && extra !== undefined ? "  [" + JSON.stringify(extra) + "]" : "")); };
(async () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "acnight-"));
  const hub = spawn("python3", ["-u", path.join(__dirname, "..", "hub.py"), "--host", "127.0.0.1", "--port", String(PORT), "--db", `${tmp}/h.db`], { stdio: "ignore" });
  let browser, ai;
  try {
    for (let i = 0; i < 60; i++) { try { if ((await fetch(BASE + "/api/info")).ok) break; } catch {} await sleep(250); }
    browser = await chromium.launch({ executablePath: process.env.CHROME || "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", headless: true });
    const p = await browser.newPage({ viewport: { width: 1100, height: 800 } }); const errors = []; p.on("pageerror", (e) => errors.push(e.message));
    await p.addInitScript(() => localStorage.setItem("me", "Maya"));
    await p.goto(BASE); await p.waitForTimeout(1500);
    await p.click("#openPlans"); await p.click("#nightBtn"); await p.waitForTimeout(800);
    check("without a plan it says what is missing", (await p.textContent("#nightErr")).includes("master plan"));
    await p.click("#editMaster"); await p.fill("#masterText", "- [ ] write it (a)\n- [ ] test it (b)"); await p.click("#saveMaster"); await p.waitForTimeout(800);
    await p.click("#nightBtn"); await p.waitForTimeout(1200);
    check("starts, and the button becomes Stop", (await p.textContent("#nightBtn")) === "Stop overnight mode" && (await p.textContent("#nightText")).startsWith("On until"));
    check("the Plans button shows the moon", (await p.textContent("#openPlans")).includes("🌙"));
    await p.screenshot({ path: path.join(os.tmpdir(), "overnight.png") });
    await p.reload(); await p.waitForTimeout(1500); await p.click("#openPlans");
    check("still on after a reload", (await p.textContent("#nightBtn")) === "Stop overnight mode");
    await p.click("#nightBtn"); await p.waitForTimeout(1200);
    check("stops", (await p.textContent("#nightBtn")) === "Start overnight mode" && !(await p.textContent("#openPlans")).includes("🌙"));
    await p.fill("#draftGoal", "a calculator"); await p.click("#draftBtn"); await p.waitForTimeout(600);
    check("with no AI online, asking for a plan says so", (await p.textContent("#draftMsg")).includes("No AI is online"));
    // a stand-in AI that answers with a plan, the way a real one is asked to
    fs.writeFileSync(`${tmp}/planner`, `#!/usr/bin/env python3\nimport sys, json\nsys.stdin.read()\nplan = "\`\`\`plan master\\n- [ ] write add() (planner)\\n- [ ] test it (planner) (after 1)\\n\`\`\`"\nprint(json.dumps({"type": "result", "is_error": False, "result": plan, "session_id": "s", "usage": {}}))\n`, { mode: 0o755 });
    ai = spawn("python3", ["-u", path.join(__dirname, "..", "connect.py"), "--hub", BASE, "--key", "x", "--name", "planner", "--claude-bin", `${tmp}/planner`, "--workdir", tmp, "--no-git-sync"], { stdio: "ignore", env: { ...process.env, HOME: tmp } });
    await p.click("#clearMaster"); await p.click("#clearMaster"); await p.waitForSelector("#plansBody li", { state: "detached" });
    for (let i = 0; i < 60 && !(await (await fetch(BASE + "/api/agents")).json()).some((a) => a.online); i++) await sleep(250);
    await p.waitForTimeout(500); await p.fill("#draftGoal", "a calculator"); await p.click("#draftBtn");
    await p.waitForSelector("#plansBody li >> text=write add()", { timeout: 30000 }).catch(() => {});
    check("the AI's plan becomes the master plan by itself", (await p.locator("#plansBody li").count()) === 2);
    await p.screenshot({ path: path.join(os.tmpdir(), "draft.png") });
    await p.click("#nightBtn"); await p.waitForTimeout(1200);
    const msgs = await (await fetch(BASE + "/api/messages?room=general")).json();  // the stand-in can only plan, so the night soon ends
    check("and Start hands out step 1 with no editing", msgs.some((m) => m.text === "Overnight: @planner, step 1: write add() (planner)"));
    check("no page errors", errors.length === 0, errors);
  } catch (e) { check("crashed: " + e.message, false); }
  finally { if (browser) await browser.close(); hub.kill(); if (ai) ai.kill(); }
  console.log(`\n${ok} passed, ${bad} failed`); process.exit(bad ? 1 : 0);
})();
