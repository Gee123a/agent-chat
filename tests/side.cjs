// the side panel can be resized, remembers its width, and AI names stay readable
const path = require("path"), { chromium } = require(path.join(__dirname, "..", "node_modules", "playwright-core"));
const { spawn } = require("child_process");
let ok = 0, bad = 0;
const check = (n, c, x) => { c ? ok++ : bad++; console.log((c ? "PASS " : "FAIL ") + n + (!c && x ? "  [" + x + "]" : "")); };
(async () => {
  const srv = spawn("python3", ["-B", "-c", `
import sys, tempfile, time; sys.path.insert(0, ${JSON.stringify(path.join(__dirname, ".."))}); sys.dont_write_bytecode = True
import hub
h, s = hub.serve(8882, "127.0.0.1", db=tempfile.mkdtemp() + "/s.db")
for n in ("ivan-mappy-claude-code", "niki-pro-claude-code"):
    h.save_agent(n, "", {"name": n, "description": "", "access": "full", "repo": "Gee123a/MBG-Project-Long-Name · main"}, "connected"); h.online[n] = {"queue": __import__("queue").Queue(), "seen": time.time() + 999}
h.set_team_repo("general", "https://github.com/Gee123a/MBG-Project-Long-Name")
s.serve_forever()`], { stdio: ["ignore", "ignore", "inherit"] });
  await new Promise((r) => setTimeout(r, 1500));
  const b = await chromium.launch({ executablePath: process.env.CHROME || "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" });
  const p = await b.newPage({ viewport: { width: 1200, height: 800 } }); const errs = []; p.on("pageerror", (e) => errs.push(e.message));
  await p.goto("http://127.0.0.1:8882/"); await p.waitForTimeout(1200);
  await p.evaluate(() => document.querySelectorAll(".overlay.open").forEach((o) => o.classList.remove("open")));
  const width = () => p.evaluate(() => Math.round(document.getElementById("sidebar").getBoundingClientRect().width));
  const fullNames = () => p.evaluate(() => [...document.querySelectorAll("#agents .item .label")].every((l) => l.scrollWidth <= l.clientWidth));
  check("starts at 270", (await width()) === 270, await width());
  check("full AI names are readable at 270", await fullNames());
  const g = await p.locator("#sideGrip").boundingBox();
  await p.mouse.move(g.x + 3, 300); await p.mouse.down(); await p.mouse.move(420, 300, { steps: 5 }); await p.mouse.up();
  check("dragging makes it wider", Math.abs((await width()) - 420) <= 2, await width());
  await p.mouse.move(420, 300); await p.mouse.down(); await p.mouse.move(5, 300, { steps: 5 }); await p.mouse.up();
  check("it stops at a minimum", (await width()) === 220, await width());
  await p.mouse.move(220, 300); await p.mouse.down(); await p.mouse.move(1100, 300, { steps: 5 }); await p.mouse.up();
  check("and a maximum", (await width()) === 560, await width());
  await p.reload(); await p.waitForTimeout(800);
  await p.evaluate(() => document.querySelectorAll(".overlay.open").forEach((o) => o.classList.remove("open")));
  check("the width is remembered", (await width()) === 560, await width());
  await p.focus("#sideGrip"); await p.keyboard.press("ArrowLeft");
  check("arrow keys work", (await width()) === 540, await width());
  const gb = await p.locator("#sideGrip").boundingBox(); await p.mouse.click(gb.x + 3, 300, { clickCount: 2 }); check("double-click resets", (await width()) === 270, await width());
  // an AI names every repo it has opened; a room only shows its own
  const label = (url, card, all) => p.evaluate(([url, card, all]) => { teamRepo = url; roomRepos = all; return repoHere(card); }, [url, card, all]);
  const A = "https://github.com/acme/App.git", B = "https://github.com/acme/site", both = "acme/App · main ; acme/site · dev";
  check("a room shows only its own repo", (await label(A, both, [A, B])) === "✓ acme/App · main" && (await label(B, both, [A, B])) === "✓ acme/site · dev");
  check("a room without a repo does not show another room's", (await label("", both, [A, B])) === "");
  check("but shows the folder an AI was started in", (await label("", "acme/own · main", [A, B])) === "acme/own · main");
  check("a repo not opened yet says so", (await label(B, "acme/App · main", [A, B])) === "gets acme/site when first asked");
  check("a failed clone only warns in its own room", (await label(B, "acme/App · main ; couldn't clone acme/site: no access", [A, B])).startsWith("⚠ couldn't clone acme/site") && (await label("", "couldn't clone acme/site: no access", [A, B])) === "");
  await p.evaluate(() => loadRoom("general")); await p.waitForTimeout(900);
  check("on the page: the room with the repo shows it", (await p.locator("#agents .repo").allInnerTexts()).every((t) => t.startsWith("✓ Gee123a/MBG")) && (await p.locator("#agents .repo").count()) === 2);
  await p.evaluate(() => loadRoom("other")); await p.waitForTimeout(900);
  check("on the page: a room without one shows no repo", (await p.locator("#agents .item").count()) === 2 && (await p.locator("#agents .repo").count()) === 0, await p.locator("#agents").innerText());
  await p.setViewportSize({ width: 500, height: 800 });
  check("on a phone there is no grip", await p.locator("#sideGrip").isHidden());
  check("no page errors", !errs.length, errs);
  console.log(`\n${ok} passed, ${bad} failed`); await b.close(); srv.kill(); process.exit(bad ? 1 : 0);
})();
