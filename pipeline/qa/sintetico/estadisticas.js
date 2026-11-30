// flujo: estadisticas
// nombre: Métricas (tablero)
// apps: stats
// url: https://stats.funnelchat.app/
// crea: nada. No le pide gráficos a Nova ni agrega tarjetas.
await paso("Abre Métricas", async () => {
  await visible(titulo(/^(Métricas|Metrics)$/), 30000);
  await visible(boton(/Agregar gráfico|Add chart/i));
});
await paso("Muestra el tablero o las sugerencias", async () => {
  await visible(page.getByText(/Tablero|Dashboard|Crea tu primer panel|Create your first/i).first());
});
