// flujo: configuracion
// nombre: Configuración, números y plan (solo ver)
// apps: accounts
// url: https://accounts.funnelchat.app/profile
// crea: nada. No edita el perfil, no conecta ni desconecta números y no toca el plan (los pagos además están cortados:
//   Stripe no carga y eso es esperado).
await paso("Abre el perfil", async () => {
  await visible(titulo(/^(Perfil|Profile)$/), 30000);
  await visible(page.getByText(/Datos personales|Personal (data|information)/i).first());
});
await paso("Abre los números de WhatsApp", async () => {
  await ir("https://devices.funnelchat.app/", titulo(/Números de WhatsApp|WhatsApp numbers/i));
  await visible(page.getByText(/\d+ números?|\d+ numbers?/i).first());
});
await paso("Abre Facturación y consumo (solo ver el plan)", async () => {
  await ir("https://accounts.funnelchat.app/billing", page.getByText(/Facturación y consumo|Billing/i).first());
  await visible(page.getByText(/Tu plan|Your plan|próximo cobro|next (charge|payment)/i).first());
});
