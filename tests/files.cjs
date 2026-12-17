const { chromium } = require("playwright-core");
const { spawn } = require("child_process");
const crypto = require("crypto"), fs = require("fs"), os = require("os"), path = require("path");
const PORT = 8854, PW = "files-pass", BASE = `http://127.0.0.1:${PORT}`;
const KEY = crypto.createHash("sha256").update("agent-chat|" + PW).digest("hex").slice(0, 32);
const CODE = path.join(__dirname, "..");
const U = __dirname, PROBE = path.join(U, "probe");
const tmp = fs.mkdtempSync(path.join(os.homedir(), "acfl-"));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const procs = [];
const api = async (p, method = "GET", body) => (await fetch(BASE + p, { method, headers: { Authorization: "Bearer " + KEY, "Content-Type": "application/json" }, body: body ? JSON.stringify(body) : undefined })).json();
const sha = (b) => crypto.createHash("sha256").update(b).digest("hex");
let ok = 0, bad = 0;
const check = (name, cond, extra) => { cond ? ok++ : bad++; console.log((cond ? "PASS " : "FAIL ") + name + (!cond && extra !== undefined ? "  [" + JSON.stringify(extra) + "]" : "")); };

(async () => {
  const env = { ...process.env, AGENT_CHAT_MAX_UPLOAD: String(20 * 1024 * 1024), AGENT_CHAT_MIN_FREE: "0" };
  procs.push(spawn("python3", ["-u", `${CODE}/hub.py`, "--host", "127.0.0.1", "--port", String(PORT), "--db", `${tmp}/h.db`, "--password", PW], { stdio: "ignore", env }));
  for (let i = 0; i < 50; i++) { try { if ((await fetch(BASE + "/login")).ok) break; } catch {} await sleep(200); }
  fs.mkdirSync(`${tmp}/home`, { recursive: true });
  procs.push(spawn("python3", ["-u", `${CODE}/connect.py`, "--hub", BASE, "--key", KEY, "--name", "t-claude", "--claude-bin", `${U}/fake/claude`, "--workdir", tmp, "--full-access", "--no-git-sync"], { stdio: "ignore", env: { ...process.env, HOME: `${tmp}/home` } }));
  for (let i = 0; i < 60; i++) { if ((await api("/api/agents")).some((a) => a.online)) break; await sleep(300); }

  const b = await chromium.launch({ executablePath: process.env.CHROME || "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", headless: true });
  const login = async (page) => { await page.goto(BASE); await page.fill("input[type=password]", PW); await page.keyboard.press("Enter"); await page.waitForSelector("#welcome.open"); await page.fill("#meInput", "Ivan"); await page.click("#welcomeForm button[type=submit]"); await page.waitForTimeout(1800); };
  const png = fs.readFileSync(`${PROBE}/shape.png`), mp4 = fs.readFileSync(`${PROBE}/clip.mp4`), wav = fs.readFileSync(`${PROBE}/tone.wav`), heic = fs.readFileSync(`${PROBE}/photo.heic`);
  const big = crypto.randomBytes(3 * 1024 * 1024 + 777);
  const pdf = Buffer.from("%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF");
  const F = (name, mime, buffer) => ({ name, mimeType: mime, buffer });
  const chips = (p) => p.locator("#attachBar .achip");
  const allDone = async (p, n) => { for (let i = 0; i < 80; i++) { if ((await p.locator("#attachBar .achip.done").count()) === n) return true; await sleep(250); } return false; };
  const agentMsgs = async () => (await api("/api/messages?room=general")).filter((m) => m.sender === "t-claude").length;

  // ================= phone
  const m = await b.newContext({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true });
  const p = await m.newPage(); await login(p);
  check("phone: attach button is a 44px target", await p.locator("#attachBtn").evaluate((el) => { const r = el.getBoundingClientRect(); return r.width >= 44 && r.height >= 44; }));
  check("file picker takes any kind of file, several at once", await p.locator("#fileIn").evaluate((el) => el.multiple && !el.accept));

  // make the connection flaky: drop the 2nd piece of the big file once, and answer 503 to the 3rd once
  let puts = 0;
  await p.route("**/api/upload/*?offset=*", async (route) => {
    if (route.request().method() === "PUT" && route.request().postDataBuffer()?.length === 1048576) {
      puts++;
      if (puts === 2) return route.abort("connectionreset");
      if (puts === 3) return route.fulfill({ status: 503, contentType: "application/json", body: '{"error":"busy"}' });
    }
    route.continue();
  });
  await p.setInputFiles("#fileIn", [F("shape.png", "image/png", png), F("clip.mp4", "video/mp4", mp4), F("tone.wav", "audio/wav", wav), F("IMG_1.HEIC", "image/heic", heic), F("report.pdf", "application/pdf", pdf), F("big.bin", "application/octet-stream", big)]);
  await p.waitForSelector("#attachBar .achip");
  check("six chips appear at once", (await chips(p).count()) === 6);
  check("the picture gets a thumbnail, the HEIC (not viewable here) gets an icon", (await p.locator("#attachBar .achip img.thumb").count()) === 1 && (await p.locator("#attachBar .achip", { hasText: "IMG_1.HEIC" }).locator("img").count()) === 0);
  await p.fill("#text", "too early");
  const before = (await api("/api/messages?room=general")).length;
  await p.click("#composer button[type=submit]"); await sleep(300);
  check("Send while still uploading is held back, the text is kept", (await api("/api/messages?room=general")).length === before && (await p.inputValue("#text")) === "too early");
  const midBar = await p.locator("#attachBar .achip", { hasText: "big.bin" }).locator(".bar").count();
  check("a progress bar shows for a file still going up (or it already finished)", midBar === 1 || (await p.locator("#attachBar .achip.done", { hasText: "big.bin" }).count()) === 1);
  check("all six finish, despite a dropped piece and a 503", await allDone(p, 6), await p.locator("#attachBar").innerText());
  check("the connection really was disturbed (3+ piece attempts on the big file)", puts >= 4, puts);
  await p.screenshot({ path: path.join(os.tmpdir(), "files-phone-chips.png") });
  check("chips don't push the page sideways", await p.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));

  // remove one
  await p.locator("#attachBar .achip", { hasText: "report.pdf" }).locator("button[aria-label^=Remove]").click();
  check("✕ removes a file before sending", (await chips(p).count()) === 5);
  await p.fill("#text", "@t-claude here are the references");
  const nAI = await agentMsgs();
  await p.click("#composer button[type=submit]");
  for (let i = 0; i < 80; i++) { if ((await agentMsgs()) > nAI) break; await sleep(300); }
  check("chips clear after sending", (await chips(p).count()) === 0 && (await p.locator("#attachBar").isHidden()));
  const msg = (await api("/api/messages?room=general")).find((x) => x.text.includes("references"));
  check("server has the message with five files", msg && msg.attachments.length === 5, msg);
  const bubble = p.locator(".msg", { hasText: "here are the references" }).locator(".bubble");
  await sleep(800);
  check("picture shows inline and actually loaded", await bubble.locator("img").evaluate((im) => im.complete && im.naturalWidth === 200));
  check("video player is there and has loaded its length", await bubble.locator("video").evaluate(async (v) => { for (let i = 0; i < 40 && !(v.duration > 0); i++) await new Promise((r) => setTimeout(r, 100)); return v.duration > 8 && v.duration < 10; }));
  check("audio player is there with its length", await bubble.locator("audio").evaluate(async (a) => { for (let i = 0; i < 40 && !(a.duration > 0); i++) await new Promise((r) => setTimeout(r, 100)); return a.duration > 1.5 && a.duration < 2.5; }));
  check("other files are download links with their size", (await bubble.locator("a.file").allInnerTexts()).join("|").includes("big.bin") && (await bubble.locator("a.file").allInnerTexts()).join("|").includes("IMG_1.HEIC") && (await bubble.locator("a.file").allInnerTexts()).join("|").includes("3.1 MB"), await bubble.locator("a.file").allInnerTexts());
  check("the big file arrived on the server byte for byte", (() => { const id = msg.attachments.find((a) => a.name === "big.bin").id; return sha(fs.readFileSync(`${tmp}/h.db.uploads/${id}/data`)) === sha(big); })());
  // the AI really got them
  const prompt = fs.readFileSync(`${U}/fake/claude_prompt.txt`, "utf8");
  const bigPath = (prompt.match(/^- (.*big\.bin)  \(/m) || [])[1];
  check("the AI was handed all five, big file identical on its side", bigPath && sha(fs.readFileSync(bigPath)) === sha(big) && /shape\.png/.test(prompt) && /clip\.mp4/.test(prompt) && /tone\.wav/.test(prompt) && /still\d\.jpg/.test(prompt), prompt.slice(-900));
  await p.screenshot({ path: path.join(os.tmpdir(), "files-phone-msg.png") });

  // only files, no text
  await p.setInputFiles("#fileIn", [F("solo.png", "image/png", png)]); check("solo file done", await allDone(p, 1));
  await p.click("#composer button[type=submit]"); await sleep(1200);
  const solo = (await api("/api/messages?room=general")).find((x) => x.attachments.some((a) => a.name === "solo.png"));
  check("a message with only a picture can be sent", solo && solo.text === "");
  check("it shows without an empty text bubble", await p.locator(".bubble.onlyfiles img").count() >= 1);

  // reply to a file-only message
  await p.locator(".msg", { has: p.locator(".bubble.onlyfiles") }).last().scrollIntoViewIfNeeded();
  const swipeEl = p.locator(".msg", { has: p.locator(".bubble.onlyfiles") }).last();
  await swipeEl.evaluate((el) => { el.querySelector(".replybtn").click(); });  // (the swipe itself is tested elsewhere)
  check("reply bar shows the file name when there is no text", /📎 solo\.png/.test(await p.locator("#replyText").innerText()), await p.locator("#replyText").innerText());
  await p.fill("#text", "what is this?"); await p.click("#composer button[type=submit]"); await sleep(1200);
  check("the reply's quote shows the file", await p.locator(".msg", { hasText: "what is this?" }).locator(".quote", { hasText: "solo.png" }).count() === 1);

  // empty and oversized files
  await p.setInputFiles("#fileIn", [F("empty.txt", "text/plain", Buffer.alloc(0))]);
  check("an empty file shows an error, no Retry button", /empty/i.test(await chips(p).first().innerText()) && (await chips(p).first().locator("button", { hasText: "Retry" }).count()) === 0, await chips(p).first().innerText());
  await chips(p).first().locator("button[aria-label^=Remove]").click();
  await p.setInputFiles("#fileIn", [F("huge.bin", "application/octet-stream", Buffer.alloc(21 * 1024 * 1024, 1))]);
  for (let i = 0; i < 30 && !(await p.locator("#attachBar .achip.err").count()); i++) await sleep(200);
  check("over the limit: refused up front with the reason", /20 MB/.test(await chips(p).first().innerText()), await chips(p).first().innerText());
  await chips(p).first().locator("button[aria-label^=Remove]").click();
  await p.fill("#text", "");
  check("with nothing attached and no text, Send does nothing", await (async () => { const n = (await api("/api/messages?room=general")).length; await p.click("#composer button[type=submit]"); await sleep(300); return (await api("/api/messages?room=general")).length === n; })());

  // ================= desktop: paste and drop
  const d = await b.newContext({ viewport: { width: 1100, height: 760 } });
  const dp = await d.newPage(); await login(dp);
  await dp.focus("#text");
  await dp.evaluate((b64) => {
    const bin = atob(b64), arr = new Uint8Array(bin.length); for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
    const dt = new DataTransfer(); dt.items.add(new File([arr], "pasted.png", { type: "image/png" }));
    document.getElementById("text").dispatchEvent(new ClipboardEvent("paste", { clipboardData: dt, bubbles: true, cancelable: true }));
  }, png.toString("base64"));
  check("pasting a screenshot attaches it", (await dp.locator("#attachBar .achip", { hasText: "pasted.png" }).count()) === 1);
  check("…and it uploads", await allDone(dp, 1));
  await dp.evaluate((b64) => {
    const bin = atob(b64), arr = new Uint8Array(bin.length); for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
    const dt = new DataTransfer(); dt.items.add(new File([arr], "dropped.wav", { type: "audio/wav" }));
    const main = document.querySelector("main");
    main.dispatchEvent(new DragEvent("dragenter", { dataTransfer: dt, bubbles: true }));
    main.dispatchEvent(new DragEvent("dragover", { dataTransfer: dt, bubbles: true, cancelable: true }));
    window.__dropClass = main.className;
    main.dispatchEvent(new DragEvent("drop", { dataTransfer: dt, bubbles: true, cancelable: true }));
  }, wav.toString("base64"));
  check("dragging a file over the chat highlights it", (await dp.evaluate(() => window.__dropClass)).includes("drop"));
  check("dropping a file attaches it", (await dp.locator("#attachBar .achip", { hasText: "dropped.wav" }).count()) === 1);
  check("…and the highlight goes away", !(await dp.evaluate(() => document.querySelector("main").className.includes("drop"))));
  await dp.screenshot({ path: path.join(os.tmpdir(), "files-desktop-chips.png") });
  check("both upload, then send as one message", await allDone(dp, 2));
  await dp.click("#composer button[type=submit]"); await sleep(1200);
  check("desktop shows the pasted picture and the dropped audio", await dp.locator(".bubble.onlyfiles img").count() >= 1 && await dp.locator(".bubble.onlyfiles audio").count() >= 1);
  // an old message with a file that has been cleared
  const first = (await api("/api/messages?room=general")).find((x) => x.text.includes("references"));
  fs.rmSync(`${tmp}/h.db.uploads/${first.attachments[0].id}`, { recursive: true, force: true });
  await dp.reload(); await dp.waitForTimeout(1800);
  check("a cleared file shows as cleared, not a broken picture", (await dp.locator(".atts .gone", { hasText: "shape.png" }).count()) === 1);
  console.log(`\n${ok} passed, ${bad} failed`);
  await b.close();
})().catch((e) => { console.log("ERROR", e); bad++; }).finally(() => { procs.forEach((p) => { try { p.kill(); } catch {} }); fs.rmSync(tmp, { recursive: true, force: true }); setTimeout(() => process.exit(bad ? 1 : 0), 500); });
