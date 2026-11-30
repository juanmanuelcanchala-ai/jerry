const { chromium } = require("playwright");
(async () => {
  const b = await chromium.launch({ executablePath: "/home/hermes/.cache/ms-playwright/chromium-1243/chrome-linux64/chrome", headless: false,
    ignoreDefaultArgs: ["--enable-automation"], args: ["--disable-blink-features=AutomationControlled", "--lang=es-419"] });
  const c = await b.newContext({ locale: "es-419", userAgent: "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0.0.0 Safari/537.36" });
  await c.addInitScript(() => { Object.defineProperty(navigator, "webdriver", { get: () => undefined }); });
  const p = await c.newPage();
  await p.goto(process.argv[2], { waitUntil: "domcontentloaded" });
  await p.waitForTimeout(9000);
  console.log((await p.innerText("body")).replace(/\s+/g, " ").slice(0, 300));
  await p.screenshot({ path: "/tmp/stealth.png" });
  await b.close();
})();
