// Bot de reuniones de Fischer: entra a un Google Meet como invitado, avisa que graba y guarda el audio de la llamada.
// Uso: node meet-bot.js <url-meet> <dir-salida> [nombre] [max-minutos]
// El audio se toma de las pistas WebRTC que llegan a la página (no hace falta tarjeta de sonido): audio.webm en <dir-salida>.
// Sale cuando: termina la llamada, lo sacan, queda solo 3 min, aparece <dir-salida>/stop o pasa max-minutos.
const { chromium } = require("playwright");
const fs = require("fs");
const path = require("path");

const CHROME =
  process.env.QA_CHROME ||
  "/home/hermes/.cache/ms-playwright/chromium-1243/chrome-linux64/chrome";
const [, , url, out, nombre = "Jerry 2.0 · toma notas", maxMin = "150"] =
  process.argv;
const SESION =
  process.env.MEET_SESION && fs.existsSync(process.env.MEET_SESION) ? process.env.MEET_SESION : null;
// Voz (26-nov): con MEET_VOZ=1 el bot tiene micrófono (el virtual de PULSE_SOURCE, donde habla oido.py) y el audio de
// la llamada sale al altavoz virtual (PULSE_SINK), que oido.py escucha. El micrófono queda apagado salvo mientras
// exista <dir-salida>/hablando.
const VOZ = process.env.MEET_VOZ === "1";
// Pantalla (28-nov, Juan: «apenas alguien arranque a presentar jerry tiene que ver lo que está haciendo para tener
// contexto junto a la transcripción»): con MEET_PANTALLA=1, mientras alguien presenta, el bot deja en <dir-salida>/pantalla/
// actual.jpg (lo que se ve ahora, para oido.py), NNNN.jpg + indice.jsonl cada vez que la pantalla cambia (ojo.py las
// describe) y estado.json. No mira nada hasta que ojo.py deja <dir-salida>/pantalla-ok (revisó que no es una 1:1 ni de
// RR. HH.); con <dir-salida>/pantalla-off deja de mirar.
const PANTALLA = process.env.MEET_PANTALLA === "1";
if (
  !url ||
  !out ||
  !/^https:\/\/meet\.google\.com\/[a-z]{3}-[a-z]{4}-[a-z]{3}/.test(url)
) {
  console.error(
    "uso: meet-bot.js https://meet.google.com/xxx-yyyy-zzz <dir> [nombre] [max-min]",
  );
  process.exit(2);
}
fs.mkdirSync(out, { recursive: true });
const AUDIO = path.join(out, "audio.webm");
const meta = {
  url,
  nombre,
  estado: "iniciando",
  pedido_at: new Date().toISOString(),
  entro_at: null,
  salio_at: null,
  motivo: null,
  titulo: null,
  participantes: [],
};
const guardar = () =>
  fs.writeFileSync(path.join(out, "meta.json"), JSON.stringify(meta, null, 1));
const log = (...a) => {
  const l = `${new Date().toISOString()} ${a.join(" ")}`;
  console.log(l);
  fs.appendFileSync(path.join(out, "bot.log"), l + "\n");
};
const espera = (ms) => new Promise((r) => setTimeout(r, ms));

const AVISO =
  "Hola, soy Jerry, el asistente de IA de Funnelchat. Grabo el audio de esta reunión para transcribirla" +
  (PANTALLA ? " y miro la pantalla cuando alguien presenta." : ".");
const RE = {
  unirse:
    /Solicitar unirse|Pedir unirse|Unirse ahora|Unirme ahora|Unirse de todos modos|Unirse aquí también|Ask to join|Join now|Join anyway|Join here too/i,
  sinMic: /Continue without (microphone|mic)|Continuar sin (micrófono|micro)/i,
  salir:
    /Leave call|Salir de la llamada|Abandonar la llamada|Abandonar llamada/i,
  esperando:
    /Asking to be let in|Please wait until a meeting host|Solicitando unirse|Espera a que el organizador|Pidiendo unirse/i,
  rechazado:
    /You can't join this (video )?call|No puedes unirte a esta|denied your request|rechaz[oó] tu solicitud|Your request to join was declined/i,
  termino:
    /You left the meeting|You've left the meeting|The call has ended|You've been removed|removed you from|Saliste de la reunión|Has salido de la reunión|La llamada (ha )?finaliz|Te (quitaron|han quitado|eliminaron)|Return to home screen|Volver a la pantalla principal/i,
  solo: /You're the only one here|No one else is here|Eres el único participante|Eres la única persona|No hay nadie más/i,
};

