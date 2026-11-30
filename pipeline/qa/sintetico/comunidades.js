// flujo: comunidades
// nombre: Grupos y comunidades (campañas, mensajes programados y grupos, solo ver)
// apps: communities
// url: https://communities.funnelchat.app/campaigns
// crea: nada. Mira las listas y abre los formularios de campaña y de mensaje programado sin guardar (no programa envíos).
await paso("Lista las campañas", async () => {
  await visible(titulo(/^(Campañas|Campaigns)$/));
  await visible(boton(/Crear campaña|Create campaign/i));
});
await paso("Abre el formulario de campaña sin guardar", async () => {
  await boton(/Crear campaña|Create campaign/i).click();
  await hasta(async () => /\/campaigns\/create/.test(page.url()), 20000, 500, null, "no abrió el formulario de campaña");
  await hasta(async () => (await page.locator("input, textarea").count()) > 0, 20000, 1000, null, "el formulario no tiene campos");
});
await paso("Lista los mensajes programados", async () => {
  await ir("https://communities.funnelchat.app/messages", titulo(/^(Mensajes programados|Scheduled messages)$/));
  await visible(boton(/Nuevo mensaje|New message/i));
});
await paso("Abre el formulario de mensaje programado sin guardar", async () => {
  await boton(/Nuevo mensaje|New message/i).click();
  await hasta(async () => /\/messages\/create/.test(page.url()), 20000, 500, null, "no abrió el formulario de mensaje");
  await hasta(async () => (await page.locator("input, textarea, [contenteditable=true]").count()) > 0, 20000, 1000, null,
    "el formulario no tiene campos");
});
await paso("Lista los grupos y comunidades", async () => {
  await ir("https://communities.funnelchat.app/groups", titulo(/Grupos|Groups/));
  await visible(boton(/^(Importar|Import)$/i));
  const n = await page.locator("table tbody tr:has(td + td)").count();
  console.log(`grupos en la cuenta: ${n}`);
});
