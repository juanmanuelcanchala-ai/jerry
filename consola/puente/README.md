# El puente de hermes hacia la Torre de los VPS

Un proceso en hermes (jerry-2) que **lee** el estado local de la operación de Jerry 2.0 y lo **empuja** por HTTPS a la
Torre, y que cada 15 s **pregunta** si hay órdenes y ejecuta solo las de una lista cerrada. Nada entra al VPS desde
internet. Python 3.13, solo biblioteca estándar.

## Piezas

| Archivo                | Qué es                                                                                     |
| ---------------------- | ------------------------------------------------------------------------------------------ |
| `puente.py`            | Todo el puente (lectores, lotes, condiciones, cliente HTTPS, ejecutor de órdenes, modos)   |
| `test_puente.py`       | Pruebas de la lógica (`python3 -m unittest`): no usan la red ni el hermes de verdad        |
| `jerry-puente.service` | Unidad de usuario: `Restart=always`, `Nice=10`, `CPUQuota=25%`, `MemoryMax=300M`           |
| `instalar.sh`          | Copia a `~/jerry-console/puente/`, instala y habilita la unidad; sin secreto no la arranca |

## Ritmo

| Cada  | Qué hace                                                                                                                                                                                                               |
| ----- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 15 s  | `GET /api/v1/ops/ordenes`, ejecuta, informa. Eventos y comentarios nuevos del kanban por cursor, con sus tarjetas y los avisos «Listo» / «Bloqueada». Líneas nuevas de `novedades.jsonl` (actividad `novedad` y sus avisos, ver «Novedades») |
| 60 s  | Fotos de `state/flota/*.json` (si cambió su `ts`), `produccion.jsonl` y `trazas.jsonl` desde el cursor (actividad, avisos y pasos de los ciclos), asientos de Claude (avisos de cambio), estados chicos (solo los que cambiaron, entre ellos `reuniones`), condiciones (si cambiaron; igual cada 10 min) y el latido |
| 30 s  | Transcripciones en vivo (bloque «sesiones», desde 1.5.0): lo nuevo de los JSONL de Claude Code, de las reuniones no privadas y del chat de WhatsApp de cada encargo, a `POST /api/v1/ops/sesiones` (ver «Sesiones») |
| 300 s | `merge-auto.json` (diff por clave: reenvía las tarjetas cuyo merge cambió), `specs.json` (solo si cambió su mtime), todas las tarjetas vivas, PRs abiertos por `gh api graphql`, `sesiones.jsonl` y los estados lentos |

Los cursores solo avanzan cuando la Torre responde 200 a todos los lotes de la vuelta. Red caída o 5xx: reintento a los
5, 10, 20, 40, 80, 160 y 300 s. 401/403: se anota y se esperan 5 min. Un lote que el esquema rechaza (422) se reintenta
dos veces y al tercero se descarta y queda escrito en el log (`LOTE DESCARTADO`), para no trabar todo lo demás.

**Condiciones de merge-auto** (desde 1.3.3, 26-nov): una por PR en `humano` («PR espera a una persona», los críticos
primero) y en `deploy_fallo` («Falló el deploy»). Como merge-auto puede dejar en `humano` un PR ya mergeado, el aviso
`humano` se apaga solo si el PR no está entre los abiertos de una búsqueda aparte de **toda la org, sin filtro de autor**
(`org:Funnelchat20 is:pr is:open`, solo la URL, 100 por página, cada 300 s; la URL se compara sin mayúsculas). Esa lista
sirve si la búsqueda salió completa (todas las páginas, tantas URLs como `issueCount` y menos de 1000 resultados, el
tope de la búsqueda de GitHub), tiene menos de 10 min y el PR es de la org `Funnelchat20`. Un PR que merge-auto
anotó después de esa búsqueda cuenta como abierto hasta la siguiente. Si una búsqueda falla (`gh`
falla, cupo bajo, cortada o incompleta) la lista anterior sigue valiendo hasta sus 10 min; sin lista vigente (recién
arrancado o vencida) o con un PR de otra org (p. ej. `funnelchat-backups/wapi`), avisa como antes. `deploy_fallo` no
cambia. La búsqueda por autores (la lista de PRs de la Torre, ver abajo) tampoco: la nueva no sube nada.

## Archivos que lee (todo en solo lectura)

- `~/.hermes/kanban.db`: `file:…?mode=ro`, una conexión por consulta, siempre por clave primaria o por índice.
- `~/pipeline/state/`: `flota/jerry-N.json`, `reparto.json`, `merge-auto.json`, `ok-juan-prs.json`, `specs.json`,
  `pedidos.json` (solo cuenta los escalados), `produccion.jsonl`, `trazas.jsonl`, `sesiones.jsonl`, `novedades.jsonl`,
  `agenda-jerry.json` (solo los títulos de las reuniones programadas), `voz-jerry-off` (solo si existe),
  `vigia-prod.json`, `vigia-prod-dias.json`, `centinela-alarmas.json`, `centinela-aws.json`, `externos.json`,
  `salud-mensajeria.json`, `limites.json`, `limits.json` y `cpu-creditos.json` (solo su fecha), `github-watch.json` y
  `pedidos-tiempos.jsonl` (solo su fecha), `mode`, `force-mode` y las banderas. `avisos.jsonl` ya no se lee (desde 1.4.0).
- `~/pipeline/reuniones/<id>/` (ver «Reuniones»): `meta.json`, `fuente.json`, `omitida.json`, `card`, `requerimientos.json`
  (solo cuántos hay y su título) y, de `oido.log`, solo cuántas líneas dicen `pedido «`. **Nunca** la transcripción, las
  notas, `vivo.txt` ni nada de lo que se dijo. Solo carpetas de verdad, nunca enlaces. **Excepción desde 1.5.0:** el bloque
  «sesiones» lee `vivo.txt` y `transcripcion.txt` de las reuniones **no privadas** (bot, Gemini o archivo) y los sube tapados
  (ver «Sesiones»); las privadas y las ideas del grupo de WhatsApp nunca.
- `~/.claude-reserva/projects/` y `~/.claude/projects/` (bloque «sesiones»): solo los JSONL de los proyectos
  `-home-hermes-encargos-<id>` y `-home-hermes-repos-*`, desde su offset. Nunca `/tmp`, cachés ni sesiones a mano del home.
  De `~/pipeline/state/claude-sessions/t_*.txt`, solo qué sesión es de qué tarjeta.
- `~/encargos/<id>/conversacion.txt` (bloque «sesiones»): el chat de WhatsApp del encargo, tapado.
- `systemctl --user list-timers --all --output=json 'fischer-reunion-*.timer'` (las reuniones programadas); si falla, los
  `.timer` de `$XDG_RUNTIME_DIR/systemd/transient/` (solo su `OnCalendar`).
