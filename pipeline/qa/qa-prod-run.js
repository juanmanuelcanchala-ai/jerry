// QA en PRODUCCIÓN con la cuenta de QA de FunnelChat (Juan, 27-nov): ~/.hermes/secretos/QA_PROD_EMAIL y QA_PROD_PASSWORD.
// Uso: node qa-prod-run.js <guion.js> <salida> [url-inicial]   (por defecto https://dashboard.funnelchat.app/)
// - Entra por login.funnelchat.app en un contexto SIN grabar: el video no muestra el login ni la cuenta.
// - Corre el guion grabando video + una captura por paso. El guion es el cuerpo de una función async con
//   page, base, paso(nombre, fn), ver(texto), igual que qa-run.js. La cuenta está en inglés.
// - Corta todo pedido a pagos (Stripe, Hotmart, pay.funnelchat) y anota en resultado.json cada escritura
//   (POST/PUT/PATCH/DELETE a FunnelChat), para que quede a la vista qué tocó el QA en producción.
// - 28-nov (QA después del deploy, Juan: «que verifique que funcione a la perfección»): el guion recibe además
//   api(metodo, url, cuerpo, opciones) para probar un BACKEND con la sesión ya iniciada: manda las cookies del contexto
//   y las cabeceras de sesión que la propia app usó con ese host (se capturan de su tráfico: abre antes con page.goto la
//   pantalla que llama a ese backend; api.hosts() lista los hosts con sesión). Devuelve {status, ok, json, texto}.
//   Solo hosts de FunnelChat, nunca pagos, y no escribe en rutas de envíos, pagos, miembros, clave o conexiones. Cada
//   llamada queda en resultado.json («api»: método, url, status, respuesta recortada y sin secretos; nunca las
//   cabeceras) y cada escritura también en «escrituras».
const { chromium } = require("playwright");
const fs = require("fs");
const path = require("path");
const CHROME =
  process.env.QA_CHROME ||
  "/home/hermes/.cache/ms-playwright/chromium-1243/chrome-linux64/chrome";
const SECRETOS = path.join(process.env.HOME, ".hermes", "secretos");
const LOGIN = "https://login.funnelchat.app/";
const [, , guion, out, inicio] = process.argv;
const base = inicio || "https://dashboard.funnelchat.app/";
const PAGOS =
  /(^|\.)(stripe\.com|stripe\.network|hotmart\.com|pay\.hotmart\.com)$|^pay\.funnelchat\./i;
const FC = /(^|\.)funnelchat\.(app|io|com)$/i;
// 28-nov: escrituras de api() que nunca se hacen desde la cuenta de QA (llegan a otras personas, mueven plata, cambian
// la cuenta o conectan números). Las lecturas (GET) sí se pueden.
const SENSIBLE =
  /(send|enviar|envio|broadcast|campaign|campan|bulk|masiv|invit|member|miembro|password|contrase|clave|profile|perfil|connect|conect|logout|qr|plan|billing|subscri|suscrip|payment|pago|invoice|factur|checkout|coupon|cupon|charge|cobro|stripe|hotmart|wallet|recarga|refund|reembols)/i;
const SECRETO =
  /token|secret|password|passwd|contrase|clave|api[-_]?key|authorization|cookie|session|jwt|bearer|private|signature|firma|xsrf|csrf/i;
// cabeceras de la app que no se copian a api() (las pone el navegador o el propio pedido)
const NO_COPIAR =
  /^(cookie|content-length|content-type|host|connection|accept-encoding|transfer-encoding|upgrade|:)/i;
// una cabecera así dice que el pedido llevaba sesión (si no, no pisa la sesión ya capturada de ese host)
const DE_SESION =
  /authorization|token|xsrf|csrf|auth|workspace|tenant|account/i;
const escrituras = [];
const bloqueados = [];
const errores = [];
const llamadas = [];
const sesiones = {}; // host -> cabeceras de sesión que usó la app con ese host (nunca salen a resultado.json)

