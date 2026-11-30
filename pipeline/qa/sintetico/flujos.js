// flujo: flujos
// nombre: Automatizaciones (listar, abrir el editor, crear una vacía y borrarla)
// apps: conversations
// url: https://conversations.funnelchat.app/flow
// escribe: /v1/flows, filemanager
// crea: una automatización vacía «QA Jerry sint flujo <sello>» (sin disparador ni pasos: queda como borrador y nunca
//   se activa, así que no le escribe a nadie) y la borra.
const URL_FLOW = "https://conversations.funnelchat.app/flow";
const NOMBRE = nombreQA("flujo");
const TITULO = /^(Automatizaciones|Automations)$/;
const BORRAR = /^(Eliminar|Delete)/i;

// La fila de una automatización se abre con «Detalles»; el borrado está en su menú «Más acciones» (⋮)
async function borrarFlujos() {
  let n = 0;
  for (let i = 0; i < 6; i++) {
    await ir(URL_FLOW, titulo(TITULO));
    await esperar(1500);
    const f = filas(RE_PREFIJO);
    if (!(await f.count())) break;
    const antes = await f.count();
    await f
      .first()
      .getByRole("button", { name: /Detalles|Details/i })
      .click();
    const mas = page
      .getByRole("button", { name: /Más acciones|More actions/i })
      .first();
    await mas.waitFor({ state: "visible", timeout: 15000 });
    await mas.click();
    await page
      .getByRole("menuitem", { name: /^(Eliminar|Delete)$/i })
      .first()
      .click();
    const d = dialogo();
    await d.waitFor({ state: "visible", timeout: 15000 });
    await boton(BORRAR, d).click();
    await d.waitFor({ state: "hidden", timeout: 20000 }).catch(() => {});
    n++;
    await hasta(
      async () => {
        await ir(URL_FLOW, titulo(TITULO));
        await esperar(1000);
        return (await filas(RE_PREFIJO).count()) < antes;
      },
      25000,
      1000,
      null,
      "la automatización borrada sigue en la lista",
    );
  }
  return n;
}

await paso("Lista las automatizaciones", async () => {
  await visible(titulo(TITULO));
  await visible(boton(/Crear automatización|Create automation/i));
});
await paso("Limpia restos «QA Jerry sint» de una corrida cortada", async () => {
  const n = await borrarFlujos();
  if (n)
    console.log(`restos: borré ${n} automatización(es) QA Jerry sint de antes`);
});
try {
  await paso("Abre el editor de una automatización nueva", async () => {
    if (!(await titulo(TITULO).isVisible())) await ir(URL_FLOW, titulo(TITULO));
    await boton(/Crear automatización|Create automation/i).click();
    await hasta(
      async () => /\/flow\/board/.test(page.url()),
      20000,
      500,
      null,
      "no abrió el editor",
    );
    await visible(page.getByPlaceholder(/título|title/i));
    await visible(boton(/Guardar automatización|Save automation/i));
  });
  await paso(
    `Guarda la automatización vacía «${NOMBRE}» (borrador, sin disparador)`,
    async () => {
      await page
        .getByPlaceholder(/título|title/i)
        .first()
        .fill(NOMBRE);
      await boton(/Guardar automatización|Save automation/i).click();
      // resumen antes de guardar: «¿Guardar automatización?» con el botón Guardar
      const d = dialogo();
      await d.waitFor({ state: "visible", timeout: 15000 });
      await boton(
        /^(Guardar( automatización)?|Save( automation)?)$/i,
        d,
      ).click();
      await visible(/Automatización guardada|Automation saved/i, 25000);
    },
  );
  await paso("La automatización aparece en la lista", async () => {
    await hasta(
      async () => {
        await ir(URL_FLOW, titulo(TITULO));
        await esperar(1200);
        return (await filas(NOMBRE).count()) === 1;
      },
      30000,
      1000,
      null,
      "la automatización guardada no aparece en la lista",
    );
  });
} finally {
  await paso("Borra la automatización creada", async () => {
    await borrarFlujos();
    await ir(URL_FLOW, titulo(TITULO));
    await esperar(1500);
    if (await filas(RE_PREFIJO).count())
      throw new Error("quedó una automatización «QA Jerry sint» en la lista");
  });
}
