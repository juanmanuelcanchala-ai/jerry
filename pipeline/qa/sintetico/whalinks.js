// flujo: whalinks
// nombre: Whalinks (crear y borrar un enlace)
// apps: conversations, whalinks
// url: https://conversations.funnelchat.app/whalinks
// escribe: /api/whalinks
// crea: un enlace «QA Jerry sint whalink <sello>» al número de Cloud API de la cuenta; nadie lo abre y se borra.
const URL_WL = "https://conversations.funnelchat.app/whalinks";
const NOMBRE = nombreQA("whalink");
const TITULO = /^Whalinks$/;
const BORRAR = /^(Eliminar enlace|Delete link)$/i;
const BUSCA = /Busca|Search/i;
const filtrar = async (t) => {
  const caja = page.getByPlaceholder(BUSCA).first();
  if (await caja.count()) await buscarEnLista(BUSCA, t);
};

await paso("Lista los whalinks", async () => {
  await visible(titulo(TITULO));
  await visible(boton(/Crear (primer )?enlace|Create (first )?link/i));
});
await paso("Limpia restos «QA Jerry sint» de una corrida cortada", async () => {
  await filtrar(QA_PREFIJO);
  const n = await borrarFilas(RE_PREFIJO, BORRAR, () => filtrar(QA_PREFIJO));
  if (n) console.log(`restos: borré ${n} whalink(s) QA Jerry sint de antes`);
});
try {
  await paso(`Crea el enlace «${NOMBRE}»`, async () => {
    await ir(URL_WL + "/create", "css=#whalink-name");
    // selector de números (popover): el primero que se puede elegir y está conectado
    await boton(/Selecciona un número|Select a number/i).click();
    const opcion = page
      .locator('[data-radix-popper-content-wrapper] div[aria-disabled="false"]')
      .filter({ hasText: /Conectado|Connected/ })
      .last();
    await opcion.waitFor({ state: "visible", timeout: 15000 });
    console.log(
      "número elegido:",
      (await opcion.innerText()).replace(/\s+/g, " ").slice(0, 60),
    );
    await opcion.click();
    await page.locator("#whalink-name").fill(NOMBRE);
    await page
      .locator("#whalink-text")
      .fill("Hola, esto es una prueba del QA sintético (no se envía).");
    await boton(/^(Crear enlace|Create link)$/i).click();
    await hasta(
      async () => !/\/whalinks\/create/.test(page.url()),
      20000,
      1000,
      null,
      "el formulario no se cerró al crear",
    );
    await ir(URL_WL, titulo(TITULO));
    await hasta(
      async () => {
        await filtrar(NOMBRE);
        return (await filas(NOMBRE).count()) === 1;
      },
      25000,
      1500,
      null,
      "el enlace creado no aparece en la lista",
    );
  });
} finally {
  await paso("Borra el enlace creado", async () => {
    await ir(URL_WL, titulo(TITULO));
    await filtrar(QA_PREFIJO);
    await borrarFilas(RE_PREFIJO, BORRAR, () => filtrar(QA_PREFIJO));
  });
}
