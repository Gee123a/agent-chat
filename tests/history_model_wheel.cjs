// Up-arrow history, model labels and trackpad swipe-to-reply. Throwaway hub on 8862, temp HOME and DB.
const { chromium } = require("playwright-core");
const { spawn } = require("child_process");
const crypto = require("crypto"), fs = require("fs"), os = require("os"), path = require("path");
const PORT = 8862, PW = "hist-pass", BASE = `http://127.0.0.1:${PORT}`;
const KEY = crypto.createHash("sha256").update("agent-chat|" + PW).digest("hex").slice(0, 32);
const CODE = path.join(__dirname, ".."), U = __dirname;
const tmp = fs.mkdtempSync(path.join(os.homedir(), "achm-"));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const procs = [];
const api = async (p, method = "GET", body) => (await fetch(BASE + p, { method, headers: { Authorization: "Bearer " + KEY, "Content-Type": "application/json" }, body: body ? JSON.stringify(body) : undefined })).json();
let ok = 0, bad = 0, browser;
const check = (name, cond, extra) => { cond ? ok++ : bad++; console.log((cond ? "PASS " : "FAIL ") + name + (!cond && extra !== undefined ? "  [" + JSON.stringify(extra) + "]" : "")); };
const spawnPy = (args, env) => procs.push(spawn("python3", ["-B", "-u", ...args], { stdio: "ignore", env: env || process.env }));

