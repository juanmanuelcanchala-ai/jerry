// flujo: nova
// nombre: Nova (una pregunta de solo lectura)
// apps: nova
// url: https://dashboard.funnelchat.app/
// escribe: assistant.funnelchat.app
// crea: una conversación con Nova que empieza con «QA Jerry sint nova <sello>» y pregunta cuántas etiquetas hay (solo
//   lectura: nada hacia contactos ni cambios); al final se borra del historial, junto con restos «QA Jerry sint» de antes
//   (el historial solo se ve con una conversación abierta).
const PREGUNTA = `${nombreQA("nova")}: ¿cuántas etiquetas tengo en mi cuenta? Respóndeme solo con el número. No crees, cambies ni envíes nada.`;
const BORRAR_QA = /^(Borrar|Delete) "QA Jerry sint/i;
const itemQA = () => page.locator("li", { hasText: RE_PREFIJO });
const botonesQA = () => page.getByRole("button", { name: BORRAR_QA });
let pregunto = false;

async function borrarDelHistorial() {
  let n = 0;
  for (let i = 0; i < 8; i++) {
    const antes = await botonesQA().count();
    if (!antes) break;
    await botonesQA().first().click({ force: true }); // en pantallas anchas aparece al pasar el mouse
    const d = dialogo();
    if (await d.isVisible().catch(() => false)) await boton(/^(Borrar|Eliminar|Delete)/i, d).click();
    n++;
    await hasta(async () => (await botonesQA().count()) < antes, 15000, 1000, null,
      "la conversación borrada sigue en el historial");
  }
  return n;
}

await paso("Abre el inicio con Nova", async () => {
  await visible(/¿cómo te ayudo\?|how can I help/i, 30000);
  await visible(page.locator("main textarea").first());
});
try {
  await paso("Le pregunta a Nova cuántas etiquetas hay (solo lectura)", async () => {
    const caja = page.locator("main textarea").first();
    await caja.fill(PREGUNTA);
    await caja.press("Enter");
    pregunto = true;
    await hasta(async () => (await itemQA().count()) > 0, 30000, 1500, null, "la pregunta no quedó en el historial");
  });
  await paso("Nova contesta con un número", async () => {
    await hasta(async () => {
      const t = (await itemQA().first().innerText()).replace(/\s+/g, " ");
      return /·\s*\D{0,40}\d+/.test(t);
    }, 120000, 3000, null, "Nova no contestó con un número en 2 min");
    console.log("Nova:", (await itemQA().first().innerText()).replace(/\s+/g, " ").split("·").pop().trim().slice(0, 80));
  });
} finally {
  await paso("Borra la conversación (y restos «QA Jerry sint») del historial", async () => {
    if (!pregunto) return; // no se abrió ninguna conversación: no hay nada que borrar
    const n = await borrarDelHistorial();
    if (n > 1) console.log(`restos: borré ${n - 1} conversación(es) QA Jerry sint de antes`);
    if (!n) throw new Error("no encontré la conversación en el historial para borrarla");
  });
}
