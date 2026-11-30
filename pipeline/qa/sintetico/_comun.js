// QA sintético de Jerry 2.0 (28-nov): ayudas comunes. El corredor (~/pipeline/qa/qa-sintetico.py) arma cada guion como
// «QA_SELLO + QA_NUM + este archivo + el guion del flujo» y lo corre con ~/pipeline/qa/qa-prod.sh (la cuenta de QA en
// producción, paso/ver como qa-run.js). Reglas de la cuenta: nada que llegue a otras personas (mensajes, campañas, envíos,
// tareas de Nova hacia contactos), nada de plan ni pagos, no conectar ni desconectar números, no tocar perfil ni miembros.
// Todo lo que un guion crea se llama «QA Jerry sint <qué> <sello>» y se borra al final, aunque falle a la mitad; al
// empezar, cada guion barre los restos «QA Jerry sint …» de una corrida que se cortó (solo los suyos, nunca otros «QA …»).
// La cuenta puede estar en español o en inglés: los textos que se buscan van con las dos versiones.
const QA_PREFIJO = "QA Jerry sint";
const nombreQA = (que) => `${QA_PREFIJO} ${que} ${QA_SELLO}`;
// El sello en letras (0→a … 9→j), para donde no se aceptan números (el nombre de un contacto pierde todo si trae 3 dígitos)
const selloLetras = () => String(QA_SELLO).replace(/[0-9]/g, (d) => "abcdefghij"[Number(d)]);
const esperar = (ms) => page.waitForTimeout(ms);
// Cada escritura a FunnelChat que el servidor rechaza (4xx/5xx) queda en la salida («rechazo: …»): el corredor la suma
// al detalle de la falla, para saber si fue la pantalla o el backend.
const rechazos = [];
page.on("response", (r) => {
  try {
    const m = r.request().method();
    if (!["GET", "HEAD", "OPTIONS"].includes(m) && r.status() >= 400 && /funnelchat\.(app|io|com)/.test(r.url())) {
      const t = `${m} ${r.url().split("?")[0].replace(/^https:\/\//, "")} → ${r.status()}`;
      rechazos.push(t);
      console.log("rechazo: " + t);
    }
  } catch {}
});
const RE_PREFIJO = /QA Jerry sint/i; // sin distinguir mayúsculas (los contactos se guardan como «Qa Jerry Sint …»)

// Un texto o una RegExp se busca como texto visible; "css=…" es un selector CSS; si no, ya es un locator.
function loc(x) {
  if (typeof x === "string" && x.startsWith("css="))
    return page.locator(x.slice(4)).first();
  return typeof x === "string" || x instanceof RegExp
    ? page.getByText(x).first()
    : x.first();
}

async function visible(x, ms = 25000) {
  const l = loc(x);
  await l.waitFor({ state: "visible", timeout: ms });
  return l;
}

async function ir(url, ancla, ms = 30000) {
  await page.goto(url, { waitUntil: "domcontentloaded" });
  if (ancla) await visible(ancla, ms);
}

const titulo = (re) => page.getByRole("heading", { name: re }).first();
const boton = (re, raiz = page) =>
  raiz.getByRole("button", { name: re }).first();
const dialogo = () =>
  page.locator("[role=dialog]:visible, [role=alertdialog]:visible").last();
// Filas de datos de una tabla (con 2 celdas o más: la fila «Sin resultados para "…"» repite lo que se buscó y no cuenta)
const filas = (texto) => page.locator("table tbody tr:has(td + td)", { hasText: texto });
const iconoBorrar = (raiz) =>
  raiz.locator('button:has(svg[class*="lucide-trash"])').first();
const iconoEditar = (raiz) =>
  raiz.locator('button:has(svg[class*="lucide-pencil"])').first();

// Espera a que cond() dé true (reintenta cada `cada` ms; si se pasa `recargar`, lo llama entre intentos).
async function hasta(cond, ms = 30000, cada = 1500, recargar = null, que = "") {
  const fin = Date.now() + ms;
  let ultimo = null;
  for (;;) {
    try {
      if (await cond()) return true;
    } catch (e) {
      ultimo = e;
    }
    if (Date.now() >= fin) break;
    await esperar(cada);
    if (recargar) await recargar().catch(() => {});
  }
  throw new Error(
    `${que || "no se cumplió"} en ${Math.round(ms / 1000)} s` +
      (ultimo
        ? `: ${String(ultimo.message || ultimo)
            .split("\n")[0]
            .slice(0, 160)}`
        : ""),
  );
}

// Escribe en el buscador de una lista (placeholder «Busca una etiqueta», «Buscar por contacto», …) y espera la respuesta.
async function buscarEnLista(rePlaceholder, texto) {
  const caja = page.getByPlaceholder(rePlaceholder).first();
  await caja.waitFor({ state: "visible", timeout: 20000 });
  await caja.fill("");
  await caja.fill(texto);
  await esperar(1500);
}

// Borra, de la tabla que se ve, cada fila que diga `texto` (icono de papelera + confirmar en el diálogo) y espera a que
// no quede ninguna. `buscar()` vuelve a filtrar la lista entre intentos. Devuelve cuántas borró.
async function borrarFilas(texto, reConfirmar, buscar, maximo = 8, alAbrir = null) {
  let borradas = 0;
  for (let i = 0; i < maximo; i++) {
    const f = filas(texto);
    const antes = await f.count();
    if (!antes) break;
    await f.first().hover();
    await iconoBorrar(f.first()).click();
    const d = dialogo();
    await d.waitFor({ state: "visible", timeout: 15000 });
    if (alAbrir) await alAbrir(d).catch(() => {});
    await boton(reConfirmar, d).click();
    await d.waitFor({ state: "hidden", timeout: 20000 }).catch(() => {});
    borradas++;
    // que la fila se vaya antes de buscar la próxima (el borrado puede ir por una cola): no se borra dos veces lo mismo
    await hasta(
      async () => (await filas(texto).count()) < antes,
      20000,
      1500,
      buscar,
      "la fila borrada sigue en la lista",
    ).catch(() => {});
  }
  await hasta(
    async () => (await filas(texto).count()) === 0,
    30000,
    2000,
    buscar,
    `todavía se ve «${texto}» en la lista`,
  );
  return borradas;
}