- `~/pipeline/logs/verificar-prod.log` y `autoreparar.log`: solo su fecha de modificación.
- `~/whatsapp-jerry/avisar-en-prod.json`: los avisos prometidos por WhatsApp. Solo `quien`, `prometido_at`, `tarjeta_po`,
  el PR, la nota y si ya se avisó; **nunca** `jid` ni `reply_to`.
- `~/encargos/*/estado.json` (las 300 carpetas más nuevas), su `ENTREGA.json` (solo `prs`) y su `encargo.log` (solo la hora
  del último «arranco»), y `~/pipeline/state/encargos-auto.json` (qué encargo es de qué issue). **Nunca** `para` (el jid,
  el canal de Discord o el correo), `cita`, `clave`, `asunto`, `ENCARGO.md` ni el texto de la entrega (ver «Encargos»).
- `~/entrada/instabox/<carpeta>/` (las entregas de la flota de agentes, ver «Propuestas»): `ENTREGA.json`, `resultado.json`,
  `informe.md`, el último `veredicto-N.json`, `chequeos.json`, `archivos.txt`, `diffstat.txt`, `TAREA.md` (solo el título),
  `cambios.patch` (solo su sha256), `medios/*`, `DECISION.json` e `IMPORTACION.json`. Nunca sigue enlaces.
- `gh api graphql` (PRs abiertos de la org de `author:jerry-funnelchat` y `author:juanmanuelcanchala-ai`, en una sola
  búsqueda: desde el 17-nov Jerry 2.0 abre sus PRs con jerry-funnelchat y los viejos son de la cuenta de Juan; solo cuentan
  las ramas `agent/`, `hermes/` y `jerry/`. Otras cuentas con `PUENTE_GH_AUTOR`, separadas por comas).
- `gh api graphql` (desde 1.3.3): las URLs de todos los PRs abiertos de la org, de cualquier autor, en otra búsqueda
  paginada (`org:Funnelchat20 is:pr is:open`, 1 punto de cupo por página; hoy una página). Solo para «PR espera a una
  persona» (ver «Condiciones de merge-auto»); no se sube.

No lee ningún `.env` salvo el suyo, ni `discord-channels.json`, `dm-bandeja.json` o `personas.json`.

## Archivos propios

| Ruta                                 | Qué                                                                      |
| ------------------------------------ | ------------------------------------------------------------------------ |
| `~/.hermes/torre-control.env` (0600) | `TORRE_URL=https://…` y `TORRE_KEY=tc_…`. Si no es 0600, no se usa       |
| `~/jerry-console/puente/estado.json` | Cursores e informes de órdenes pendientes (escritura atómica)            |
| `~/pipeline/logs/torre-puente.log`   | Log; a los 5 MB pasa a `.1`                                              |
| `~/pipeline/logs/torre-ordenes.log`  | Una línea por orden: fecha, id, tipo, objetivo, quién, estado, resultado |
| `~/pipeline/state/torre-sesiones.json` | Offsets y seq de las transcripciones (escritura atómica; avanza solo con 200) |
| `~/entrada/instabox/<c>/DECISION.json` | Lo único que escribe fuera de lo suyo: la orden `decidir_propuesta` (temporal + rename) |

## Interruptores

| Archivo                              | Efecto                                                                          |
| ------------------------------------ | ------------------------------------------------------------------------------- |
| `~/pipeline/state/torre-puente-off`  | El puente no empuja nada ni pide órdenes (la Torre verá el latido viejo)        |
| `~/pipeline/state/torre-ordenes-off` | Toma las órdenes y las rechaza con ese motivo (el texto del archivo se muestra) |
| `~/jerry-console/puente/ordenes-on`  | **Si falta, las órdenes están apagadas.** Apagadas por defecto                  |
| `~/pipeline/state/torre-sesiones-off` | No sube transcripciones; todo lo demás sigue (desde 1.5.0)                     |

## Órdenes

Lista cerrada, la misma de `src/lib/ops/ordenes.ts`. El puente vuelve a validar todo (id, tipo, objetivo por expresión
regular completa, parámetros exactos, vencimiento) y nunca usa un shell.

| Orden                          | Qué hace                                                                                                                                                                                                           |
| ------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `tarjeta.comentar`             | `hermes kanban comment <id> "[Torre · <quien>] <texto>"`                                                                                                                                                           |
| `tarjeta.destrabar`            | Solo si está `blocked`: comentario opcional y `hermes kanban unblock <id>`                                                                                                                                         |
| `pr.aprobar`                   | Agrega la URL a `state/ok-juan-prs.json` (`por`, `reabrir: true`, `at`), con temporal + rename. Solo si el PR figura en merge-auto.json o entre los PRs abiertos. No toca merge-auto.json ni escribe `prompt_nova` |
| `decidir_requerimiento`        | La PO aprueba o descarta un requerimiento de las reuniones (ver «Requerimientos»). Escribe `state/requerimientos-tablero.json` con su candado y, al aprobar, crea UN issue en `Funnelchat20/Funnelchat` con `gh` (cuenta jerry-funnelchat) |
| `decidir_propuesta`            | La PO aprueba o descarta una propuesta de la flota (ver «Propuestas»). Escribe `DECISION.json` en la carpeta solo si el sha256 de `cambios.patch` es el que vio quien decidió |
| `freno.poner` / `freno.quitar` | Crea o borra la bandera en `state/`. **Solo** `drenar`, `no-push`, `freno-qa` y `merge-auto-off`. No pisa una bandera que ya estaba; `drenar` no se quita si corre `drenar-cuando-baje.sh`                         |
| `spec.decidir`                 | `{spec, decision: aprobar\|descartar, nota?}` (nota ≤1000): el ✅/❌ que Juan daba en el hilo de la spec. La spec tiene que estar en `specs.json`. La ejecuta `jerry-orden.py` |
| `spec.responder`               | `{spec, texto}` (texto ≤4000): la respuesta de Juan en el hilo, que vuelve al PO. La spec tiene que estar en `specs.json`. La ejecuta `jerry-orden.py` |
| `reunion.salir`                | `{reunion}`: el id de carpeta (el `id` de `recientes`). Tiene que ser una carpeta de verdad de `~/pipeline/reuniones`. La ejecuta `jerry-orden.py` |
| `reunion.entrar`               | `{url}`: exactamente `https://meet.google.com/xxx-xxxx-xxx`. La ejecuta `jerry-orden.py` |

