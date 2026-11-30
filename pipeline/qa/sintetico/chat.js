// flujo: chat
// nombre: Bandeja de chat (listar y abrir una conversación, sin escribir)
// apps: conversations
// url: https://chat-v2.funnelchat.app/
// crea: nada. Solo abre una conversación YA LEÍDA (abrir una no leída le marcaría el visto al contacto) y no escribe.
const items = () => page.locator("article[role=button]");
const nombreDe = async (a) => (await a.innerText()).split("\n")[0].trim();
const bandeja = (re) => page.getByRole("button", { name: re }).first();

let elegido = null;
await paso("Carga la bandeja con conversaciones", async () => {
  await hasta(
    async () => (await items().count()) > 0,
    30000,
    1000,
    null,
    "la bandeja no muestra conversaciones",
  );
});
await paso("Abre una conversación ya leída, sin escribir", async () => {
  // las no leídas, desde la bandeja «No leídos», para no abrir ninguna de esas
  const noLeidas = new Set();
  const nl = bandeja(/^(No leídos|Unread)\b/i);
  if (await nl.count()) {
    await nl.click();
    await esperar(2500);
    for (let i = 0; i < Math.min(await items().count(), 40); i++)
      noLeidas.add(await nombreDe(items().nth(i)));
    await bandeja(/^(Todos|All)\b/i).click();
    await hasta(
      async () => (await items().count()) > 0,
      20000,
      1000,
      null,
      "la bandeja «Todos» quedó vacía",
    );
  }
  const n = await items().count();
  for (let i = n - 1; i >= 0; i--) {
    const a = items().nth(i);
    const nom = await nombreDe(a);
    if (
      !noLeidas.has(nom) &&
      !/\n\s*\d+\s*$/.test((await a.innerText()).trim())
    ) {
      elegido = { i, nom };
      break;
    }
  }
  if (!elegido)
    throw new Error(`las ${n} conversaciones están sin leer: no abro ninguna`);
  await items().nth(elegido.i).click();
  await hasta(
    async () => /chat-v2\.funnelchat\.app\/\d+/.test(page.url()),
    20000,
    500,
    null,
    "no abrió la conversación",
  );
  await visible(page.locator("textarea"), 20000); // la caja de respuesta se ve, pero no se toca
});
await paso("Busca la conversación por nombre", async () => {
  if (!elegido) throw new Error("no hubo conversación para buscar");
  const caja = page
    .getByPlaceholder(/Buscar conversaci|Search conversation/i)
    .first();
  if (!(await caja.isVisible().catch(() => false))) {
    await page.goto("https://chat-v2.funnelchat.app/", {
      waitUntil: "domcontentloaded",
    });
    await caja.waitFor({ state: "visible", timeout: 20000 });
  }
  const termino = elegido.nom
    .replace(/[^\p{L}\p{N} +]/gu, "")
    .slice(0, 14)
    .trim();
  await caja.fill(termino);
  await hasta(
    async () => {
      const n = await items().count();
      for (let i = 0; i < n; i++)
        if ((await nombreDe(items().nth(i))).includes(termino.split(" ")[0]))
          return true;
      return false;
    },
    20000,
    1000,
    null,
    "la búsqueda por nombre no trajo la conversación abierta",
  );
});
