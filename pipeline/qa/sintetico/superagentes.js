// flujo: superagentes
// nombre: Superagentes (listar y abrir la configuración)
// apps: super-agents
// url: https://aiagents.funnelchat.app/
// crea: nada. No usa «Probar» (gasta mensajes de IA) ni cambia la configuración.
await paso("Lista los superagentes", async () => {
  await visible(titulo(/^(Superagentes|Superagents|Super agents)$/i), 30000);
  await visible(boton(/Crear Superagente|Create (Super ?agent)/i));
});
await paso("Abre la configuración de un superagente", async () => {
  const conf = page.getByText(/^(Configurar|Configure|Settings)$/).first();
  if (!(await conf.count())) throw new Error("no hay superagentes para abrir (falta el «QA – Agente ventas» de la cuenta)");
  await conf.click();
  await hasta(async () => /\/ai-agents\/\d+/.test(page.url()), 20000, 500, null, "no abrió el superagente");
  await visible(page.getByRole("tab").first().or(page.getByText(/^(Prompt|Instrucciones|Instructions)$/).first()));
});