const leer = (n) => {
  try {
    return fs.readFileSync(path.join(SECRETOS, n), "utf8").trim();
  } catch {
    return "";
  }
};
const host = (u) => {
  try {
    return new URL(u).hostname;
  } catch {
    return "";
  }
};
const sinQuery = (u) => String(u).split("?")[0].slice(0, 160);
// 28-nov: lo que queda en resultado.json de api() va sin secretos: claves con nombre de secreto, JWT y «Bearer …»
function ocultar(v, prof = 0) {
  if (prof > 8) return "[…]";
  if (typeof v === "string")
    return v
      .replace(
        /eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.?[A-Za-z0-9_-]*/g,
        "[jwt oculto]",
      )
      .replace(/Bearer\s+[A-Za-z0-9._~+/=-]+/gi, "Bearer [oculto]");
  if (Array.isArray(v)) return v.slice(0, 50).map((x) => ocultar(x, prof + 1));
  if (v && typeof v === "object") {
    const o = {};
    for (const [k, x] of Object.entries(v))
      o[k] = SECRETO.test(k) ? "[oculto]" : ocultar(x, prof + 1);
    return o;
  }
  return v;
}
const recortar = (v, n) => {
  if (v === undefined || v === null || v === "") return v;
  const s = typeof v === "string" ? v : JSON.stringify(v);
  return s.length > n ? s.slice(0, n) + `… (${s.length} caracteres)` : s;
};
function urlLimpia(u) {
  const x = new URL(u);
  for (const k of [...x.searchParams.keys()])
    if (SECRETO.test(k)) x.searchParams.set(k, "oculto");
  return x.toString().slice(0, 300);
}
// 28-nov: las cabeceras de sesión que la app usa con cada host de FunnelChat (de su propio tráfico xhr/fetch)
function capturarSesiones(ctx) {
  ctx.on("request", async (req) => {
    try {
      const h = host(req.url());
      if (
        !FC.test(h) ||
        PAGOS.test(h) ||
        !["xhr", "fetch"].includes(req.resourceType())
      )
        return;
      const todas = await req.allHeaders();
      const cab = {};
      for (const [k, v] of Object.entries(todas))
        if (!NO_COPIAR.test(k)) cab[k] = v;
      if (Object.keys(cab).some((k) => DE_SESION.test(k)) || !sesiones[h])
        sesiones[h] = cab;
    } catch {}
  });
}
function crearApi(ctx, page) {
  async function api(metodo, url, cuerpo, opciones = {}) {
    metodo = String(metodo || "GET").toUpperCase();
    let u;
    try {
      u = new URL(url, page.url());
    } catch {
      throw new Error("api(): url inválida: " + String(url).slice(0, 120));
    }
    const h = u.hostname;
    const reg = { metodo, url: urlLimpia(u.toString()) };
    const escribe = !["GET", "HEAD", "OPTIONS"].includes(metodo);
    let motivo = null;
    if (PAGOS.test(h)) {
      motivo = "pagos: cortado";
      bloqueados.push(`${metodo} ${sinQuery(u)} (api)`);
    } else if (!FC.test(h) || u.protocol !== "https:")
      motivo = "fuera de FunnelChat (solo https de FunnelChat)";
    else if (escribe && SENSIBLE.test(u.pathname))
      motivo =
        "ruta de envíos, pagos, miembros, clave o conexiones: no se escribe desde la cuenta de QA";
    if (motivo) {
      reg.bloqueado = motivo;
      llamadas.push(reg);
      throw new Error(`api(): ${metodo} ${sinQuery(u)}: ${motivo}`);
    }
    const de = opciones.sesion_de || h;
    if (!FC.test(de))
      throw new Error("api(): sesion_de tiene que ser un host de FunnelChat");
    const cab = {
      accept: "application/json",
      ...(sesiones[de] || {}),
      ...(opciones.headers || {}),
    };
    const pedido = {
      method: metodo,
      headers: cab,
      timeout: opciones.timeout || 30000,
      failOnStatusCode: false,
      maxRedirects: 0,
    };
    if (cuerpo !== undefined && cuerpo !== null) {
      if (typeof cuerpo === "string") pedido.data = cuerpo;
      else {
        pedido.data = JSON.stringify(cuerpo);
        cab["content-type"] = "application/json";
      }
      reg.cuerpo = recortar(ocultar(cuerpo), 1500);
    }
    reg.sesion = sesiones[de] ? `la de ${de}` : "sin sesión capturada";
    if (escribe) escrituras.push(`${metodo} ${sinQuery(u)} (api)`);
    const t0 = Date.now();
    let r;
    try {
      r = await ctx.request.fetch(u.toString(), pedido);
    } catch (e) {
      reg.error = String(e.message || e)
        .split("\n")[0]
        .slice(0, 200);
      llamadas.push(reg);
      throw new Error(`api(): ${metodo} ${sinQuery(u)}: ${reg.error}`);
    }
    const texto = await r.text().catch(() => "");
    let json = null;
    try {
      json = JSON.parse(texto);
    } catch {}
    reg.status = r.status();
    reg.ms = Date.now() - t0;
    reg.respuesta = recortar(ocultar(json !== null ? json : texto), 3000);
    llamadas.push(reg);
    if (reg.status >= 500) errores.push(`${reg.status} ${sinQuery(u)} (api)`);
    return { status: reg.status, ok: r.ok(), json, texto };
  }
  api.hosts = () => Object.keys(sesiones);
  return api;
}

