// files open inside the chat and are listed in the side panel; AIs can be paused; the mic only fills the message box
const path = require("path"), { chromium } = require(path.join(__dirname, "..", "node_modules", "playwright-core"));
const { spawn } = require("child_process"), SHOTS = process.env.SHOTS;
let ok = 0, bad = 0;
const check = (n, c, x) => { c ? ok++ : bad++; console.log((c ? "PASS " : "FAIL ") + n + (!c && x !== undefined ? "  [" + JSON.stringify(x) + "]" : "")); };
(async () => {
  const srv = spawn("python3", ["-B", "-c", `
import sys, tempfile, time, struct, zlib; sys.path.insert(0, ${JSON.stringify(path.join(__dirname, ".."))}); sys.dont_write_bytecode = True
import hub
h, s = hub.serve(8884, "127.0.0.1", db=tempfile.mkdtemp() + "/v.db")
h.save_agent("ivan-vps-agus", "", {"name": "ivan-vps-agus", "description": ""}, "connected"); h.online["ivan-vps-agus"] = {"queue": __import__("queue").Queue(), "seen": time.time() + 1e9}
def png(w, h_):
    raw = b"".join(b"\\x00" + b"".join(bytes((194, 87 + x * 120 // w, 47 + y * 150 // h_)) for x in range(w)) for y in range(h_))
    c = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    return b"\\x89PNG\\r\\n\\x1a\\n" + c(b"IHDR", struct.pack(">IIBBBBB", w, h_, 8, 2, 0, 0, 0)) + c(b"IDAT", zlib.compress(raw)) + c(b"IEND", b"")
def pdf():
    body = b"BT /F1 28 Tf 72 700 Td (Quarterly report) Tj ET"
    objs = [b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>", b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>",
            b"<</Length %d>>stream\\n" % len(body) + body + b"\\nendstream", b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"]
    out, at = b"%PDF-1.4\\n", []
    for i, o in enumerate(objs, 1): at.append(len(out)); out += b"%d 0 obj" % i + o + b"endobj\\n"
    x = len(out); out += b"xref\\n0 6\\n0000000000 65535 f \\n" + b"".join(b"%010d 00000 n \\n" % a for a in at)
    return out + b"trailer<</Size 6/Root 1 0 R>>\\nstartxref\\n%d\\n%%%%EOF" % x
def send(who, kind, text, *files):
    ids = []
    for name, data, t in files:
        u = h.upload_start(name, len(data), t, "general")["id"]; h.upload_chunk(u, 0, data); ids.append(u)
    h.add_message("general", who, kind, text) if not ids else h.post("general", who, kind, text, attach_ids=ids)
send("Ivan", "human", "Make me a chart and a report please")
send("ivan-vps-agus", "agent", "Here are the chart and the report.", ("sales-chart.png", png(480, 270), "image/png"), ("quarterly-report.pdf", pdf(), "application/pdf"))
send("ivan-vps-agus", "agent", "And the notes.", ("notes.html", b"<script>window.top.hacked = 1</script><b>plain text</b>", "text/html"), ("data.bin", b"\\x00\\x01", "application/octet-stream"))
s.serve_forever()`], { stdio: ["ignore", "ignore", "inherit"] });
  await new Promise((r) => setTimeout(r, 1500));
  const b = await chromium.launch({ executablePath: process.env.CHROME || "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" });
  const ctx = await b.newContext({ viewport: { width: 1200, height: 800 } });
  await ctx.addInitScript(() => {
    if (window !== top) return;  // not inside the PDF frame
    localStorage.setItem("agentchat-name", "Ivan");
    window.SpeechRecognition = window.webkitSpeechRecognition = class { start() { window.rec = this; } stop() { this.onend(); } };
  });
  const p = await ctx.newPage(); const errs = []; p.on("pageerror", (e) => errs.push(e.message));
  const shot = (n) => SHOTS && p.screenshot({ path: `${SHOTS}/${n}.png` });
  await p.goto("http://127.0.0.1:8884/"); await p.waitForTimeout(1500);
  const closeIntro = () => p.evaluate(() => document.querySelectorAll(".overlay.open").forEach((o) => o.classList.remove("open")));
  await closeIntro();
  const open = () => p.evaluate(() => document.getElementById("viewer").classList.contains("open"));
  // side panel
  check("the side panel counts the files", (await p.textContent("#filesCount")) === "(4)", await p.textContent("#filesCount"));
  await p.click("#filesBox summary");
  check("and lists them, newest first", (await p.locator("#filesList .name").allTextContents()).slice().sort().join() === "data.bin,notes.html,quarterly-report.pdf,sales-chart.png", await p.locator("#filesList .name").allTextContents());
  await shot("1-chat");
  // pictures
  await p.click(".atts img"); await p.waitForTimeout(400);
  check("a picture opens in the chat", (await open()) && (await p.evaluate(() => document.querySelector("#viewBody img")?.naturalWidth)) === 480);
  await shot("2-picture");
  await p.keyboard.press("Escape"); check("Escape closes it", !(await open()));
  // PDF
  await p.click('.atts a.file:has-text("quarterly-report.pdf")'); await p.waitForTimeout(1800);
  check("a PDF opens in the chat, not a new tab", (await open()) && ctx.pages().length === 1 && (await p.evaluate(() => document.querySelector("#viewBody iframe")?.src.startsWith("blob:"))));
  await shot("3-pdf");
  await p.click("#viewClose"); check("Close closes it and empties it", !(await open()) && (await p.evaluate(() => !document.getElementById("viewBody").childElementCount)));
  // text is shown, never run
  await p.click('#filesList a:has-text("notes.html")'); await p.waitForTimeout(500);
  check("an HTML file is shown as text and never runs", (await p.textContent("#viewBody pre")).includes("<script>") && !(await p.evaluate(() => window.hacked)));
  await p.mouse.click(5, 5); check("a click outside closes it", !(await open()));
  // anything else still downloads
  const dl = p.waitForEvent("download", { timeout: 5000 }).catch(() => null); await p.click('#filesList a:has-text("data.bin")');
  check("other files download", (await dl)?.suggestedFilename() === "data.bin" && !(await open()));
  // pause
  await p.click("#pauseAis"); await p.waitForTimeout(700);
  check("Pause AIs turns into Resume AIs", (await p.textContent("#pauseAis")) === "Resume AIs" && (await p.textContent("#feed")).includes("paused the AIs"));
  await shot("4-paused");
  const other = await ctx.newPage(); await other.goto("http://127.0.0.1:8884/"); await other.waitForTimeout(1200);
  check("everyone in the room sees it", (await other.textContent("#pauseAis")) === "Resume AIs"); await other.close();
  await p.click("#pauseAis"); await p.waitForTimeout(700); check("and back", (await p.textContent("#pauseAis")) === "Pause AIs");
  // dictation
  await p.fill("#text", "Hello"); const m = await p.locator("#micBtn").boundingBox();
  await p.mouse.move(m.x + 5, m.y + 5); await p.mouse.down();
  await p.evaluate(() => window.rec.onresult({ results: [[{ transcript: "make a chart" }]] }));
  await p.locator("#micBtn").dispatchEvent("contextmenu");
  check("holding it doesn't switch the language", (await p.evaluate(() => localStorage.getItem("agentchat-dict-lang"))) === null);
  await shot("7-mic-on"); const sent = await p.locator(".msg").count(); await p.mouse.up(); await shot("8-mic-off");
  check("dictation is added to the message box and not sent", (await p.inputValue("#text")) === "Hello make a chart" && (await p.locator(".msg").count()) === sent, await p.inputValue("#text"));
  const t = await p.locator("#text").boundingBox();
  check("the mic sits inside the message box", m.x > t.x && m.x + m.width <= t.x + t.width && m.y >= t.y && m.y + m.height <= t.y + t.height, { m, t });
  check("the mic lets go", await p.evaluate(() => !document.getElementById("micBtn").classList.contains("on")));
  // phone
  const ph = await b.newContext({ viewport: { width: 390, height: 800 }, hasTouch: true, isMobile: true }); await ph.addInitScript(() => localStorage.setItem("agentchat-name", "Ivan"));
  const q = await ph.newPage(); q.on("pageerror", (e) => errs.push(e.message)); await q.goto("http://127.0.0.1:8884/"); await q.waitForTimeout(1500);
  await q.evaluate(() => document.querySelectorAll(".overlay.open").forEach((o) => o.classList.remove("open")));
  check("nothing sticks out on a phone", await q.evaluate(() => document.documentElement.scrollWidth <= innerWidth), await q.evaluate(() => document.documentElement.scrollWidth));
  if (SHOTS) await q.screenshot({ path: `${SHOTS}/5-phone.png` });
  await q.tap(".atts img"); await q.waitForTimeout(400);
  check("pictures open on a phone too", await q.evaluate(() => document.getElementById("viewer").classList.contains("open")));
  if (SHOTS) await q.screenshot({ path: `${SHOTS}/6-phone-picture.png` });
  check("no page errors", !errs.length, errs);
  console.log(`\n${ok} passed, ${bad} failed`); await b.close(); srv.kill(); process.exit(bad ? 1 : 0);
})();