// Inyectado antes que el código de Meet: cada pista de audio remota se mezcla en un único MediaRecorder.
function captura() {
  // Un MediaRecorder por pista de audio remota (sin WebAudio: en el VPS no hay tarjeta de sonido y el AudioContext
  // no arranca, así que la mezcla salía en silencio). Las pistas se mezclan después con ffmpeg (transcribir.py).
  const Orig = window.RTCPeerConnection;
  if (!Orig || window.__fx) return;
  const fx = (window.__fx = { pistas: 0, bytes: 0 });
  const recs = [];
  window.RTCPeerConnection = function (...a) {
    const pc = new Orig(...a);
    pc.addEventListener("track", (ev) => {
      if (ev.track.kind !== "audio") return;
      const idx = fx.pistas++;
      const st = new MediaStream([ev.track]);
      const el = new Audio();
      el.srcObject = st;
      el.muted = true;
      el.play().catch(() => {});
      const rec = new MediaRecorder(st, { mimeType: "audio/webm;codecs=opus", audioBitsPerSecond: 32000 });
      rec.ondataavailable = async (e) => {
        if (!e.data.size) return;
        const b = new Uint8Array(await e.data.arrayBuffer());
        let s = "";
        for (let i = 0; i < b.length; i += 0x8000) s += String.fromCharCode.apply(null, b.subarray(i, i + 0x8000));
        fx.bytes += b.length;
        window.fxChunk(idx, btoa(s));
      };
      rec.start(5000);
      recs.push(rec);
    });
    return pc;
  };
  window.RTCPeerConnection.prototype = Orig.prototype;
  Object.setPrototypeOf(window.RTCPeerConnection, Orig);
  window.__fxStop = () =>
    Promise.all(
      recs.map(
        (rec) =>
          new Promise((r) => {
            if (rec.state === "inactive") return r();
            rec.onstop = () => setTimeout(r, 1500);
            rec.stop();
          }),
      ),
    );
}

async function clic(page, re, ms = 1500) {
  const b = page.locator("button, [role=button]").filter({ hasText: re }).first();
  if (await b.isVisible({ timeout: ms }).catch(() => false)) {
    await b.click().catch(() => {});
    return true;
  }
  return false;
}

async function abrirChat(page) {
  // El botón del chat no tiene texto visible (solo ícono): se busca por aria-label y, si no, con el atajo Ctrl+Alt+C.
  const b = page.getByRole("button", { name: /chat/i }).first();
  if (await b.isVisible({ timeout: 3000 }).catch(() => false)) await b.click().catch(() => {});
  else await page.keyboard.press("Control+Alt+c").catch(() => {});
  await espera(1500);
}

async function avisarEnChat(page) {
  try {
    await abrirChat(page);
    let caja = page.getByRole("textbox", { name: /mensaje|message/i }).first();
    if (!(await caja.isVisible({ timeout: 3000 }).catch(() => false))) caja = page.locator("textarea").first();
    await caja.fill(AVISO, { timeout: 5000 });
    await caja.press("Enter");
    log("aviso de grabación enviado al chat");
    await espera(1500);
    await page.screenshot({ path: path.join(out, "chat.png") }).catch(() => {});
    await abrirChat(page); // lo cierra
  } catch (e) {
    log("no pude escribir en el chat:", e.message.split("\n")[0]);
    await page.screenshot({ path: path.join(out, "chat-error.png") }).catch(() => {});
  }
}

const MIC_PRENDIDO = /^(Desactivar micr[oó]fono|Turn off microphone)/i; // el botón ofrece apagarlo: está prendido
const MIC_APAGADO = /^(Activar micr[oó]fono|Turn on microphone)/i;
let terminado = false;

async function estadoMic(page) {
  const ver = (re) =>
    page.getByRole("button", { name: re, includeHidden: true }).first().isVisible().catch(() => false);
  if (await ver(MIC_PRENDIDO)) return true;
  if (await ver(MIC_APAGADO)) return false;
  return null; // sin botón de micrófono (no hay dispositivo o Meet cambió)
}

async function ponerMic(page, prender) {
  for (let i = 0; i < 3; i++) {
    const actual = await estadoMic(page);
    if (actual === null || actual === prender) return actual;
    await page
      .getByRole("button", { name: prender ? MIC_APAGADO : MIC_PRENDIDO, includeHidden: true })
      .first()
      .click({ timeout: 2000, force: true })
      .catch(() => {});
    await espera(250);
  }
  return await estadoMic(page);
}