async function guardas(ctx) {
  await ctx.route("**/*", (route) => {
    const req = route.request();
    const h = host(req.url());
    if (PAGOS.test(h)) {
      bloqueados.push(`${req.method()} ${sinQuery(req.url())}`);
      return route.abort();
    }
    if (FC.test(h) && !["GET", "HEAD", "OPTIONS"].includes(req.method()))
      escrituras.push(`${req.method()} ${sinQuery(req.url())}`);
    return route.continue();
  });
}

function terminar(r) {
  fs.writeFileSync(
    path.join(out, "resultado.json"),
    JSON.stringify(r, null, 1),
  );
  console.log(
    JSON.stringify({
      pasos: (r.pasos || []).map((p) => `${p.ok ? "OK" : "NO"} ${p.nombre}`),
      errores: (r.errores || []).length,
      escrituras: escrituras.length,
      bloqueados: bloqueados.length,
      api: llamadas.map((l) => `${l.metodo} ${sinQuery(l.url)} → ${l.status ?? l.bloqueado ?? l.error}`),
      entorno: r.entorno || null,
    }),
  );
}

(async () => {
  fs.mkdirSync(out, { recursive: true });
  const email = leer("QA_PROD_EMAIL");
  const clave = leer("QA_PROD_PASSWORD");
  if (!email || !clave) {
    terminar({
      pasos: [],
      errores,
      entorno: "faltan QA_PROD_EMAIL o QA_PROD_PASSWORD en ~/.hermes/secretos",
    });
    process.exit(3);
  }
  const browser = await chromium.launch({ executablePath: CHROME });
  // 1. Login sin grabar
  const ctxLogin = await browser.newContext({
    viewport: { width: 1366, height: 768 },
    locale: "es-ES",
  });
  await guardas(ctxLogin);
  const pl = await ctxLogin.newPage();
  pl.setDefaultTimeout(30000);
  let estado = null;
  try {
    await pl.goto(LOGIN, { waitUntil: "domcontentloaded" });
    await pl.fill("input[type=email], input[name=email]", email);
    await pl.fill("input[type=password]", clave);
    await Promise.all([
      pl.waitForURL((u) => host(u.toString()) !== "login.funnelchat.app", {
        timeout: 45000,
      }),
      pl.locator("button[type=submit]").first().click(),
    ]);
    estado = await ctxLogin.storageState();
  } catch (e) {
    terminar({
      pasos: [],
      errores,
      entorno:
        "no pude entrar con la cuenta de QA en login.funnelchat.app: " +
        String(e.message || e)
          .split("\n")[0]
          .slice(0, 200),
    });
    await browser.close();
    process.exit(3);
  }
  await ctxLogin.close();
  // 2. Guion grabando, con la sesión ya iniciada
  const ctx = await browser.newContext({
    viewport: { width: 1366, height: 768 },
    locale: "es-ES",
    storageState: estado,
    recordVideo: { dir: out, size: { width: 1366, height: 768 } },
  });
  await guardas(ctx);
  capturarSesiones(ctx);
  const page = await ctx.newPage();
  page.setDefaultTimeout(20000);
  const api = crearApi(ctx, page);
  const pasos = [];
  page.on("pageerror", (e) =>
    errores.push("error de la página: " + e.message.slice(0, 200)),
  );
  page.on("response", (r) => {
    if (r.status() >= 500 && FC.test(host(r.url())))
      errores.push(`${r.status()} ${sinQuery(r.url())}`);
  });
  async function paso(nombre, fn) {
    const t = { nombre };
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
    await page.goto(base, { waitUntil: "domcontentloaded" });
    await new AsyncFunction(
      "page",
      "base",
      "paso",
      "ver",
      "api",
      fs.readFileSync(guion, "utf8"),
    )(page, base, paso, ver, api);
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
  const url = page.url();
  await ctx.close();
  await browser.close();
  terminar({
    pasos,
    errores,
    video,
    url,
    escrituras,
    bloqueados,
    api: llamadas,
    entorno: null,
  });
})();