`stop-all` y `solo-pedidos` **se rechazan**: en hermes el freno total es `~/pipeline/fischer frena|sigue|solo-pedidos`,
que además pausa y reanuda crons, avisa en Discord y arranca el runner.

### Las órdenes de `jerry-orden.py` (desde 1.4.0)

`spec.decidir`, `spec.responder`, `reunion.salir` y `reunion.entrar` hacen lo que Juan hacía en los hilos de Discord.
La clave (`spec`, `reunion` o `url`) puede venir en `objetivo`, en `params` o en los dos (entonces tienen que ser
iguales); `objetivo` igual tiene que ser texto (vacío vale). El puente valida la forma completa: clave de spec
`[A-Za-z0-9][A-Za-z0-9_#:-]{1,119}` (sin `/` ni `.`), id de reunión `MMDD-HHMMSS[-slug]` en minúsculas (sin `/` ni
`..`), el link de Meet exacto y los largos. Después:

- `spec.*`: la spec tiene que estar en `specs.json` (si no se puede leer, decide el script); `reunion.salir`: la carpeta
  tiene que existir y ser una carpeta (no un enlace). Si no, la orden se **rechaza** sin llamar al script.
- Corre `~/pipeline/jerry-orden.py <tipo> --json '<params>'` como lista de argumentos (nunca un shell; si el archivo no
  es ejecutable, con el mismo `python3` del puente), con **90 s** de tope. `<params>` es el JSON de los parámetros ya
  validados y normalizados (sin la `nota` si vino vacía). El id de la orden y quién la pidió van en las variables de
  entorno `JERRY_ORDEN_ID` y `JERRY_ORDEN_QUIEN`.
- El script imprime una línea JSON `{"ok": true|false, "mensaje": "…"}` (la última línea que lo sea; antes puede haber
  trazas) y sale con 0 aunque no pueda cumplir la orden. `ok: true` → orden `hecha` con `mensaje`; `ok: false` → `fallo`
  con `mensaje`. Sale con otro código, se pasa de 90 s, no imprime esa línea o **falta el script** → `fallo` con un
  mensaje claro. El mensaje se sanea (secretos) y se corta a 1500.
- Con `--orden-seca` dice qué correría (y avisa si hoy falta el script), sin correr nada.

## Estados que sube (`ops_estado`)

`frenos` `{nombre: {activo, nota, desde, clase, efecto, torre}}` · `modo` `{modo, forzado, turbo, ahorro}` · `reparto` ·
`kanban_conteo` `{status: n}` · `vigia` `{servicios: {nombre: {ok, fallos, desde, lento, motivo}}}` ·
`vigia_dias` `{día: {servicio: {ok, total, caido_s}}}` (31 días) · `alarmas` `{total, por_estado, en_alarma[], sin_datos[], eventos_dia[]}` ·
`externos` `[{clave, fuente, nivel, desde, texto}]` · `merge_auto` `{total, por_estado, por_nivel, humano_por_nivel}` ·
`merge_dias` `{dias: {día: n}, por_repo}` (30 días) · `specs` `{total, por_estado, esperan_total, esperan[]}` (ver «Specs») ·
`esperan` `{total, prs_humano, prs_humano_criticos, deploys_fallidos, specs_aclarar, specs_aprobar, bloqueadas, triage, pedidos_escalados, mas_vieja}` ·
`limites_carga` · `sesiones_dia` `{vps, dias: {día: {usd, llamadas, seg}}}` (usd equivalente de Claude; sin créditos de Kiro) ·
`reuniones` `{ts, voz_activa, proximas[], recientes[]}` (ver «Reuniones») ·
`ordenes_puente` `{activas, version, motivo, frenos[], frenos_fuera[]}` · `prs_meta` `{ok, total, completo, seg, ts}` ·
`asientos` `{alias: {estado, ultimo_ok}}` (ver abajo) · `ciclos` `{specs: {clave: {titulo, status, url, repo, card, impl[], prs[], reportado, whatsapp, at, po_at, aprobada_at, hilo}}}`
(ver abajo) · `avisos_prod` `{clave: {quien, prometido_at, tarjeta_po, pr, nota, avisado, avisado_at}}` ·
`ejecutando` `{runs: [{run, tarjeta, titulo, tipo, repo, issue, issue_url, vps, perfil, estado, inicio, tarjeta_inicio,
clave_ciclo, paso: {de, a, resultado, ronda, motor, fallo, ts, vps}, comentario: {autor, texto, ts}, agentes: [{tipo,
modelo, desde}], cuentas: {claude, modo}}], trazas_de: [vps]}` (ver abajo). ·
`encargos` `{lista: [{id, titulo, quien, estado, prioridad, de_juan, origen, creado_at, inicio, terminado_at, minutos,
intentos, cuenta, usd, entregado, prs[], issues[], agentes[]}], horas}` (ver «Encargos»). ·
`requerimientos` `{existe, apagado, total, lista: [{id, reunion: {id, titulo, fecha, fuente}, titulo, problema, app, tipo,
prioridad, pedido_por, citas[], falta_definir, estado, decidido_por, decidido_at, motivo, issue, pr, historial[]}]}` (ver «Requerimientos»). ·
`propuestas` `{existe, total, carpetas[], pesados, incompletas, medio_max}` (ver «Propuestas»).

## Novedades: lo que antes iba a Discord (desde 1.4.0)

`~/pipeline/state/novedades.jsonl` (contrato en `docs/SIN-DISCORD.md`, sección 1) se lee cada 15 s desde su cursor de
bytes (`novedades: {pos}` en `estado.json`). La primera vez (o con `--completo`) se sube el diario entero desde el
principio, repartido en vueltas (1,5 MB y 1500 líneas por vuelta). Si el archivo se achica, se relee desde el principio;
lo repetido no se duplica porque el `uid` sale del id de la línea. Cada línea es una fila de `ops_actividad`:

```json
{"uid": "nov:<id>", "tipo": "novedad", "ts": "2026-11-27T00:40:00Z", "titulo": "primera línea del texto (≤200)",
 "datos": {"tema": "listos", "hilo": "spec:accounts#1887", "hilo_titulo": "Spec accounts#1887 …", "texto": "… (≤4000)",
           "emisor": "kiro-runner.py", "severidad": "info|p2|p1", "mencion": false,
           "archivo": {"nombre": "qa-1887.mp4", "tipo": "video", "bytes": 4123456}}}
```

- `texto`: saneado como el resto (secretos, teléfonos de 9 dígitos o más y correos tapados; las horas `<t:N>` de Discord
  pasan a fecha legible) y cortado a 4000. `titulo`: su primera línea; sin texto, «Archivo: <nombre>» o «(sin texto)».
