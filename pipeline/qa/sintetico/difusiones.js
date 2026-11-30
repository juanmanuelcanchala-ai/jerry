// flujo: difusiones
// nombre: Envíos masivos (listar y abrir el formulario, sin guardar ni enviar)
// apps: conversations
// url: https://conversations.funnelchat.app/broadcasts
// crea: nada. Abre el formulario de un envío masivo, escribe el nombre y sale con «Cancelar»: no guarda borrador ni
//   programa nada (un envío masivo le llega a contactos reales).
const TITULO = /^(Envíos masivos|Broadcasts)$/;
await paso("Lista los envíos masivos", async () => {
  await visible(titulo(TITULO));
  await visible(boton(/Crear envío masivo|Create broadcast/i));
});
await paso("Abre el formulario de un envío masivo nuevo", async () => {
  await boton(/Crear envío masivo|Create broadcast/i).click();
  await hasta(async () => /\/broadcasts\/create/.test(page.url()), 20000, 500, null, "no abrió el formulario");
  await visible(/Nuevo envío masivo|New broadcast/i);
  for (const s of [/Mensaje|Message/, /Audiencia|Audience/, /Programación|Schedul/]) await visible(page.getByText(s));
  await page.getByPlaceholder(/Promo/i).first().fill(nombreQA("difusion"));
});
await paso("Sale con «Cancelar» sin guardar", async () => {
  await boton(/^(Cancelar|Cancel)$/i).click();
  // puede preguntar si descarta los cambios
  const d = dialogo();
  if (await d.isVisible().catch(() => false)) {
    const salir = d.getByRole("button", { name: /Descartar|Salir|Discard|Leave|Sí|Yes/i }).first();
    if (await salir.count()) await salir.click();
  }
  await hasta(async () => !/\/broadcasts\/create/.test(page.url()), 15000, 500, null, "no salió del formulario");
  await visible(titulo(TITULO));
  if (await page.getByText(RE_PREFIJO).count()) throw new Error("quedó un envío masivo «QA Jerry sint» en la lista");
});
