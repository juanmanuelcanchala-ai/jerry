#!/usr/bin/env node
// Tarjeta de novedad de Jerry 2.0 (18-nov): novedad.json -> JPG de 1600x880 con el diseño de las novedades de Ana
// (novedad-tarjeta.html, al lado de este archivo). Sin red: Chromium de Playwright (el mismo del QA) y la fuente Inter
// de fuentes/.
//
// Uso: node tarjeta.js <novedad.json> <salida.jpg|.png>
//   novedad.json: {modulo, chip, titulo, donde, pasos: [{imagen, texto, recuadro?: [x, y, w, h]}], ...}
//   «imagen» es relativa a la carpeta de novedad.json (o absoluta). «recuadro», en píxeles de esa imagen.
// Imprime una línea JSON: {"ok": true, "salida": "...", "avisos": [...]} (avisos: lo que conviene corregir: un título que
// no entra, un texto largo, una captura que quedó muy chica). Sale 0 si escribió la imagen, 2 si no (también si una
// captura no se pudo cargar o no hay ninguna: esa tarjeta no sirve).
"use strict";
const fs = require("fs");
const path = require("path");

const HOME = process.env.HOME || "/home/hermes";
const QA = process.env.NOVEDADES_QA || path.join(HOME, "pipeline", "qa");
// El Chromium de Playwright: QA_CHROME, o el de revisión más alta que haya en ~/.cache/ms-playwright (el QA lo instala; si
// se actualiza, cambia el número de la carpeta: no se fija una revisión)
function chromes() {
  const base = path.join(HOME, ".cache", "ms-playwright");
  let dirs = [];
  try {
    dirs = fs.readdirSync(base);
  } catch (e) {}
  const rev = (d) => Number((d.match(/-(\d+)$/) || [])[1] || 0);
  const de = (prefijo, sub) =>
    dirs
      .filter((d) => new RegExp("^" + prefijo + "-\\d+$").test(d))
      .sort((a, b) => rev(b) - rev(a))
      .map((d) => path.join(base, d, sub));
  return [
    process.env.QA_CHROME,
    ...de("chromium", "chrome-linux64/chrome"),
    ...de("chromium_headless_shell", "chrome-headless-shell-linux64/chrome-headless-shell"),
  ].filter(Boolean);
}
// avisos que dejan la tarjeta inservible: no se escribe la imagen
const GRAVES = ["no pude cargar una imagen", "la novedad no tiene capturas"];
const PLANTILLA = path.join(__dirname, "novedad-tarjeta.html");
const MIME = {
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".jpeg": "image/jpeg",
  ".webp": "image/webp",
};

function salir(codigo, obj) {
  process.stdout.write(JSON.stringify(obj) + "\n");
  process.exit(codigo);
}

(async () => {
  const [, , entrada, salida] = process.argv;
  if (!entrada || !salida)
    salir(2, {
      ok: false,
      error: "uso: node tarjeta.js <novedad.json> <salida.jpg>",
    });
  let datos;
  try {
    datos = JSON.parse(fs.readFileSync(entrada, "utf8"));
  } catch (e) {
    salir(2, {
      ok: false,
      error: "no pude leer " + entrada + ": " + e.message,
    });
  }
  const base = path.dirname(path.resolve(entrada));
  const pasos = [];
  for (const p of (datos.pasos || []).slice(0, 3)) {
    const ruta = path.resolve(base, String(p.imagen || ""));
    const mime = MIME[path.extname(ruta).toLowerCase()];
    if (!mime || !fs.existsSync(ruta))
      salir(2, {
        ok: false,
        error: "no existe la imagen (png/jpg/webp): " + p.imagen,
      });
    const src =
      `data:${mime};base64,` + fs.readFileSync(ruta).toString("base64");
    pasos.push({
      src,
      texto: String(p.texto || ""),
      recuadro: p.recuadro || null,
    });
  }
  const chrome = chromes().find((c) => fs.existsSync(c));
  if (!chrome)
    salir(2, { ok: false, error: "no encuentro el Chromium de Playwright" });
  let pw;
  try {
    pw = require(path.join(QA, "node_modules", "playwright-core"));
  } catch (e) {
    salir(2, { ok: false, error: "no encuentro playwright-core en " + QA });
  }
  const browser = await pw.chromium.launch({
    executablePath: chrome,
    args: ["--allow-file-access-from-files"],
  });
  try {
    const page = await browser.newPage({
      viewport: { width: 1600, height: 880 },
      deviceScaleFactor: 1,
    });
    await page.route(/^https?:/, (r) => r.abort()); // nada de red
    await page.goto("file://" + PLANTILLA);
    const r = await page.evaluate((d) => window.pintar(d), {
      modulo: datos.modulo,
      chip: datos.chip,
      titulo: datos.titulo,
      donde: datos.donde,
      pasos,
    });
    const graves = (r.avisos || []).filter((a) => GRAVES.some((g) => String(a).startsWith(g)));
    if (graves.length) {
      await browser.close();
      salir(2, { ok: false, error: graves.join("; "), avisos: r.avisos || [] });
    }
    const png = /\.png$/i.test(salida);
    await page.screenshot({
      path: salida,
      type: png ? "png" : "jpeg",
      ...(png ? {} : { quality: 92 }),
      clip: { x: 0, y: 0, width: 1600, height: 880 },
    });
    await browser.close();
    salir(0, {
      ok: true,
      salida: path.resolve(salida),
      avisos: r.avisos || [],
    });
  } catch (e) {
    await browser.close().catch(() => {});
    salir(2, { ok: false, error: String((e && e.message) || e).slice(0, 300) });
  }
})();