- `tema` fuera de `[a-z0-9][a-z0-9_-]{0,39}` → `otros`; `hilo` que no tenga forma de clave → `null`; una severidad
  desconocida → `info`. `archivo` solo con nombre (sin carpetas), tipo y bytes: **`ruta` nunca sale de hermes**.
  `archivo` es `null` si la línea no trae.
- Sin `id` válido (`[A-Za-z0-9_-]{6,80}`), el uid es `nov:h<huella de ts, emisor, hilo y texto>`.
- Con severidad `p1`/`p2` o `mencion: true`, además un **aviso** (fuente `novedades`, clave = el uid, severidad `p1`, `p2`
  o `juan` si es solo mención, `canal` = tema). Es un evento: no queda abierto (la campana tiene que mostrar los eventos
  de `novedades` como hoy los de `asientos`). Solo para las líneas de las últimas 48 h: la carga inicial no llena la campana.

## Reuniones (desde 1.4.0)

Estado `reuniones`, cada minuto, solo si cambió:

```json
{"ts": "2026-11-26T17:42:00Z", "voz_activa": true,
 "proximas": [{"id": "1127-165900-qqb-bcde-fgb", "titulo": "Daily - Desarrollo", "inicio": "2026-11-27T16:59:00Z", "meet": "qqb-bcde-fgb"}],
 "recientes": [{"id": "1126-165900-qqb-bcde-fgb", "titulo": "Daily - Desarrollo", "fuente": "bot", "estado": "terminada",
                "inicio": "…", "entro_at": "…", "salio_at": "…", "minutos": 42, "motivo": null, "privada": false,
                "voz": {"respuestas": 3}, "requerimientos": 2, "card": "t_xxxxxxxx", "hilo": "reunion:1126-165900-qqb-bcde-fgb"}]}
```

- `recientes`: las carpetas `~/pipeline/reuniones/<id>/` de los últimos 30 días (40 como mucho, la más nueva primero).
  `fuente`: `bot` (hay `meta.json`, o `fuente.json` dice bot, o la carpeta termina en un código de Meet), `gemini` (notas
  de Gemini o transcripción de un Doc) o `archivo`. Las del comité por WhatsApp no son reuniones y no van.
  `estado`: `omitida` si hay `omitida.json`; si no, el de `meta.json`; si no, `terminada` (hay `fuente.json`) o
  `iniciando`. `titulo` de `meta.json` (sin «Meet: »), `fuente.json`, la agenda o `requerimientos.json`. `minutos` de
  entró a salió. `motivo` (≤300) de `meta.json` o, si está omitida, de `omitida.json`. `voz.respuestas`: cuántas veces
  contestó Jerry en voz (líneas `pedido «` de `oido.log`); `null` si no hay `oido.log`. `requerimientos`: cuántos sacó el
  PO (`null` si no hay archivo). `card`: la tarjeta, si `card` tiene un id válido. `ts`: la hora más nueva de las recientes.
- **Privadas** (`privada: true` en `fuente.json` u `omitida.json`, `omitida.json` con `motivo: "privada"` o
  `fuente.json` con `omitida: true`): `titulo` «Reunión privada», sin `motivo`. Si el nombre de la carpeta no termina en
  un código de Meet (lleva el título, p. ej. `…-notas-1-1-persona-desempeno`), el `id` es la hora y un hash
  (`1126-184036-privada-1a2b3c4d`) y `hilo` es `null`.
- `proximas`: los timers `fischer-reunion-<id>.timer` que todavía no corrieron (20 como mucho, la más cercana primero).
  `inicio` = cuando entra Jerry; `titulo` de `~/pipeline/state/agenda-jerry.json`; `meet` = el código de Meet del id.
- `voz_activa`: `false` si existe `~/pipeline/state/voz-jerry-off`.
- Nunca la transcripción, las notas, `vivo.txt`, los participantes ni nada de lo que se dijo. Cada carpeta se vuelve a
  leer solo si cambió alguno de sus archivos.

## Sesiones: transcripciones en vivo (desde 1.5.0)

Cada 30 s, aparte del lote de ingesta, el puente lee **solo lo nuevo** de tres fuentes y lo manda a
`POST /api/v1/ops/sesiones` (contrato completo en [`docs/SESIONES.md`](../docs/SESIONES.md)):

| Fuente | Sesión | Qué sube |
| --- | --- | --- |
| JSONL de Claude Code de los encargos (`-home-hermes-encargos-<id>`) y del pipeline (`-home-hermes-repos-*`) | `claude:<uuid>`, tipo `agente` | Pedido inicial, texto del agente, pensamiento (≤1500), cada herramienta en una línea (el comando, el archivo, el patrón; **nunca** lo que escribe un `Write`) y su resultado (≤1500) |
| `~/pipeline/reuniones/<id>/` **no privadas** | `reunion:<id>`, tipo `reunion` | `vivo.txt` mientras dura (lo que oye y contesta Jerry); al terminar, una marca y `transcripcion.txt` entera (formato del bot o notas de Gemini por párrafo) |
| `~/encargos/<id>/conversacion.txt` | `whatsapp:<id>`, tipo `whatsapp` | Los últimos 80 mensajes la primera vez; después, los que se agregan |

- **Tapado** antes de salir (`tapar`): lo de `redactar` más claves privadas, llaves de Google, líneas `*_KEY=`/`*_TOKEN=`
  de `.env`, jids de WhatsApp, correos, teléfonos (con `+` y ≥9 dígitos; sin `+`, celulares de Colombia y números con
  indicativo) y menciones `@<número>` que no son un teléfono (el LID de la persona). Fechas, epochs, ids de Sentry, de corridas de GitHub, IPs y números de PR no se tocan. El servidor vuelve a
  tapar todo (defensa en profundidad).
- **Agente** de cada sesión: `implementador` en los encargos; en el pipeline sale del prompt (`gatekeeper`, `po`,
  `analista`, `aprobador`, `investigador`, `revisor`, `qa`, `tests`…), `programador` en los worktrees y `jerry` si no se
  reconoce. El título: el del encargo, o «Segundo revisor · funnelchat PR #1554», «Analista · nova#12», o el de la tarjeta.
- **Terminada**: un JSONL sin cambios en 30 min o de un encargo terminado; una reunión con `transcripcion.txt` o
  `estado` terminada; un chat cuyo encargo terminó. Las terminadas sin nada nuevo ni se vuelven a mirar.
