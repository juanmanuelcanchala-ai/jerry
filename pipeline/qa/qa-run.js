// Corre un guion de QA en el navegador y graba video + una captura por paso.
// Uso: node qa-run.js <guion.js> <salida> <puerto>   (TOKEN por env)
// El guion es el cuerpo de una funcion async con: page, base (url del front), paso(nombre, fn), ver(texto).
const { chromium } = require("playwright");
const fs = require("fs");
const path = require("path");

const CHROME =
  process.env.QA_CHROME ||
  "/home/hermes/.cache/ms-playwright/chromium-1243/chrome-linux64/chrome";
const [, , guion, out, port] = process.argv;

(async () => {
  const browser = await chromium.launch({ executablePath: CHROME });
  const ctx = await browser.newContext({
    viewport: { width: 1366, height: 768 },
    locale: "es-ES",
    recordVideo: { dir: out, size: { width: 1366, height: 768 } },
  });
  await ctx.addCookies([
    {
      name: "token",
      value: process.env.TOKEN || "",
      domain: "127.0.0.1",
      path: "/",
    },
  ]);
  const page = await ctx.newPage();
  page.setDefaultTimeout(15000);
  const base = `http://127.0.0.1:${port}`;
  const pasos = [];
  const errores = [];
  page.on("pageerror", (e) =>
    errores.push("error de la página: " + e.message.slice(0, 200)),
  );
  page.on("response", (r) => {
    if (r.status() >= 500 && /localhost:80\d\d/.test(r.url()))
      errores.push(`${r.status()} ${r.url().slice(0, 140)}`);
  });

  // 17-oct (#2378): si el front no compila, Vite muestra su pantalla de error y cada paso esperaba 15-45 s: 2 min de
  // video de la misma pantalla. Se detecta la pantalla, se informa como problema del entorno y no se corren más pasos.
  let entorno = null;
  const pantallaDeError = async () => {
    if (entorno) return entorno;
    const ov = page.locator("vite-error-overlay");
    if (!(await ov.count().catch(() => 0))) return null;
    const msg = await ov
      .evaluate((el) => (el.shadowRoot?.querySelector(".message")?.textContent || "").trim())
      .catch(() => "");
    entorno = "el front no compila: " + (msg || "pantalla de error de Vite").slice(0, 250);
    errores.push(entorno);
    return entorno;
  };
  async function paso(nombre, fn) {
    const t = { nombre };
    if (await pantallaDeError()) {
      t.ok = false;
      t.error = "no se corrió: " + entorno;
      pasos.push(t);
      return;
    }
    try {
      await fn();
      t.ok = true;
    } catch (e) {
      t.ok = false;
      t.error = String(e.message || e)
        .split("\n")[0]
        .slice(0, 300);
    }
    await page.waitForTimeout(700);
    t.captura = `paso-${pasos.length + 1}.png`;
    await page.screenshot({ path: path.join(out, t.captura) }).catch(() => {});
    pasos.push(t);
  }
  const ver = (texto) =>
    page
      .getByText(texto, { exact: false })
      .first()
      .waitFor({ state: "visible" });

  const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor;
  try {
    await new AsyncFunction(
      "page",
      "base",
      "paso",
      "ver",
      fs.readFileSync(guion, "utf8"),
    )(page, base, paso, ver);
  } catch (e) {
    errores.push(
      "el guion se cortó: " +
        String(e.message || e)
          .split("\n")[0]
          .slice(0, 300),
    );
  }
  await page.waitForTimeout(1200);
  const video = page.video() ? path.basename(await page.video().path()) : null;
  await ctx.close();
  await browser.close();
  fs.writeFileSync(
    path.join(out, "resultado.json"),
    JSON.stringify({ pasos, errores, video, url: page.url(), entorno }, null, 1),
  );
  console.log(
    JSON.stringify({
      pasos: pasos.map((p) => `${p.ok ? "OK" : "NO"} ${p.nombre}`),
      errores: errores.length,
    }),
  );
})();
