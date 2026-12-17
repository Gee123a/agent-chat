const { chromium } = require("playwright-core");
const { spawn } = require("child_process");
const crypto = require("crypto"), fs = require("fs"), os = require("os"), path = require("path");
const PORT = 8842, PW = "reply-pass", BASE = `http://127.0.0.1:${PORT}`;
const KEY = crypto.createHash("sha256").update("agent-chat|" + PW).digest("hex").slice(0, 32);
const CODE = path.join(__dirname, "..");
const U = __dirname;
const tmp = fs.mkdtempSync(path.join(os.homedir(), "acrp-"));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const procs = [];
const api = async (p, method = "GET", body) => (await fetch(BASE + p, { method, headers: { Authorization: "Bearer " + KEY, "Content-Type": "application/json" }, body: body ? JSON.stringify(body) : undefined })).json();
let ok = 0, bad = 0;
const check = (name, cond, extra) => { cond ? ok++ : bad++; console.log((cond ? "PASS " : "FAIL ") + name + (!cond && extra !== undefined ? "  [" + JSON.stringify(extra) + "]" : "")); };

(async () => {
  procs.push(spawn("python3", ["-u", `${CODE}/hub.py`, "--host", "127.0.0.1", "--port", String(PORT), "--db", `${tmp}/h.db`, "--password", PW], { stdio: "ignore" }));
  for (let i = 0; i < 50; i++) { try { if ((await fetch(BASE + "/login")).ok) break; } catch {} await sleep(200); }
  fs.mkdirSync(`${tmp}/home`, { recursive: true });
  procs.push(spawn("python3", ["-u", `${CODE}/connect.py`, "--hub", BASE, "--key", KEY, "--name", "t-claude", "--claude-bin", `${U}/fake/claude`, "--workdir", tmp, "--full-access", "--no-git-sync"], { stdio: "ignore", env: { ...process.env, HOME: `${tmp}/home` } }));
  procs.push(spawn("python3", ["-u", `${CODE}/connect.py`, "--hub", BASE, "--key", KEY, "--name", "t-agy", "--backend", "agy", "--agy-bin", `${U}/fake/agy`, "--workdir", tmp, "--full-access", "--no-git-sync"], { stdio: "ignore", env: { ...process.env, HOME: `${tmp}/home` } }));
  for (let i = 0; i < 60; i++) { if ((await api("/api/agents")).filter((a) => a.online).length === 2) break; await sleep(300); }
  const say = (sender, text, cid) => api("/api/messages", "POST", { room: "general", sender, kind: "human", text, cid });
  await say("Wesley", "Morning! Can you start on the calculator? " + "It should handle addition, subtraction and a long list of other things. ".repeat(2), "s1");
  await say("Ivan hp", "I will review it later today", "s2");
  await say("Ivan", "@t-claude hello", "s3"); await say("Ivan", "@t-agy hello", "s4");
  for (let i = 0; i < 40; i++) { const all = await api("/api/messages?room=general"); if (["t-claude", "t-agy"].every((n) => all.some((m) => m.sender === n))) break; await sleep(300); }

  const b = await chromium.launch({ executablePath: process.env.CHROME || "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", headless: true });
  const login = async (page) => { await page.goto(BASE); await page.fill("input[type=password]", PW); await page.keyboard.press("Enter"); await page.waitForSelector("#welcome.open"); await page.fill("#meInput", "Ivan"); await page.click("#welcomeForm button[type=submit]"); await page.waitForTimeout(2000); };
  const msgBy = (page, who) => page.locator(".msg", { has: page.locator(`.meta b:text-is("${who}")`) }).first();
  const reply = (page) => page.evaluate(() => ({ bar: !document.getElementById("replyBar").hidden, who: document.getElementById("replyWho").textContent, text: document.getElementById("text").value }));

  // ================= phone
  const m = await b.newContext({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true });
  const p = await m.newPage(); await login(p);
  const cdp = await m.newCDPSession(p);
  const touch = async (type, x, y) => cdp.send("Input.dispatchTouchEvent", { type, touchPoints: type === "touchEnd" ? [] : [{ x, y }] });
  const center = async (loc) => { await loc.scrollIntoViewIfNeeded(); const r = await loc.locator(".bubble").boundingBox(); return { x: r.x + 30, y: r.y + r.height / 2 }; };
  const swipe = async (loc, dx, dy = 0, hold = false) => {
    const { x, y } = await center(loc);
    await touch("touchStart", x, y);
    for (let i = 1; i <= 8; i++) { await touch("touchMove", x + (dx * i) / 8, y + (dy * i) / 8); await sleep(16); }
    if (hold) return { x, y };
    await touch("touchEnd"); await sleep(300);
  };

  check("phone: the hover Reply button is hidden (swipe is the way)", !(await msgBy(p, "Wesley").locator(".replybtn").isVisible()));

  // mid swipe: the message follows the finger and the arrow fades in
  let w = msgBy(p, "Wesley");
  await swipe(w, 40, 0, true);
  const mid = await w.evaluate((el) => ({ tx: new DOMMatrix(getComputedStyle(el).transform).m41, op: +getComputedStyle(el.querySelector(".swipeicon")).opacity }));
  check("mid-swipe: message moved with the finger (~40px)", mid.tx > 30 && mid.tx < 50, mid);
  check("mid-swipe: arrow is partly visible", mid.op > 0.4 && mid.op < 0.9, mid);
  check("mid-swipe: no sideways page scroll", (await p.evaluate(() => document.getElementById("feed").scrollLeft + document.scrollingElement.scrollLeft)) === 0);
  await touch("touchEnd"); await sleep(350);
  check("let go too early: no reply started", !(await reply(p)).bar);
  check("let go too early: message sprang back", (await w.evaluate((el) => new DOMMatrix(getComputedStyle(el).transform).m41)) === 0);

  // a scroll is not a swipe
  await swipe(w, 8, -120);
  check("vertical drag does not start a reply", !(await reply(p)).bar);

  // a real swipe on a person
  await swipe(w, 110);
  let r = await reply(p);
  check("swipe on Wesley: reply bar shows", r.bar && r.who === "Wesley", r);
  check("swipe on Wesley: @Wesley added to the box", r.text === "@Wesley ", r);
  check("the keyboard target is the message box", await p.evaluate(() => document.activeElement.id === "text"));
  check("cancel button is a 44px target", await p.locator("#replyX").evaluate((el) => { const b = el.getBoundingClientRect(); return b.width >= 44 && b.height >= 44; }));
  check("reply bar and its ✕ stay inside the screen", await p.evaluate(() => { const bar = document.getElementById("replyBar").getBoundingClientRect(), x = document.getElementById("replyX").getBoundingClientRect(); return bar.right <= innerWidth + 0.5 && x.right <= innerWidth + 0.5 && x.left >= 0; }));
  await p.screenshot({ path: path.join(os.tmpdir(), "reply-phone.png") });

  // send it
  await p.fill("#text", "@Wesley sounds good, starting now");
  await p.click("#composer button[type=submit]"); await sleep(1200);
  const sent = (await api("/api/messages?room=general")).find((x) => x.text.includes("sounds good"));
  check("server stored it as a reply to Wesley's message", sent && sent.quote && sent.quote.sender === "Wesley", sent);
  check("the sent message shows the quote", await p.locator(".msg", { hasText: "sounds good" }).locator(".quote", { hasText: "Wesley" }).count() === 1);
  check("reply bar closed after sending", !(await reply(p)).bar);

  // swipe on a person whose name has a space
  await swipe(msgBy(p, "Ivan hp"), 110);
  r = await reply(p);
  check("name with a space: mentions the first word", r.bar && r.text === "@Ivan ", r);
  await p.click("#replyX"); await sleep(100);
  r = await reply(p);
  check("cancel removes the reply bar and the auto-mention", !r.bar && r.text === "", r);

  // swipe on an AI wakes that AI
  const before = (await api("/api/messages?room=general")).filter((x) => x.sender === "t-claude").length;
  await swipe(msgBy(p, "t-claude"), 110);
  r = await reply(p);
  check("swipe on an AI: @its-name added", r.bar && r.text === "@t-claude ", r);
  await p.fill("#text", "@t-claude and now the tests please");
  await p.click("#composer button[type=submit]");
  for (let i = 0; i < 40; i++) { if ((await api("/api/messages?room=general")).filter((x) => x.sender === "t-claude").length > before) break; await sleep(300); }
  check("replying to an AI got an answer from it", (await api("/api/messages?room=general")).filter((x) => x.sender === "t-claude").length > before);
  const qd = fs.readFileSync(`${U}/fake/claude_prompt.txt`, "utf8");
  check("and that AI was told what it was a reply to", /reply to t-claude, who wrote: "claude done"/.test(qd), qd.slice(-300));

  // swipe on my own message: reply bar, but no self-mention
  await swipe(msgBy(p, "Ivan"), 110);
  r = await reply(p);
  check("own message: reply works, no self-mention", r.bar && r.text === "", r);
  await p.click("#replyX");

  // tapping a quote jumps back and highlights
  await p.locator(".msg", { hasText: "sounds good" }).locator(".quote").scrollIntoViewIfNeeded();
  await p.locator(".msg", { hasText: "sounds good" }).locator(".quote").click(); await sleep(150);
  check("tapping a quote highlights the original", await msgBy(p, "Wesley").evaluate((el) => el.classList.contains("flash")));

  // normal scrolling still works
  const top0 = await p.evaluate(() => document.getElementById("feed").scrollTop);
  await touch("touchStart", 200, 300); for (let i = 1; i <= 8; i++) { await touch("touchMove", 200, 300 + i * 25); await sleep(16); } await touch("touchEnd"); await sleep(400);
  check("the feed still scrolls with a finger", (await p.evaluate(() => document.getElementById("feed").scrollTop)) !== top0 || top0 === 0);

  // usage on the phone
  check("phone: Usage button is a 44px target", await p.locator("#openUsage").evaluate((el) => { const b = el.getBoundingClientRect(); return b.width >= 44 && b.height >= 44; }));
  await p.tap("#openUsage"); await p.waitForTimeout(150);
  check("phone: Usage opens", (await p.locator("#usageOverlay.open").count()) === 1);
  await p.waitForSelector("#usageBody .ucard", { timeout: 5000 });
  check("usage cards fit the phone width", await p.evaluate(() => [...document.querySelectorAll("#usageBody .ucard")].every((c) => c.scrollWidth <= c.clientWidth + 1)));
  await p.screenshot({ path: path.join(os.tmpdir(), "usage-phone.png") });

  // ================= desktop
  const d = await b.newContext({ viewport: { width: 1100, height: 760 } });
  const dp = await d.newPage(); await login(dp);
  const dw = msgBy(dp, "Wesley");
  check("desktop: Reply button hidden until hover", (await dw.locator(".replybtn").evaluate((el) => +getComputedStyle(el).opacity)) === 0);
  await dw.hover();
  check("desktop: Reply button shows on hover", (await dw.locator(".replybtn").evaluate((el) => +getComputedStyle(el).opacity)) === 1);
  await dw.locator(".replybtn").click();
  r = await reply(dp);
  check("desktop: Reply click sets the reply and @Wesley", r.bar && r.who === "Wesley" && r.text === "@Wesley ", r);
  await dp.keyboard.press("Escape");
  r = await reply(dp);
  check("desktop: Esc cancels the reply and the auto-mention", !r.bar && r.text === "", r);
  await dw.hover(); await dw.locator(".replybtn").focus(); await dp.keyboard.press("Enter");
  check("desktop: Reply button works from the keyboard", (await reply(dp)).bar);
  await dp.fill("#text", "typed before cancelling"); await dp.click("#replyX");
  r = await reply(dp);
  check("cancel keeps what you had typed", !r.bar && r.text === "typed before cancelling", r);
  await dp.fill("#text", "");

  // usage dialog
  await sleep(4500);  // agy's limits are fetched a few seconds after its answer
  await dp.click("#openUsage"); await dp.waitForSelector("#usageBody .ucard");
  const cards = await dp.locator("#usageBody .ucard").evaluateAll((els) => els.map((e) => e.innerText));
  const tc = cards.find((c) => c.startsWith("t-claude")) || "", ta = cards.find((c) => c.startsWith("t-agy")) || "";
  check("usage: Claude card lists the tool and model/online", /Claude Code/.test(tc) && /online/.test(tc), tc.slice(0, 200));
  check("usage: Claude card shows 5-hour 12% and weekly 60%", /5-hour limit: 12% used/.test(tc) && /Weekly limit: 60% used/.test(tc), tc);
  check("usage: Claude card shows an API-price cost", /\$0\.0[0-9]/.test(tc), tc);
  check("usage: two runs added up and formatted (161.9k in, 28 out)", /161\.9k/.test(tc) && /\b28\b/.test(tc), tc);
  check("usage: agy card has tokens and no plan bars or cost", /Antigravity/.test(ta) && /23\.8k/.test(ta) && /Gemini Models · 5-hour limit: 25% used/.test(ta) && /Gemini Models · Weekly limit: 30% used/.test(ta) && /Claude and GPT models · 5-hour limit: 0% used/.test(ta) && !/\$/.test(ta), ta);
  check("usage: limits say when they were read", /Limits as of the last run/.test(ta) && /Limits as of the last run/.test(tc), ta);
  await dp.screenshot({ path: path.join(os.tmpdir(), "usage-desktop.png") });
  await dp.click("#usageOverlay .close");

  // connect dialog wording
  await dp.click("#openConnect"); await dp.waitForTimeout(250);
  const term = await dp.locator("#openTerm").innerText();
  check("connect: no 'in your project folder' step any more", !/in your project folder/i.test(term) && /Open Terminal/.test(term) && /don't need to go to a folder/.test(term), term);
  check("connect: folder choice kept as an optional fold-out", await dp.locator("#openTerm details summary").innerText() === "Want it in one specific folder instead? (optional)");
  check("connect: no repo, says so", /no project repo yet/.test(term), term);
  await dp.click('[data-os="win"]'); await dp.waitForTimeout(100);
  const winTerm = await dp.locator("#openTerm").innerText();
  check("connect: Windows says Open PowerShell, no folder needed", /Open PowerShell/.test(winTerm) && /don't need to go to a folder/.test(winTerm), winTerm);
  await dp.screenshot({ path: path.join(os.tmpdir(), "connect2.png") });
  await dp.click("#connect .close");
  await api("/api/repo", "POST", { room: "general", url: "https://github.com/acme/project" });
  await dp.waitForTimeout(800);
  await dp.click("#openConnect"); await dp.waitForTimeout(250);
  const term2 = await dp.locator("#openTerm").innerText();
  check("connect: with a room repo, says the AI finds or clones it", /finds it on your computer, or clones it/.test(term2), term2);

  console.log(`\n${ok} passed, ${bad} failed`);
  await b.close();
})().catch((e) => { console.log("ERROR", e); bad++; }).finally(() => { procs.forEach((p) => { try { p.kill(); } catch {} }); fs.rmSync(tmp, { recursive: true, force: true }); setTimeout(() => process.exit(bad ? 1 : 0), 500); });