- **Primera vez**: solo las sesiones de Claude tocadas en las últimas 24 h; reuniones y chats de 14 días.
- **Topes por pasada**: 2.000 eventos (los agentes se llevan hasta 1.400; reuniones y chats no se quedan sin turno), lo
  más vivo primero; lotes de ≤40 sesiones, ≤2.500 eventos y ≤1,8 MB. Una transcripción va entera o en la pasada siguiente.
- **Offsets** en `~/pipeline/state/torre-sesiones.json` (por archivo: posición, inodo, seq): solo avanzan si la Torre
  recibió todos los lotes. Red caída, 5xx o 401: se reintenta en la siguiente pasada. Un lote rechazado (422) tres veces
  seguidas se descarta (`LOTE DESCARTADO` en el log) para no trabar el bloque. Un fallo aquí nunca frena el resto.
- Probar con datos reales sin tocar nada: `python3 puente.py --volcar-sesiones` (con `--completo`, desde cero); escribe
  en stderr cuántas sesiones y eventos de cada tipo y el tiempo y CPU que tomó.
- **Falta**: los satélites (vps2, vps3, vps4) no corren el puente, así que sus sesiones no llegan; Kiro no deja un log
  legible de la sesión.

## Specs: lo que hace falta para decidir (desde 1.4.0)

El estado `specs` (cada 5 min, si cambió `specs.json`) trae, además del conteo, las que esperan a una persona
(`aclarar` y `aprobar`; las 60 más viejas):

```json
{"total": 412, "por_estado": {"aprobar": 13, "aclarar": 17, "…": 0}, "esperan_total": 30,
 "esperan": [{"clave": "fun-api#304", "status": "aclarar", "titulo": "…", "url": "https://github.com/…", "desde": "…",
              "tarjeta": "t_…", "resumen": "… (≤1200)", "preguntas": ["pregunta\nOpciones:\n- …\nRecomendación: …"],
              "hilo": "spec:fun-api#304", "tipo": "bug", "repo": "fun-api", "issue": 304, "ui": false, "version": 2,
              "texto": "la spec que escribió el PO (≤8000) o null"}]}
```

`hilo` = el campo `hilo` de la spec si tiene forma de clave; si no, `spec:<clave>` (la misma clave que usan las
novedades de esa spec). `clave` es lo que va en `spec` de las órdenes `spec.decidir` y `spec.responder`. Las
preguntas que vienen como objeto (`{pregunta, opciones, recomendacion}`) viajan como texto. Todo saneado (sin secretos,
teléfonos ni correos). Las metas de los ciclos (`ciclos`) también llevan `hilo`.

## Kiro (desde 1.4.0)

El puente ya no manda nada de las cuentas de Kiro: las fotos de `ops_vps` van sin `cuentas.kiro`, la condición de la
flota no avisa ni cupo ni error de Kiro, `ejecutando` lleva `cuentas: {claude, modo}` y `sesiones_dia` no lleva
créditos. Lo de Claude (asientos, cupos) sigue igual. `kiro-runner` sigue siendo el nombre del motor (autor de los
comentarios del runner) y eso no cambia.

## Ciclos: la línea completa de cada issue

`~/pipeline/state/trazas.jsonl` tiene una línea por paso del pipeline (`{ts, tarjeta, titulo, de, a, resultado, …}`:
po → juan, aprobador → programador, analista → revisor-analisis, programador → gates, auditor → atacante/revisor,
revisor → suite, suite → entrega, qa → entrega, entrega → github, gatekeeper, merge-auto → produccion…). El puente la
sube como **actividad de tipo `traza`** (la tabla `ops_actividad`, sin tabla nueva; la vista Actividad no las muestra):

- `uid` = `traza:<huella de ts, tarjeta, de, a, resultado, spec y ronda>`: si el archivo se rota, se relee o el paso
  llega dos veces (de un satélite), no se duplica.
- `titulo` = `de → a: resultado`; `datos` = la línea saneada (sin secretos, textos de 400 como mucho, 1,2 KB en total,
  sin `version`) más `ciclo` (la clave del issue), `tarjeta`, `de`, `a`, `resultado`, `titulo` (de la tarjeta, 160) y
  `n` (desplazamiento, para ordenar los pasos del mismo segundo) y `vps` (dónde corrió el paso).
- Cursor por bytes en `estado.json` (`trazas: {pos}`). La primera vez (o con `--completo`) arranca en el primer paso
  de los últimos **7 días** y sube como mucho **600 KB por vuelta** (la carga inicial se reparte en 2 o 3 minutos).
  Nada más viejo que 7 días se manda. Si el archivo se achica, se vuelve a leer desde los últimos 7 días.

La **clave del ciclo** une las tarjetas de un mismo issue (la de spec y las de programación tienen otro id): `repo#N`,
`pedido:N`, `roadmap:…`, `sentry:…`, `feedback:…`, `reunion:…`. Se toma, en este orden, de la `spec` de la línea, de
specs.json (`card`, `impl_card`, `impl_cards`), de las `tarjetas` que nombra una aprobación (`juan → programador`), del
prefijo del título (`[spec accounts#1887]`, `[super-agents#622]`, `[impacto nova] accounts#1510`, `[pedido-4 · accounts]`,
`[nova PR#1151]`…), de lo aprendido de otras líneas de la misma tarjeta (las de merge-auto no traen título) y del título
en el kanban. Si nada sirve, `tarjeta:t_…`. Para aprender, al arrancar el proceso se lee el archivo entero una vez
(~0,2 s con 17.500 líneas).

Estado `ciclos`: de specs.json, las specs con pasos en los últimos 7 días, las tocadas en ese tiempo y las que esperan
a una persona: título, estado, tarjetas, PRs y quién lo reportó (`Reportado por:` del issue, sin teléfonos ni correos;
`whatsapp` si lo dice). Nunca el cuerpo.

## Asientos de Claude

Cada minuto, con las fotos de los tres VPS (las de más de 15 min no cuentan), el puente calcula el asiento de cada
cuenta de Claude con la misma regla del panel «Asientos de Claude» de la Flota (`src/lib/ops/asientos.ts`):

| Lectura de limits-watch en un VPS                               | Qué dice                                       |
| --------------------------------------------------------------- | ---------------------------------------------- |
| `error` vacío y algún porcentaje (`pct_5h` o `pct_7d`)          | la cuenta responde                             |
| `sin_datos: true`, o `error` vacío y ningún porcentaje          | sin medir: sin dato (nada del asiento)         |
| `HTTP Error 403: Forbidden`                                     | la organización le quitó el asiento            |
| `HTTP Error 401: Unauthorized`                                  | venció la sesión de ese VPS (nada del asiento) |
| `HTTP Error 429` u otro error                                   | sin dato (nada del asiento)                    |

