// flujo: contactos
// nombre: Contactos (listar, buscar, importar uno y borrarlo)
// apps: conversations
// url: https://conversations.funnelchat.app/contacts
// escribe: contacts-sync, contacts/import, filemanager, contacts/delete, contacts/\d+
// crea: un contacto «QA Jerry sint contacto <sello en letras>» importado desde un CSV de una fila, con un número de
//   ficción +1 202 555 01xx (la serie 555-01xx de Norteamérica está reservada para ficción: no es de nadie). No se le
//   escribe, no lleva etiquetas (no dispara automatizaciones) y se borra al final. El nombre va sin números porque la
//   importación borra los nombres con 3 dígitos o más; se reconoce por el teléfono, y todo lo de +1 202 555 01xx es del QA.
const URL_CONTACTOS = "https://conversations.funnelchat.app/contacts";
const NOMBRE = `${QA_PREFIJO} contacto ${selloLetras()}`;
const RANGO = "+120255501";
const RANGO_BUSCA = RANGO.slice(1); // el buscador no encuentra nada si el teléfono lleva «+»
const RE_RANGO = /\+?1\s?202\s?555\s?01\d\d/;
const TELEFONO = RANGO + String(QA_NUM).padStart(2, "0").slice(-2);
const TITULO = /^(Contactos|Contacts)$/;
const BUSCA = /Buscar por contacto|Search by contact/i;
const BORRAR = /Confirmar eliminación|Confirm deletion/i;
const buscar = (t) => buscarEnLista(BUSCA, t);
const datos = () => page.locator("table tbody tr:has(td + td)");

await paso("Lista los contactos", async () => {
  await visible(titulo(TITULO));
  await hasta(
    async () => (await datos().count()) > 0,
    25000,
    1000,
    null,
    "la tabla de contactos no muestra filas",
  );
});
await paso("Busca un contacto por nombre", async () => {
  // el primer contacto con nombre (los «Sin nombre» no sirven para buscar)
  let nombre = null;
  const n = Math.min(await datos().count(), 25);
  for (let i = 0; i < n && !nombre; i++) {
    const t = (await datos().nth(i).innerText()).replace(/\s+/g, " ").trim();
    if (/^(Sin nombre|No name)\b/i.test(t)) continue;
    nombre = (t.match(/^([A-Za-zÁÉÍÓÚáéíóúÑñ]{3,})/) || [null, null])[1];
  }
  if (!nombre) throw new Error("no hay contactos con nombre para buscar");
  await buscar(nombre);
  await hasta(
    async () => (await filas(new RegExp(nombre, "i")).count()) > 0,
    20000,
    1500,
    () => buscar(nombre),
    "la búsqueda por nombre no devolvió el contacto",
  );
});
await paso(
  "Limpia restos del QA (teléfonos +1 202 555 01xx) de una corrida cortada",
  async () => {
    await buscar(RANGO_BUSCA);
    const n = await borrarFilas(RE_RANGO, BORRAR, () => buscar(RANGO_BUSCA));
    if (n) console.log(`restos: borré ${n} contacto(s) del QA de antes`);
  },
);
let importado = false;
try {
  await paso(
    `Importa el contacto «${NOMBRE}» desde un CSV (sin escribirle)`,
    async () => {
      await ir(URL_CONTACTOS, titulo(TITULO));
      await boton(/^(Importar contactos|Import contacts)$/i).click();
      const d = dialogo();
      await d.waitFor({ state: "visible", timeout: 15000 });
      const csv = `Nombre,Correo,Telefono\n${NOMBRE},,${TELEFONO}\n`;
      await d.locator("input[type=file]").setInputFiles({
        name: "qa-jerry-sintetico.csv",
        mimeType: "text/csv",
        buffer: Buffer.from(csv, "utf8"),
      });
      // subida y análisis del CSV: mientras tanto el botón dice «Analizando…»
      await hasta(
        async () => (await d.innerText()).includes("qa-jerry-sintetico.csv"),
        30000,
        1000,
        null,
        "el CSV no se subió",
      );
      const importar = d
        .getByRole("button", {
          name: /^(Importar contactos|Import contacts)$/i,
        })
        .first();
      await hasta(
        async () => await importar.isEnabled(),
        60000,
        1000,
        null,
        "el análisis del CSV no terminó",
      );
      await importar.click();
      // si detectara columnas extra pediría confirmar: no debería (solo columnas base), pero se acepta igual
      const confirmar = boton(/Confirmar e importar|Confirm and import/i, d);
      if (await confirmar.isVisible().catch(() => false))
        await confirmar.click();
      // si la importación sale bien, el diálogo se cierra solo
      const cerrado = await d.waitFor({ state: "hidden", timeout: 30000 }).then(
        () => true,
        () => false,
      );
      if (!cerrado)
        throw new Error(
          "el diálogo no se cerró: la importación no salió" +
            (rechazos.length ? ` (${rechazos.at(-1)})` : ""),
        );
      importado = true;
    },
  );
  await paso(
    "El contacto importado aparece al buscarlo, con su nombre",
    async () => {
      await hasta(
        async () => {
          await buscar(TELEFONO.slice(1));
          return (await filas(RE_PREFIJO).count()) === 1;
        },
        120000,
        4000,
        null,
        "el contacto importado no apareció con su nombre en 2 min (busqué por el teléfono)",
      );
    },
  );
  await paso("Abre la ficha del contacto y la cierra sin guardar", async () => {
    const f = filas(RE_PREFIJO).first();
    await f.hover();
    await iconoEditar(f).click();
    const d = dialogo();
    await d.waitFor({ state: "visible", timeout: 15000 });
    // nombre y teléfono están en los campos del formulario (no en el texto)
    await hasta(async () => {
      const valores = (await d.locator("input").evaluateAll((xs) => xs.map((x) => x.value))).join(" ");
      return RE_PREFIJO.test(valores) && /202\D?555/.test(valores);
    }, 15000, 1000, null, "la ficha no muestra el nombre y el teléfono del contacto");
    await boton(/^(Cancelar|Cancel)$/i, d).click();
    await d.waitFor({ state: "hidden", timeout: 10000 });
  });
} finally {
  await paso("Borra el contacto importado", async () => {
    await ir(URL_CONTACTOS, titulo(TITULO));
    await buscar(RANGO_BUSCA);
    // el diálogo de borrado dice cuántos van en el mes (hay un tope por plan): queda en el registro
    const n = await borrarFilas(RE_RANGO, BORRAR, () => buscar(RANGO_BUSCA), 8, async (d) => {
      const uso = ((await d.innerText()).match(/\d+\s*\/\s*\d+/) || [""])[0];
      if (uso) console.log(`contactos borrados este mes: ${uso}`);
    });
    if (!n && importado) throw new Error("no encontré el contacto importado para borrarlo");
  });
}
