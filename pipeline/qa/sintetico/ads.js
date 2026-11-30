// flujo: ads
// nombre: Ads (abrir la bienvenida)
// apps: ads
// url: https://ads.funnelchat.app/
// crea: nada. No toca «Empezar» (arma una campaña en Meta).
await paso("Abre Funnelchat Ads", async () => {
  await visible(page.getByText(/Funnelchat Ads/i).first(), 30000);
  await visible(boton(/^(Empezar|Start|Get started)$/i).or(page.getByText(/Paso 1|Step 1/i).first()));
});