`sin_datos` lo pone estado-flota.py cuando la cuenta está en `claude-cuentas.json` y limits-watch todavía no la midió
en ese VPS (pasa con cada sesión nueva): esa entrada no trae `error` y no dice que la cuenta responda.

`activo` si responde en algún VPS; `sin_asiento` si no responde en ninguno y alguno da 403 (el asiento es de la
cuenta: un 401, un 429 o una cuenta sin medir en otro VPS no lo desmiente); `desconocido` en el resto, que no cambia
lo guardado. Lo guardado va en `estado.json` (`asientos`: `{alias: {estado, desde, cupo}}`) y solo avanza cuando la
Torre recibe la vuelta.

- La primera vez (o una cuenta que aparece por primera vez) solo se guarda: no hay aviso.
- De `sin_asiento` a `activo`: aviso `info` «cuenta7 recuperó el asiento de Claude» (fuente `asientos`).
- De `activo` a `sin_asiento`: aviso `p2` «cuenta9 perdió el asiento de Claude», con lo que dice cada VPS y el último cupo
  leído. Clave `asiento:<alias>:<recupero|perdio>:<cuándo empezó el estado anterior>`: única por cuenta y cambio, y
  si la vuelta no llega a la Torre la siguiente arma la misma (no se duplica).
- En la Torre estos avisos son eventos (no quedan abiertos): la campana los muestra y los cuenta durante 24 h (con
  enlace a la Flota) y después siguen en Avisos > Recientes.
- Estado `asientos` en `ops_estado`: el estado guardado y, de las cuentas que hoy no responden en ningún VPS, el último
  cupo leído con su hora (`ultimo_ok`: `pct_5h`, `reset_5h`, `pct_7d`, `reset_7d`, `vps`, `ts`).
- Desde el 16-nov un 403 de una cuenta de Claude ya **no** cuenta en la condición «N cuentas con error» del VPS
  (`flota:<vps>:cuentas-error`): no es un problema de la máquina. Un 401, un 429 u otro error siguen contando.

En las tarjetas `[impacto nova] accounts#N`, `repo` es `nova` (donde se trabaja) y `issue_url` apunta al repo de origen:
el enlace hay que armarlo con `issue_url`, no con `repo#issue`. En `[revisar nova PR#N]`, `issue_url` va a `/pull/N`.

## Cómo probar sin instalar

```bash
# lógica, en la PC
cd puente && python3 -m unittest

# datos reales: copia de prueba en hermes (no usa la red de la Torre ni guarda cursores)
ssh hermes 'mkdir -p ~/jerry-console/puente-prueba'
scp puente/puente.py hermes:jerry-console/puente-prueba/
ssh hermes 'nice python3 ~/jerry-console/puente-prueba/puente.py --volcar' > volcado.ndjson   # un lote JSON por línea
ssh hermes 'nice python3 ~/jerry-console/puente-prueba/puente.py --volcar fotos,estados'      # solo algunos bloques
ssh hermes 'nice python3 ~/jerry-console/puente-prueba/puente.py --medir'                     # tiempo y CPU por vuelta
ssh hermes "python3 ~/jerry-console/puente-prueba/puente.py --orden-seca '{\"tipo\":\"freno.poner\",\"objetivo\":\"drenar\",\"params\":{\"nota\":\"prueba\"}}'"
ssh hermes "python3 ~/jerry-console/puente-prueba/puente.py --orden-seca '{\"tipo\":\"spec.decidir\",\"objetivo\":\"\",\"params\":{\"spec\":\"accounts#1887\",\"decision\":\"aprobar\"}}'"

# mandar el volcado a un servidor (la key en un archivo 0600, nunca en la línea de comandos)
python3 puente/puente.py --enviar volcado.ndjson --url http://127.0.0.1:3100 --archivo-key .puente-key-local
```

La carga inicial completa no cabe en un solo POST (tope de 3 MB y de 400 tarjetas por lote): `--volcar` imprime varios
lotes, uno por línea, y `--enviar` los manda en orden.

## Instalar, apagar, desinstalar

```bash
# en hermes, con la carpeta puente/ copiada (p. ej. a /tmp/puente-instalar)
./instalar.sh                                   # sin ~/.hermes/torre-control.env no arranca
touch ~/jerry-console/puente/ordenes-on         # solo cuando se quieran prender las órdenes

touch ~/pipeline/state/torre-puente-off         # pausa sin detener el servicio
systemctl --user stop jerry-puente              # detener
systemctl --user disable --now jerry-puente     # apagar del todo
python3 ~/jerry-console/puente/puente.py --una-vez --completo   # rehacer la carga inicial a mano
```

## Ejecutando: lo que corre ahora en los tres VPS

Cada minuto, estado `ejecutando`: las corridas `running` de `task_runs` en el kanban de hermes (los satélites usan ese
mismo kanban por ssh, así que ahí están las de los tres VPS), con el título, el VPS (autor del último comentario del
runner o reparto), cuándo empezó la corrida y la tarjeta, el último informe del runner, los procesos de Claude o Kiro de
la foto de ese VPS cuya carpeta es el worktree de la tarjeta (tipo y modelo), la cuenta de Claude activa en ese VPS y el
modo. Sin horas que cambien solas: solo se reenvía cuando algo cambia.

El **paso actual** sale de `trazas.jsonl` (el último paso de la tarjeta en las últimas 12 h):

- hermes: la cola (256 KB) de su propio `~/pipeline/state/trazas.jsonl`.
- vps2 y vps3: hermes no tiene llave hacia los satélites; son ellos los que entran a hermes (`kanban-remoto`, el mismo
  canal por el que mandan su foto cada minuto). Por eso los pasos de un satélite llegan en su foto, en la lista `trazas`,
  **cuando su `~/jerry-console/agente/estado-flota.py` la agregue** (abajo). Esa misma lista alimenta los ciclos. Mientras no la mande, la Torre muestra el
  último informe del runner de esa tarjeta (que sí llega al kanban de hermes). `trazas_de` dice qué VPS ya la mandan.
  `kanban-remoto estado` guarda la foto tal cual (hasta 300 KB): no hace falta tocar hermes.

Lo que hay que agregar a `estado-flota.py` en vps2 y vps3 (en hermes no hace falta: el puente lee su archivo), dentro
del dict de `foto()`:

```python
        "trazas": trazas_recientes(),
```

y la función: los pasos de las últimas 6 h (unos 20 por hora en cada satélite; el tope de 300 deja la foto lejos de
los 300 KB que acepta `kanban-remoto`). Los textos largos van recortados; el puente vuelve a sanear todo lo que llega.

