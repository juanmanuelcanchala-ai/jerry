await paso('Abrir Tags', async () => {
  await page.goto(base + '/tags');
  await ver('Tags');
});
await paso('Abrir el formulario de nueva etiqueta', async () => {
  await page.getByRole('button', { name: /crear/i }).first().click();
  await page.locator('input').first().waitFor();
});
await paso('Crear la etiqueta "QA Fischer"', async () => {
  await page.locator('input').first().fill('QA Fischer');
  await page.getByRole('button', { name: /crear|guardar/i }).last().click();
});
await paso('La etiqueta aparece en la lista', async () => {
  await ver('QA Fischer');
});