// Prende el micrófono mientras exista <out>/hablando (oido.py lo crea al contestar y lo borra al terminar) y lo apaga
// cuando desaparece. Un archivo de más de 90 s se ignora (por si oido.py se cayó a mitad).
async function sincronizarMic(page) {
  const f = path.join(out, "hablando");
  let quiero = false;
  while (!terminado) {
    let pide = false;
    try {
      pide = Date.now() - fs.statSync(f).mtimeMs < 90000;
    } catch {}
    if (pide !== quiero) {
      const r = await ponerMic(page, pide);
      log(pide ? "prendí el micrófono para hablar" : "apagué el micrófono", r === pide ? "" : `(no pude: quedó ${r})`);
      if (r === pide) {
        quiero = pide;
        if (pide) meta.hablo = (meta.hablo || 0) + 1;
        // oido.py espera esta marca antes de soltar la voz
        if (pide) fs.writeFileSync(path.join(out, "mic-prendido"), "");
        else fs.rmSync(path.join(out, "mic-prendido"), { force: true });
      }
    }
    await espera(120);
  }
}

// Corre en la página (page.evaluate): busca el video de la presentación, lo compara con lo último guardado (miniatura en
// grises de 160×90) y, si cambió, lo devuelve en JPEG a su resolución real (hasta 1920 de ancho). Se dibuja el <video>
// en un canvas, así que no importa lo que lo tape (avisos, menús) ni lo chico que se vea el recuadro.
async function mirar({ reiniciar }) {
  const st = (window.__fxPant = window.__fxPant || { guardada: null, actual: null, tGuardada: 0, tActual: 0 });
  if (reiniciar) st.guardada = null;
  const RE_PRES = /presentaci[oó]n|presentando|presenting|presentation/i;
  const cuerpo = document.body.innerText || "";
  const m =
    cuerpo.match(/([^\n()]{2,60}?)\s*\((?:Presentando|Presenting)\b/i) ||
    cuerpo.match(/([^\n]{2,60}?)\s+(?:est[aá] presentando|is presenting)/i);
  const presentador = m ? m[1].trim() : null;
  const etiqueta = (v) => {
    const tile =
      v.closest("[data-participant-id]") ||
      v.closest("[data-requested-participant-id]") ||
      v.parentElement?.parentElement?.parentElement;
    if (!tile) return "";
    const arias = [...tile.querySelectorAll("[aria-label]")].slice(0, 20).map((e) => e.getAttribute("aria-label"));
    return `${tile.getAttribute("aria-label") || ""} ${(tile.innerText || "").slice(0, 200)} ${arias.join(" ")}`
      .replace(/\s+/g, " ")
      .trim();
  };
  const vids = [...document.querySelectorAll("video")]
    .map((v) => {
      const r = v.getBoundingClientRect();
      return { v, area: r.width * r.height, w: Math.round(r.width), h: Math.round(r.height), vw: v.videoWidth, vh: v.videoHeight, et: etiqueta(v) };
    })
    .filter((x) => x.area > 0 && x.vw > 0 && x.v.readyState >= 2);
  const porTamano = (a, b) => b.area - a.area || b.vw * b.vh - a.vw * a.vh;
  // el recuadro de la presentación dice «presentación»; si ninguno lo dice pero Meet avisa que alguien presenta, el más grande
  const marcados = vids.filter((x) => RE_PRES.test(x.et)).sort(porTamano);
  const elegido = marcados[0] || (m ? [...vids].sort(porTamano)[0] : null);
  const como = marcados[0] ? "etiqueta" : elegido ? "mas-grande" : null;
  const diag = { aviso: m ? m[0] : null, como, videos: vids.map(({ v, ...x }) => ({ ...x, et: x.et.slice(0, 160) })) };
  if (!elegido) return { presentando: false, aviso: !!m, diag: m ? diag : null };
  const v = elegido.v;
  const fc = st.fc || (st.fc = document.createElement("canvas"));
  fc.width = 160;
  fc.height = 90;
  const fx = fc.getContext("2d", { willReadFrequently: true });
  fx.drawImage(v, 0, 0, 160, 90);
  const px = fx.getImageData(0, 0, 160, 90).data;
  const firma = new Uint8Array(160 * 90);
  let suma = 0;
  for (let i = 0; i < firma.length; i++) {
    firma[i] = (px[4 * i] * 3 + px[4 * i + 1] * 6 + px[4 * i + 2]) / 10;
    suma += firma[i];
  }
  const base = { presentando: true, presentador, como, vw: v.videoWidth, vh: v.videoHeight, w: elegido.w, h: elegido.h, diag };
  if (suma / firma.length < 2) return { ...base, negro: true }; // todavía sin imagen
  const dif = (a) => {
    if (!a) return 1;
    let n = 0;
    for (let i = 0; i < firma.length; i++) if (Math.abs(a[i] - firma[i]) > 24) n++;
    return n / firma.length;
  };
  const ahora = Date.now();
  const dG = dif(st.guardada);
  const dA = dif(st.actual);
  // guarda si cambió algo visible (≥0,4 % de la miniatura; el cursor solo no alcanza), como mucho cada 5 s; si cambió
  // poco (alguien escribe), una vez por minuto. actual.jpg se renueva con cualquier cambio, como mucho cada 3 s.
  const guardar =
    !st.guardada || (dG > 0.004 && ahora - st.tGuardada >= 5000) || (dG > 0.001 && ahora - st.tGuardada >= 60000);
  if (!guardar && !(dA > 0.001 && ahora - st.tActual >= 3000)) return { ...base, dif: dG };
  const esc = Math.min(1, 1920 / v.videoWidth);
  const gc = st.gc || (st.gc = document.createElement("canvas"));
  gc.width = Math.round(v.videoWidth * esc);
  gc.height = Math.round(v.videoHeight * esc);
  gc.getContext("2d").drawImage(v, 0, 0, gc.width, gc.height);
  const blob = await new Promise((r) => gc.toBlob(r, "image/jpeg", 0.85));
  if (!blob) return { ...base, dif: dG };
  const b = new Uint8Array(await blob.arrayBuffer());
  let s = "";
  for (let i = 0; i < b.length; i += 0x8000) s += String.fromCharCode.apply(null, b.subarray(i, i + 0x8000));
  st.actual = firma;
  st.tActual = ahora;
  if (guardar) {
    st.guardada = firma;
    st.tGuardada = ahora;
  }
  return { ...base, dif: Math.round(dG * 1e4) / 1e4, guardar, jpeg: btoa(s) };
}

const PDIR = path.join(out, "pantalla");
const MAX_CAPTURAS = 1500;
async function vigilarPantalla(page) {
  const ok = path.join(out, "pantalla-ok");
  const off = path.join(out, "pantalla-off");
  while (!terminado && !fs.existsSync(ok)) {
    if (fs.existsSync(off)) return log("no miro la pantalla: ojo.py dice que es una 1:1 o de RR. HH. (o no quiere)");
    await espera(1000);
  }
  if (terminado) return;
  fs.mkdirSync(PDIR, { recursive: true });
  const indice = (o) => fs.appendFileSync(path.join(PDIR, "indice.jsonl"), JSON.stringify(o) + "\n");
  const escribir = (nombre, datos) => {
    const f = path.join(PDIR, nombre);
    fs.writeFileSync(f + ".tmp", datos);
    fs.renameSync(f + ".tmp", f);
  };
  let n = 0;
  let presentando = false;
  let presentador = null;
  let desde = null;
  let sinVer = 0;
  let diags = 0;
  let reiniciar = false;
  let errores = 0;
  let sinVideo = 0;
  log("miro la pantalla compartida cuando alguien presente");
  while (!terminado && !fs.existsSync(off)) {
    let r = null;
    try {
      r = await page.evaluate(mirar, { reiniciar });
      reiniciar = false;
      errores = 0;
    } catch (e) {
      if (++errores <= 3) log("no pude mirar la pantalla:", e.message.split("\n")[0]);
    }
    const t = new Date().toISOString();
    if (!(r && r.diag && !r.presentando)) sinVideo = 0;
    if (r && r.presentando) {
      sinVer = 0;
      if (!presentando || (r.presentador && presentador && r.presentador !== presentador)) {
        if (presentando) indice({ t, evento: "fin", presentador });
        presentando = true;
        presentador = r.presentador || presentador;
        desde = t;
        indice({ t, evento: "inicio", presentador });
        meta.presentaciones = (meta.presentaciones || 0) + 1;
        log(`${presentador || "alguien"} empezó a presentar (video ${r.vw}×${r.vh}, recuadro ${r.w}×${r.h}, por ${r.como})`);
        // qué videos había y cuál se eligió (las primeras veces), por si Meet cambia
        if (diags < 10) fs.writeFileSync(path.join(PDIR, `diag-${++diags}.json`), JSON.stringify({ t, ...r.diag }, null, 1));
        if (!r.guardar) reiniciar = true; // la primera imagen de cada presentación se guarda siempre
      }
      presentador = presentador || r.presentador;
      if (r.jpeg) {
        const buf = Buffer.from(r.jpeg, "base64");
        escribir("actual.jpg", buf);
        if (r.guardar && n < MAX_CAPTURAS) {
          const archivo = `${String(++n).padStart(4, "0")}.jpg`;
          fs.writeFileSync(path.join(PDIR, archivo), buf);
          indice({ t, evento: "captura", archivo, presentador, w: r.vw, h: r.vh, cambio: r.dif });
          meta.capturas_pantalla = n;
        }
      }
      escribir("estado.json", JSON.stringify({ presentando: true, presentador, desde, t, capturas: n }));
    } else if (r && r.diag && ++sinVideo === 3 && diags < 10) {
      // Meet dice que alguien presenta pero no encontré su video (3 vueltas seguidas): queda el detalle para corregir
      fs.writeFileSync(path.join(PDIR, `diag-${++diags}.json`), JSON.stringify({ t, sin_video: true, ...r.diag }, null, 1));
      log("Meet dice que alguien presenta pero no encuentro el video:", r.diag.aviso);
    }
    if (presentando && !(r && r.presentando) && ++sinVer >= 2) {
      presentando = false;
      indice({ t, evento: "fin", presentador });
      log(`${presentador || "alguien"} dejó de presentar (${n} capturas en la reunión)`);
      escribir("estado.json", JSON.stringify({ presentando: false, presentador, desde, t, capturas: n }));
      presentador = null;
      reiniciar = true;
    }
    await espera(presentando ? 2000 : 3000);
  }
  if (presentando) indice({ t: new Date().toISOString(), evento: "fin", presentador });
  try {
    escribir("estado.json", JSON.stringify({ presentando: false, t: new Date().toISOString(), capturas: n }));
  } catch {}
}

// 28-nov (prueba de Juan: «haz que vea la cámara»; por ahora sin aviso en el chat): cuando oido.py la pide al contestar un
// «Okey Jerry» (<dir-salida>/pedir-camaras), arma una foto con las cámaras prendidas y el nombre de cada uno
// (camaras.jpg + camaras.json). Fuera de eso no mira las cámaras.
async function fotoCamaras() {
  const PRES = /presentaci[oó]n|presentation/i; // el recuadro de la presentación no es una cámara
  const vistos = new Set();
  const camaras = [];
  for (const v of document.querySelectorAll("video")) {
    if (!v.getBoundingClientRect().width || !v.videoWidth || v.readyState < 2) continue;
    const tile = v.closest("[data-participant-id]");
    const arias = tile ? [...tile.querySelectorAll("[aria-label]")].slice(0, 20).map((e) => e.getAttribute("aria-label")).join(" ") : "";
    if (PRES.test(`${tile?.innerText || ""} ${arias}`)) continue;
    const id = tile?.getAttribute("data-participant-id") || `v${camaras.length}`;
    if (vistos.has(id)) continue;
    vistos.add(id);
    const nombre = (tile?.querySelector("[data-self-name], .zWGUib, .notranslate")?.textContent || "").trim().slice(0, 40);
    camaras.push({ v, nombre });
  }
  if (!camaras.length) return { n: 0, nombres: [] };
  const sel = camaras.slice(0, 9);
  const cols = Math.ceil(Math.sqrt(sel.length));
  const filas = Math.ceil(sel.length / cols);
  const W = 640;
  const H = 360;
  const c = document.createElement("canvas");
  c.width = cols * W;
  c.height = filas * H;
  const x = c.getContext("2d");
  x.fillStyle = "#000";
  x.fillRect(0, 0, c.width, c.height);
  sel.forEach(({ v, nombre }, i) => {
    const cx = (i % cols) * W;
    const cy = Math.floor(i / cols) * H;
    const esc = Math.min(W / v.videoWidth, H / v.videoHeight);
    const w = v.videoWidth * esc;
    const h = v.videoHeight * esc;
    x.drawImage(v, cx + (W - w) / 2, cy + (H - h) / 2, w, h);
    if (nombre) {
      x.font = "bold 22px sans-serif";
      x.fillStyle = "rgba(0,0,0,.65)";
      x.fillRect(cx + 8, cy + H - 42, x.measureText(nombre).width + 16, 34);
      x.fillStyle = "#fff";
      x.fillText(nombre, cx + 16, cy + H - 17);
    }
  });
  const blob = await new Promise((r) => c.toBlob(r, "image/jpeg", 0.85));
  if (!blob) return { n: 0, nombres: [] };
  const b = new Uint8Array(await blob.arrayBuffer());
  let s = "";
  for (let i = 0; i < b.length; i += 0x8000) s += String.fromCharCode.apply(null, b.subarray(i, i + 0x8000));
  return { n: sel.length, nombres: sel.map((e) => e.nombre), jpeg: btoa(s) };
}

async function atenderCamaras(page) {
  const pedido = path.join(out, "pedir-camaras");
  const foto = path.join(out, "camaras.jpg");
  while (!terminado) {
    if (fs.existsSync(pedido)) {
      let r = null;
      try {
        r = await page.evaluate(fotoCamaras);
      } catch (e) {
        log("no pude tomar la foto de las cámaras:", e.message.split("\n")[0]);
      }
      try {
        if (r && r.jpeg) {
          fs.writeFileSync(foto + ".tmp", Buffer.from(r.jpeg, "base64"));
          fs.renameSync(foto + ".tmp", foto);
        } else fs.rmSync(foto, { force: true });
        const n = (r && r.n) || 0;
        fs.writeFileSync(path.join(out, "camaras.json"), JSON.stringify({ t: new Date().toISOString(), n, nombres: (r && r.nombres) || [] }));
        log(`foto de las cámaras: ${n} prendida(s)`);
      } catch (e) {
        log("no pude guardar la foto de las cámaras:", e.message.split("\n")[0]);
      }
      fs.rmSync(pedido, { force: true }); // oido.py espera a que desaparezca
    }
    await espera(80);
  }
}

async function nombresVisibles(page) {
  return page
    .evaluate(() =>
      [
        ...document.querySelectorAll(
          "[data-participant-id] [data-self-name], [data-participant-id] .zWGUib, [data-participant-id] .notranslate",
        ),
      ]
        .map((e) => (e.textContent || "").trim())
        .filter((t) => t && t.length < 60),
    )
    .catch(() => []);
}

(async () => {
  guardar();
  const browser = await chromium.launch({
    executablePath: CHROME,
    headless: false, // Meet rechaza el modo headless; corre dentro de xvfb-run
    ignoreDefaultArgs: ["--enable-automation"], // con esta marca Meet responde "No puedes unirte" a los invitados
    args: [
      "--autoplay-policy=no-user-gesture-required",
      // sin voz: salida falsa que igual consume (y decodifica) el audio remoto; con voz, sale al altavoz virtual
      ...(VOZ ? [] : ["--disable-audio-output"]),
      "--disable-blink-features=AutomationControlled",
      "--no-first-run",
      "--lang=es-419",
    ],
  });
  const ctx = await browser.newContext({
    locale: "es-419",
    // con pantalla, 1920×1080 (como el Xvfb de reunion.py): Meet manda la presentación con más resolución
    viewport: PANTALLA ? { width: 1920, height: 1080 } : { width: 1280, height: 800 },
    userAgent:
      "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0.0.0 Safari/537.36",
    permissions: VOZ ? ["microphone"] : [], // sin cámara; micrófono solo con voz (y apagado salvo cuando habla)
    // Sesión de Google (MEET_SESION, archivo 600): entra como esa cuenta y no hace falta que lo admitan.
    ...(SESION ? { storageState: SESION } : {}),
  });
  meta.cuenta = SESION ? "sesion" : "invitado";
  const pistas = {};
  await ctx.exposeBinding("fxChunk", (_src, idx, b64) => {
    if (!(idx in pistas)) pistas[idx] = fs.openSync(path.join(out, `pista-${idx}.webm`), "a");
    fs.writeSync(pistas[idx], Buffer.from(b64, "base64"));
  });
  await ctx.addInitScript(() => Object.defineProperty(navigator, "webdriver", { get: () => undefined }));
  await ctx.addInitScript(captura);
  const page = await ctx.newPage();
  let fin = async (estado, motivo) => {
    fin = async () => {};
    terminado = true;
    meta.estado = estado;
    meta.motivo = motivo;
    meta.salio_at = new Date().toISOString();
    log("fin:", estado, motivo);
    await page
      .evaluate(() => window.__fxStop && window.__fxStop())
      .catch(() => {});
    meta.audio_bytes = fs.readdirSync(out).filter((n) => /^pista-\d+\.webm$/.test(n)).reduce((t, n) => t + fs.statSync(path.join(out, n)).size, 0);
    meta.participantes = [...new Set(meta.participantes)].filter((x) => !/^[a-z_]+$/.test(x)); // fuera los íconos (mic_off…)
    guardar();
    await page.screenshot({ path: path.join(out, "salida.png") }).catch(() => {});
    await page
      .getByRole("button", { name: RE.salir, includeHidden: true })
      .first()
      .click({ timeout: 3000, force: true })
      .catch(() => {});
    await espera(1000);
    Object.values(pistas).forEach((d) => fs.closeSync(d));
    if (SESION) {
      // guarda las cookies renovadas (solo cookies: storageState navega a cada origen y falla con Google)
      const ck = await ctx.cookies().catch(() => null);
      if (ck && ck.length) fs.writeFileSync(SESION, JSON.stringify({ cookies: ck, origins: [] }), { mode: 0o600 });
    }
    await browser.close().catch(() => {});
  };
  process.on("SIGTERM", () =>
    fin("detenido", "SIGTERM").then(() => process.exit(0)),
  );

  try {
    log("abro", url);
    await page.goto(url, { waitUntil: "domcontentloaded", timeout: 60000 });
    await espera(6000);
    await clic(page, RE.sinMic, 3000);
    await clic(page, /^(Got it|Entendido|Dismiss|Descartar)$/i, 1000);
    const campo = page
      .getByRole("textbox", {
        name: /Your name|Tu nombre|¿Cuál es tu nombre\?|What's your name\?/i,
      })
      .first();
    if (await campo.isVisible({ timeout: 8000 }).catch(() => false))
      await campo.fill(nombre);
    await espera(1000);
    await page.screenshot({ path: path.join(out, "antes-de-entrar.png") });
    // Si la cuenta ya está en la llamada (Juan), Meet solo muestra "Cambiar aquí" (lo sacaría a él): se abre
    // "Otras formas de unirte" y se elige "Unirse aquí también". Nunca se toca "Cambiar aquí".
    if (VOZ) log("micrófono antes de entrar:", await ponerMic(page, false));
    let unido = await clic(page, RE.unirse, 8000);
    // 26-nov: el aviso «Cambia la llamada aquí… Entendido» tapa «Otras formas de unirte»: se cierra antes
    if (!unido) await clic(page, /^(Got it|Entendido|Dismiss|Descartar)$/i, 1500);
    if (!unido && (await clic(page, /Otras formas de unirte|Other ways to join/i, 2000))) {
      await espera(1500);
      unido = await page
        .locator("button, [role=button], [role=menuitem], li")
        .filter({ hasText: /Unirse (aquí )?también|Unirme (aquí )?también|Join (here )?too|Also join/i }) // 26-nov: Meet ahora dice «Unirse también»
        .first()
        .click({ timeout: 4000 })
        .then(() => true)
        .catch(() => false);
    }
    if (!unido) {
      const txt = (await page.innerText("body").catch(() => ""))
        .slice(0, 600)
        .replace(/\s+/g, " ");
      await fin(RE.rechazado.test(txt) ? "rechazado" : "no_pude_entrar", txt);
      process.exit(3);
    }
    meta.estado = "esperando_admision";
    guardar();
    log("pedí entrar; espero que me admitan");
    const limiteAdm = Date.now() + 15 * 60000;
    let rechazos = 0;
    while (true) {
      if (
        await page
          .getByRole("button", { name: RE.salir })
          .first()
          .isVisible({ timeout: 2000 })
          .catch(() => false)
      )
        break;
      const txt = await page.innerText("body").catch(() => "");
      const rech = txt.match(RE.rechazado);
      if (rech) {
        // dos lecturas seguidas con el texto de rechazo (Meet deja textos ocultos que aparecen un instante)
        rechazos = (rechazos || 0) + 1;
        fs.writeFileSync(path.join(out, `espera-${rechazos}.txt`), txt);
        await page.screenshot({ path: path.join(out, `espera-${rechazos}.png`) }).catch(() => {});
        log("texto de rechazo:", JSON.stringify(rech[0]), `(lectura ${rechazos})`);
        if (rechazos >= 2) {
          await fin("rechazado", `no me admitieron: "${rech[0]}"`);
          process.exit(4);
        }
      } else rechazos = 0;
      if (Date.now() > limiteAdm) {
        await fin("sin_admision", "nadie me admitió en 15 min");
        process.exit(5);
      }
      await espera(3000);
    }
    meta.estado = "en_llamada";
    meta.entro_at = new Date().toISOString();
    meta.titulo = await page.title().catch(() => null);
    guardar();
    log("dentro de la llamada");
    if (VOZ) {
      log("micrófono al entrar:", await ponerMic(page, false));
      sincronizarMic(page);
      atenderCamaras(page).catch((e) => log("se cayó la foto de las cámaras:", e.message.split("\n")[0]));
    }
    if (PANTALLA) vigilarPantalla(page).catch((e) => log("se cayó la vigilancia de la pantalla:", e.message.split("\n")[0]));
    await espera(3000);
    await page.screenshot({ path: path.join(out, "dentro.png") });
    await avisarEnChat(page);

    const limite = Date.now() + Number(maxMin) * 60000;
    let soloDesde = null;
    let vistoOtros = false;
    let faltas = 0; // revisiones seguidas sin ver el botón de colgar
    let textoVisto = false;
    while (true) {
      await espera(15000);
      const txt = await page.innerText("body").catch(() => "");
      meta.participantes.push(...(await nombresVisibles(page)));
      const fx = await page.evaluate(() => window.__fx).catch(() => null);
      if (fx) {
        meta.pistas = fx.pistas;
        meta.audio_grabado = fx.bytes;
      }
      guardar();
      if (fs.existsSync(path.join(out, "stop")))
        return await fin("terminada", "me pidieron salir");
      // 26-nov: el bot salió del Daily al minuto, justo cuando entró Juan, sin que la llamada terminara. Antes bastaba
      // un vistazo sin el botón de colgar (o el texto de fin en cualquier parte de la página, chat incluido) para salir.
      // Ahora: el botón se busca aunque un diálogo deje el resto de la página con aria-hidden; si falta, se guarda
      // captura y texto, se cierra cualquier diálogo con Escape y solo se sale si se ve la pantalla de fin o si falta
      // 3 revisiones seguidas (~45 s).
      const enLlamada = await page
        .getByRole("button", { name: RE.salir, includeHidden: true })
        .first()
        .isVisible({ timeout: 1000 })
        .catch(() => false);
      if (enLlamada) {
        if (faltas) log(`volví a ver el botón de colgar después de ${faltas} revisión(es)`);
        faltas = 0;
        if (RE.termino.test(txt) && !textoVisto) {
          textoVisto = true;
          log("texto de fin en la página, pero sigo en la llamada:", JSON.stringify(txt.match(RE.termino)[0]));
          fs.writeFileSync(path.join(out, "texto-fin-en-llamada.txt"), txt);
        }
      } else {
        faltas++;
        log(`no veo el botón de colgar (revisión ${faltas})`);
        fs.writeFileSync(path.join(out, `falta-${faltas}.txt`), txt);
        await page.screenshot({ path: path.join(out, `falta-${faltas}.png`) }).catch(() => {});
        if (RE.termino.test(txt) || faltas >= 3)
          return await fin("terminada", "la llamada terminó o me sacaron");
        await page.keyboard.press("Escape").catch(() => {});
        continue;
      }
      // Cuántos participantes hay (cada uno tiene un [data-participant-id]; el bot cuenta como uno).
      // 26-nov: los grabadores automáticos (Fireflies, Read AI, Otter…) no cuentan como personas. En el Jueves de
      // Novedades se fueron todos menos el de Fireflies y Jerry se quedó 55 min en una llamada vacía.
      const { n, bots } = await page
        .evaluate(() => {
          const BOT = /notetaker|fireflies|read\.?ai|otter|fathom|tl;?dv|grain|krisp|meetgeek|bluedot|avoma|gong|\bbot\b/i;
          const ids = new Map();
          for (const e of document.querySelectorAll("[data-participant-id]")) {
            const id = e.getAttribute("data-participant-id");
            const nombre = (e.querySelector("[data-self-name], .zWGUib, .notranslate")?.textContent || "").trim();
            if (!ids.has(id) || (!ids.get(id) && nombre)) ids.set(id, nombre);
          }
          return { n: ids.size, bots: [...ids.values()].filter((x) => BOT.test(x)).length };
        })
        .catch(() => ({ n: 0, bots: 0 }));
      if (meta.grabadores_n !== bots) {
        meta.grabadores_n = bots;
        if (bots) log(`grabadores automáticos en la llamada: ${bots} (no cuentan como personas)`);
      }
      if (meta.participantes_n !== n) {
        meta.participantes_n = n;
        guardar(); // el oído lo lee para «¿cuántos estamos?»
      }
      vistoOtros = vistoOtros || n >= 2;
      if (RE.solo.test(txt) || n === 1 || (n > 1 && n - bots <= 1)) {
        soloDesde = soloDesde || Date.now();
        // si ya hubo gente y se fueron, la reunión terminó: 2 min; si todavía no llegó nadie, espera 10
        const tope = vistoOtros ? 2 : 10;
        if (Date.now() - soloDesde > tope * 60000) return await fin("terminada", `quedé solo ${tope} min`);
      } else soloDesde = null;
      if (Date.now() > limite)
        return await fin("terminada", `tope de ${maxMin} min`);
    }
  } catch (e) {
    await page
      .screenshot({ path: path.join(out, "error.png") })
      .catch(() => {});
    await fin("error", e.message.split("\n")[0]);
    process.exit(1);
  }
})();