```python
def trazas_recientes(horas=6, tope=300, cola=262_144):
    ruta = ST / "trazas.jsonl"
    try:
        tam = ruta.stat().st_size
        with open(ruta, "rb") as f:
            f.seek(max(0, tam - cola))
            datos = f.read(cola)
    except OSError:
        return []
    if tam > cola:
        datos = datos[datos.find(b"\n") + 1:]
    corte, out = time.time() - horas * 3600, []
    for cruda in datos.split(b"\n"):
        try:
            d = json.loads(cruda)
        except ValueError:
            continue
        if isinstance(d, dict) and isinstance(d.get("ts"), (int, float)) and d["ts"] >= corte:
            out.append({k: (v[:300] if isinstance(v, str) else v) for k, v in d.items() if k != "version"})
    return out[-tope:]
```

Con eso, cada minuto el puente toma de la foto de cada satélite los pasos que la Torre todavía no tiene (los recuerda
24 h en memoria; si se reinicia, los repite y la Torre los descarta por uid) y los sube como trazas con `vps` del
satélite: así los ciclos de accounts y conversations, que se programan en vps2 y vps3, se ven completos. Mientras un
satélite no la mande, la Torre arma esos tramos con los informes del runner en el kanban.

La foto que el puente sube a `ops_vps` va **sin** `trazas` (viajan una sola vez, en `ejecutando`).

## Encargos: lo que corre en hermes fuera del kanban

Desde el 17-nov el pipeline del kanban solo toma nova, super-agents y wha-link; lo demás (accounts, conversations,
communities, stats…) lo trabajan los **encargos**: `~/pipeline/encargo.py` corre Claude Code en `~/encargos/<id>/` y
`~/pipeline/encargos-auto.py` (cada 5 min) lanza uno por cada reporte del equipo de una app que el kanban no toma.

Cada minuto, estado `encargos`: los que corren, esperan turno o están pausados, y los terminados o sin terminar de las
últimas **48 h** (60 como mucho; lo vivo primero). De cada uno:

- `id` (encargo.py lo arma con el comienzo del título: si el título trae un teléfono o un correo, viaja la hora con un
  hash, `1118-145209-x3f9a…`), `titulo` (sin correos ni teléfonos), `estado`, `prioridad`, `de_juan`, `creado_at`, `terminado_at` (si no lo
  tiene, la hora de su `estado.json`), `minutos` (de creado a terminado), `intentos`, `cuenta` (la del último intento),
  `usd` (la suma de los intentos), `entregado` (solo de los terminados).
- `quien`: solo el nombre («Laura (soporte), por el grupo…» → «Laura»). De un correo del equipo, el nombre de su parte
  local; de uno de afuera, nada. Nunca teléfonos ni correos.
- `origen`: `auto` si está en `encargos-auto.json`; si no, según el prefijo de `para`: `wa:` → `whatsapp`, `dc:` →
  `discord`, `mail:` → `correo`; sin `para`, `manual`. El valor de `para` no viaja.