(async () => {
  spawnPy([`${CODE}/hub.py`, "--host", "127.0.0.1", "--port", String(PORT), "--db", `${tmp}/h.db`, "--password", PW]);
  for (let i = 0; i < 50; i++) { try { if ((await fetch(BASE + "/login")).ok) break; } catch {} await sleep(200); }
  fs.mkdirSync(`${tmp}/home`);
  const env = { ...process.env, HOME: `${tmp}/home` };
  const conn = (name, code, ...extra) => spawnPy([code, "--hub", BASE, "--key", KEY, "--name", name, "--workdir", tmp, "--full-access", "--no-git-sync", ...extra], env);
  conn("t-claude", `${CODE}/connect.py`, "--claude-bin", `${U}/fake_model/claude`);
  conn("t-agy", `${CODE}/connect.py`, "--backend", "agy", "--agy-bin", `${U}/fake_model/agy`);
  for (let i = 0; i < 60; i++) { if ((await api("/api/agents")).filter((a) => a.online).length === 2) break; await sleep(300); }

  browser = await chromium.launch({ executablePath: process.env.CHROME || "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", headless: true });
  const open = async (opts) => {
    const ctx = await browser.newContext({ viewport: { width: 1200, height: 700 }, ...opts });
    const p = await ctx.newPage(); p.errors = []; p.on("pageerror", (e) => p.errors.push(e.message));
    await p.goto(BASE); await p.fill("input[type=password]", PW); await p.keyboard.press("Enter");
    await p.waitForSelector("#welcome.open"); await p.fill("#meInput", "Ivan"); await p.click("#welcomeForm button[type=submit]"); await p.waitForTimeout(1500);
    return p;
  };
  const p = await open();
  const box = p.locator("#text");
  const val = () => box.inputValue();
  const caret = () => box.evaluate((t) => t.selectionStart);
  const setCaret = (n) => box.evaluate((t, n) => t.setSelectionRange(n, n), n);
  const press = (k) => box.press(k);
  const send = async (s) => { await box.fill(s); await box.evaluate((t) => hideMention()); await press("Enter"); await p.waitForTimeout(250); };

  // ================= history
  await box.click(); await press("ArrowUp");
  check("history: nothing sent yet, ArrowUp does nothing", (await val()) === "");
  await send("one"); await send("two"); await send("three");
  await box.fill("my draft");
  const seen = [];
  for (let i = 0; i < 3; i++) { await press("ArrowUp"); seen.push(await val()); }
  check("history: ArrowUp x3 shows the last three, newest first", seen.join() === "three,two,one", seen);
  check("history: caret sits at the end", (await caret()) === 3);
  await press("ArrowUp");
  check("history: stays at the oldest", (await val()) === "one");
  await press("ArrowDown"); const d1 = await val(); await press("ArrowDown"); const d2 = await val(); await press("ArrowDown");
  check("history: ArrowDown goes forward and back to the draft", d1 === "two" && d2 === "three" && (await val()) === "my draft", [d1, d2, await val()]);
  await press("ArrowDown");
  check("history: ArrowDown on your own draft does nothing", (await val()) === "my draft");
  await press("ArrowUp"); await box.press("End"); await box.pressSequentially("!"); await press("ArrowUp"); const e1 = await val(); await press("ArrowDown");
  check("history: an edited recall becomes the draft", e1 === "three" && (await val()) === "three!", [e1, await val()]);

  for (const k of ["Shift+ArrowUp", "Alt+ArrowUp", "Control+ArrowUp", "Meta+ArrowUp"]) {
    await box.fill("keep"); await press(k);
    check(`history: ${k} is left alone`, (await val()) === "keep", await val());
  }
  await box.fill("keep");
  await box.evaluate((t) => t.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowUp", isComposing: true, bubbles: true, cancelable: true })));
  check("history: ignored while composing (IME)", (await val()) === "keep");

  // multi-line and wrapped drafts keep normal caret movement
  await box.fill("line one\nline two"); await press("ArrowUp");
  check("history: ArrowUp on line 2 only moves the caret", (await val()) === "line one\nline two" && (await caret()) <= 8, [await val(), await caret()]);
  await press("ArrowUp");
  check("history: ArrowUp on line 1 recalls", (await val()) === "three", await val());
  await press("ArrowDown");
  check("history: the multi-line draft comes back", (await val()) === "line one\nline two");
  const long = "wrapped words ".repeat(30).trim();
  await box.fill(long); await press("ArrowUp");
  check("history: ArrowUp on a wrapped second line only moves the caret", (await val()) === long && (await caret()) < long.length, [await caret(), long.length]);
  await send("first row\nsecond row"); await box.fill("");
  await press("ArrowUp");
  check("history: a multi-line message is recalled whole", (await val()) === "first row\nsecond row");
  await press("ArrowUp");
  check("history: inside it, ArrowUp moves the caret first", (await val()) === "first row\nsecond row" && (await caret()) <= 9);
  await press("ArrowDown");
  check("history: ArrowDown from its first line moves the caret", (await val()) === "first row\nsecond row" && (await caret()) > 9);
  await press("ArrowUp"); await press("ArrowUp");
  check("history: then ArrowUp goes further back", (await val()) === "three", await val());

  // mention popup keeps its arrows
  await box.fill(""); await box.pressSequentially("@t-");
  await p.waitForSelector("#mention:not([hidden])");
  const act = () => p.evaluate(() => mActive);
  const a0 = await act(); await press("ArrowDown"); const a1 = await act(); await press("ArrowUp"); const a2 = await act();
  check("mention popup: arrows still move the selection, not history", a1 !== a0 && a2 === a0 && (await val()) === "@t-", [a0, a1, a2, await val()]);
  await press("Escape");
  check("mention popup: Escape closes it", await p.locator("#mention").isHidden());

  // Escape still cancels a reply
  await box.fill(""); await press("ArrowUp");
  await p.evaluate(() => setReply([...msgData.values()][0]));
  await press("Escape");
  check("Escape still cancels a reply", await p.locator("#replyBar").isHidden());

  // persists, dedupes, caps
  await box.fill(""); await send("same"); await send("same");
  await p.reload(); await p.waitForTimeout(1500);
  await box.fill(""); await press("ArrowUp"); const r1 = await val(); await press("ArrowUp"); const r2 = await val();
  check("history: survives a reload", r1 === "same", r1);
  check("history: consecutive duplicates stored once", r2 === "first row\nsecond row", r2);
  const cap = await p.evaluate(() => { for (let i = 0; i < 110; i++) remember("m" + i); const h = JSON.parse(localStorage.getItem("history")); return [h.length, h[0], h[99]]; });
  check("history: capped at 100", cap[0] === 100 && cap[1] === "m10" && cap[2] === "m109", cap);

  // ================= model labels
  const names = ["t-claude", "t-agy"];
  for (const n of names) await send(`@${n} hi`);
  for (let i = 0; i < 60; i++) { if ((await p.locator(".msg .tag").count()) >= 2) break; await sleep(300); }
  const labels = () => p.evaluate((ns) => ns.map((n) => { const m = [...document.querySelectorAll(".msg")].find((e) => e.querySelector(".meta b").textContent === n && e.querySelector(".tag")); return m ? [m.querySelector(".tag").textContent, m.querySelector(".model")?.textContent ?? null] : "missing"; }), names);
  const want = JSON.stringify([["AI", "Sonnet 5.5"], ["AI", "Gemini 4 Hydrogen"]]);
  check("model: live labels (one per connector)", JSON.stringify(await labels()) === want, await labels());
  await p.reload(); await p.waitForTimeout(1500);
  check("model: same labels after the room reloads", JSON.stringify(await labels()) === want, await labels());
  check("model: people have no label", (await p.locator(".msg.mine .model").count()) === 0);
  const pretty = await p.evaluate(() => ["claude-sonnet-5-5", "claude-opus-5-5", "claude-haiku-5-5", "claude-fable-5-2", "claude-sonnet-4-5-20250929", "claude-opus-5-5[1m]", "claude-3-5-sonnet-20241022", "claude-sonnet-5-5-high", "gemini-4-neon-xhigh", "Gemini 4 Hydrogen", "gpt-6.2-sol", "opus"].map(prettyModel));
  check("model: prettyModel names", JSON.stringify(pretty) === JSON.stringify(["Sonnet 5.5", "Opus 5.5", "Haiku 5.5", "Fable 5.2", "Sonnet 4.5", "Opus 5.5", "Sonnet 3.5", "Sonnet 5.5", "Gemini 4 Neon", "Gemini 4 Hydrogen", "gpt-6.2-sol", "opus"]), pretty);
  const head = p.locator(".msg", { has: p.locator(".model") }).first().locator(".meta");
  await head.screenshot({ path: `${os.tmpdir()}/model-header.png` });

  // ================= trackpad swipe
  await p.evaluate(() => { window.replies = 0; const real = setReply; window.setReply = (m) => { if (m) window.replies++; real(m); }; });
  for (let i = 0; i < 12; i++) await api("/api/messages", "POST", { room: "general", sender: "Wesley", kind: "human", text: "filler " + i, cid: "f" + i });
  await api("/api/messages", "POST", { room: "general", sender: "Wesley", kind: "human", text: "swipe me", cid: "w1" });
  await api("/api/messages", "POST", { room: "general", sender: "Wesley", kind: "human", text: "```\n" + "x".repeat(600) + "\n```", cid: "w2" });
  await p.waitForTimeout(1500);
  const target = p.locator(".msg", { hasText: "swipe me" });
  const count = () => p.evaluate(() => window.replies);
  const state = () => target.evaluate((el) => ({ tx: new DOMMatrix(getComputedStyle(el).transform).m41, op: +getComputedStyle(el.querySelector(".swipeicon")).opacity, bar: !document.getElementById("replyBar").hidden }));
  const over = async (loc) => { const b = await loc.locator(".bubble").boundingBox(); await p.mouse.move(b.x + 20, b.y + b.height / 2); };
  const wheel = async (x, y = 0, wait = 30) => { await p.mouse.wheel(x, y); await sleep(wait); };
  const clear = async () => { await p.evaluate(() => { setReply(null); window.replies = 0; document.getElementById("text").value = ""; }); await sleep(400); };
  const fresh = async () => { await clear(); await target.scrollIntoViewIfNeeded(); await over(target); };

  await fresh(); await wheel(-20); await wheel(-20, 0, 60);
  let s = await state();
  check("swipe: the message follows the fingers, arrow partly shown", s.tx > 30 && s.tx < 50 && s.op > 0.4 && s.op < 0.9, s);
  await sleep(500); s = await state();
  check("swipe: a short one springs back with no reply", s.tx === 0 && s.op === 0 && !s.bar && (await count()) === 0, s);

  await fresh(); await wheel(-90, 0, 60);
  check("swipe: past the threshold replies once", (await count()) === 1 && (await state()).bar, await count());
  for (let i = 0; i < 8; i++) await wheel(-30);
  s = await state();
  check("swipe: the momentum tail neither replies again nor moves it", (await count()) === 1 && Math.abs(s.tx) < 1, [await count(), s]);
  await sleep(400); await over(target); await wheel(-90, 0, 300);
  check("swipe: a new gesture works after 150 ms of quiet", (await count()) === 2, await count());

  await fresh(); await wheel(90, 0, 60); await wheel(90, 0, 60); s = await state();
  check("swipe: the other direction does nothing", s.tx === 0 && !s.bar && (await count()) === 0, s);

  await fresh();
  const top = () => p.evaluate(() => document.getElementById("feed").scrollTop);
  const t0 = await top(); await wheel(0, -200, 300); const t1 = await top();
  check("swipe: vertical scrolling still scrolls and never replies", t1 < t0 && (await count()) === 0, [t0, t1]);
  await fresh(); await wheel(-10, -40); await wheel(-90, -5, 300);
  check("swipe: a scroll that drifts sideways stays a scroll", (await count()) === 0);

  const prevented = (sel, x, y) => p.evaluate(([sel, x, y]) => { const el = [...document.querySelectorAll(".msg")].find((m) => m.textContent.includes("swipe me")); const ev = new WheelEvent("wheel", { deltaX: x, deltaY: y, bubbles: true, cancelable: true }); (sel ? document.querySelector(sel) : el).dispatchEvent(ev); return ev.defaultPrevented; }, [sel, x, y]);
  await fresh();
  check("swipe: horizontal wheel on a message is prevented (no browser back)", (await prevented("", -10, 0)) && (await prevented("", 10, 0)));
  await sleep(300);
  check("swipe: vertical wheel is not prevented", !(await prevented("", 0, -10)));
  check("swipe: #feed contains horizontal overscroll", (await p.evaluate(() => getComputedStyle(document.getElementById("feed")).overscrollBehaviorX)) === "contain");

  await clear(); const pre = p.locator(".msg pre").last(); await pre.scrollIntoViewIfNeeded();
  const pb = await pre.boundingBox(); await p.mouse.move(pb.x + 40, pb.y + pb.height / 2);
  await wheel(90, 0, 200); await wheel(-60, 0, 300);
  const wide = await pre.evaluate((e) => e.scrollWidth > e.clientWidth);
  check("swipe: ignored over a sideways-scrolling code block", wide && (await count()) === 0, [wide, await count()]);

  await clear();
  await p.evaluate(() => renderPending({ cid: "pend1", sender: "Ivan", text: "still sending", room: "general" }));
  const pend = p.locator(".msg.pending"); await pend.scrollIntoViewIfNeeded(); await over(pend); await wheel(-90, 0, 300);
  check("swipe: a pending message cannot be replied to", (await count()) === 0);
  check("no page errors", p.errors.length === 0, p.errors);

  const q = await open({ reducedMotion: "reduce" });
  const tr = await q.evaluate(() => { const el = document.querySelector(".msg[data-id]"); el.classList.add("settle"); return getComputedStyle(el).transitionDuration; });
  check("reduced motion: no spring-back animation (same as touch)", parseFloat(tr) < 0.001, tr);
  const qm = q.locator(".msg", { hasText: "swipe me" }); await qm.scrollIntoViewIfNeeded();
  const bb = await qm.locator(".bubble").boundingBox(); await q.mouse.move(bb.x + 20, bb.y + bb.height / 2); await q.mouse.wheel(-90, 0); await sleep(300);
  check("reduced motion: swipe still replies", await q.locator("#replyBar").isVisible());
})().catch((e) => { bad++; console.log("FAIL crashed: " + e.stack); }).finally(async () => {
  if (browser) await browser.close();
  procs.forEach((c) => c.kill());
  await sleep(500);
  fs.rmSync(tmp, { recursive: true, force: true });
  console.log(`\n${ok} passed, ${bad} failed`);
  process.exit(bad ? 1 : 0);
});
