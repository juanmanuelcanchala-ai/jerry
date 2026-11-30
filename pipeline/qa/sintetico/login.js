// flujo: login
// nombre: Login e inicio
// apps: accounts
// url: https://dashboard.funnelchat.app/
// crea: nada. qa-prod.sh entra por login.funnelchat.app con la cuenta de QA (si no puede, sale 3 y el corredor lo
//   cuenta como falla de este flujo); aquí se ve que el inicio cargó con la sesión y el menú.
await paso("Entra con la cuenta de QA y ve el inicio", async () => {
  await visible(/¿cómo te ayudo\?|how can I help/i, 30000);
});
await paso("El menú muestra las secciones principales", async () => {
  for (const s of [/^Chat$/, /^(Contactos|Contacts)$/, /^(Métricas|Metrics)$/, /^(Configuración|Settings)$/])
    await visible(page.getByText(s));
});
