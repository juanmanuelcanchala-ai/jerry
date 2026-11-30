// Busca en el calendario de hoy (sesión de Google del bot) los eventos con link de Meet.
const { chromium } = require("playwright");
(async () => {
  const b = await chromium.launch({ executablePath: "/home/hermes/.cache/ms-playwright/chromium-1243/chrome-linux64/chrome", headless: false,
    ignoreDefaultArgs: ["--enable-automation"], args: ["--disable-blink-features=AutomationControlled", "--lang=es-419"] });
  const c = await b.newContext({ locale: "es-419", storageState: process.env.HOME + "/.hermes/meet-sesion.json",
    userAgent: "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0.0.0 Safari/537.36" });
  const p = await c.newPage();
  await p.goto("https://calendar.google.com/calendar/u/0/r/day", { waitUntil: "domcontentloaded" });
  await p.waitForTimeout(8000);
  const ev = await p.evaluate(() => [...document.querySelectorAll("[data-eventid]")].map((e) => (e.innerText || "").replace(/\s+/g, " ").slice(0, 120)));
  console.log("EVENTOS:", JSON.stringify(ev.slice(0, 15)));
  const el = p.locator("[data-eventid]").filter({ hasText: /novedades/i }).first();
  if (await el.isVisible().catch(() => false)) {
    await el.click();
    await p.waitForTimeout(3000);
    const html = await p.locator("[role=dialog]").first().innerHTML().catch(() => "");
    const m = html.match(/https:\/\/meet\.google\.com\/[a-z]{3}-[a-z]{4}-[a-z]{3}/g);
    console.log("MEET:", [...new Set(m || [])].join(" "));
  } else console.log("MEET: no encontré el evento");
  await b.close();
})();
