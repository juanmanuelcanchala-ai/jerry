// flujo: campos
// nombre: Campos personalizados (crear, editar y borrar)
// apps: conversations
// url: https://conversations.funnelchat.app/custom-fields
// escribe: /v1/custom-fields
// crea: un campo de texto «QA Jerry sint campo <sello>»; lo renombra y lo borra.
const URL_CAMPOS = "https://conversations.funnelchat.app/custom-fields";
const NOMBRE = nombreQA("campo");
const EDITADO = NOMBRE + " ed";
const BUSCA = /Buscar por nombre|Search by name/i;
const TITULO = /^(Campos personalizados|Custom fields)$/;
const BORRAR = /^(Eliminar campo|Delete field)$/i;
const buscarRestos = () => buscarEnLista(BUSCA, QA_PREFIJO);
// Con la lista vacía no hay buscador: se mira la tabla tal cual
const hayBuscador = async () =>
  (await page.getByPlaceholder(BUSCA).count()) > 0;
const filtrar = async (t) => {
  if (await hayBuscador()) await buscarEnLista(BUSCA, t);
};

await paso("Lista los campos personalizados", async () => {
  await visible(titulo(TITULO));
  await visible(boton(/Crear campo|Create field/i));
});
await paso("Limpia restos «QA Jerry sint» de una corrida cortada", async () => {
  await filtrar(QA_PREFIJO);
  const n = await borrarFilas(RE_PREFIJO, BORRAR, () => filtrar(QA_PREFIJO));
  if (n) console.log(`restos: borré ${n} campo(s) QA Jerry sint de antes`);
});
try {
  await paso(`Crea el campo «${NOMBRE}» (texto)`, async () => {
    await ir(URL_CAMPOS, titulo(TITULO));
    await boton(/Crear campo|Create field/i).click();
    const d = dialogo();
    await d.locator("#cf-name").fill(NOMBRE);
    await d
      .locator("#cf-description")
      .fill("Campo de prueba del QA sintético de Jerry; se borra solo.");
    await boton(/^(Crear campo|Create field)$/i, d).click();
    await d.waitFor({ state: "hidden", timeout: 20000 });
    await hasta(
      async () => {
        await filtrar(NOMBRE);
        return (await filas(NOMBRE).count()) === 1;
      },
      25000,
      1500,
      null,
      "el campo creado no aparece en la lista",
    );
  });
  await paso("Lo renombra", async () => {
    const f = filas(NOMBRE).first();
    await f.hover();
    await iconoEditar(f).click();
    const d = dialogo();
    await d.locator("#cf-name").fill(EDITADO);
    await boton(/Guardar cambios|Save changes/i, d).click();
    await d.waitFor({ state: "hidden", timeout: 20000 });
    await hasta(
      async () => {
        await filtrar(EDITADO);
        return (await filas(EDITADO).count()) === 1;
      },
      25000,
      1500,
      null,
      "no se ve el nombre nuevo",
    );
  });
} finally {
  await paso("Borra el campo creado", async () => {
    await ir(URL_CAMPOS, titulo(TITULO));
    await filtrar(QA_PREFIJO);
    await borrarFilas(RE_PREFIJO, BORRAR, () => filtrar(QA_PREFIJO));
  });
}
