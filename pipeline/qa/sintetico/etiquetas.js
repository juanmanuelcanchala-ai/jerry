// flujo: etiquetas
// nombre: Etiquetas (crear, editar y borrar)
// apps: conversations
// url: https://conversations.funnelchat.app/tags
// escribe: /v1/tags
// crea: una etiqueta «QA Jerry sint etiqueta <sello>» sin contactos; la renombra y la borra.
const URL_TAGS = "https://conversations.funnelchat.app/tags";
const NOMBRE = nombreQA("etiqueta");
const EDITADA = NOMBRE + " ed";
const BUSCA = /Busca una etiqueta|Search for a tag/i;
const buscarRestos = () => buscarEnLista(BUSCA, QA_PREFIJO);

await paso("Lista las etiquetas", async () => {
  await visible(titulo(/^(Etiquetas|Tags)$/));
  await visible(boton(/Crear etiqueta|Create tag/i));
});
await paso("Limpia restos «QA Jerry sint» de una corrida cortada", async () => {
  await buscarRestos();
  const n = await borrarFilas(
    RE_PREFIJO,
    /Eliminar etiqueta|Delete tag/i,
    buscarRestos,
  );
  if (n) console.log(`restos: borré ${n} etiqueta(s) QA Jerry sint de antes`);
});
try {
  await paso(`Crea la etiqueta «${NOMBRE}»`, async () => {
    await ir(URL_TAGS, titulo(/^(Etiquetas|Tags)$/));
    await boton(/Crear etiqueta|Create tag/i).click();
    const d = dialogo();
    await d.locator("#tag-name").fill(NOMBRE);
    await d
      .locator("#tag-description")
      .fill("Etiqueta de prueba del QA sintético de Jerry; se borra sola.");
    await boton(/^(Crear etiqueta|Create tag)$/i, d).click();
    await d.waitFor({ state: "hidden", timeout: 20000 });
    await buscarEnLista(BUSCA, NOMBRE);
    await hasta(
      async () => (await filas(NOMBRE).count()) === 1,
      20000,
      1500,
      () => buscarEnLista(BUSCA, NOMBRE),
      "la etiqueta creada no aparece en la lista",
    );
  });
  await paso("La renombra", async () => {
    const f = filas(NOMBRE).first();
    await f.hover();
    await iconoEditar(f).click();
    const d = dialogo();
    await d.locator("#tag-name").fill(EDITADA);
    await boton(/Guardar cambios|Save changes/i, d).click();
    await d.waitFor({ state: "hidden", timeout: 20000 });
    await buscarEnLista(BUSCA, EDITADA);
    await hasta(
      async () => (await filas(EDITADA).count()) === 1,
      20000,
      1500,
      () => buscarEnLista(BUSCA, EDITADA),
      "no se ve el nombre nuevo",
    );
  });
} finally {
  await paso("Borra la etiqueta creada", async () => {
    await ir(URL_TAGS, titulo(/^(Etiquetas|Tags)$/));
    await buscarRestos();
    await borrarFilas(
      RE_PREFIJO,
      /Eliminar etiqueta|Delete tag/i,
      buscarRestos,
    );
  });
}