- `inicio`: del que corre, la hora del último «arranco» de `encargo.log` (la Torre calcula cuánto lleva).
- `prs`: los de `ENTREGA.json` (`prs[].pr`) y los de `prs_anotados`. `issues`: claves normalizadas («funnelchat#538») de
  `prs[].clave`, de `prs_anotados` y del registro de `encargos-auto.json`. Con ellas la Torre pone el encargo como paso
  actual del ciclo de ese issue.
- `agentes`: del que corre, los procesos de Claude de la foto de hermes cuya carpeta es `~/encargos/<id>` (si no hay
  ninguno, está esperando cupo o entre dos intentos).

Sin horas que cambien solas (lo que lleva cada uno lo calcula la Torre): solo se reenvía cuando algo cambia.

## Requerimientos: lo que se pidió en las reuniones

En hermes, `~/pipeline/requerimientos.py` (cada 5 min) junta en `~/pipeline/state/requerimientos-tablero.json` lo que el PO
sacó de cada reunión (`reuniones/<id>/requerimientos.json`, desde las notas de Gemini, la transcripción o el bot de Meet):
`{"version": 1, "items": {<id>: {id, reunion: {id, titulo, fecha, fuente}, titulo, problema, app, tipo, prioridad,
pedido_por, citas, falta_definir, estado, decidido_por, decidido_at, motivo, issue, pr, historial}}}`. El id es un hash
estable de la reunión y el título normalizado (el puente acepta `[A-Za-z0-9][A-Za-z0-9_.:-]{3,79}`).

**Estado `requerimientos`** (cada minuto, solo cuando cambia): los ítems con **solo** esos campos, saneados (sin secretos,
correos ni teléfonos; textos recortados; 3 citas como mucho; las últimas 20 líneas del historial). Nunca las notas, la
transcripción ni otros campos del registro. Lo vivo primero; los descartados y los que ya están en producción, solo los de
los últimos 120 días; 400 como mucho. `existe: false` si todavía no hay registro; `apagado` si existe
`state/requerimientos-off`. `app` sale con el nombre de la carpeta del monorepo (`wha-link` → `whalinks`).

**Orden `decidir_requerimiento`** (objetivo = id; params `{decision: aprobar|descartar, motivo, editar?: {titulo, problema,
app, prioridad, tipo}}`). La Torre solo la deja pedir a OPS_PRODUCTO y OPS_DUENOS; el puente vuelve a validar todo:

- **Escritura del registro:** candado `fcntl` sobre `state/requerimientos-tablero.lock` (el mismo que debe tomar
  requerimientos.py), temporal `.requerimientos-tablero.json.torre-tmp` + rename, conserva los permisos y todo campo que no
  toca. Si el archivo cambió mientras tanto (alguien escribió sin el candado), lo vuelve a leer y a aplicar (3 veces).
- **Descartar:** exige motivo; deja `estado: descartado`, `decidido_por/at`, `motivo` y una línea en el historial. No se
  puede descartar lo que ya tiene issue (hay que cerrarlo en GitHub). Repetirlo igual no cambia nada.
- **Aprobar:** aplica las ediciones, exige app del monorepo y tipo feature/mejora/bug, deja `estado: aprobado` y entonces:
  comprueba que `gh` está con **jerry-funnelchat**, lee las etiquetas del monorepo (una vez por hora), busca un issue que
  ya lleve el id en el cuerpo (un reintento no duplica) y si no hay crea UNO con `gh issue create -R Funnelchat20/Funnelchat`
  (título `[app] título`, etiquetas `app:<app>` y `tipo:feature` —si no existe, `tipo:req`— / `tipo:mejora` / `tipo:bug`;
  cuerpo: problema, citas, falta definir, la reunión, quién lo pidió, «Aprobado por <quien> en la Torre (<fecha>)», la nota
  y el id). Después anota `issue` y `estado: en_cola`. Si `gh` falla, queda `aprobado` con «no pudo crear el issue» en el
  historial y la PO lo reintenta desde la Torre. Lo que ya tiene issue no se vuelve a aprobar.
- El cuerpo **no** lleva «Reportado por:» (esa línea la leen los avisos de WhatsApp de otros flujos).
- Con `--orden-seca` dice qué haría, sin escribir el registro ni hablar con GitHub.

Lo que pasa después (en_cola → en_desarrollo → en_produccion) lo sincroniza requerimientos.py desde GitHub y
`produccion.jsonl`; el puente solo lo muestra.

## Propuestas: lo que entrega la flota de agentes (Instabox)

El recolector de la flota (en la PC de Juan, `instabox-flota/plan-18nov/recolector.sh`) deja cada 10 min en
`~/entrada/instabox/<carpeta>/` lo que entregó cada agente, y rehace las carpetas enteras (cambia la fecha de todo aunque
el contenido sea el mismo). Por eso el puente compara contenido, nunca fechas.

**Cada minuto** (desde 1.3.0):

- Lee las carpetas (nombre `[a-z0-9][a-z0-9-]{2,80}`, carpetas de verdad, nunca enlaces; las 600 más nuevas). Solo rearma la
  que cambió (nombre, fecha y tamaño de sus archivos) y solo rehace el sha256 de `cambios.patch` o de un medio si cambió su
  fecha o su tamaño. Una carpeta sin `ENTREGA.json` legible (se está copiando) se cuenta como `incompletas` y se salta.
- Bloque **`propuestas`** de la ingesta (tabla `ops_propuestas`): solo las que cambiaron de huella (y todas cada 6 h). Cada
  una lleva `tarjeta` (lo de la pila: origen, lote, id, app, tipo, issue, pr, rama, título, resumen, verificador, veredicto,
  estado, `tiene_patch`, `sha256_patch` —calculado por el puente—, commits, las marcas `solo_diagnostico`,
  `requiere_migracion`, `requiere_juan_a_mano` y `front_visible`, `que_hacer`, archivos y diff, los medios con su sha256,
  `decision` e `importacion`) y `detalle` (informe.md hasta 20.000 caracteres, causa raíz, pruebas, riesgos, decisiones,
  hallazgos, tests nuevos, los problemas del último veredicto, el PR que ya existía, los archivos tocados y los chequeos).
  Todo saneado: sin secretos, correos, teléfonos ni rutas absolutas de las máquinas (`/data/home/…/x.log` → `…/x.log`).
  `notas_entorno` no viaja. Del recolector viejo (sin `titulo` ni marcas) se deducen igual que él: título de TAREA.md,
  verificador del último veredicto, sin patch = solo diagnóstico, wapi-gateway o archivos de `packages/wapi-gateway` o
  `apps/wapi-go` = requiere a Juan a mano.
- `DECISION.json` y `IMPORTACION.json` viajan con quien decidió o aprobó como **nombre**, nunca el correo.
  `IMPORTACION.json` lo deja el importador de Jerry: `{estado, pr, url, fecha, error, sha, rama, sha256_patch, aprobado_por,
  aprobado_fecha}`, con `estado` en importando, pr_listo, mergeado, cerrado, requiere_juan, sin_patch, no_autorizado,
  pr_cambio, no_aplica, conflicto_con_main o error (uno desconocido viaja como `error`).
- Estado **`propuestas`**: qué carpetas hay (la Torre ignora las filas de las que ya no están), cuántos medios pesan demasiado
  y cuántas carpetas están incompletas.
- **Medios** (`medios/*.png|jpg|jpeg|webp|gif|mp4|webm`, 12 por propuesta): después de los datos, `POST /api/v1/ops/medios?carpeta=&archivo=&sha256=`
  con el archivo crudo y su Content-Type. Solo lo nuevo o lo que cambió de sha256 (lo subido queda en `estado.json`,
  `medios`), hasta 12 MB por minuto (la carga inicial, unos 15 MB, se reparte en 2 o 3 minutos). Lo de más de **4 MB** no se
  sube (el cuerpo de un pedido a Vercel no pasa de ~4,5 MB): la tarjeta lo marca `omitido: "pesado"` y la Torre lo avisa.
  Si la Torre rechaza un medio (422), no se reintenta en 1 h. La Torre comprueba el sha256 y los primeros bytes, y lo guarda
  en el bucket privado `propuestas` (`<carpeta>/<sha256>.<ext>`); la vista lo pide por `/api/ops/medio`, que con la sesión
  de la persona responde con una URL firmada de 1 h. Para volver a subir todos los medios: borrar la clave `medios` de
  `estado.json` con el servicio detenido.

**Orden `decidir_propuesta`** (objetivo = la carpeta; params `{decision: aprobado|descartado, sha256_patch, por, motivo?}`;
`por` lo agrega el servidor con el correo de quien decide: el navegador no puede mandarlo). La Torre solo la deja pedir a
OPS_PRODUCTO y OPS_DUENOS, comprueba que la carpeta siga en hermes y que el sha256 sea el de la tarjeta, y la orden espera
12 s antes de que el puente pueda tomarla (`no_antes_at`), para poder deshacerla. El puente vuelve a validar todo:

- La carpeta con expresión regular completa, que exista, que sea una carpeta (no un enlace) y que esté dentro de
  `~/entrada/instabox`; que tenga `ENTREGA.json`.
- Que el sha256 de `cambios.patch` **ahora** sea el de la orden; si no, la rechaza con «La entrega cambió: vuelve a revisarla».
- `aprobado` exige cambios (`cambios.patch` no vacío) y que no sea solo diagnóstico; si no, solo se puede archivar
  (`descartado`, con sha256 vacío).
- Escribe `DECISION.json` con temporal `.DECISION.json.torre-tmp` (O_NOFOLLOW, fsync) + rename, 0644:
  `{"decision","por","fecha","sha256_patch","motivo"?}`. La misma decisión con la misma entrega no cambia nada; otra decisión
  la sobrescribe (así se cambia de idea desde Aprobadas o Descartadas).
- Al aprobar, el resultado avisa si «requiere a Juan a mano: aprobarla no la sube sola» o si «la migración la corre Juan».
- Con `--orden-seca` dice qué escribiría, sin escribir.

Lo que pasa después lo hace Jerry, no el puente: su importador toma las aprobadas cuyo sha256 coincide con el `cambios.patch`
actual (solo `pr-*`, `req-*` y `tv-*` con origen instabox-flota) y deja `IMPORTACION.json`; lo descartado no se toca.
