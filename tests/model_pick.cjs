// a model can be picked for an AI from the side panel, and it is saved on the server
const path = require("path"), { chromium } = require(path.join(__dirname, "..", "node_modules", "playwright-core"));
const { spawn } = require("child_process");
let ok = 0, bad = 0;
const check = (n, c, x) => { c ? ok++ : bad++; console.log((c ? "PASS " : "FAIL ") + n + (!c && x ? "  [" + x + "]" : "")); };
(async () => {
  const srv = spawn("python3", ["-B", "-c", `
import sys, tempfile; sys.path.insert(0, ${JSON.stringify(path.join(__dirname, ".."))}); sys.dont_write_bytecode = True
import hub
h, s = hub.serve(8883, "127.0.0.1", db=tempfile.mkdtemp() + "/s.db")
for n, b in (("cc-ai", "claude-code"), ("agy-ai", "agy"), ("app-ai", "desktop")):
    h.save_agent(n, "", {"name": n, "description": "", "backend": b, "model": "default", "models": ["gemini-x-high", "claude-opus-5-5-high"] if b == "agy" else []}, "connected")
s.serve_forever()`], { stdio: ["ignore", "ignore", "inherit"] });
  await new Promise((r) => setTimeout(r, 1500));
  const b = await chromium.launch({ executablePath: process.env.CHROME || "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" });
  const p = await b.newPage({ viewport: { width: 1200, height: 800 } }); const errs = []; p.on("pageerror", (e) => errs.push(e.message));
  await p.goto("http://127.0.0.1:8883/"); await p.waitForTimeout(1200);
  await p.evaluate(() => document.querySelectorAll(".overlay.open").forEach((o) => o.classList.remove("open")));
  const item = (n) => p.locator("#agents .item", { hasText: n });
  const saved = () => p.evaluate(async () => (await (await fetch("/api/agents")).json()).find((a) => a.name === "cc-ai").model);
  check("an AI with a known tool has a model line", (await item("cc-ai").locator(".mbtn").count()) === 1);
  check("the Claude app has none (it picks its own)", (await item("app-ai").locator(".mbtn").count()) === 0);
  check("it reads like a quiet text line", (await item("cc-ai").locator(".mbtn").innerText()).replace(/\s+/g, " ").trim() === "model · its own default ▾", await item("cc-ai").locator(".mbtn").innerText());
  await item("cc-ai").locator(".mbtn").click();
  const menu = p.locator(".mmenu"); const texts = await menu.locator(".mitem").allInnerTexts();
  check("clicking it opens a menu of its tool's models, with short names", (await menu.count()) === 1 && texts.some((t) => t.trim() === "Sonnet 5.5") && !texts.join("|").includes("fastest"), texts.join("|"));
  check("the menu offers its own default first and Other… last", texts[0].includes("Its own default") && texts[texts.length - 1].trim() === "Other…", texts.join("|"));
  await p.keyboard.press("Escape");
  check("Escape closes it", (await p.locator(".mmenu").count()) === 0);
  await item("cc-ai").locator(".mbtn").click(); await menu.locator(".mitem", { hasText: "Haiku 5.5" }).click(); await p.waitForTimeout(800);
  check("picking one saves it on the server", (await saved()) === "claude-haiku-5-5", await saved());
  check("the line shows it and the menu closed", (await item("cc-ai").locator(".mbtn").innerText()).includes("Haiku 5.5") && (await p.locator(".mmenu").count()) === 0);
  await item("cc-ai").locator(".mbtn").click();
  check("the current model has the check mark", (await menu.locator(".mitem.on").innerText()).includes("Haiku 5.5") && (await menu.locator(".mitem.on .ck").count()) === 1);
  await p.mouse.click(700, 500);
  check("clicking elsewhere closes it", (await p.locator(".mmenu").count()) === 0);
  await item("cc-ai").locator(".mbtn").click(); await menu.locator(".mitem", { hasText: "Its own default" }).click(); await p.waitForTimeout(800);
  check("Its own default clears the pick", (await saved()) === "", await saved());
  await item("agy-ai").locator(".mbtn").click();
  const agyTexts = (await menu.locator(".mitem").allInnerTexts()).join("|");
  check("an AI that lists its own models shows exactly those", agyTexts.includes("gemini-x-high") && agyTexts.includes("claude-opus-5-5-high") && !agyTexts.includes("Neon"), agyTexts);
  const box = await menu.boundingBox(), anchor = await item("agy-ai").locator(".mbtn").boundingBox();
  check("the menu sits right under the line", Math.abs(box.x - anchor.x) < 14 && box.y >= anchor.y + anchor.height - 2, JSON.stringify([box, anchor]));
  await p.keyboard.press("Escape");
  // the connect window
  const opts = () => p.locator("#modelPick option").evaluateAll((os) => os.map((o) => o.textContent + "=" + o.value));
  await p.click("#openConnect"); await p.locator("#advSummary").click(); const cl = (await opts()).join("|");
  check("connect: Claude starts with the newest ones, then fixed versions", /^My own default=\|Newest Opus \(most capable\)=opus\|Newest Sonnet \(balanced\)=sonnet\|/.test(cl) && cl.includes("Opus 5.6=claude-opus-5-6") && cl.includes("Sonnet 5.6=claude-sonnet-5-6"), cl);
  await p.selectOption("#modelPick", "opus");
  check("connect: picking one puts it in the command", (await p.locator("#codeCmd").textContent()).includes(" --model opus") && (await p.locator("#modelHint").innerText()).includes("claude update"));
  await p.locator('[data-ai="agy"]').click(); const ag = (await opts()).join("|");
  check("connect: Antigravity shows what a connected AI's tool lists", ag === "My own default=|Gemini X (High)=gemini-x-high|Opus 5.5 (High)=claude-opus-5-5-high|Other…=__custom", ag);
  check("connect: without such an AI there is a list with Helium", await p.evaluate(() => { const keep = agents; agents = []; const l = modelsFor("agy"); agents = keep; return l.some((m) => m[0] === "gemini-helium-high") && l.some((m) => m[0] === "gemini-4-neon-high"); }));
  check("no page errors", !errs.length, errs);
  console.log(`\n${ok} passed, ${bad} failed`); await b.close(); srv.kill(); process.exit(bad ? 1 : 0);
})();
