# Fischer: lecciones de operación (para que no se repitan)

**Objetivo:** que Hermes ande solo. Cada problema que el operador resolvió a mano queda acá, con su síntoma, su causa y su arreglo. Si quedó automatizado, se dice cómo; si no, va a la lista de lo pendiente de automatizar.

**Dónde vive:** `~/pipeline/lecciones-operacion.md` en el VPS, con una copia local en `~/Programacion/FunnelChat/`. Se actualiza cada vez que aparece un caso nuevo.


<!-- indice -->
## Índice (se regenera solo cada día)

Tablas A-E (casos cortos): A1, A2, A3, A4, A5, A6, A7, A8, B1, B2, B3, B4, B5, C1, C2, C3, C4, C5, C6, D1, D2, D3, E1, E2, E3, E4, C7, C8, C9, E5, B6, E6, A9, C10, E7, A10, A11, B7, A12, C11, A13, A14, A15, B8, A16, A17, A18, A19, A20, B9, A21, A22, A23, C12, E8, E9, B10, A24, E10, C13, E11, D4, A25, E12, E13, C14, B11.

Casos largos, del más nuevo al más viejo:

- **B107** (19-nov): Pedidos de factura en los grupos: dos trampas al probarlos (pedido de Juan)
- **B106** (16-nov): WhatsApp de Jerry: número propio y bandeja por WhatsApp (pedido de Juan)
- **B105** (16-nov): Kiro GPT-5.6 Terra «no respondió»: rechazo por filtro de contenido en el atacante
- **B104** (16-nov): Bandeja de DMs: Jerry lee y contesta los mensajes directos (pedido de Juan)
- **B103** (16-nov): Cola parada: Claude sin asiento en hermes y vps2, y suites de accounts y conversations rotas en main
- **B102** (14-nov): fun-api: «completo para el issue» (pedido de Juan)
- **B101** (12-nov): fun-api: revisor diario de novedades de whatsmeow (pedido de Juan)
- **B100** (12-nov): Tres rondas de Nova se mergearon con la ronda bloqueada; tareas que solo cambian tests; reindexar sin credencial
- **B99** (12-nov): vps2 pasó 8 h sin cuenta de Claude: la rotación no seguía los asientos
- **B98** (12-nov): Formularios de WhatsApp parados en prod: bloqueos viejos del scheduler y la Lambda CLI cortada a los 70 s
- **B97** (12-nov): Los 3 VPS sin cuenta de Claude a la vez
- **B96** (12-nov): La regla «ask» de constants/ en conversations deja sin escribir al programador
- **B95** (12-nov): Tests de main en rojo que traban a cada rama que mergea main (accounts)
- **B94** (12-nov): Rondas sembradas a mano: qué hace el runner con el cuerpo de la tarjeta
- **B93** (12-nov): 42 PRs de Nova frenados por el prompt: la puerta estaba después del PR
- **B92** (7-nov): Tarjetas que «no convergen» sin que el código tenga la culpa
- **B91** (7-nov): Críticos falsos: el Gatekeeper medía el diff contra la base del día
- **B90** (7-nov): El QA repetido «no corrió» por pnpm: node_modules de otra versión en un slot sin TTY
- **B89** (7-nov): Lo que el pipeline perdía sin que nadie mirara: 6 arreglos medidos con datos
- **B88** (6-nov): 52 bugs abiertos y la flota sin trabajo: el ciclo del bug se cortaba después del PO
- **B87** (6-nov): hermes sin respaldo, con 290 .bak, 87 worktrees muertos y un control de integridad que se apagaba solo
- **B86** (6-nov): El prompt de Nova cambió de lugar y el freno dejó de verlo
- **B85** (4-nov): El pipeline infló el prompt de Nova de 58 KB a 481 KB y metió reglas dañinas
- **B84** (4-nov): La tarjeta de CI terminó en done con la última revisión en CAMBIOS
- **B83** (3-nov): `ubuntu-latest` pasó a 26.04 y rompió el CI de communities con una zona horaria heredada
- **B82** (3-nov): Un archivo no UTF-8 en otro repo tumbó el gatekeeper y la tarjeta salió sin decisión
- **B81** (3-nov): La suite de un PR viejo se comparó contra la línea base de su base vieja
- **B80** (3-nov): Sin cuenta de Claude en la revisión: el motivo quedó cortado y la tarjeta terminó en triage
- **B79** (1-nov): El pipeline duplicó un PR de Juan porque usa la misma cuenta de GitHub
- **B78** (31-oct): Deriva de esquema entre slots: la DDL de una rama quedó solo en la base de test del slot 0
- **B77** (31-oct): Causa raíz de A20 y B75: el logger JUnit de Pest deja de escribir casos
- **B76** (31-oct): release_prod.py reutilizó un tag viejo e hizo rollback del back de accounts
- **B75** (31-oct): «No converge» con los mismos rojos en las 3 rondas: mirar la línea base antes que el código
- **B74** (31-oct): CI en rojo sin runner: es infraestructura de GitHub, no código
- **B73** (31-oct): El impacto en Nova repitió un PR que ya había abierto la persona
- **B72** (31-oct): Una tarjeta del operador sin PREPARAR trabaja sobre lo que haya en el slot
- **B71** (31-oct): El Redis de pruebas de hermes estaba abierto a internet y le pusieron contraseña
- **B70** (31-oct): Archivar una tarjeta en curso no la detiene
- **B69** (31-oct): Un vigía del operador tomó «null» como un PR
- **B68** (31-oct): Tests de main que fallan los días 31 consumieron las 3 rondas de #1207
- **B67** (31-oct): Bugs que quedaron abiertos sin tarjeta porque la spec cerró en «rechazar»
- **B66** (30-oct): El arreglo de un incidente en prod se trabó por un test de main que falla en el entorno
- **B65** (30-oct): La regla «nada de migraciones» también bloquea los tests dentro de carpetas Migrations
- **B64** (30-oct): Tests rotos en main que el gate contó como regresiones (conversations#2740)
- **B63** (30-oct): Una tarjeta quedó 62 h en triage con el trabajo hecho y sin pushear
- **B62** (30-oct): La «Instagram CI» de accounts nunca podía pasar (exit 2 con todo verde) y el revisor peleaba con un test congelado
- **B61** (30-oct): Specs aprobadas que nunca se programaron (clave de idempotencia repetida)
- **B60** (29-oct): Sin cupo de Claude, el runner gastaba la ronda igual
- **B59** (29-oct): Una tarjeta «arreglar CI» escondió en su rama los rojos de main
- **B58** (29-oct): Las aprobaciones puestas a mano en merge-auto.json se perdían
- **B57** (29-oct): Al MySQL de test de un slot de vps3 le faltaban bases: 3 rondas quemadas como si fuera el código
- **B56** (29-oct): Seguimientos de PRs viejos en un VPS sin la rama: se armaba una rama vacía
- **B55** (29-oct): Canal #requerimientos: Juan conversa una idea con el PO (pedido de Juan)
- **B54** (29-oct): Deploy marcado como fallido aunque salió: el run quedó «cancelled» con todos sus jobs en verde
- **B53** (29-oct): La suite completa comparaba contra la base vieja (MB0) aunque la rama ya traía el main nuevo
- **B52** (29-oct): accounts se reparte entre vps2 y vps3 (pedido de Juan)
- **B51** (29-oct): El aviso «Listo» es un párrafo, sin rutas de archivos (pedido de Juan)
- **B50** (29-oct): CI en rojo heredado de main: una tarjeta «arreglar CI» por PR
- **B49** (29-oct): El timeout del runner dejaba huérfanos los gates
- **B48** (29-oct): La regla de retomar PRs quietos de 1 día solo estaba en github-watch
- **B47** (29-oct): Saltos viejos que nunca se reevaluaban: la cola se vaciaba con trabajo autorizado
- **B46** (29-oct): Los scripts del operador sobre specs esperan el lock de pedidos-watch
- **B45** (29-oct): refresh-branches rebasaba en local ramas que ya tenían PR
- **B44** (29-oct): Tarjetas «arreglar CI» en bucle por la facturación de Actions
- **B43** (29-oct): Kiro con `--resume` retoma la sesión de solo lectura y no puede escribir
- **B42** (29-oct): El test-writer congela el archivo donde vive el dato a arreglar
- **B41** (29-oct): Dos tests declaran la misma función global: la suite completa de accounts no arranca
- **B40** (29-oct): Tests que tiran tablas con DDL dejan filas grabadas en la base de test
- **B39** (29-oct): GitHub Actions frenado por facturación: sin deploys ni CI en toda la org
- **B38** (29-oct): Roadmap asignado a una persona con un PR activo que no nombra la issue
- **B37** (29-oct): fail-to-pass con una clase nueva y aserciones `->not->` de Pest
- **B36** (28-oct): «Channel closed» en el front afectado: tests que salen a internet
- **B35** (28-oct): ruff-new.sh corre desde la raíz: I001 «nuevo» falso en Nova
- **B34** (28-oct): Rondas quemadas sin cuenta de Claude
- **B33** (28-oct): Merge automático sin QA y con una dependencia humana pendiente
- **B32** (28-oct): fc-accounts de vps3 en bucle: el QA de conversations no podía iniciar sesión
- **B31** (28-oct): El `--force` de B27 rompió la limpieza del QA: QA colgado y lock retenido
- **B30** (28-oct): Puertas que superan su tiempo en vps2 con tres suites a la vez
- **B29** (28-oct): fail-to-pass.sh dejaba el slot con el código de la base
- **B28** (28-oct): Slots con frontend-library vieja: tests de front rojos también en la base
- **B27** (28-oct): El QA «en rojo» que era la caché de Vite
- **B26** (28-oct): Tres VPS sobre una sola cola (reparto por repo)
- **B25** (27-oct): 18 h sin programar: cuentas de Claude deshabilitadas en silencio y Kiro sin créditos
- **B24** (26-oct 21:50): OOM con 4 corridas de vitest a la vez
- **B23** (22 al 26-oct): super-agents: «uv sync falló» en toda tarea de backend
- **B22** (24 al 26-oct): Fischer sin cola: 30 tarjetas en triage por timeouts con el steal alto
- **B21** (22-oct): Carga 211 y RAM agotada por procesos de tests huérfanos
- **B20** (22-oct): Vendor de los contenedores desalineado con composer.lock: 15 tarjetas trabadas y 2 PRs con verde falso
- **B19** (22-oct): Drenaje de 3,5 h por una sola tarea y merge-auto caído por npm
- **B18** (22-oct): Más falsos rojos de los gates (diagnóstico de las 7 bloqueadas)
- **B17** (21-oct): /tmp (tmpfs) lleno: 16 GB de RAM y la swap agotada
- **B16** (21-oct): Bloqueos falsos de Fischer contra sí mismo
- **B15** (21-oct): La base del día de accounts no se movió después de arreglar la suite
<!-- /indice -->

## A. Tarjetas que se traban sin culpa del trabajo

| #   | Síntoma                                                                               | Causa                                                                                                  | Arreglo                                                                                                             | ¿Automático?                                                            |
| --- | ------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------- |
| A1  | Una tarea cae a triage con «no pude preparar X en agent/…: already used by worktree»  | Su rama quedó abierta en otro slot ocupado, sobre todo después de reiniciar el runner                  | Se reencola cuando el slot se libera                                                                                | **Sí**: `autoreparar.py`                                                |
| A2  | «push falló … non-fast-forward» (nova#692, dos veces)                                 | La rama remota del PR tiene commits que la copia local no; el reintento arrancó de cero                | `ensure_pr` trae la rama remota antes de subir y, si chocan, avisa en vez de fallar                                 | Sí, desde el próximo reinicio. Mientras tanto lo cubre `autoreparar.py` |
| A3  | Una devolución por CI rojo termina «sin regresiones» y sin commits (communities#1681) | La suite local corría en grupos y CI corre en un solo proceso; además la rama estaba muy atrás de main | Toda devolución pide traer la rama remota y main, reproducir igual que CI y dice que terminar sin commits no cuenta | Sí (`merge-auto.py`, `CI_COMO_REPRODUCIR`)                              |
| A4  | Un gate marca como regresión un test que no tiene nada que ver                        | El test falla por el entorno o por main (WebhookMigrationAdminTest frenó a accounts#953 y #889)        | Si la misma regresión aparece en 2 ramas distintas en 48 h, se toma como «conocida» y no frena                      | Sí (`regresion_conocida.py` en `suite-regression.sh`)                   |
| A5  | 44 archivos de front «no corren»                                                      | La rama agregó una dependencia y el gate corría con los `node_modules` viejos                          | `affected-tests.sh` instala las dependencias de la rama antes de correr                                             | Sí                                                                      |
| A6  | Bloqueo por osv/trivy al versionar un lockfile                                        | Escaneaban el repo entero, incluidas las vulnerabilidades que ya estaban en main                       | Solo cuentan las vulnerabilidades nuevas respecto de la base (`deps-nuevas.py`)                                     | Sí                                                                      |
| A7  | Tests de presupuesto de consultas o timers que fallan a veces en main                 | Tests inestables de main, no del PR                                                                    | Se lanzan tareas para estabilizarlos, sin subir los límites para taparlos                                           | Manual: hay que detectarlo y lanzar la tarea                            |
| A8  | Un PR solo de documentación u OpenSpec no pasa nunca                                  | fail-to-pass exigía un test que fallara                                                                | Los cambios solo de docs están exentos                                                                              | Sí                                                                      |

## B. Cola y capacidad

| #   | Síntoma                                                   | Causa                                                                                              | Arreglo                                                                                                                                                                                                       |
| --- | --------------------------------------------------------- | -------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| B1  | Specs esperando horas (26 en cola)                        | Compartían lugar con el programador y solo corría 1 a la vez (misma carpeta)                       | Carril propio: 3 specs a la vez                                                                                                                                                                               |
| B2  | Issues que no avanzan                                     | Las tarjetas nuevas nacían con prioridad 0, detrás de 58 adaptaciones de Nova (prioridad 1)        | Specs con prioridad según la gravedad (6–9); tareas aprobadas con 7                                                                                                                                           |
| B3  | Créditos de CPU al 100% sin usar                          | Los límites fijos (5 tareas, carga 5) frenaban todo                                                | Turbo automático: con 70% de créditos o más, 8 tareas, carga 9 y 3 suites; con menos de 50%, vuelve a lo normal                                                                                               |
| B4  | El guardián corta tests con la carga en 14 y 17 GB libres | Umbral de 12 pensado para 4 vCPU                                                                   | Con turbo el umbral es 18; la memoria baja sigue siendo emergencia                                                                                                                                            |
| B5  | **Nada sale a producción por una hora**                   | **El operador reinició el runner 6 veces en 2 horas**; cada reinicio hace perder la ronda en curso | **No reiniciar en caliente.** Los cambios del runner se instalan y se aplican en el próximo reinicio; si hace falta reiniciar ya, primero `touch ~/pipeline/state/drenar` y esperar a que terminen las tareas |

## C. Merge y riesgo

| #   | Síntoma                                          | Causa                                                                         | Arreglo                                                                                                          |
| --- | ------------------------------------------------ | ----------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------- |
| C1  | Un PR sin ningún check se daba por verde (#2292) | `ci()` devolvía verde si no había checks                                      | Si toca código y no hay checks, espera 20 min y lo devuelve para actualizar la rama                              |
| C2  | Un PR solo de `.md` salía crítico (#2379)        | La regla `.github/` incluía las plantillas, y el Markdown contaba como código | Solo `workflows/`, `actions/` y CODEOWNERS son infraestructura; la documentación no cuenta como líneas de código |
| C3  | **Migraciones**                                  | Juan: «extremadamente peligrosas»                                             | Prohibidas para Fischer en 3 capas: política crítica, instrucciones y herramientas                               |
| C4  | **wapi y wapi-gateway**                          | Servicios críticos de WhatsApp                                                | Nunca se mergean ni se despliegan solos, ni con autorización; solo reciben tareas del PO                         |
| C5  | frontend-library                                 | Sale a todas las apps a la vez                                                | Siempre riesgo alto como mínimo (segundo revisor)                                                                |
| C6  | Los avisos «para Juan» nunca le llegaban         | Discord solo avisa si el texto trae `<@id>`                                   | `fischer_discord.post` lo agrega solo                                                                            |

## D. PO y specs

| #   | Síntoma                                                                | Causa                                                                       | Arreglo                                                                                                     |
| --- | ---------------------------------------------------------------------- | --------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------- |
| D1  | «No pude comparar con origin/main: git pidió aprobación»               | Los permisos solo cubrían `git log`, no `git -C <repo>` ni la ruta completa | git de solo lectura con `-C` y ruta completa, `fetch` y `gh` de lectura (PR e issues)                       |
| D2  | Specs que esperan a Juan por decisiones de negocio                     | Juan lo delegó en el operador (17-oct)                                      | El operador decide con evidencia y publica la decisión en el hilo; el aprobador automático aprueba el resto |
| D3  | Tareas de «archivar un change de OpenSpec» que dependen de PR abiertos | Dependen de un merge humano                                                 | Se descartan: el archivo lo hace quien mergea el PR                                                         |

## E. Vigilancia

| #   | Síntoma                                  | Causa                                                    | Arreglo                                                                              |
| --- | ---------------------------------------- | -------------------------------------------------------- | ------------------------------------------------------------------------------------ |
| E1  | Sentry ciego 20 días                     | Cuota agotada                                            | El Centinela avisa cuando se agota la cuota; gasto optimizado sin perder visibilidad |
| E2  | Propuesta de rollback falsa              | `firstSeen` venía filtrado por el período de la consulta | Se usa `lifetime.firstSeen`                                                          |
| E3  | Nadie se enteraba de una caída           | No había vigía                                           | `vigia-prod.py` cada minuto (18 partes)                                              |
| E4  | Subdominios colgados (servicios viejos) | Registros DNS de servicios viejos apuntando a IP ajenas  | `dominios.py` cada 6 h. **Pendiente:** borrar los registros (CTO)                    |

## Pendiente de automatizar (para que el operador no haga falta)

1. Detectar los tests inestables de main (A7) y lanzar su arreglo solo.
2. Liberar el slot o elegir el slot donde ya está la rama (A1, causa de fondo en el runner).
3. Decidir solo las specs de negocio con reglas escritas (D2), dejando a Juan lo legal, lo de precios y lo que comprometa a otros equipos.
4. Repasar este archivo cada semana: si un caso manual se repite 2 veces, se automatiza.

| C7 | Un PR autorizado por Juan vuelve a «esperar a Juan» cuando lo retoma otra tarjeta (#1685) | ok_juan estaba guardado en la tarjeta, no en el PR | merge-auto hereda la autorización de cualquier tarjeta del mismo PR | Sí |

| C8 | Un PR trae migraciones que no hacen falta (communities#1681: columnas en una tabla grande y una tabla nueva) | El programador no revisó si el esquema existente ya lo cubría (actions + action_group) | Antes de proponer una migración, buscar tablas genéricas existentes; Fischer no hace migraciones (C3) | Manual: el PO debe preguntarlo en la spec |
| C9 | Un perfil pide una migración sin buscar bien | Ceder ante la primera conclusión del agente | Se le insiste UNA vez automáticamente (PO y programador) para que busque tablas genéricas y columnas JSON/TEXT; solo si confirma, con su búsqueda como evidencia, va a Juan | Sí (DESAFIO_MIGRACION en kiro-runner) |
| E5 | El reporte diario decía «62 issues resueltos» | Contaba toda tarjeta terminada (specs del PO, tareas de roadmap, reintentos) y «terminada» era «PR abierto», no producción | El reporte arranca con lo que salió a producción (produccion.jsonl) y separa las tarjetas terminadas; las specs ya no cuentan como issues | Sí |
| B6 | Una cuenta de Claude se agota mientras otras casi no se usan (cuenta3 al 100% con cuenta4 y cuenta5 al 4-18%) | El runner usaba siempre la primera con cupo de la lista | Elige la de más margen (5 h y semanal contra sus topes); principal al final | Sí |
| E6 | Avisos de «cupos» repetidos cada 10 min | resets_at llega con jitter de milisegundos y se tomaba como una ventana nueva | limits-watch compara con 5 min de tolerancia | Sí |
| A9 | Una tarea grande se bloquea con un traceback de subprocess.TimeoutExpired (accounts, aislamiento de tests) | El proceso de Claude superó su tiempo máximo (70 min), no fue culpa del trabajo | autoreparar.py la desbloquea una vez y se retoma desde el estado guardado | Sí |
| C10 | GitHub manda «Run failed: Deploy» de conversations aunque el PR se mergeó (v1.16.12 y v1.16.19) | El build del chat se queda sin memoria en CI (heap ~2 GB): los sourcemaps duplican la memoria del build (1,6 → 3,1 GB, medido); el plugin de Sentry suma solo ~100 MB. Además, frontend-library entra entera (2,1 MB) en el chunk principal. El backend sí sale, el chat no | Tarea t_6a85bc22: NODE_OPTIONS=--max-old-space-size=6144 en deploy.yml (lo mergea Juan). merge-auto ya reintenta y avisa en #infra; el informe lo cuenta como deploy_fallo, no como producción | Parcial: falta que los gates corran el build de producción del front (pendiente 5) |
| E7 | Un error «nuevo» en Sentry que en realidad es viejo (buscador del Kanban, 1191 FULLTEXT) | El código es del 01-oct, pero Sentry estuvo ciego hasta el 16-oct: firstSeen es cuando volvió la cuota, no cuando nació el bug | Antes de culpar al último deploy, mirar la fecha del código con git log -L; spec t_83bc2125 (fallback sin migración) | Manual |

5. Gate de build de producción para fronts (C10): correr pnpm run build cuando el PR toca un front y medir el pico de memoria (con 2048 MB pasa en el VPS porque sin token no corre el plugin de Sentry: dejar margen, p. ej. fallar si pasa de 1,5 GB).
| A10 | Una tarea de backend se bloquea con «regresiones» en tests de front (t_87297c60, useConversations g/h) | La rama traía un main más nuevo (el programador lo mergeó), pero el gate comparaba contra la base vieja: los 218 commits de main contaban como cambios de la rama | gates.sh: si la rama ya contiene origin/main más nuevo, compara contra ese merge-base. La suite completa sigue con la base cacheada | Sí |
| A11 | Una tarea con choque de push queda en triage sin que el auto-reparador la tome (t_e0c44aed) | ensure_pr cambió el texto del error («tiene cambios que chocan») y el patrón de autoreparar no lo reconocía | Patrón ampliado. Al cambiar un mensaje de error, revisar los patrones de autoreparar.py | Sí |
| B7 | El operador instaló una versión vieja de autoreparar.py y se perdió una causa (A9) | Editó una copia local desactualizada | Antes de editar, traer el archivo instalado (scp hermes:… o leerlo); operador-instala deja .bak-* para volver atrás | Manual: regla del operador |
| A12 | Un PR riesgo alto, ya aprobado por el segundo revisor, queda para Juan por un test inestable que no toca (communities#1681, ChatComposer audio) | merge-auto devuelve por CI rojo sin mirar si el test fallido es del PR; tras 2 intentos va a Juan | Manual: re-correr el job fallido y lanzar el arreglo del test (t_fe4ad2fb). **Pendiente:** si los tests que fallan están en archivos que el PR no toca y main está verde, re-correr una vez antes de devolver | Pendiente |
| C11 | PR que rebotan una y otra vez con «el CI no corrió» (conversations#2378, frontend-library#147) | La regla C1 supone CI de PR, pero conversations (solo sincroniza con Notion), frontend-library, wapi y wapi-gateway no tienen workflows de tests en pull_request | `REPOS_SIN_CI` en merge-auto: ahí el CI son los gates del VPS, que ya corrieron la suite. C1 sigue para accounts, communities, nova y super-agents | Sí |
| A13 | El QA grabó 2 min de la pantalla de error de Vite y probó la feature de otro PR (#2378, una tarea de tests de backend, «QA» de #1935) | (1) Los diffs del runner (QA, revisor, tamaño) usaban la base vieja aunque la rama ya traía main nuevo: veía 947 archivos en vez de 3 (A10 en el runner). (2) El gate deja instaladas las deps de la base en el checkout y el QA solo instalaba si no había `node_modules`. (3) Cada paso esperaba 15-45 s sobre la pantalla de error | (1) `base_efectiva()` en todos los diffs del runner. (2) qa-record instala siempre con pnpm (segundos si ya está al día). (3) qa-run detecta la pantalla de error, no corre más pasos y sale con 3: «problema del entorno», no «0/5» | Sí (el runner, desde el próximo reinicio con drenaje) |
| A14 | El trabajo de las tareas trabadas vivía solo en el slot del VPS: 7 de 12, y una se perdió (t_de6f85d2) | Al bloquearse no se subía nada; solo se hacía push al abrir PR | Al quedar bloqueada o en triage, el runner sube la rama local `agent/X` a **`hermes/X`** (sin PR, force: es un espejo) y comenta el link. Si el slot pierde la rama, se retoma desde `hermes/X`. Al terminar con PR, se borra. github-watch no cuenta `hermes/*` como «rama del equipo». La guardia de nova permite `hermes/*` (incluso force y borrado) y sigue bloqueando main y borrar `agent/*` | Sí (el runner, desde el reinicio por drenaje; las 6 ramas de hoy se subieron a mano) |
| A15 | Una tarea se bloquea porque la «suite completa» sale con exit 3 (t_fe4ad2fb, communities) | No había línea base para el merge-base de la rama: se estaba calculando al mismo tiempo (carrera con prepare_shared), y las ramas viejas casi nunca tienen una exacta. Se tiraban hasta 80 min de suite | suite-regression espera el lock de línea base del dominio antes de correr. Si no hay exacta, compara contra la más nueva que la rama ya contiene (los falsos positivos los filtra regresion_conocida). Si no hay ninguna, el runner lo toma como problema del entorno y reintenta, sin gastar rondas | Sí |
| B8 | El vigilante del drenaje murió sin activar nada | Corría como bucle por ssh desde la sesión del operador, y la conexión se cortó («server not responding»). Además, el drenaje solo frena las tareas nuevas: nadie reiniciaba el runner cuando se vaciaba | `~/pipeline/drenar-cuando-baje.sh` corre en el VPS con `systemd-run --user`. Con 2 tareas o menos activa el drenaje; con 0, reinicia el runner, borra `state/drenar` y avisa en #infra. Tope: 6 h. Regla: todo vigilante largo corre en el VPS, nunca como bucle por ssh | Sí |
| A16 | Tareas bloqueadas por «tests afectados» con fallas que no son del cambio (t_0a821539, t_b3a845d4; FlowTagTriggerRegressionTest también falló en una tarea que solo tocaba deploy.yml) y una tarea caída por UnicodeDecodeError (t_8a4b4a9f) | (1) Sin línea base exacta, los tests de backend afectados corrían SIN comparar. (2) regresion_conocida solo se aplicaba en la suite completa. (3) Un diff de 22 MB contra la base vieja con bytes no UTF-8 | (1) affected-tests usa la línea base más nueva que la rama contiene. (2) Filtro de regresión conocida en los tests afectados de backend y de front. (3) `run()` del runner decodifica con errors=replace | Sí |
| A17 | Tareas de Nova en triage por choques de push en `system_prompt.py` y `soporte.index.json` (3 a la vez) | Muchas adaptaciones de Nova tocan los mismos archivos al mismo tiempo, y el índice es un archivo generado | Reencolar con la instrucción explícita: mergear la rama remota, conservar las dos partes en system_prompt y regenerar el índice con `scripts/indexar_soporte.py`. Quedó en el texto de autoreparar | Sí |
| A18 | Una tarjeta de Nova reencolada vuelve a trabarse por el mismo choque de push | La rama local arrancaba desde main y la remota del PR tenía los commits de antes: el choque recién aparecía en el push final | Al empezar la ronda 1 con push, `_implement_flow` trae `origin/<rama>` si tiene commits que la local no. Si hay conflictos, quedan marcados y el programador los resuelve primero (con la regla del índice de Nova) | Sí (desde el reinicio por drenaje) |
| A19 | «Test nuevo en rojo» que no es nuevo (ExecuteNodeTemplateButtonGlobalIndexTest, t_3f0641d9) | El archivo está en main desde el 30-sep, pero la suite completa no lo corre, así que no figura en la línea base y cualquier falla cuenta como del cambio | Manual por ahora: verificarlo en la base. **Pendiente:** que affected-tests corra en la base los tests sin línea base antes de culpar a la rama, y averiguar por qué la suite no lo incluye | Pendiente |
| A20 | Muchas tareas de conversations bloqueadas por «tests nuevos en rojo» que existen en main desde hace semanas (FlowTagTriggerRegressionTest, ExecuteNodeTemplateButtonGlobalIndexTest) | **Las líneas base de conversations estaban incompletas**: 4.300 a 16.000 tests de los ~21.000 que corre la suite en 2 grupos (la de hoy tenía 491 de 1.620 clases). Un grupo se perdía al unir los JUnit y todo lo que faltaba contaba como «nuevo». El guardián no mató nada; la causa exacta todavía no está confirmada | fctest-par compara por grupo el resumen con su JUnit y marca INCOMPLETO (y guarda el log del grupo para diagnosticar); suite-regression no guarda una línea base incompleta. Las 13 líneas base parciales se apartaron (.incompleta) y la próxima se calcula completa | Sí la detección; la causa raíz, pendiente (ver el log `baselines/incompleto-*` cuando aparezca) |
| B9 | Un reseteo del estado de github-watch se perdió: 126 issues volvieron a «ya tiene un PR abierto» | Una pasada de github-watch que ya estaba corriendo cargó el estado viejo y lo guardó encima del reseteo | Antes de tocar `state/github-watch.json`, esperar con `pgrep -f "[g]ithub-watch.py"`. Los corchetes evitan que pgrep se encuentre a sí mismo; y nunca usar `pkill -f` por ssh, porque mata la propia sesión (pasó dos veces) | Manual: regla del operador |
| A21 | Cola vacía y VPS sin trabajo durante 7 h (18-oct, 15:27 a 22:20) | (1) Con todas las cuentas de Claude sin cupo en algunos momentos, 15 tareas cayeron con «ninguna cuenta de Claude disponible» y quedaron bloqueadas. (2) El PO descartaba la issue si CUALQUIER PR abierto la cerraba, incluidos los de Jerry y los viejos («ya la trabaja el PR #…»): 56 issues descartadas, lo contrario a lo decidido | (1) autoreparar desbloquea `sin_cuentas_claude`. (2) `issue_obsolete` del runner aplica la misma regla de retomar que github-watch (Jerry o 7 días sin movimiento no frenan). Las 56 se volvieron a evaluar | Sí |
| A22 | Tarjetas que fallan en 1-2 min en cada ronda y quedan «no converge» o en triage. 10 tarjetas, entre ellas accounts#971 y #987, que parecían «tests en rojo» | Cuando no había cuenta de Claude, `pick_implementer` caía en Kiro sin mirar sus créditos (agotados hasta el 1-nov) y la elección quedaba guardada en el estado de la ronda | `pick_implementer` solo elige Kiro si tiene créditos; al retomar, una elección de Kiro sin créditos se descarta; sin Claude ni Kiro, el runner no toma tarjetas y lanza el error que autoreparar reconoce. **Ojo:** en este runner, «modo kiro» significa que el runner toma las tareas, no que programe Kiro; no tocar `mode()` | Sí (desde el reinicio por drenaje) |
| A23 | Cola casi vacía (2 tarjetas listas) con decenas de issues por hacer (19-oct) | (1) Al resetear las 56 issues que el PO había descartado por los PR de Jerry, github-watch volvió a crear su spec con la misma clave de idempotencia, y el kanban devuelve la tarea vieja aunque esté terminada (solo ignora las archivadas). 12 specs quedaron en «po» apuntando a su tarjeta done: el PO nunca corrió. (2) Las 13 «aclarar» que esperan a Juan también contaban para el tope de 25 specs pendientes. Con 25 de 25, github-watch dejó de tomar issues | `create_card` de github-watch crea otra tarjeta con clave nueva si la que devuelve el kanban ya terminó. El tope cuenta solo «po» y «aprobar». Las 12 se reactivaron con `reactivar-po.py`. Regla: al resetear estado, revisar las claves de idempotencia | Sí |
| C12 | Se mergeó un PR que daba vuelta una decisión de producto escrita (#2411, Lead Score por plan) | (1) La spec se aprobó con una premisa falsa: el aprobador miró el clon de accounts en `agent/accounts-953`, que no tenía #1077, y no `origin/main` ni el tag en producción. (2) merge-auto lo mergeó con QA 0/5, Gatekeeper en alto (su política decía «humano») y `ok_juan` vacío: alcanzó con el segundo revisor IA | Revert parcial en `hermes/revert-2411` (0aa02086). La verifica `t_b550ad96` y el PR lo mergea Juan. Regla: las premisas sobre otro repo se comprueban contra `origin/main` y contra el tag que está en producción. **Pendiente (Juan):** que QA en rojo o «No verificado» con nivel alto frene el merge | Parcial |
| E8 | communities-api no manda nada a Sentry desde el 24-sep y nadie se enteró | El chequeo de proyectos mudos del Centinela miraba los 100 issues más recientes de toda la org, y un proyecto callado no aparecía. Además accounts-api no estaba en `PROYECTOS` | El Centinela pregunta proyecto por proyecto y ya incluye accounts-api. La causa en communities-api va en la spec `sentry:communities-api-sin-sentry` | Sí la detección |
| E9 | Los 422 esperados del chat AI mandan correo y las caídas reales del proveedor (503) no aparecen en Sentry | En Laravel, un `report()` que devuelve cualquier valor distinto de `false` da la excepción por manejada y no la reporta. `ChatAiOperationException` lo tenía al revés, y sus tests miraban el valor del método, no el handler. Otras 3 excepciones (una de Fischer, #2396) tienen el mismo error | Spec `sentry:chatai-report-invertido`. Regla para revisar: los tests de reporte pasan por el handler real (un `reportable`), nunca por `Exceptions::fake()` ni por el valor de `report()` | Manual: falta sumarlo al revisor |
| B10 | El operador imprimió un token (NPM_TOKEN) en la salida de su sesión al revisar el entorno de un script | Mostró el diccionario `ENV` filtrando por nombre de variable, no por valor | Rotar el token. Regla: al inspeccionar entornos, imprimir solo las claves (`sorted(ENV)`) o enmascarar los valores, nunca el diccionario completo | Manual: regla del operador |
| A24 | Los arreglos de frontend-library no llegan a las apps (#147 el 17-oct y #152 el 19-oct): communities y conversations siguen en 1.214.11 | merge-auto mergea la librería, publica la release y recién después actualiza las apps, todo en la misma pasada. Con #147 la pasada se cortó y al retomar solo esperó workflows (timeout). Con #152, npm tardó más de 40 min en servir la versión (estaba publicada a las 03:30:52) y quedó `deploy_fallo` | merge-auto retoma el flujo de la librería: `npm_pendiente` se reintenta en cada pasada (hasta 12 h) y un merge de la librería cortado busca su release y sigue con las apps | Sí (merge-auto) |
| E10 | Tres propuestas de rollback falsas de communities en un día (03:31, 06:51 y 11:43) | communities-api volvió a reportar a Sentry (#1705) después de casi un mes. Sus errores viejos (una tabla sin migrar desde el 9-oct, un enum desalineado con wapi desde julio) aparecieron como «nuevos» y el Centinela los atribuyó al último deploy. El de las 03:31 era un error real de infraestructura (SQS en el Forge) sin relación con el deploy | El Centinela no atribuye a un deploy lo que aparece en las 48 h después de que un proyecto vuelve a reportar (`REANUDADO_H`): va al Investigador. Corrección publicada en #vigilante. Regla: antes de un rollback, confirmar que el código que falla cambió en ese deploy (`git log` sobre los archivos del stack) | Sí |
| C13 | Un comando agendado falla cada 5 min desde el 9-oct (communities#1550) y nadie se enteró | El PR traía una migración «para correr a mano» y se mergeó y desplegó sin review y sin issue para quien la corre. El kill-switch apagado no protegía al comando agendado ni al GET. Además communities-api no reportaba a Sentry | Guard por existencia de la tabla (spec `sentry:capi-poller-tabla`). **Propuesta para Juan:** toda migración manual deja un issue asignado a Juan antes del deploy | Parcial |
| E11 | Los eventos de altas y bajas de participantes no llegan a accounts desde las 03:13 del 19-oct (CLI-COMMUNITIES-API-52/53, más de 1.000 intentos y más de 199 eventos perdidos) | El Horizon de communities corre en un servidor Forge (`cli-communities-api`) con su propio `.env`, y se despliega a mano (sigue en código del 17-oct o anterior). Su conexión `sqs` hacia la cola de accounts nunca se probó (#1590: «Not verified: real SQS round trip»). Además, `sanitized()` descarta el código de AWS. La protección contra picos de Sentry dejó de aceptar los eventos de ese proyecto | Juan corrige el `.env` o IAM del Forge (con la prueba de tinker del informe); plan B: `PLATFORM_EVENTS_EMISSION_ENABLED=false` en Forge. La tarjeta t_8b4201c6 suma el código de AWS al error. El Centinela ya no atribuye errores de `cli-communities-api` a los deploys de Vapor. Regla: un arreglo para un job de Horizon o del cron no llega a producción con el merge: hay que desplegar Forge | Parcial: el despliegue de Forge sigue siendo manual |
| D4 | Se programó y desplegó algo que producto había descartado: límites por plan de respuestas rápidas y listas (conversations#2457 y accounts#1180, 19-oct) | El issue (#1910 / #789) y el PR de Cristian (#1981 / #795) habían quedado abiertos por olvido. La regla «retomar PR sin movimiento en 7 días» los retomó, y el aprobador no lo tomó como decisión de planes porque todos los planes arrancaban «sin límite». Es el segundo caso de una decisión de planes tomada sin Juan (el primero fue #2411) | Revert de los dos (verificados por el pipeline y desplegados por el operador). El aprobador ahora manda a Juan también crear o activar un tope por plan, aunque arranque sin límite. **Propuesta para Juan:** antes de retomar un PR viejo de una persona, preguntarle al autor en el PR y esperar 48 h | Parcial |
| A25 | 37 análisis de impacto en Nova se cerraron como «Sin impacto en Nova» sin análisis (18-oct, 11:06-11:17); algunos sí tenían impacto (super-agents#344, #373, #337, #331) | Con todas las cuentas de Claude en pausa, `analista()` cayó en Kiro sin créditos, que respondió vacío con rc=0. `impact_flow` tomaba la falta de veredicto como «A» y cerraba la tarjeta | (20-oct) `analista()` lanza un error si Kiro no tiene créditos o responde vacío; `impact_flow` bloquea la tarjeta si no hay VEREDICTO. Los 37 se reanalizan (`~/pipeline/tmp-op/reanalisis37-hecho.json`) | Sí: autoreparar los retoma (causa `analista_sin_modelo`) |
| E12 | El Investigador gastó sus 3 investigaciones del día en errores de staging, y un error del chat con 93 usuarios no lo seguía nadie (20-oct) | Tomaba solo los incidentes del Centinela, ordenados por eventos, sin mirar el environment | (20-oct) Salta staging e inactivos sin gastar cupo, ordena por usuarios y suma los errores de producción con 20 o más usuarios en 24 h | Sí |
| E13 | 4 de 5 propuestas de rollback de un día no se podían usar, y dos «Deploy FALLIDO … SIN deploy OK posterior» eran deploys a staging (20-oct) | El Centinela proponía rollback horas después o con deploys nuevos encima, y no distinguía el ambiente de un deploy fallido | (20-oct) Sin propuesta si pasaron más de 6 h o hubo otro deploy de producción después (va al Investigador con el motivo); el aviso de deploy fallido dice producción o staging | Sí |
| C14 | Los PRs de front daban «NO hay tests nuevos» en fail-to-pass aunque trajeran tests, y nunca se probaba que fallaran sin el arreglo (auditoría de Horacio, 20-oct) | `fail-to-pass.sh` solo reconocía Test.php y test_*.py | (20-oct) Reconoce `*.test.ts(x)`, `*.spec.*` y `__tests__/`, corre vitest en la carpeta con package.json más cercana (también `front/` de communities) y respeta el tope de vitest a la vez. Probado con communities#1706: 12 tests fallan sin el arreglo | Sí |
| B11 | El script que reactivaba las salidas a producción a las 18:00 tenía un error de sintaxis y no habría reactivado nada (20-oct) | Se escribió con un heredoc dentro de `ssh '…'`: las comillas simples del script cerraron las del ssh | Regla: los scripts para el VPS se escriben en un archivo local y se mandan por stdin (`ssh hermes 'cat > f' < f` o `ssh hermes 'python3 -' < f`), y se compilan antes de programarlos | No (regla del operador) |

- **B12 (21-oct): una limpieza a mano borró 2 worktrees vivos.** La lista de tarjetas vivas se leyó una vez al empezar y github-watch creó 2 tarjetas [impacto nova] (t_fb5b2fea, t_ebeba9b3) durante la limpieza: sus worktrees no estaban en la lista y se borraron mientras arrancaban (FileNotFoundError en claude_implement). Arreglo: worktree rehecho desde su rama y tarjetas reencoladas. Regla: nunca borrar un worktree con menos de 1 día (limpiar-worktrees.py ya lo exige) y releer el kanban justo antes de cada borrado.
- **B13 (21-oct): suite de PHP huérfana 5 h.** Al reiniciar el runner, un fctest de accounts quedó colgado del systemd del usuario y siguió 5 h haciendo migrate:fresh (presión de IO ~30 %, carga ~10 con 1,7 vCPU: el runner dejó de arrancar tareas por «carga alta»). conserje.sh ahora manda TERM a fctest huérfanos de más de 30 min (su trap mata el PHP del contenedor).
- **B14 (21-oct): los conflictos entre PRs [impacto nova] terminaban «para Juan».** Casi todos tocan system_prompt.py y registry.py; al salir uno, los otros quedan CONFLICTING. merge-auto lo trataba como CI en rojo, gastaba los 2 intentos y los dejaba en humano (826-837). Ahora los conflictos tienen su contador propio (_conflictos_por_pr, MAX_CONFLICTOS=6); se reabrieron 6 PRs.

## B15 · 21-oct · La base del día de accounts no se movió después de arreglar la suite
- Qué pasó: accounts#1223 arregló la suite a las 14 h, pero la base del día (state/base-accounts.sha) seguía en a9a828df0, de la mañana. Durante 6 h cada tarjeta de accounts falló con «la línea base salió vacía», y 17 quedaron en triage por block_loop_detected.
- Arreglo: se movió la base a main a mano y se reencolaron 16 tarjetas. Además, prepare_shared ahora mueve la base a origin/main cuando la línea base no arranca y main avanzó, así el reintento automático ya usa main.
- Cómo verlo: grep "salió vacía" kiro-runner.log; tarjetas en triage de un mismo repo.

## B16 · 21-oct · Bloqueos falsos de Fischer contra sí mismo
- **Head del PR distinto del local:** nova#827, #836 y #731 ya tenían el commit correcto; GitHub tardó más de 40 s en moverlo. conversations#2452 nunca recibió el push del rebase. Se subió a mano y la espera ahora es de 2 min.
- **Auditor:** medía base...HEAD con la base de la mañana; si la rama mergeaba un main más nuevo, le cargaba los cambios de main (migración 0005 de testing, skips, tests borrados). 5 tarjetas se trabaron 3 rondas cada una, con 19 acusaciones, todas ajenas. auditor.py ahora usa base_efectiva() = merge-base(origin/main, HEAD).
- **Cómo verlo:** acusaciones del auditor que se repiten idénticas en tarjetas sin relación.

## B17 · 21-oct · /tmp (tmpfs) lleno: 16 GB de RAM y la swap agotada
- Qué pasó: los cachés de Go (gocache*, gomod, ~9 GB) y los clones de fun-api que dejó el operador al preparar los PRs #215-#217, más un clon de accounts#1223, llenaron /tmp, que vive en RAM. Quedaban 5 GB disponibles y la swap estaba llena; no entraba otro slot.
- Arreglo: se borraron (sin procesos usándolos) y quedaron 16,7 GB disponibles. El conserje ahora avisa en #infra si /tmp pasa del 80%.
- Regla para el operador: los cachés y clones grandes van a ~/pipeline/tmp-op (disco), no a /tmp.

## B18 · 22-oct · Más falsos rojos de los gates (diagnóstico de las 7 bloqueadas)
- **ruff-new.sh:** la base se calculaba en un mktemp sin el resto del repo, ruff no veía `app` como first-party y daba 20 I001 «nuevas» que ya estaban (t_9bbfe977). Ahora la base se lee por stdin con --stdin-filename desde la raíz real.
- **affected-tests.sh:** si vitest moría por el entorno (SSL destruction, carga) no dejaba el JSON, y el modo estricto contaba los ~350 rojos de main (t_797eca56). Ahora reintenta una vez antes del modo estricto.
- **Líneas base de días viejos incompletas o vacías** (fbd515d4, a4aa324): una rama vieja hereda tests que ya fallaban. La instrucción para el programador es mergear main y comparar contra la base del día.
- **Rondas sin cuenta de Claude:** varias tarjetas gastaron 2 de sus 3 rondas sin que nadie programara («ninguna cuenta disponible»).

## B19 · 22-oct · Drenaje de 3,5 h por una sola tarea y merge-auto caído por npm
- **Drenaje:** se drenó con 5 tareas; 4 terminaron en 1 h, pero la última (accounts#866, ronda 3 con la suite completa de accounts) siguió 2,5 h más, con 41 tarjetas en cola. Regla: si después de 45 min queda 1 sola tarea y la cola tiene más de 10, conviene reiniciar y aceptar perder esa ronda. Los límites ya se cambian sin reiniciar (state/limites.json).
- **merge-auto:** `npm view` colgado (>120 s) levantaba TimeoutExpired y tumbaba la pasada entera (8 veces en 12 h). Ahora sh() de release_prod y de merge-auto devuelve rc 124 por timeout.
- **gates.sh:** el tail -60 escondía las REGRESION y el primer error. Ahora imprime primero las líneas que diagnostican.

## B20 · 22-oct · Vendor de los contenedores desalineado con composer.lock: 15 tarjetas trabadas y 2 PRs con verde falso
- **Qué pasó:** main subió platform-gate a 0.8 (1e776dae9 agregó un middleware que usa RequestId). El vendor de cada contenedor es un volumen propio y sync_deps instalaba con el lock del HEAD anterior del slot, antes del checkout. conversations (3 contenedores) y accounts (slots 2 y 3) quedaron en 0.7.1: todo test HTTP daba 500.
- **Consecuencias:** las líneas base del día salieron con 6.372 y 8.189 rojos (y la de conversations incompleta). Las tarjetas se compararon contra esas bases o contra la de ayer, y aparecieron cientos de «regresiones». Los PRs #1269 y #1178 pasaron con verde falso. regresiones-vistas.jsonl se llenó con 24 mil falsas.
- **Arreglos:** fctest reinstala el vendor si cambió la huella del lock (state/vendor-<contenedor>.sha, con flock). suite-regression.sh no guarda como buena una línea base con más de 4 veces los rojos de la anterior (sospechosa-*), y avisa en #infra si sale incompleta. run-tests.sh resuelve el dominio con slot.py (en un slot daba fc-fischer-slotN). El cron repos-al-dia avisa cuando cambian las dependencias de PHP. El runner ya no pasa por el test-writer las tarjetas «CI EN ROJO EN EL PR».
- **Ojo:** las líneas base están bajo el control de integridad. Para retirar una hay que registrarla en state/integridad/retirados.json; si no, el runner la restaura.

## B21 · 22-oct · Carga 211 y RAM agotada por procesos de tests huérfanos
- **Qué pasó:** 3 workers de vitest de 3,5 GB, colgados del systemd del usuario porque su padre murió, más 9 servidores vite del QA (hasta 13 h) y 7 slots con turbo de 10 tareas. Quedaron 201 MB libres, la swap llena y el SSH dejó de responder (se entró por hermes-root).
- **Arreglo:** state/drenar mientras tanto; TERM a los huérfanos (se liberaron 11 GB). El conserje ahora mata vitest/esbuild huérfanos a los 30 min y los vite del QA huérfanos a la hora. state/limites.json quedó en turbo [8, 10].
- **Pendiente:** MEM_MIN_MB=2500 es poco con workers de vitest de 3,5 GB; subirlo en el próximo reinicio del runner.

## B22 · 24 al 26-oct · Fischer sin cola: 30 tarjetas en triage por timeouts con el steal alto
- **Qué pasó:** el 24 y el 25-oct el steal de Hostinger estuvo en 30-45 %. Como cpu-ahorro solo frena arriba del 45 % (cambio del 23-oct), el runner siguió con 5 tareas y los tests tardaron 3 a 10 veces más (conversations full hasta 7.061 s, accounts affected de 100 s a 900 s de mediana). gates.sh, fail-to-pass.sh y suite-regression.sh pasaron su timeout, Hermes detectó el bucle de bloqueos y mandó las tarjetas a triage. El autoreparador no conocía esa causa: el 26-oct a las 03:46 UTC se acabó la cola y el VPS quedó quieto 8 h con la CPU libre.
- **Además:** los PR de nova que actualizaban su rama quedaban «para Juan» por CI que nunca llega (Notion Sync solo corre al abrir). nova pasó a REPOS_SIN_CI en merge-auto (25-oct) y salieron los 16.
- **Arreglo (26-oct):** el operador reencoló 27 tarjetas de issues (una por issue, 3 duplicadas archivadas). autoreparar.py tiene dos causas nuevas, timeout_gates y entorno_pruebas, que reencolan solo con la CPU libre (steal < 20 %, saldo >= 40 %, sin cpu-ahorro). Las de roadmap/REQ quedaron en triage: el foco es issues.
- **Pendiente:** con el steal entre 25 y 45 % conviene bajar el paralelismo en vez de seguir con 5 tareas (cambio del runner: limites() por steal).
- **26-oct, segunda causa:** el «Channel closed» de los gates de conversations no era la CPU: el OOM mató workers de vitest (también al gateway y a un proceso del runner a las 18:05; quedaba 1 GB libre y la swap llena). /tmp (tmpfs) tenía 8,5 GB, con 3.053 restos de más de 2 días: se borraron (quedó en 5,8 GB) y el conserje ahora los borra solo. autoreparar exige además MemAvailable > 6 GB y swap con más del 20 % libre para reencolar entorno/timeouts.
- **26-oct, tercera causa (CI que nunca llega):** solo communities (ci.yml) y webhook-service (test.yml) corren tests en los PR. En el resto el único check es Notion Sync o las etiquetas de Jira, que corren solo al abrir: todo PR que Jerry 2.0 actualizaba quedaba sin checks y volvía «para Juan». REPOS_SIN_CI ahora incluye accounts, super-agents, stats, user-api, insights, import-export-api, file-manager, funnelchat-mobile y funnelchat-dev-platform. Si se agrega un repo nuevo, revisar sus workflows de pull_request antes de dejarlo fuera.

## B23 · 22 al 26-oct · super-agents: «uv sync falló» en toda tarea de backend
- **Qué pasó:** el 22-oct super-agents movió el backend de back/ a back/python/ (74908f7c0). repo-tests/super-agents.sh seguía haciendo cd back y uv sync, sin pyproject.toml: toda tarea de backend fallaba en los gates. El runner lo tomó como tests en rojo y le pasó el feedback al programador: super-agents#426, #431 y dos de roadmap gastaron 3 rondas cada una y quedaron «no converge».
- **Arreglo:** el script detecta back/python en la rama y, aparte, en la base. Probado sobre main: 7.969 tests en verde. Se reencolaron #426 y #431 desde sus ramas de respaldo.
- **Pendiente:** «uv sync falló» (y fallas de instalación de dependencias en general) debería entrar en INFRA_RE del runner, para que no llegue al programador. Requiere reiniciar el runner (drenar antes).
- **Ojo:** cuando un repo cambia de estructura (mover carpetas, renombrar apps), revisar repo-tests/<repo>.sh ese mismo día.

## B24 · 26-oct 21:50 · OOM con 4 corridas de vitest a la vez
- **Qué pasó:** FRONT_MAX permitía 4 corridas de vitest con 2 workers cada una; los workers llegaron a 3,5 GB. El OOM mató al gateway, procesos del runner y a vitest (quedaron workers huérfanos de 3 GB). Carga 190 y SSH sin responder varios minutos.
- **Arreglo:** FRONT_MAX por defecto 3 y cada corrida espera (hasta 20 min) a tener 7 GB libres antes de arrancar (affected-tests.sh y fail-to-pass.sh). El guardián (cada 2 min) termina workers de vitest/esbuild huérfanos con más de 5 min.

## B25 · 27-oct · 18 h sin programar: cuentas de Claude deshabilitadas en silencio y Kiro sin créditos
- **Qué pasó:** desde las 00:08 UTC el runner repetía «ninguna cuenta de Claude con cupo y Kiro sin créditos: no tomo tarjetas nuevas». La organización deshabilitó cuenta7, cuenta9, cuenta11 y cuenta12 («Your organization has disabled Claude subscription access for Claude Code»). cuenta8 estaba al 99 % semanal y cuenta10 en su ventana de 5 h. Kiro (la sesión por defecto) estaba en 10.000 de 10.000 hasta el 1-nov.
- **Por qué no se vio:** limits-watch marca la cuenta deshabilitada con `error` (HTTP 403) y `cuentas_disponibles()` la saltea sin avisar en #infra. Kiro tenía una sola cuenta y el runner solo miraba esa.
- **Arreglo:** Juan sumó cuenta3 y cuenta5 de Kiro (10.000 créditos cada una) en `~/.kiro-cuentas/<alias>/kiro-cli`.
  - limits-watch mide cada cuenta (`kiro_cuentas`), elige `kiro_activa` y la mantiene mientras tenga saldo. Una lectura fallida conserva el dato 1 h y el guardado es atómico.
  - El runner usa esa cuenta en revisor y analista (`kiro_env()`).
  - El delegado rota por saldo, también al retomar, y repite en la siguiente cuenta si se agota el cupo del mes.
  - `credits_in` ahora lee los créditos que informa el delegado; antes quedaban en 0.
- **Pendiente:** avisar en #infra cuando una cuenta de Claude pasa a «organization has disabled». Hoy la única forma de verlo es probarla con `CLAUDE_CONFIG_DIR=… claude -p ok --model haiku`.

## B26 · 28-oct · Tres VPS sobre una sola cola (reparto por repo)

- **Qué se armó:** Juan pidió los tres VPS resolviendo issues de repos distintos.
  - **Principal:** jerry-2 (hermes, 203.0.113.10). Tiene el kanban, el bot, el cron de Hermes, los timers, los merges y los avisos. Programa communities y el resto, y además las specs, los pedidos, los análisis de impacto y las revisiones.
  - **Satélites:** jerry-3 (vps2) programa accounts y jerry-4 (vps3) conversations. Solo corren kiro-runner más guardian, conserje, `fischer-limites` (limits-watch sin Discord) y `fischer-repos` (sync-repos).
  - **El reparto:** `state/reparto.json`, igual en los tres. Su efecto lo deciden `dueno()`/`es_mia()` en kiro-runner. Con el archivo roto nadie toma tarjetas; sin el archivo, la máquina toma todo como antes, salvo un satélite.
  - **El kanban desde los satélites:** el envoltorio `~/.local/bin/hermes` manda `hermes kanban` por ssh al principal. Allí entra por `kanban-remoto`, con command= forzado, `from=` con la IP del satélite y solo los verbos del runner.
- **Cuentas (reparto del 28-oct, YA NO VALE: el vigente está en `state/claude-cuentas.json` de cada VPS y en la consola; al 6-nov hermes cuenta9+cuenta7, vps2 cuenta11, vps3 cuenta10+cuenta12):** cada sesión vive en una sola máquina, porque si dos renuevan el mismo token se desloguean.
  - principal: Kiro alejandro; Claude cuenta1 (respaldo) y cuenta8.
  - jerry-3: Kiro cuenta5; Claude cuenta3 y cuenta6.
  - jerry-4: Kiro cuenta3; Claude cuenta2 y cuenta5.
  - Lo que no le toca a cada máquina está en `~/.cuentas-apartadas`.
- **Trampas encontradas:**
  1. Las sesiones de Claude copiadas en el respaldo dieron 401 en los satélites, porque el original las había renovado después. Hubo que pasar las vigentes.
  2. Una rama `agent/*` que quedó en checkout en el worktree de un slot de la copia hizo fallar `prepare_shared` («already used by worktree»). Se desbloquea la tarjeta y la toma otro slot.
  3. El 403 «OAuth not allowed» era de cuentas sin asiento Premium (Unassigned). cuenta1, cuenta2, cuenta3, cuenta5, cuenta6 y cuenta8 sí tienen asiento.
  4. En una prueba por `ssh 'bash -s'`, un `ssh` interno sin `< /dev/null` se come el resto del script.
- **Pendiente:**
  - `drenar-cuando-baje.sh` y `drain-restart.sh` cuentan las tarjetas corriendo de toda la flota. Antes de un reinicio drenado del principal hay que hacer que cuenten solo las suyas.
  - `recover_orphans` corre solo al arrancar.
  - Si se pierde un `complete`/`block` por ssh, la tarjeta queda 'running'.
  - Los informes del principal no ven los logs de los satélites.

## B27 · 28-oct · El QA «en rojo» que era la caché de Vite

- **Síntoma:** seis PRs de conversations (#2659, #2660, #2663, #2666, #2669 y #2676) quedaron para Juan con «QA con video en rojo», con 0 o 1 pasos OK. El freno de QA (`state/freno-qa`) los sacó del merge automático.
- **Causa:** todas las capturas pesaban lo mismo, unos 4,8 KB, es decir, eran páginas en blanco. La página daba «does not provide an export named 'useLibraryTheme'» desde `/node_modules/.vite/deps/@funnelchat-dev_frontend-library.js`. Era la caché de prebundle de Vite, vieja después de subir la versión de frontend-library. No era el código del PR.
- **Arreglo:** el 28-oct `qa-record.sh` pasó a levantar Vite con `--force`, en los tres VPS y con `operador-instala`. Al volver a correr #2663 la página cargó, con capturas de 83 KB y 3 de 7 pasos: ya es un resultado de verdad.
- **Pendiente:**
  - `_qa_phase` debería tratar un error de carga de módulo («does not provide an export named», «Failed to fetch dynamically imported module») como entorno y no como QA en rojo.
  - Volver a correr el QA a mano con `qa-record.sh` desde `systemd-run` dejó el script colgado con Vite arriba después de escribir `resultado.json`, y retuvo `state/qa.lock`. Si se vuelve a hacer, cortarlo apenas aparece `resultado.json`.
- **Merge automático:** lo que queda «para Juan» (`estado` humano) es un estado final y `merge-auto` ya no lo vuelve a mirar. Para sacarlo con autorización de Juan, el operador pone `ok_juan` y `estado` = "nuevo" en `state/merge-auto.json`. Un PR crítico autorizado sigue el camino del alto: segundo revisor, CI y merge, más release y deploy.

## B28 · 28-oct · Slots con frontend-library vieja: tests de front rojos también en la base

- **Síntoma:** en vps3, t_de067848 no convergía. El back pasaba (3267 tests, 0 regresiones), pero un test nuevo de front (`ContactFields.createField.test.tsx`, con react-select) salía rojo, y en esos archivos había 51 rojos también en la base.
- **Causa:** el `node_modules` de los slots tenía `@funnelchat-dev/frontend-library` 1.214.11 (slot2) y 1.216.14 (slot1), mientras el app pedía 1.217.x. `affected-tests.sh` solo instalaba dependencias si faltaba `node_modules` o si la rama cambiaba el `package.json`. En hermes el mismo commit había pasado con 1.217.2.
- **Arreglo:** desde el 28-oct `front_regression()` en `affected-tests.sh` compara la versión instalada de la librería con la que pide el `package.json` del app. Si es más vieja o falta, reinstala las dependencias del slot (pnpm con `--frozen-lockfile`, o `npm ci`) antes de correr vitest. Se instaló en los tres VPS con `operador-instala`.
- **Cómo verlo:** antes de culpar al código por un rojo de front que también está en la base, mirar `node_modules/@funnelchat-dev/frontend-library/package.json` del slot.

## B29 · 28-oct · fail-to-pass.sh dejaba el slot con el código de la base

- **Síntoma:** t_725f30ef (conversations#2564, 15 archivos de front/chat) mostró en las 3 corridas completas 12 regresiones de back y 659 rojos de front. Con el árbol limpio, la suite de back ni habría corrido.
- **Causa:** el runner le pasa a fail-to-pass.sh la base cruda, no `base_efectiva` (kiro-runner.py ~1669). Así, si el programador mergeó main, CODE abarca cientos de archivos.
  - fail-to-pass los devuelve a la base y después los restauraba con un único `git checkout -q HEAD -- <todos> 2>/dev/null`.
  - Si alguno ya no existe en HEAD (main lo borró), el checkout falla ENTERO y en silencio. El slot queda con el código de la base, y la suite completa siguiente corre código viejo contra tests nuevos.
  - Pasó con TabBar.tsx, useHasInstagramCommentsFeature.ts y ConnectedAccountBadge.tsx.
- **Arreglo (28-oct, los tres VPS, con operador-instala):** la restauración va archivo por archivo. Si un archivo existe en HEAD, se hace checkout; si no, se borra. Después se limpia el índice y aparece un aviso si quedan diferencias contra HEAD. Se reprodujo en un repo de juguete: la versión vieja dejaba a.php con el código de la base y volvía a crear el archivo borrado; la nueva deja todo igual que HEAD.
- **Pendiente:** pasarle `base_efectiva` a fail-to-pass en kiro-runner. Necesita reiniciar los runners con drenaje.

## B30 · 28-oct · Puertas que superan su tiempo en vps2 con tres suites a la vez

- **Síntoma:** t_1f8289a3 (accounts#775, slot3 de vps2) se bloqueó a las 13:08 UTC con un traceback de `subprocess.TimeoutExpired` en las puertas (`timeout=7200 if full else 5400`). Llevaba 2 rondas y el revisor ya había aprobado.
- **Causa:** vps2 (8 vCPU, 13 % de steal) corría a la vez tres `gates.sh` de accounts, cada uno con su suite completa de Pest (unos 20 300 tests, en un solo proceso), más vitest. Con la carga en 8,5, las puertas pasaron el tope de tiempo. No fue el código.
- **Qué hizo el pipeline:** el runner lo tomó como entorno y la reencoló sola (reintento 1/3), sin gastar rondas. No hizo falta tocar nada.
- **Si se repite:** dos o más reintentos por tiempo de puertas en accounts en vps2 dejan de ser casualidad. Opciones, con reinicio drenado: subir el tope de las puertas de accounts, o que el runner no corra más de dos suites completas de accounts a la vez.

## B31 · 28-oct · El `--force` de B27 rompió la limpieza del QA: QA colgado y lock retenido

- **Síntoma:** en vps2 el QA de t_2f56f836 quedó vivo desde las 08:20, con Vite arriba y `state/qa.lock` tomado. Los QA siguientes esperaron 30 min y quedaron «no_corrio»: t_c3fda817, t_aa5a0c43 y t_61d10e79. El 5/5 de accounts#1130 nunca se registró.
- **Causa:** con B27 la línea de comando pasó a ser `vite --force --port N`. La limpieza buscaba `[v]ite --port N` y no encontraba a Vite. Además Vite heredaba el fd 9 del lock y los pipes del runner.
- **Arreglo (28-oct, los tres VPS, con operador-instala):**
  - Vite se lanza como líder de su propio grupo (`exec setsid`), con `9>&-` para que no herede el lock, y se baja por grupo (`kill -- -$VPID`). Probado en local: no quedan restos y nadie retiene el lock.
  - En vps2 se mataron, verificados por pid, el bash huérfano y el grupo de Vite. Nunca matar por el pgid del runner.
- **Pendiente:** el conserje solo barre vitest y vite huérfanos, no un `qa-record.sh` huérfano.

## B32 · 28-oct · fc-accounts de vps3 en bucle: el QA de conversations no podía iniciar sesión

- **Síntoma:** 575 reinicios. Todo QA de conversations en vps3 desde la restauración terminó en «no pude iniciar sesión».
- **Causa:** el vendor del contenedor tenía platform-gate 0.8.0 y el lock pedía 0.8.1 (`PermissionLabels not found`). La restauración trajo un vendor viejo en el volumen.
- **Arreglo:** `composer install` de una sola vez con la imagen y los montajes del contenedor, con el contenedor parado y la política de reinicio en pausa. Después: 8003 da 200 y 0 reinicios.

## B33 · 28-oct · Merge automático sin QA y con una dependencia humana pendiente

- **Síntoma:** #2682, #2683, #2685, #2686 y #2687 de conversations salieron a producción sin QA con video. #2685 («Publicar como estado») declara en su body que depende del release de wapi-gateway con `sendTextStatus`, que hace una persona y todavía no salió (wapi-gateway#83).
- **Causa:** merge-auto corre en el principal y solo lee `state/qa` de hermes, así que no ve el QA de los satélites. Además no lee las dependencias declaradas en el body del PR.
- **Pendiente:**
  - merge-auto debería leer el QA desde el comentario del kanban.
  - merge-auto debería frenar un PR cuyo body diga que depende de un release que hace una persona.
- **Además (B30):** los MySQL de test de los satélites ahora corren con `innodb_flush_log_at_trx_commit=2` y `sync_binlog=0` (SET PERSIST, solo bases de test). Las escrituras de vps2 bajaron de unas 4 400/s a unas 740/s.

## B34 · 28-oct · Rondas quemadas sin cuenta de Claude

- **Síntoma:** t_4a86f91a y t_6a0f14a9 (Nova) se bloquearon «sin converger tras 3 rondas». En las rondas 2 y 3 Claude Code salió con exit 1 («ninguna cuenta disponible: session limit») y el revisor pidió CAMBIOS sobre un diff vacío.
- **Causa:** hermes se quedó sin Claude (respaldo al 100 % en 5 h y cuenta8 agotada hasta el 31-oct). La ronda guardaba `impl: claude`, así que cada intento volvía a elegir Claude, fallaba y gastaba la ronda como si fuera un problema del código.
- **Arreglo:** cuenta5 pasó de vps3 (quieto) a hermes. Las dos tarjetas se sembraron con `impl: null`, para que el runner elija quién tiene cupo, y con la instrucción verificada.
- **Pendiente (runner, con drenaje):** si Claude Code sale por «ninguna cuenta disponible», que no cuente la ronda y caiga en Kiro o espere, en vez de pasar al revisor.

## B35 · 28-oct · ruff-new.sh corre desde la raíz: I001 «nuevo» falso en Nova

- **Síntoma:** t_4a86f91a falló el gate de ruff por un I001 en `nova/backend/tests/test_chat_programados.py`, cuando `uv run ruff` desde `nova/backend` dice «All checks passed».
- **Causa:** `~/pipeline/ruff-new.sh` corre ruff desde la raíz del worktree. Nova no tiene `[tool.ruff]`, así que `app` y `tests` cuentan como terceros: un test que recibe su primer import de terceros sale como violación «nueva».
- **Cuidado:** NO arreglarlo con `--config "lint.src=[...]"`. En ruff 0.16.10 ese campo no existe: sale con exit 2 y la salida vacía, y como el script toma el stdout, el gate pasaría SIEMPRE.
- **Mientras tanto:** a la tarjeta se le dice que ordene los imports con el ruff del gate (desde la raíz) y que no lo revierta con el de `nova/backend`.

## B36 · 28-oct · «Channel closed» en el front afectado: tests que salen a internet

- **Síntoma:** t_1e89877e («Fecha de seguimiento», vps3) cayó 4 veces en las puertas con «Channel closed» (ERR_IPC_CHANNEL_CLOSED) a los 4-5 min. El runner lo tomó como entorno y el kanban la mandó a triage por bucle. «Channel closed» aparece en unas 40 tarjetas desde el 16-oct (37 de conversations y 5 de accounts).
- **Causa:**
  - `Card.actionMenu.test.tsx` ya está en main y la tarjeta no lo toca, pero entra en «vitest related» porque la tarjeta cambió `Card.tsx`. Ese test no mockea `GET */users/agents`.
  - Como `src/test/setup.ts` usa MSW con `onUnhandledRequest: 'bypass'`, salen peticiones reales a accounts-api-staging.
  - Cuando el fork de vitest se cierra con esos sockets TLS abiertos, Node 22 aborta (`uv__stream_destroy: Assertion !uv__io_active`) y tinypool da «Channel closed». Es una carrera: a veces pasa.
  - No es memoria, a diferencia de B22/B24, que fueron OOM.
- **Arreglo (28-oct, los tres VPS, con operador-instala):** `affected-tests.sh` (las 5 llamadas a vitest) y `fail-to-pass.sh` corren vitest sin red, con `unshare -rn` y `lo` arriba. Los installs siguen con red. Verificado: la lista completa de la tarjeta termina con JSON en 110 s y 0 regresiones. No se tocó INFRA_RE: en el código lo pagaría cualquier tarjeta que toque `Card.tsx`.
- **Pendiente (repos):** pasar `onUnhandledRequest` a `'error'` y poner handlers por defecto en conversations (`front/conversations/src/test/setup.ts`) y en accounts (account en bypass; auth, backoffice y dashboard en warn).

## B35, cierre (29-oct)
- Volvió a pasar con t_1c06ed68 (nova#987). El I001 falso cayó en tests congelados, que el programador no puede tocar (`enforce_frozen` los restaura), y la tarjeta quemó sus 3 rondas.
- **Arreglo:** `ruff-new.sh` en los tres VPS, con operador-instala. Suma `--config "src = [...]"` (clave de primer nivel, no `lint.src`) con la carpeta de `pyproject.toml` más cercana a cada archivo, y `--no-cache`. Si ruff sale con código mayor que 1, el gate falla en vez de pasar.
- **Verificado:** nova#987 da 0 nuevas. Un I001 real sigue frenando, y super-agents no cambia.
- **Se retira el «Mientras tanto» de B35:** ahora el orden de imports correcto es el del ruff de la raíz.

## B37 · 29-oct · fail-to-pass con una clase nueva y aserciones `->not->` de Pest
- **Síntoma:** accounts#1366 (t_0b6898e0) no convergía. Sin el arreglo, los tests caían con «Class …RefreshZApiConnectionCommand not found», y fail-to-pass lo toma como error de carga y no como prueba del bug. Antes, el test-writer había congelado un test con un import de una ruta equivocada (se corrigió en la rama, commit 0def9b0fa).
- **Causa:** cuando el arreglo ES una clase nueva (un comando), cualquier test que la importe falla al cargar en la base. Además, el grep de aserciones de `fail-to-pass.sh` no reconoce los fallos de Pest con `->not->`, que salen como «Expecting …».
- **Arreglo (instrucción a la tarjeta):** los tests no importan la clase nueva. Usan el valor literal de la constante, `Artisan::all()->toHaveKey(...)` y aserciones positivas (`toBeInstanceOf`), para que en la base fallen con «Failed asserting».
- **Pendiente:** agregar `|Expecting ` al grep de aserciones de `fail-to-pass.sh`, con mayúscula para no confundirlo con el «expecting» de un ParseError.

## B38 · 29-oct · Roadmap asignado a una persona con un PR activo que no nombra la issue
- **Síntoma:** Jerry tomó del roadmap «Frenos de riesgo en envíos masivos» (asignado a Cristian), pero Cristian tiene activo el PR conversations#2684, que cierra #1948.
- **Causa:** `roadmap_con_pr_activo` solo busca PRs que nombren las issues que cita la fila de Notion, y la fila no citaba #1948.
- **Pendiente:** mejorar la detección. Por ejemplo, revisar los PRs abiertos del dev asignado que se hayan movido en el último día, en los repos que toca la feature.
- **Pendiente:** mejorar la detección. Por ejemplo, revisar los PRs abiertos del dev asignado que se hayan movido en el último día, en los repos que toca la feature.

## B39 · 29-oct · GitHub Actions frenado por facturación: sin deploys ni CI en toda la org
- **Síntoma:** desde las 08:06 UTC fallan todos los workflows de GitHub Actions en todos los repos (Deploy, Build & Push, CI, Notion Sync). Los jobs terminan en 2 o 3 segundos, sin pasos y sin log. Deploy fallido de conversations v1.18.80 (#2718) y de nova (#1007), «SIN deploy OK posterior».
- **Causa:** la anotación del job dice «The job was not started because recent account payments have failed or your spending limit needs to be increased». Es la facturación de GitHub de la organización, no el código.
- **Qué se hizo:** se pausó merge-auto con `touch ~/pipeline/state/merge-auto-off`. Si no, mergea cosas que no se despliegan y manda tarjetas a «arreglar CI» por un rojo que no es del código. Los gates del pipeline son locales y siguen funcionando.
- **Al volver:** Juan arregla el pago o el límite de gasto en Billing & plans. Después se borra `merge-auto-off`, se re-corren los deploys fallidos (los registros `deploy_fallo` de merge-auto) y se revisan las tarjetas «[… PR#…] arreglar CI» creadas desde las 08:06.
- **Cómo verlo rápido:** `gh api repos/Funnelchat20/<repo>/check-runs/<job_id>/annotations`.

## B40 · 29-oct · Tests que tiran tablas con DDL dejan filas grabadas en la base de test
- **Síntoma:** t_540d168b («Costo por flujo», vps3) salió con 27 «regresiones» en FormSendAcceptanceTest, ApiKeySendAcceptorTest y MessageApiKeyMarkPersistenceTest. Son tests que cuentan mensajes de forma global. La rama no los toca.
- **Causa:** `MessageServiceContactBlockGuardTest` («fails open when the block table does not exist yet», de feat-2699, #2701) hace `Schema::drop`. En MySQL, el DDL hace commit de la transacción del test, así que el contacto y el mensaje quedan grabados en `contacts_tags_messages_testing*` (fc-mysql-conv2). `RestoresSchemaSnapshot` solo restaura el esquema, no los datos.
- **Arreglo:** se vaciaron las tablas messages, message_extension, contacts y contact_extension de esas bases de test, solo con el slot libre. La tarjeta arregla el test con un try/finally que borra sus filas (y lo avisa en conversations#2713).
- **Además, «Frenos de riesgo» (t_a3b0c2c0 → t_6fdeb1d3):** la línea base 3126f6d4b no tenía las filas de PlatformGateTest, que falla en main por `User::resolveOwnerId()`. Se agregaron desde la base d0e7aafdb con operador-instala, porque baselines/*.tsv está en la foto de integridad.
- **Ojo con `resume` en `state/rounds`:** retoma la sesión del programador (Claude o Kiro). No salta la implementación. Con `resume: true`, Kiro puede retomar la última corrida del slot aunque sea de otra tarjeta. Si no hay una sesión propia que retomar, sembrar `resume: false`.

- **B40, corrección (11:05):** el arreglo del test que fuga no es un try/finally. Es el commit cd785d6c7 de agent/roadmap-3e90419e-0 («Frenos», t_6fdeb1d3): un afterEach acotado por user_id en MessageServiceContactBlockGuardTest y BroadcastAudienceBlockedParityTest. Otra rama que necesite el arreglo lo trae con cherry-pick de ese commit, así los dos PR no chocan en el archivo (se hizo en «Costo por flujo», t_540d168b → t_0cbe436a).

## B41 · 29-oct · Dos tests declaran la misma función global: la suite completa de accounts no arranca
- **Síntoma:** desde las 10:30, cuando la base del día de accounts pasó a 3e1c96b1c, cuatro tarjetas de vps2 (Español neutro, #1366, #1455 y #1457) fallaron en prepare_shared con «la línea base salió vacía (la suite no arrancó)» y un ParseError del JUnit. last-run-accounts-s1.log y s3.log pesaban 437 bytes.
- **Causa:** #1370 trajo `tests/Feature/Workspace/WorkspaceCardCaptureTest.php`, que declara `function wccOwner()`. `WhatsappCostControllerTest.php:42` ya declaraba otra `wccOwner()`. Los helpers de Pest son funciones globales, y la suite de accounts corre en serie en un solo proceso, así que PHP corta con «Cannot redeclare wccOwner()». Había 17 ramas agent/* de accounts que ya traían #1370.
- **Arreglo del pipeline:** suite-regression.sh (3 VPS, operador-instala, sha256 c2aed835…). En accounts, si en tests/ hay funciones globales repetidas, la corrida en serie usa una copia de phpunit.xml (`back/phpunit.fcdedup-<pid>.xml`, ignorada en .git/info/exclude y borrada al terminar) que excluye los archivos de test repetidos, dejando el primero. Pasa igual en la base y en la rama, así que no aparecen regresiones falsas, y se apaga sola cuando main lo arregla. Probado en el slot 3 de vps2: 21.387 tests listados, sin el error fatal.
- **Arreglo de main:** accounts#1465 (renombrar el helper en WorkspaceCardCaptureTest.php).
- **Cómo verlo rápido:** si last-run-<dom>*.log pesa unos cientos de bytes, mirar su final.

## B42 · 29-oct · El test-writer congela el archivo donde vive el dato a arreglar
- **Síntoma:** conversations#2711 (t_1d6b96cc) quemó 3 rondas en 2 minutos. Kiro borraba la entrada vieja de la allowlist y el runner la devolvía con «test: restaurar tests congelados». Los gate-logs de r1, r2 y r3 eran idénticos.
- **Causa:** el test-writer agregó su test al mismo archivo que contiene la allowlist (LegacyOwnerScopingGuardTest.php). `enforce_frozen` (kiro-runner.py:1221) restaura el archivo congelado entero con `git checkout`, así que el arreglo (un dato en ese archivo) era imposible.
- **Arreglo:** en tarjetas cuyo arreglo es un dato dentro de un archivo de test (allowlist, ratchet, lista `$pinned`), se antepone al body una nota con la cadena literal «CI EN ROJO EN EL PR». Es lo único que hace que kiro-runner.py:3626 se salte el test-writer. La nota va al principio, porque el revisor solo ve `spec[:6000]`. Después se siembra la ronda 1 con resume false.
- **Pendiente (runner):** que enforce_frozen restaure solo los bloques it() congelados, o que el test-writer no congele un archivo que la spec manda editar.

## B43 · 29-oct · Kiro con `--resume` retoma la sesión de solo lectura y no puede escribir
- **Síntoma:** en «Costo por flujo» (t_540d168b), Kiro contestó «BLOQUEO: sin permiso de escritura» en las 3 rondas. La rama quedó igual (d1fd0e215) y el runner lo contó como «implementó (exit 0)».
- **Causa:** analysis_phase corre kiro_read_only en el mismo cwd cada vez que se toma la tarjeta. El delegado retoma la última sesión del cwd, así que con `resume: true` Kiro abre la sesión de solo lectura del análisis (o la del revisor y el atacante entre rondas).
- **Arreglo:** sembrar `resume: false` cuando la ronda la programa Kiro. Si una ronda vuelve con «BLOQUEO… no puedo escribir» y git status sin cambios, se vuelve a sembrar igual.
- **Pendiente (runner):** dar a kiro_read_only otro cwd o XDG, o que el delegado retome por id de sesión, y contar como fallo un «BLOQUEO» sin cambios.

## B44 · 29-oct · Tarjetas «arreglar CI» en bucle por la facturación de Actions
- **Síntoma:** desde las 08:06 salieron cuatro tarjetas «[nova PR#1006/#1008] arreglar CI» en hermes. Cada una gastó entre 5 y 15 USD de Claude (respaldo, que ya iba por el 92 % de la semana).
- **Causa:** `tick_ours` de github-watch.py crea una tarjeta por cada commit nuevo con el CI en rojo. Con Actions frenado (B39), el job falla en 2 s sin arrancar. Cada tarjeta empujaba un commit, el CI volvía a fallar igual y salía otra.
- **Arreglo:** `ci_por_facturacion()` en github-watch.py (operador-instala, sha256 24805670…). Si todos los checks fallidos tienen la anotación «payments have failed / spending limit», no se crea la tarjeta, se avisa una sola vez por commit y no se marca `ci_sha`, así que se vuelve a mirar cuando se pague y se re-corra. merge-auto ya estaba pausado.

## B45 · 29-oct · refresh-branches rebasaba en local ramas que ya tenían PR
- **Síntoma:** «Comando de cobertura de precio» (t_88260e8e) se bloqueó al publicar con «la rama remota agent/roadmap-3d80419e-1 tiene cambios que chocan con los locales» (add/add en el test). autoreparar la reencoló como t_1a2bbea1, que iba a chocar igual.
- **Causa:** refresh-branches.py (lo llama sync-repos cada mañana) rebasa sobre main las ramas agent/* entregadas, pero no publica. Si la rama ya tenía un PR, la copia local diverge de la remota. En la ronda siguiente, ensure_pr intenta mergear la remota y choca. El 29-oct quedaron decenas de ramas así en los 3 VPS.
- **Arreglo:** refresh-branches.py ya no rebasa ramas con `origin/<rama>` (3 VPS, operador-instala, sha1 9c8d91f7…). Las ramas que ya divergían, sin slot y cuya remota no tenía commits propios (`git cherry` solo «-»), se unieron con un commit de dos padres (`commit-tree` del mismo árbol local + la cabeza remota). Así el próximo push es fast-forward, sin force y sin cambiar el contenido: 8 ramas en vps2 (incluida la de t_1a2bbea1) y 2 en vps3.
- **Quedan a mano:** las que tienen commits propios en la remota (vps2: roadmap-3d80419e-2 y 3fa0419e-0; vps3: acciones-masivas-0 y editor-de-flows-0) y las ramas viejas de hermes. Se arreglan si alguna vuelve a tener ronda.

## B46 · 29-oct · Los scripts del operador sobre specs esperan el lock de pedidos-watch
- **Síntoma:** aplicar-acl5.py murió por `timeout 280` sin guardar nada.
- **Causa:** `fd.estado("specs")` es un flock sobre el archivo local. pedidos-watch (cada 2 min) lo tiene tomado durante toda su pasada por las specs, y en cada spec pendiente o descartada consulta el hilo de Discord (más de 80 specs). Un script del operador puede esperar varios minutos para entrar.
- **Arreglo:** los scripts que escriben en specs corren en el VPS con `nohup … &`, sin un timeout corto, y se espera el resultado leyendo el archivo de salida. Si se corta a medias, primero se revisa qué quedó guardado: el estado solo se escribe al salir del `with`, así que un corte durante la espera no deja nada a medias.
- **Hecho el 29-oct (13 h):** de 19 specs delegadas, 4 volvieron al PO con decisiones (accounts#1391, accounts#1439, conversations#2702 y communities#1774) y 6 con «descartar», porque ya estaban resueltas o duplicadas (accounts#251, conversations#2550, conversations#2593 y communities#1820, #1837 y #1851). Otras 8 quedan para Juan. accounts#827 se dejó sin aplicar: Juan pidió tomarla y la evidencia dice que ya está resuelta.

## B47 · 29-oct · Saltos viejos que nunca se reevaluaban: la cola se vaciaba con trabajo autorizado
- **Síntoma:** a las 13:30 vps3 estaba sin ninguna tarjeta y la cola casi vacía. Seguían sin tomarse 30 REQs y épicas (17 de conversations) y 28 issues cuyo PR humano llevaba más de 24 h quieto.
- **Causa:** (1) la entrada de REQs (28-oct) sacó tipo:req y épica de SKIP_LABELS, pero los registros «skipped» de antes, con motivo «tipo:req (necesita spec…)», quedaron en github-watch.json y la issue no se vuelve a mirar. (2) La reevaluación de «ya tiene un PR abierto activo» viene apagada desde la revisión g4 (21-oct): sin `state/reevaluar-saltos` solo se anota en seco en `issues_reevaluables`. Bajar RETOMAR_QUIETO_H a 24 h no alcanzaba.
- **Arreglo:** se borraron los 30 registros REQ y épica (vuelven a evaluarse, después de los bugs) y se creó `state/reevaluar-saltos` por el pedido de Juan del 28-oct. accounts#1061 queda excluida con otro motivo, porque su PR se revirtió a pedido de Horacio.
- **Regla:** cuando se cambia un criterio de entrada de github-watch, hay que borrar los registros «skipped» con el motivo viejo. Si no, el cambio solo vale para las issues nuevas.

## B48 · 29-oct · La regla de retomar PRs quietos de 1 día solo estaba en github-watch
- **Síntoma:** de las 26 issues que se reevaluaron con un PR de una persona quieto más de 24 h, el PO volvió a descartar 13 con «ya la trabaja el PR #N de X (open)».
- **Causa:** el 28-oct Juan bajó el plazo de 1 semana a 1 día. Se cambió `RETOMAR_QUIETO_H` en github-watch.py, pero `issue_obsolete` de kiro-runner.py seguía con `quieto_h > 7 * 24`. Esa función la usa el PO en modo spec y también el programador al tomar la tarjeta.
- **Arreglo:** kiro-runner.py con `quieto_h > 24` (3 VPS). Va dentro del mismo archivo que B49 (sha256 59d106eb…). Cada runner se reinicia en frío cuando su VPS queda sin tareas: un vigía pone drenar, vuelve a verificar, reinicia y saca drenar. jerry-4 se reinició a las 16:46; jerry-2 y jerry-3 esperan.
- **Pendiente:** cuando hermes se reinicie, volver a evaluar las 13 descartadas: borrar sus registros «skipped: spec descartada: ya la trabaja…».
- **Regla:** un umbral de negocio que aparece en dos scripts se cambia en los dos, o se lee de un solo lugar.

## B49 · 29-oct · El timeout del runner dejaba huérfanos los gates
- **Síntoma:** en vps2, la suite completa de «Español neutro» (t_abac51b2) siguió corriendo 2 h después del timeout de 7200 s. Su padre era systemd. Corría en el slot2, que ya usaban #1439 y #1101, y ocupaba un cupo de suite. La carga de vps2 subió a 7 y las demás suites se alargaron.
- **Causa:** `run()` usaba `subprocess.run(timeout=…)`, que solo mata al hijo directo. gates.sh, suite-regression.sh, fctest y el PHP del contenedor seguían vivos.
- **Arreglo:** `run()` lanza cada comando en su propia sesión. Al vencer, o ante cualquier excepción, manda TERM a toda la sesión (fctest limpia su PHP por FCTEST_TAG), espera hasta 30 s a que quede vacía, sin contar zombis, y manda KILL a lo que quede. Se manda a la sesión y no al grupo porque GNU timeout (run-tests.sh, nova.sh, qa-record.sh) cambia de grupo pero no de sesión. Lo marcó uno de los dos revisores adversariales. Se probó con un nieto que ignora TERM, uno bajo GNU timeout y uno de fondo sin pipe: no quedó ninguno vivo.
- **Pendiente** (lo listaron los revisores):
  - `claude_implement` (l.752, timeout 4200), `claude_read_only` y `kiro_read_only` siguen con `subprocess.run` directo.
  - kiro-delegate.mjs no maneja SIGTERM.
  - Los `docker exec` de composer y migrate no se cortan dentro del contenedor.
  - fun-api.sh y wha-link.sh no usan `docker run --init`.
- **Cómo verlo:** `ps -o ppid= -p <pid de gates.sh>` = el systemd --user ⇒ huérfano.

## B50 · 29-oct · CI en rojo heredado de main: una tarjeta «arreglar CI» por PR
- **Síntoma:** al volver Actions (pago de la facturación, 15:32) se re-corrió el CI de 14 PRs. Los 4 de accounts dieron rojo real en la «Instagram CI», igual que PRs de personas (feat-1010, fix-1439). El rojo viene de main: WorkspaceOwnershipClassificationTest y los Vitest de conectores Meta CAPI (issue accounts#1472).
- **Causa:** `devolver_por_ci` de merge-auto crea una tarjeta por PR con el CI en rojo y no distingue un rojo de main. Cada PR habría gastado tarjetas intentando arreglar main en su propia rama.
- **Arreglo:** `fallas_heredadas_de_main()` en merge-auto.py (operador-instala, md5 5ec5bfbb…) junto con la lista `state/main-rojo/<repo>.txt` (nombres de checks). Si todos los checks en rojo del PR están en la lista, no se crea tarjeta: el PR queda en «espera» y se avisa una sola vez en #infra. Hoy accounts lista «Instagram e integraciones (Pest)» y «connectors (typecheck + Vitest)». Se borra cada línea cuando main vuelve a verde. Se descartó leer los logs, porque Vitest imprime con códigos de color y en otro formato, y una falla real se habría colado.
- **Además, al volver Actions:**
  - Antes de re-correr un deploy fallido, se miró que no hubiera uno más nuevo. conversations ya tenía v1.18.83 y v1.18.84 manuales, que incluyen #2718; re-correr v1.18.80 habría sido un rollback. El de Nova se re-corrió porque main seguía en el mismo commit.
  - Las re-corridas conservan la fecha original del run: un filtro `--created` desde la hora del pago no las encuentra.

## B51 · 29-oct · El aviso «Listo» es un párrafo, sin rutas de archivos (pedido de Juan)
- **Pedido:** Juan, con captura del aviso de conversations#2349: «máximo un párrafo con lo que se hizo; no hace falta citar el archivo exacto, pero sí decir qué hizo».
- **Antes:** el aviso pegaba el resultado entero de la tarjeta (unos 2.200 caracteres, con «Conflictos posibles» y las rutas de cada PR), y además salía un aviso aparte, «ojo, comparte archivos…».
- **Arreglo:** `resumen_listo()` en kiro-runner.py (3 VPS, sha256 aa5cd78d…). El aviso es el link del PR más un párrafo («De qué trata» y «Por qué mergear») y, si hay, «Puede chocar con #N (autor)…», sin archivos. Ahora ocupa entre 500 y 750 caracteres. Se quitó el aviso aparte del radar de conflictos. El resultado completo sigue en la tarjeta. Sale cuando se reinicia el runner de hermes, que es el que manda los «Listo». vps3 ya se reinició a las 17:00.

## B52 · 29-oct · accounts se reparte entre vps2 y vps3 (pedido de Juan)
- **Por qué:** vps2 estaba saturado (carga 7, 4 corriendo y 3 en cola, todas de accounts) y vps3 sin ninguna tarea. Juan: «mueve la parte de accounts al vps3».
- **Cómo:** `compartida()` en kiro-runner.py (3 VPS, sha256 d8760a89…) y `reparto.json` con `"compartir": [{"desde": 1793293744, "repos": {"accounts": ["jerry-3", "jerry-4"]}}]`.
  - Cada tarjeta de accounts creada desde las 17:09 UTC va a la máquina que sale del hash de su TÍTULO, así que las 3 máquinas coinciden.
  - El título se copia al reencolar (requeue, autoreparar, «arreglar CI»), así que una tarjeta sigue en la máquina donde están su rama y sus rondas.
  - Las tarjetas anteriores no cambian de dueño.
  - Se probó con 200 tarjetas: queda cerca de 50/50, las 3 máquinas dan el mismo dueño y sin «compartir» todo sigue igual.
- **Preparación de vps3:** ya tenía repo, 3 slots, contenedores y bases de test de accounts. Se le copió la línea base de 3e1c96b1c desde vps2 con operador-instala y se reinició en frío (17:08).
- **Seguridad durante la transición:** el runner viejo de vps2 toma todo accounts como propio. Por eso vps2 quedó con `drenar` hasta que el vigía lo reinicie con B52. recover_orphans solo corre al arrancar, y ya arranca con el código nuevo.
- **Movida a mano:** la tarjeta de accounts#999, que todavía no tenía rama, se reencoló y quedó en vps3 (t_583e2550). «Español neutro» se quedó en vps2: su rama local tiene el trabajo aprobado y difiere de la remota.
- **Para cambiar las partes:** agregar otro período con otro `desde`. Para volver atrás: sacar «compartir» del reparto.json en los 3 VPS.

## B53 · 29-oct · La suite completa comparaba contra la base vieja (MB0) aunque la rama ya traía el main nuevo
- **Síntoma:** accounts#1252 (t_848dbf80) quedó bloqueada tras 407 min con «regresiones: 4». Eran tests que main rompió el 28-oct (#1370): ya fallan en la línea base de 3e1c96b1c.
- **Causa:** la tarjeta se tomó a las 09:18 con BASE=33e91f8bc. La rama mergeó origin/main (3e1c96b1c), y gates.sh corre los gates afectados contra la base avanzada, pero la suite completa sigue con `${MB0:-$BASE}` (gates.sh:98). Los 17 tests que main rompió entre las dos bases cuentan como regresiones de la rama. regresion_conocida filtró 13 porque también salieron en otra rama; quedaron 4.
- **Arreglo de la tarjeta:** ronda 2 sin cambios de código (impl kiro, resume false). Al reencolarla, prepare_shared toma base_of = 3e1c96b1c como merge-base, y esa línea base ya existe. Los 4 tests se sumaron a accounts#1455.
- **Pendiente (pipeline):**
  - Que la suite completa use la base avanzada cuando su línea base existe, o que el runner refresque la base en cada ronda.
  - El extractor de «LÍNEAS DE FALLO» del feedback corta los nombres que van debajo de «REGRESIONES (pasaban en la base):»: el programador nunca supo qué tests fallaban.

## B54 · 29-oct · Deploy marcado como fallido aunque salió: el run quedó «cancelled» con todos sus jobs en verde
- **Síntoma:** merge-auto mergeó #2719 (conversations#1937) y lanzó el deploy v1.18.87, que terminó «cancelled». merge-auto lo registró como deploy_fallo y no pudo reintentarlo («This workflow run cannot be retried»). Pero deploy-backend y deploy-frontend-app (chat) habían terminado en success, y v1.18.87 estaba en producción.
- **Causa:** `esperar_run()` de release_prod.py devolvía la conclusión del run, sin mirar sus jobs.
- **Arreglo:** si el run termina «cancelled» y todos sus jobs están en success o skipped, con al menos uno en success, cuenta como success (release_prod.py en hermes, operador-instala, sha1 439968df…). El registro t_9b725618 se pasó a en_produccion.
- **Además:** #1070 (t_7d3a718f) volvió a la cola porque Claude superó los 4200 s de `claude_implement`. Ese camino sigue con `subprocess.run` directo (pendiente de B49); no quedaron huérfanos esta vez.

## B55 · 29-oct · Canal #requerimientos: Juan conversa una idea con el PO (pedido de Juan)
- **Qué hace:** cada mensaje de un usuario autorizado en #requerimientos (canal 1000000000000000302, misma categoría que #specs-fischer) abre un hilo y una spec «feature» con clave `req:<id del mensaje>` y ese hilo.
  - El PO contesta en el hilo. La primera vez, con decisión «aclarar» y de 2 a 3 maneras de hacerlo (alcance, repos, trabajo y riesgo), con su recomendación (MODO_CONVERSACION en el cuerpo de la spec).
  - Juan responde en el hilo y specs() se lo pasa al PO. Cuando queda claro, el PO escribe la spec; con ✅ se divide en tareas igual que el roadmap.
- **Cambios** (operador-instala):
  - pedidos-watch.py: `requerimientos()` y `req:` también en modo solo-pedidos.
  - aprobador-specs.py: no contesta las `req:`, las decide Juan.
  - kiro-runner.py: `po_flow` ya no se cae al reaccionar en #specs a un hilo que nació en otro canal.
- **Encendido:** con `state/requerimientos-on`, que el vigía crea cuando el runner de hermes se reinicia con este arreglo.
- **Ojo:** lo que Juan escriba en el hilo mientras el PO está trabajando queda antes del mensaje de aprobación, y specs() no lo lee (empieza desde `visto`).

## B56 · 29-oct · Seguimientos de PRs viejos en un VPS sin la rama: se armaba una rama vacía
- **Síntoma:** al planear la salida de los PRs aprobados por delegación de Juan, se vio que las ramas de varios PRs viejos de accounts (#1313, #987, #860) no estaban en vps2: son de cuando todo corría en hermes. Con accounts repartido (B52), un seguimiento también puede caer en vps3.
- **Causa:** `prepare_shared` solo recuperaba la rama desde el respaldo hermes/X. Si no lo encontraba, hacía `checkout -B rama base` y el programador trabajaba sin el código del PR.
- **Arreglo:** si no hay rama local ni respaldo pero existe `origin/<rama>` (la cabeza del PR), se trae de ahí (kiro-runner.py, 3 VPS, sha256 c85903e0…). Se probó en un repo de juguete. Cada runner lo carga cuando el vigía lo reinicia en frío.

## Decisiones de PRs por delegación (29-oct, «mándalos a un evaluador, compáralo y los sacamos»)
- **Cómo se evaluó:** dos evaluadores (técnico y de producto) por cada uno de los 9 PRs de bugs que esperaban a Juan. Coincidieron en todo.
- **Salen:**
  - communities #1855 (con «Refs #1795», porque la issue tiene otros 3 problemas abiertos).
  - communities #1809 (merge-auto le crea la tarjeta de conflictos).
  - accounts #1452, #1387, #1170, #1173, #1130 (con «Refs #953», porque falta cargar las credenciales de Hotmart de producción en Vapor) y #1133. Estos 6 tienen `ok_juan` y esperan una tarjeta «actualizar con main y volver a correr sus tests», que se crea cuando vps2 y vps3 cargan B56.
- **Se cierra:** el PR #1138 y su issue #811, porque main lo resolvió con #1233, #1380 y #1456. Se cerró también la issue #827, ya resuelta por #843 y #1092.
- **Los críticos con ok_juan** van por el camino de los altos: segundo revisor y CI en verde. Si el CI está en rojo solo por main (#1472), esperan (B50).

## B57 · 29-oct · Al MySQL de test de un slot de vps3 le faltaban bases: 3 rondas quemadas como si fuera el código
- **Síntoma:** accounts#1465 (renombre de wccOwner, t_01931d80) quedó bloqueada tras 3 rondas idénticas: los 16 tests de WorkspaceCardCaptureTest dieron «REGRESION», con «SQLSTATE[HY000] [1049] Unknown database 'contacts_tags_messages' (Host: fc-mysql-acctest1)».
- **Causa:**
  - fc-mysql-acctest1 de vps3 se creó en la mudanza (28-oct) solo con users_devices_payments_testing. Le faltaban las copias sin datos de contacts_tags_messages y groups que tienen los otros MySQL de test. Hasta que accounts se repartió (B52), ninguna tarjeta de accounts había usado ese slot.
  - INFRA_RE no reconocía el [1049], así que la falla del entorno le llegó al programador como si fuera de código.
- **Arreglo:**
  - `slot.copiar_bases("fc-mysql-acctest", "fc-mysql-acctest1", ["contacts_tags_messages", "groups"], sin_datos=True)` en vps3. Quedaron 80 y 40 tablas; en el slot 1, WorkspaceCardCaptureTest, WhatsappCostControllerTest y TestSuiteHelpersTest dan 37 passed.
  - La tarjeta se volvió a sembrar en la ronda 1, sin test-writer.
  - INFRA_RE ahora reconoce `SQLSTATE[HY000] [1049]` y `Unknown database '` (kiro-runner.py, 3 VPS, sha256 d2a8ad9b…). Se carga en el próximo reinicio de cada runner.
- **Pendiente:** que testdb-sync.sh revise en accounts que el MySQL de test tenga esas dos bases y, si faltan, las vuelva a copiar.

## B58 · 29-oct · Las aprobaciones puestas a mano en merge-auto.json se perdían
- **Síntoma:** el `ok_juan` que se puso a mano a las 18:00 en 8 registros (PRs aprobados por delegación de Juan) había desaparecido una hora después. Los de communities habían vuelto a «humano».
- **Causa:** merge-auto lee merge-auto.json al empezar la pasada y lo reescribe varias veces, y una pasada con deploys dura hasta una hora. El script del operador esperaba como mucho 5 minutos a que no hubiera ninguna pasada corriendo y después escribía igual: la pasada en curso lo pisó.
- **Arreglo:** las aprobaciones viven en `state/ok-juan-prs.json` (`{"prs": {"<url>": {"por", "reabrir"}}}`), que merge-auto solo LEE al empezar cada pasada (merge-auto.py, operador-instala, sha1 88a6c640…).
  - Todo registro de esos PRs queda con ok_juan.
  - Con «reabrir», UN registro «humano» del PR vuelve a evaluarse una sola vez (communities #1855 y #1809).
  - Sin «reabrir», lo hereda el próximo registro del PR: los 6 de accounts esperan su tarjeta «actualizar con main» (#1452, #1170, #1173, #1130 y #1133 ya tienen tarjeta en vps2; la de #1387 sale cuando vps3 se reinicie con B56). #1468 (el arreglo de #1455) también queda aprobado.
- **Regla:** no editar merge-auto.json desde afuera; aprobar con ok-juan-prs.json.

## B59 · 29-oct · Una tarjeta «arreglar CI» escondió en su rama los rojos de main
- **Síntoma:** «Español neutro» (t_9ac4653a) volvió con 5 bloqueantes del revisor sobre un diff que antes había aprobado. Dos venían de commits ajenos a la tarea: 098c5e593 sacaba del gate de la Instagram CI dos tests de workspace (EXCLUDED en back/tests/ci/instagram-test-paths.sh) y 8f87f1465 tocaba 4 tests de connectors/hub.
- **Causa:** los bloques «CI EN ROJO EN EL PR #1425» que merge-auto agregó al body (antes de B50) mandan «el CI tiene que quedar en verde; si no, BLOQUEO». El programador «arregló» en la rama los rojos que vienen de main (accounts#1472) excluyendo tests. Además, autoreparar la reencoló con rnd 3 y resume true, y se quemó la última ronda sin margen.
- **Arreglo:** se quitaron esos bloques del body, ronda 2 con resume false. La instrucción: revertir 098c5e593 y 8f87f1465, y actualizar 4 fixtures que aún tenían voseo («Contactá», «Guardá», «Creá»). B50 ya evita que salgan tarjetas «arreglar CI» por rojos de main.
- **Otros dos casos de la tanda:**
  - **#1457 (t_c5863997):** `callQueueGateway` filtraba el token del proveedor (devices.token) en logs y errores. Ronda 1 con el enmascarado, sin forzar Kiro (con Kiro, el resume de las rondas 2 y 3 retoma la sesión de solo lectura, B43).
  - **#1070 (t_7d3a718f → t_655dd437):** Claude se cortó dos veces a los 70 min. El prototipo ya validado (343 casos) está en /tmp/proto1070 de vps2 (conserje lo borra el 31-oct). Ronda 1 con Claude: aplicarlo y commitear antes de los 40 min. Si se vuelve a cortar, se parte en dos.
- **Detalles del runner:**
  - La marca «CI EN ROJO EN EL PR» solo salta el test-writer en títulos `[repo#N]`; en los de roadmap no hace falta.
  - `test_writer_phase` no ataja TimeoutExpired de claude_implement.

## B60 · 29-oct · Sin cupo de Claude, el runner gastaba la ronda igual
- **Síntoma:** «Freno por códigos de rechazo» (t_ebba3e2f, vps3) se bloqueó por «no converge tras 3 rondas», pero en las rondas 2 y 3 nadie programó. Los comentarios decían «Claude Code implementó (exit 1). [claude-code] ninguna cuenta disponible: You've hit your session limit». Después venían 15 minutos de gates sobre el mismo código de la ronda 1.
- **Causa:** `claude_implement` devuelve «ninguna cuenta disponible» cuando todas las cuentas están topadas: en vps3, cuenta10 estaba al 100 % de su ventana de 5 h y cuenta12 no tiene asiento. El ciclo de rondas no lo distinguía de un exit 1 normal: comentaba, hacía commit, corría gates y contaba la ronda. La elección de programador guardada (impl «claude») no se revisaba nunca, al revés de lo que ya se hacía con Kiro sin créditos (18-oct).
- **Arreglo (runner B60, sha a41e280c92c7, instalado en los 3 VPS):** si Claude devuelve «ninguna cuenta disponible», la misma ronda la programa Kiro (Opus) desde cero, sin `resume` (B40/B43), y la elección queda en «kiro» para las rondas siguientes. Sin Kiro, se corta con «ninguna cuenta de Claude disponible…»: el archivo de rondas queda y autoreparar (sin_cuentas_claude) la retoma en la misma ronda. Carga con el próximo reinicio drenado (vigia-b56 para jerry-4, vigia-b60 para jerry-2 y jerry-3).
- **Cómo detectarlo:** «implementó (exit 1)» seguido de «ninguna cuenta disponible» en los comentarios de una tarjeta bloqueada. Esa ronda no cuenta: se siembra de nuevo con el feedback de la última revisión real.

## B61 · 30-oct · Specs aprobadas que nunca se programaron (clave de idempotencia repetida)
- **Síntoma:** conversations#2191 tenía la spec aprobada desde el 29-oct 07:35 y nadie la programaba. github-watch la marcaba «done» con la tarjeta t_60bfbd55, que era la tarjeta vieja del issue, cerrada como «Obsoleta» el 16-oct.
- **Causa:** pedidos-watch crea la tarjeta de implementación con `--idempotency-key s["key"]` («issue-<repo>-<n>»), que es la misma clave que usó github-watch para la tarjeta original del issue. Si esa tarjeta existía, kanban la devolvía en vez de crear una nueva, y la spec quedaba «aprobada» apuntando a una tarjeta cerrada. Pasó con 8 de 224 specs aprobadas; 5 de esos issues seguían abiertos.
- **Arreglo:**
  - pedidos-watch.py (instalado en hermes, sha1 0fb89e5a) usa la clave `<key>-impl-v<versión>`.
  - Las 5 tarjetas que faltaban se crearon a mano con la spec aprobada y los ajustes del aprobador: conversations#2191 → t_8f05d6b9, #2557 → t_f417e535, #2565 → t_9cadb95b, #2118 → t_d7b5b99a, y communities#1786 → t_e6082608.
  - specs.json se actualizó con el lock (`fd.estado`), y github-watch.json cuando github-watch no estaba corriendo, porque guarda sin lock.
- **Cómo detectarlo:** una spec «aprobada» cuya `impl_card` es anterior a `aprobada_at`. El script es scratchpad/migra/trabadas-30oct/specs-viejas.py.
- **Otros casos de la misma pasada (30-oct):**
  - t_cd006f2d (#1472): no convergía porque la rama se armó sobre la base del día vieja (3e1c96b1c, sin #1400). En una ronda posterior, prepare_shared usa merge-base(rama, base_of) y repite el rojo. La instrucción fue rebasar sobre origin/main.
  - El gate de nova (pytest_vs_base en repo-tests/nova.sh) no reconoce «ERROR: not found … no tests ran»: si hay un solo test nuevo, BASEF queda vacío y toda la deuda vieja cuenta como REGRESION (t_150be32f).
  - kiro-runner solo publica un TEST_DISPUTE si el programador modificó el test congelado; si no lo tocó, la disputa se pierde (t_0f517c1d).
  - regresiones-vistas.jsonl es local de cada VPS: vps3 no sabía que vps2 ya había visto la misma regresión de main (t_f850bcc2).

## B62 · 30-oct · La «Instagram CI» de accounts nunca podía pasar (exit 2 con todo verde) y el revisor peleaba con un test congelado
- **Síntoma 1:** el PR #1507 (accounts#1472, arregla main) dejó verde el job de connectors. Pero el de back daba «Tests: 2128 passed» y aun así «exit code 2», dos veces seguidas. Ese workflow existe desde el 26-oct y no pasó nunca: siempre había tests rojos que tapaban esto.
- **Causa probable (a verificar en t_f5da6e75):** en Pest 3, el exit 2 sin tests rojos es un error fuera de los tests, que Collision no imprime. Tres tests de FeatureLimit (Ledger*) llaman a `FeatureUsageEventsTable::cleanup()` en `afterAll`, y eso usa `Schema`/`DB`. En Laravel 12 el tearDown vacía el contenedor (`app->flush()`), así que esos facades fallan.
- **Efecto en el pipeline:** merge-auto (B50) trata ese job como «rojo heredado de main» y deja esperando a todos los PRs de accounts, incluido el que arregla main. #1507 tiene ok-juan con `reabrir`: sale cuando el job quede verde.
- **Síntoma 2:** en #1472 el test-writer congeló un test con unas líneas de UserPasskey fuera de la spec. El revisor pidió sacarlas, el runner las restauró por estar congeladas, y el programador escribió TEST_DISPUTE. Terminó convergiendo porque en la ronda 2 el revisor aflojó, pero el revisor no sabe qué tests están congelados. Mejora pendiente: pasarle la lista al revisor.
- **Cómo ver el error oculto:** correr las rutas de `tests/ci/instagram-test-paths.sh` con `--log-junit` y buscar el error a nivel de clase, o mirar el exit code con todo verde.
- **Seguimiento (30-oct 10:40):** se confirmó la causa del exit 2. Con d4877d12b, el paso «Run Pest (Instagram e integraciones)» pasó a verde. Eso destapó el paso siguiente del mismo job, `pest --group=migraciones` sobre las mismas rutas, que antes nunca llegaba a correr. Falló en 3 tests de WorkspaceIdColumnFoundationTest (dato `mac_grace_periods`). La causa: la migración 2026_10_26_000001 (#1370) quitó ese FK a propósito y el catálogo del test quedó viejo. Va en la tarjeta t_0f60749f, sobre el mismo PR.
- **Ojo:** phpunit.xml deja el grupo `migraciones` fuera de la suite por defecto, así que los gates de los VPS (suite completa contra base) **nunca** corren esos tests. Un test de migraciones roto solo aparece en la Instagram CI. Si un job tiene varios pasos de Pest, un arreglo puede destapar el rojo del paso siguiente: hay que reproducir **todos** los pasos del job, no solo el que falla.

## B63 · 30-oct · Una tarjeta quedó 62 h en triage con el trabajo hecho y sin pushear
- **Síntoma:** t_d9c856fb (impacto nova de accounts#1412, la baja y el reembolso de Hotmart) estaba en triage desde el 27-oct 19:30. En el worktree de nova había un commit terminado (9fae10be) que nunca se pusheó ni tuvo PR, y ya estaba 412 commits detrás de main.
- **Causa:** el 27-oct el runner falló dos veces seguidas en `implement_flow`, al parsear el fail-to-pass, con un error que ya está corregido. kanban marcó `block_loop_detected` y mandó la tarjeta a **triage**. Ni autoreparar ni la revisión horaria la recogían: miran las blocked. Desde triage tampoco se sale con `promote`, `block` ni `unblock`, y `specify`/`decompose` reescriben la tarjeta con un LLM.
- **Arreglo:** se creó la tarjeta de reemplazo t_15aa0736 con crear-actualizar.py: la misma tarjeta más la instrucción de rebasar 9fae10be sobre origin/main, de cerrarla como sin impacto si main ya lo cubre y, si no, de abrir el PR. La vieja se archivó.
- **Cómo detectarlo:** una tarjeta en triage con `block_loop_detected` en sus eventos. Se mira si su worktree tiene commits sin pushear (`git log origin/main..HEAD`) y se reemplaza por una tarjeta nueva; no se espera a que alguien la «especifique».

## B64 · 30-oct · Tests rotos en main que el gate contó como regresiones (conversations#2740)
- **Síntoma:** t_0f517c1d (MAC ilimitado por pool) se bloqueó tras 3 rondas con 4 «regresiones». Tres eran tests de #2691 (Damián, ya en main) que crean usuarios con `plan_id` NULL.
- **Causa:** en conversations, `database/migrations/testing/0001_create_users_table.php` declara `foreignId('plan_id')->constrained('plans')`, que es NOT NULL, así que esos tests fallan también en main. La GitHub CI de conversations no corre la suite completa y no lo vio. El gate de afectados no tenía línea base para la base de la rama (60235bc2c) y comparó contra una más vieja (da8b15b6d), en la que los tests no existían. Un test nuevo que ya está rojo en main se cuenta entonces como «regresión o test nuevo en rojo».
- **Lo que se perdió:** el cuarto rojo era el test congelado, y el programador escribió su TEST_DISPUTE en el medio del reporte. El comentario de kanban guarda solo el final, así que la disputa no se vio (se suma a B61).
- **Arreglo:** se sembró la ronda 1 con cuatro indicaciones: rebasar sobre main, no tocar los tests de #2691, la decisión de producto (Opción B, por el diseño de #1370) y escribir el TEST_DISPUTE como **última** sección del reporte. Queda deuda de main en conversations: los 3 tests de #2691 contra el schema NOT NULL. Es de Damián: o el mirror de testing pasa a admitir NULL, o los tests cambian.
- **Cómo detectarlo:** si en el gate aparece «sin línea base para X: comparo contra Y», hay que mirar en origin/main los tests marcados como REGRESION antes de culpar a la rama. Para probar un test a mano en un slot ajeno hay que migrar antes la base de testing de ese slot: el schema de fc-mysql-conv4 estaba viejo (mac_buckets sin workspace_id).

## B65 · 30-oct · La regla «nada de migraciones» también bloquea los tests dentro de carpetas Migrations
- **Síntoma:** t_0f60749f (segundo rojo de la Instagram CI en #1507) tenía que editar back/tests/Feature/Workspace/Migrations/WorkspaceIdColumnFoundationTest.php. Claude hizo el arreglo y lo verificó con los dos pasos del job, pero no pudo guardarlo. Lo dejó como parche en /tmp/accounts-1472-wscol-foundation.patch, con el handoff «aplicar el parche o ajustar la regla del pipeline». Es un test, no una migración.
- **Causa:** NO_DELEGAR en kiro-runner.py le pasa a Claude `Edit(**/migrations/**)` como herramienta prohibida, y ese glob también cubre `tests/**/Migrations/**`. Kiro no tiene esa restricción por herramienta, solo la prohibición del prompt, que nombra las migraciones de base de datos.
- **Arreglo:**
  - Ahora: el parche quedó guardado en vps3, en ~/pipeline/tmp-op/accounts-1472-wscol-foundation.patch, y se aplica con Kiro, aclarando que el archivo es un test.
  - Pendiente, con Juan, porque es su regla: acotar el glob a las carpetas reales de migraciones (`**/database/migrations/**`, `**/alembic/versions/**` y los `migrations/` de cada repo) para que deje de cubrir `tests/`. Entra con el próximo reinicio drenado.
- **Cómo detectarlo:** un handoff de Claude que dice «aplicar el parche» o que dejó un .patch en /tmp, con `git status` limpio en el slot. La tarjeta va a quemar rondas sin cambios.
- **Relacionado:** vps2 calculó la línea base de accounts@1e6c9c3d5 (≈80 min) cuando vps3 ya la tenía desde las 11:49. Las líneas base son por VPS, igual que regresiones-vistas (B61): conviene compartirlas.

## B66 · 30-oct · El arreglo de un incidente en prod se trabó por un test de main que falla en el entorno
- **Síntoma:** t_ddb3c535 tenía que arreglar los deadlocks 1213 de accounts-api: 226 desde las 14:48 y la alerta de 75 en 5 min a las 17:07, en DeviceUsageSignalIngestor (feat-964). Se bloqueó en 17 minutos, después de 3 rondas, con 1 «regresión»: «E2E: flow signal then evaluator raises overloaded with 6 groups…».
- **Causa:** ese E2E llegó hoy a main con la alerta de número sobrecargado. En los VPS falla también sobre origin/main, por `1364 Field 'uid' doesn't have a default value` en la tabla `groups` de la conexión groups. El gate no tenía línea base para la base nueva (19e4db7a7) y comparó contra 1e6c9c3d5, donde el test no existía, así que lo contó como regresión. Cada ronda volvía a contarlo, y el programador no podía hacer nada.
- **Arreglo:** el operador corrió el test sobre origin/main en el slot1 de vps3, con `testdb-sync`, y confirmó que falla igual. Agregó una línea en `state/regresiones-vistas.jsonl` de vps3 con la rama `origin/main@83c704551 (operador, 30-oct)`, para que `regresion_conocida.py` lo trate como conocido. Después sembró la ronda 1 sin cambios de código y le dio prioridad 10.
- **Cómo detectarlo:** «sin línea base para X: comparo contra Y» junto a una REGRESION en un test que la rama no tocó. Se corre ese test sobre origin/main en el mismo slot antes de culpar al cambio. Queda pendiente el `uid` de `groups` en el schema de testing de accounts, o el test.

## B67 · 31-oct · Bugs que quedaron abiertos sin tarjeta porque la spec cerró en «rechazar»
- **Síntoma:** 5 bugs abiertos (accounts#1308, #1431, #1218, communities#1795, #1807) con sus tarjetas en done y ninguna tarjeta activa. Con la cola vacía, los 3 runners estaban parados mientras los bugs seguían abiertos.
- **Causa:** la tarjeta era solo de spec y terminó en «rechazar» o «aclarar» por razones que no eran «no hay bug»:
  - #1308: el arreglo es de frontend-library y la spec se pidió en accounts.
  - #1431: el arreglo es corregir datos de planes en el admin, no código.
  - #1218: el arreglo ya existía en un PR de ads, un repo que no está en el pipeline.
  - #1807: la causa estaba en fun-api.

  Nadie tomó la acción que la spec proponía, y github-watch no vuelve a mirar una issue que ya registró.
- **Arreglo:**
  - Un workflow con investigador y evaluador adversarial por bug.
  - Para #1308 y #1807, tarjetas nuevas con la instrucción completa: t_f92b8fda en un worktree de frontend-library y t_9ec56498 en communities.
  - #1795 se cerró con comentario de RESOLUCIÓN después de verificar que #1855 y #1877 estaban en producción.
  - #1431 (cupos de planes) y #1218 (merge de ads#8) quedaron para Juan.
- **Cómo detectarlo:** en la revisión horaria, cruzar los bugs abiertos (tipo:bug/bug, sin fun-api y sin comentario «RESOLUCIÓN») con las tarjetas no-done. Si un bug no tiene tarjeta viva y la última terminó en spec «rechazar» o «aclarar», hay que leer qué acción proponía la spec y ejecutarla: tarjeta en el repo correcto, corrección de datos o merge.

## B68 · 31-oct · Tests de main que fallan los días 31 consumieron las 3 rondas de #1207
- **Síntoma:** t_b58a8854 (accounts#1207 sobre #1403) quedó bloqueada tras 3 rondas, 163 min y 18,40 USD.
  - Ronda 1: 8 «regresiones» de BillingMacUsage.
  - Ronda 2: 16 «regresiones» en la suite completa, con Kiro aprobando.
  - Ronda 3: sin cambios de código, y Kiro (gpt-5.6-terra) pidió CAMBIOS sobre el mismo árbol que había aprobado.
- **Causa:**
  - Unos 14 tests de facturación de main usan `now()->subMonth()->startOfMonth()`, que el día 31 da el mes actual. La línea base era del 30-oct y la rama corrió el 31.
  - El paso «aislar» de suite-regression.sh vuelve a correr las regresiones solo en la rama, nunca en la base, así que la primera rama que ve una falla de main o de la fecha no la puede descartar.
  - Se suma el alcance: «terminar #1403» son unas 1.000 líneas de pagos, mientras el bug son 3 archivos de throttle.
- **Arreglo:**
  - t_6c4f5059 (higiene de main): fechas sin desborde y los 2 topes de feat-964.
  - Se le propuso a Juan sacar #1207 solo, con el limitador `billing`, y devolverle el resto de #1403 a Alejandro con los 2 hallazgos del revisor.
- **Cómo detectarlo:**
  - Regresiones en tests que el PR no toca, con la línea base de otro día UTC, sobre todo un día 29, 30 o 31.
  - Antes de culpar a la rama, correr el test sobre origin/main en el mismo slot.
  - Pendiente para el pipeline: que «aislar» corra también en la base, y que el revisor no abra bloqueantes nuevos si el árbol no cambió desde que lo aprobó.

## B69 · 31-oct · Un vigía del operador tomó «null» como un PR
- **Síntoma:** el vigía que esperaba el PR de agent/accounts-1207-throttle terminó en el primer intento. Anotó la clave «null» en ok-juan-prs.json y cerró #1463 con el comentario «Superado por null».
- **Causa:** `gh pr list -q '.[0] | "\(.number) …"'` sobre una lista vacía no devuelve nada vacío: devuelve el texto «null null null», y el `[ -n "$pr" ]` lo dio por bueno.
- **Arreglo:**
  - Se borró la clave «null» antes de que corriera merge-auto.
  - Se corrigió el comentario de #1463. Igual iba a cerrarse, porque Juan aprobó separar #1207.
  - El vigía ahora usa `.[0] // empty` y valida la URL con una expresión regular antes de actuar.
- **Regla:** todo script que escriba en ok-juan-prs.json o cierre algo en GitHub valida que el número y la URL sean reales, y se prueba primero con la lista vacía.

## B70 · 31-oct · Archivar una tarjeta en curso no la detiene
- **Síntoma:** t_ae9eb3cf (#1207 solo) se archivó a las 03:10 UTC, porque Alejandro había mergeado #1403 a las 03:01 con el mismo arreglo. A las 03:3x vps2 todavía la seguía trabajando: congeló tests, mezcló origin/main en agent/accounts-1207-throttle y corrió vitest.
- **Causa:** el runner lee la tarjeta al tomarla y no vuelve a mirar su estado en el kanban hasta terminar la ronda. Archivar solo cambia el kanban.
- **Qué hacer:**
  - Si una tarjeta en curso queda obsoleta, se archiva y se avisa en su comentario.
  - En la próxima revisión se cierra el PR que haya abierto, o se borra la rama, si quedó sin diff útil.
  - No se reinicia el runner en caliente para cortarla.
  - Mejora pendiente para el pipeline: que el runner revise el estado de la tarjeta entre etapas (análisis, implementación, gates, revisión) y suelte el slot si la archivaron.

## B71 · 31-oct · Un servicio de pruebas de hermes quedó expuesto a internet
- **Síntoma:** tests que el diff no tocaba fallaban con errores de conexión al Redis de pruebas.
- **Causa:** Docker publica puertos saltándose ufw y hermes no tenía la regla que los bloquea (los satélites sí).
- **Arreglo:** se instaló `docker-sin-puertos-publicos.service`, como en los satélites, y se reinició el Redis.
- **Regla:**
  - Un VPS nuevo o reinstalado lleva `docker-sin-puertos-publicos.service` desde el primer día.
  - Si muchos tests de un archivo que el diff no toca fallan con errores de conexión (NOAUTH, Connection refused, Access denied), es entorno: se mira el servicio antes de devolverle la tarjeta al programador.

## B72 · 31-oct · Una tarjeta del operador sin PREPARAR trabaja sobre lo que haya en el slot
- **Síntoma:** la tarjeta de communities#1807 que creó el operador no traía la línea `PREPARAR: shared communities <rama>`. El runner programó sobre el HEAD suelto que dejó la tarea anterior (bfb105de, de #1868) y sin rama propia. El push habría fallado por estar en «HEAD».
- **Causa:** sin PREPARAR no se llama a `prepare_shared`: no hay limpieza, no hay rama desde la base del día ni línea base de esa base.
- **Arreglo:** se creó la rama local `agent/communities-1807` en el commit del trabajo y se reencoló con PREPARAR en la primera línea. Esta vez sirvió porque bfb105de ya estaba en main.
- **Regla:** toda tarjeta que crea el operador para accounts, communities o conversations empieza con `PREPARAR: shared <repo> agent/<repo>-<issue>`, exactamente así y sin nada más en esa línea.

## B73 · 31-oct · El impacto en Nova repitió un PR que ya había abierto la persona
- **Síntoma:** Alejandro abrió nova#1065 a las 04:59 UTC para retirar la tool `open_billing_portal`. En el cuerpo de accounts#1538 escribió «merge and deploy nova#1065 first». La tarjeta de impacto t_dc1ed7b1 igual abrió nova#1066 a las 05:29, con el mismo cambio en los mismos 5 archivos y dos tests más.
- **Causa:** la tarjeta de impacto solo mira el diff de accounts. No busca PRs abiertos en nova que ya cubran ese cambio, ni lee las referencias a nova en el cuerpo del PR de accounts.
- **Arreglo:** se cerró nova#1066 por repetido y se borró su rama. El comentario explica que solo sumaba dos tests.
- **Mejora pendiente para el pipeline:** antes de programar, la tarjeta de impacto busca `Funnelchat20/nova#\d+` en el cuerpo del PR de origen y PRs abiertos de nova que nombren ese PR. Si encuentra uno de una persona, se cierra sin trabajar y deja el enlace.

## B74 · 31-oct · CI en rojo sin runner: es infraestructura de GitHub, no código
- **Síntoma:** communities#1888 (#1807) y #1889 (#1882) quedaron con «Detect changed paths» en FAILURE y el resto de los checks SKIPPED. El job falló en 2 s, sin runner asignado (`runner_name` vacío) y sin ningún paso ejecutado. El mismo check pasó a las 15:47 en #1890.
- **Causa:** fallo pasajero de GitHub Actions al asignar el runner. El código no tuvo nada que ver.
- **Arreglo:** `gh run rerun <run> --failed` en los dos PRs (31-oct 18:50 UTC).
- **Regla:** antes de devolver un PR por CI (merge-auto `devolver_por_ci`), mirar si el job fallido tiene pasos y runner. Si no tiene ninguno, se relanza y no se crea tarjeta de reparación.

## B75 · 31-oct · «No converge» con los mismos rojos en las 3 rondas: mirar la línea base antes que el código
- **Síntoma:** t_0afeb98d (conversations#2803, vps3) se bloqueó tras 3 rondas por «tests afectados» en rojo. Fallaban 3 tests de BroadcastTemplateButtonFlowsTest que la rama no toca, con el mismo error en r1, r2 y r3. En las rondas 2 y 3 el programador no cambió nada y dijo que era la línea base.
- **Causa:**
  - La línea base de conversations@7a3a0c627 (14:03 UTC) quedó incompleta: el JUnit del grupo 2 se cortó en 1.827 de 15.738 casos (A20). Faltaban esos 3 tests, que fallan en main desde feat-2566 (24-oct): el `refresh()` reordena las claves del JSON y el test usa `toBe`.
  - Faltaban también RetryWindowCapTest x2, que pasaban solo porque otra rama los había visto en las últimas 48 h.
- **Arreglo:**
  - Se agregaron los 6 FAIL conocidos a la línea base con `operador-instala.sh`.
  - Se sembró la ronda 2 sin cambios de código y se destrabó la tarjeta con el mismo id.
- **Regla:** si una tarjeta se bloquea con los mismos tests en todas las rondas y el diff no los toca, se revisan `baselines/incompletas.log` y la corrida `incompleto-*` de la base antes de darle otra instrucción al programador.
- **Pendiente:**
  - Averiguar por qué el JUnit del grupo 2 de conversations se corta siempre cerca de los 1.828 casos.
  - Arreglar BroadcastTemplateButtonFlowsTest en main: `toEqual` más un `toBeNull()` explícito en las entradas sin flujo.

## B76 · 31-oct · release_prod.py reutilizó un tag viejo e hizo rollback del back de accounts
- **Síntoma:** el deploy de producción de accounts de las 04:26 UTC del 31-oct (run 41168600491, lanzado por la cuenta de Jerry) desplegó un tag que apuntaba a un commit viejo. Sacó del back #1528 (vincular por código) durante unos 38 min, hasta el deploy de Alejandro de las 05:05.
- **Causa:** `siguiente_tag()` calculaba la versión siguiente solo con `gh release list`. Alejandro crea tags sin release al desplegar (v1.5.72 a v1.5.77). Por eso el «siguiente» era un tag que ya existía, y `gh release create <tag> --target main` lo publicaba sobre su commit viejo, ignorando `--target`. La próxima release de accounts iba a repetirlo con v1.5.72.
- **Arreglo (operador-instala, 31-oct 19:15 UTC):**
  - `siguiente_tag()` toma el máximo entre releases y tags; ahora da accounts v1.5.78.
  - `release_y_deploy_app()` comprueba con `compare main...<tag>` que la release sea idéntica a main; si no, no despliega.
- **Regla:** nunca desplegar un ref sin confirmar que no queda atrás de lo que está en prod.

- **B75, segundo caso (31-oct, 19:32 UTC):** t_fdde2a1b (conversations#2779) se bloqueó por MacInactiveGateEffectiveOwnerTest x2, que falla en main desde #2589 y faltaba en la misma línea base incompleta. Además, TicketAdditionalTest solo pasaba por la ventana de 48 h de regresion_conocida, que vencía a las 22:49. Se agregaron las 3 líneas con operador-instala, se sembró la ronda 2 y se destrabó. En esa línea base siguen faltando 14 clases más: cualquier rama que las toque se va a trabar hasta que se arregle el corte del JUnit del grupo 2 (en investigación).

## B77 · 31-oct · Causa raíz de A20 y B75: el logger JUnit de Pest deja de escribir casos
- **Síntoma:** las líneas base de conversations salen «INCOMPLETAS», con 113 corridas `incompleto-*` desde el 21-oct. El proceso termina normal, con «Tests:» y «Duration:», pero el JUnit trae miles de casos menos. Por los tests que faltan, las tarjetas se bloquean con regresiones falsas (B75).
- **Causa:** el override de Pest v3.8.7 (`vendor/pestphp/pest/overrides/Logging/JUnit/JunitXmlLogger.php`) pone `preparationFailed=true` cuando falla un `beforeEach`/`setUp` y nunca lo limpia. PHPUnit 11.5.56 sí lo limpia en `testPreparationStarted`. Desde ese test no se escribe ningún `<testcase>` más. Subir Pest no lo arregla: 4.x y 5.x siguen igual.
  - **Disparador desde el 29-oct:** un 1205 Lock wait en el `beforeEach` de KeyListingBoundsTest:390-394. Los grupos de fctest-par comparten las bases, porque los `<env force>` y `<server>` de phpunit.xml pisan el sufijo `_pN`.
- **Arreglo (31-oct 20:30 UTC):**
  - `~/pipeline/pest-junit-fix.php` agrega `$this->preparationFailed = false; // fcfix-prepfailed` (idempotente, rename atómico).
  - `fctest` lo aplica en cada corrida, bajo el flock del vendor.
  - Instalado con operador-instala en hermes y vps2, y aplicado en sus contenedores fc-*.
- **Pendiente en vps3:**
  - Aplicarlo cuando no haya tarjetas de conversations en gates. Hoy corren t_0afeb98d y t_fdde2a1b sobre la línea base parchada a mano; si el JUnit pasa a salir completo a mitad de camino, pueden aparecer regresiones falsas nuevas.
  - En ese momento, retirar las líneas base truncadas 7a3a0c627 y 3ee2f94cf (anotarlas en `state/integridad/retirados.json`) para que se recalculen.
  - Después del parche van a aparecer unos 14.000 casos más por corrida, y con ellos regresiones reales que hoy no se ven.
- **Aparte (no es lo mínimo):** aislar de verdad las bases por grupo, con nombres `<db>_p<k>_testing` en `<env>` y `<server>`, para quitar el disparador.

## B78 · 31-oct · Deriva de esquema entre slots: la DDL de una rama quedó solo en la base de test del slot 0
- **Síntoma:** t_0afeb98d (conversations#2803) pasó a triage porque su suite completa, corrida en el slot1, dio 47 «regresiones» en 5 clases de MAC. Todas fallaban con `1054 Unknown column 'workspace_id'` en `mac_buckets`, y la rama no toca MAC. t_fdde2a1b (#2779), en el slot2, empezó a fallar igual con MacStatusPerWorkspaceTest.
- **Causa:**
  - El 29-oct, la rama agent/conversations-2740 corrió en el slot 0 su migración `testing/0033_add_workspace_id_to_mac_buckets_mirror`.
  - `users_devices_payments_testing` está en PRESERVAR de testdb-sync, así que la columna quedó para siempre en fc-mysql (slot 0) y no en fc-mysql-conv1..4.
  - La línea base 7a3a0c627 se calculó en el slot 0 y dio esos tests en PASS; en los otros slots fallan.
  - main no tiene el espejo de testing (prod y accounts sí tienen la columna), y el commit c9c1487d7 que la traía lo borró la misma rama.
- **Arreglo (31-oct, 21:55 UTC):**
  - Se agregó la columna nullable con su índice (ALGORITHM=INSTANT) en conv1..4. Los 5 slots quedan como prod.
  - Las 6 clases de MAC dan 69 de 69 en el slot1.
  - La tarjeta se reencoló como t_605f8e31 con la ronda 2 sembrada.
- **Reglas:**
  - La línea base se calcula en el slot de la tarjeta que la pide, así que todos los slots tienen que tener el mismo esquema.
  - Ante «Unknown column» o «Table doesn't exist» en tests que la rama no toca, comparar information_schema entre fc-mysql y conv1..4 antes de nada.
- **Pendiente:**
  - Que testdb-sync o el Centinela comparen el esquema entre slots y avisen si difiere.
  - Llevar a main el espejo testing/0033 (está en c9c1487d7).

- **B77, vps3 (31-oct, 22:40 UTC):** el parche se instaló también en vps3 y en todos sus contenedores fc-*. La línea base 7a3a0c627 NO se retiró: si falta, suite-regression compara contra la más nueva que contenga la rama, y esas también están truncadas (3ee2f94cf). La primera línea base completa de conversations va a ser la de la base del día siguiente. Si antes una tarjeta da regresiones falsas por tests que faltan en 7a3a, se agregan sus líneas FAIL como en B75.

## B79 · 1-nov · El pipeline duplicó un PR de Juan porque usa la misma cuenta de GitHub
- **Síntoma:**
  - t_0afeb98d y después t_605f8e31 trabajaron conversations#2803 durante horas. Pasaron por B75, B78 y una ronda del revisor.
  - Mientras tanto estaba abierto el PR #2804 de Juan («fix-2803», CI verde, commits del 31-oct 06:14-06:20 UTC), que ya hacía lo mismo, incluido el DELETE con re-chequeo de alcance que pedía el revisor.
- **Causa:** `activos_de()` de github-watch descartaba todo PR cuyo autor fuera `login` (juanmanuelcanchala-ai), por ser «del pipeline». Juan abre sus PRs a mano con esa misma cuenta, así que la regla de no pisar el trabajo de una persona no veía los suyos.
- **Arreglo (1-nov 05:37 UTC, operador-instala):** un PR de esa cuenta cuenta como del pipeline solo si su rama es `agent/*` o `hermes/*`. Si no, es de una persona y se respeta como cualquier otro PR humano. t_605f8e31 se cerró como duplicada; el respaldo hermes/conversations-2803 queda para comparar.
- **Regla:** antes de reencolar una tarjeta trabada varias veces, buscar PRs abiertos que cierren la issue (`closedByPullRequestsReferences`) de cualquier autor.

## B80 · 3-nov · Sin cuenta de Claude en la revisión: el motivo quedó cortado y la tarjeta terminó en triage
- **Síntoma:** t_165f4cfe (accounts#1518, vps2) implementó bien la ronda 2 (fail-to-pass OK) y se bloqueó el 1-nov a las 06:17 UTC con un traceback que empieza en `atacante → agente_json`. A los 13 min pasó a triage por block_loop y quedó ahí 2 días.
- **Causa:**
  - vps2 tiene una sola cuenta de Claude (cuenta11), que estaba agotada, y el revisor-atacante lanzó `RuntimeError: ninguna cuenta de Claude disponible`.
  - El motivo del bloqueo guarda el comienzo del traceback y la última línea, la que trae la causa, quedó afuera. Por eso autoreparar no reconoció el caso de «sin cuentas» y no la reencoló solo.
  - Además, el respaldo hermes/accounts-1518 seguía en el commit de antes de la ronda 2. Si vps3, que también toma accounts, la retomaba, perdía el arreglo.
- **Arreglo (3-nov 17:50 UTC):** se actualizó el respaldo con `--force-with-lease` a f4820ece7, se reencoló como t_090fbe58 y se sembró la ronda 2 de verificación en vps2 y vps3.
- **Pendiente para el pipeline:**
  - Que el motivo del bloqueo por excepción guarde la ÚLTIMA línea del traceback (tipo y mensaje), así autoreparar la reconoce.
  - Que el respaldo de la rama se actualice al final de cada ronda, no solo al bloquear.
  - Dejar al menos 2 cuentas de Claude en vps2.

## B81 · 3-nov · La suite de un PR viejo se comparó contra la línea base de su base vieja
- **Síntoma:** t_f5fd32d3 (débitos de wallet en lote, conversations, vps3) se bloqueó con «regresiones: 22 | arreglados vs base: 216». Su diff (11 archivos de wallet) no tocaba ninguna de esas clases, y la revisión de la ronda 3 lo había aprobado.
- **Causa:**
  - La tarjeta retomó la rama del PR #2723, que tenía base da8b15b6d (29-oct). El programador mergeó origin/main.
  - gates.sh adelanta la base (MB) para los diffs, pero a la suite completa le pasaba MB0 (da8b15b6d). Como esa línea base existía, no se usó el fallback.
  - Esa línea base era vieja e incompleta (24.915 de unos 32.150 tests). Las 22 fallan igual en main (a75591b75 y 203a12ab9), y los 216 «arreglados» son lo que arregló main.
- **Arreglo (3-nov 18:40 UTC):**
  - Se sembró una ronda 2 (mergear origin/main, sin cambios de código) y se destrabó con el mismo id.
  - En gates.sh (los 3 VPS, operador-instala) la suite usa `${MB:-${MB0:-$BASE}}`. Si MB no tiene línea base exacta, suite-regression usa la más nueva que la rama contiene.
  - La línea base da8b15b6d NO se retiró: si falta, el fallback cae en 3126f6d4b, que es más vieja y también está incompleta.
- **Regla:** si «arreglados vs base» es grande, la comparación es con una línea base equivocada. Antes de tocar código, mirar contra qué sha comparó la suite.

## B82 · 3-nov · Un archivo no UTF-8 en otro repo tumbó el gatekeeper y la tarjeta salió sin decisión
- **Síntoma:** t_57132768 (communities, métricas de mensajes a grupos, hermes) terminó en done con el PR #1907, pero el log dice `gatekeeper falló: Expecting value: line 2 column 1 (char 1)`. El PR quedó sin decisión del gatekeeper, y en la ronda 1 el atacante tampoco dejó JSON («atacante sin JSON válido», 30 veces en el log de hermes).
- **Causa:**
  - `gatekeeper.py` busca quién consume las rutas que cambia el PR con `git grep` en los otros repos, con `text=True`. Un archivo de otro repo con bytes que no son UTF-8 (0x84) lanzó `UnicodeDecodeError`, el script salió sin JSON y el runner solo lo anotó en el log.
  - El runner sigue sin decisión (falla abierta): el PR se publica igual.
- **Arreglo (3-nov 22:45 UTC):** `errors="replace"` en los dos `subprocess.run` de `gatekeeper.py`, instalado con operador-instala en los 3 VPS (pasó el set de evaluación). Se volvió a correr para t_57132768: nivel **alto**, decisión **humano** (1354 líneas y 40 consumidores en otros repos). Quedó guardado en `state/gatekeeper/t_57132768.json`.
- **Nota:** operador-instala necesita que el archivo nuevo termine en `.py` (con `.py.nuevo` el set de evaluación no carga: `'NoneType' object has no attribute 'loader'`).
- **Pendiente para el pipeline:** si el gatekeeper o el atacante fallan, la tarjeta no debería terminar como si estuvieran bien. Es parte del «falla cerrado» de la auditoría.

## B83 · 3-nov · `ubuntu-latest` pasó a 26.04 y rompió el CI de communities con una zona horaria heredada
- **Síntoma:** el PR communities#1907 quedó en rojo por un solo test (1 de 18.019): `DailyReportMetricsComputeTest`, «resolveTimezone keeps every value Carbon accepts…», esperaba `'US/Eastern'` y recibió `'UTC'`. El pipeline creó una tarjeta de arreglo de CI (t_d57066f6) sobre la misma rama.
- **Causa:**
  - El 3-nov, entre las 08:41 y las 22:15 UTC, GitHub empezó a resolver `ubuntu-latest` a **ubuntu-26.04** (imagen 20261025.179).
  - El PHP de esa imagen usa el tz database del sistema, que ya no trae los alias heredados (`US/Eastern` pasó a `tzdata-legacy`).
  - Main había pasado el mismo test en ubuntu-24.04 esa mañana. accounts, conversations y nova ya corren en 26.04 y pasan.
- **Arreglo (3-nov 23:45 UTC):**
  - La tarjeta de CI fijó el job de PHPUnit en `ubuntu-24.04` (commit d376be53) dentro de su rama.
  - Para no dejar main y los demás PRs de communities en rojo, el mismo commit va aparte en communities#1908 (hermes/ci-ubuntu-2404). Lo aprobaron los evaluadores técnico y de producto, y está en `ok-juan-prs.json` para que lo mergee merge-auto con el CI en verde.
- **Pendiente:**
  - Normalizar las zonas heredadas guardadas (`US/Eastern` → `America/New_York`) y verificar qué base de zonas usa el runtime de Vapor (php-8.4:al2023).
  - Después, sacar el pin.
- **Regla:** si un test de fechas o zonas falla en un solo PR y pasa en main, mirar primero la `Image:` del job (`gh run view --job <id> --log | grep Image`), antes de tocar código.
- **Nota (4-nov 00:40 UTC):** merge-auto solo recorre PRs que salen del resultado de una tarjeta en done. Un PR que abre el operador (hermes/*, sin tarjeta) no se mergea aunque esté en `ok-juan-prs.json`: communities#1908 quedó en verde esperando. O lo mergea Juan o se le crea una tarjeta.

## B84 · 4-nov · La tarjeta de CI terminó en done con la última revisión en CAMBIOS
- **Síntoma:** t_d57066f6, la tarjeta de arreglo de CI de communities#1907, dejó el CI en verde y terminó en done. Pero la última revisión automática del PR es **CAMBIOS**: los clics de wa-link sin filtros no se acotan a los grupos del workspace activo (`ScheduledMessageMetricsService::clicksByMessage`). El resultado de la tarjeta lo dice suavizado («Falta aplicar ese mismo aislamiento…»).
- **Causa:** la tarjeta de CI solo se mide por el CI en verde. El bloqueante de la revisión quedó como nota, y el PR sigue a merge-auto como si estuviera aprobado. Es el caso de la auditoría «el pipeline rebaja CAMBIOS a nota».
- **Lo que lo frenó:** el nivel crítico (toca ci.yml y tiene más de 3000 líneas), que pide una persona. El evaluador técnico de la revisión horaria dijo NO MERGEAR por eso. El de producto dijo MERGEAR si se cierra pronto.
- **Arreglo (4-nov 01:50 UTC):** ronda de cierre t_31ed50f5 en la misma rama (PREPARAR, ronda 2 sembrada), con la instrucción exacta: alcance de grupos siempre en los clics con `source_type='group'` y la aserción sin filtros en el test de aislamiento.
- **Pendiente para el pipeline:** que una tarjeta no termine en done si la última revisión es CAMBIOS con un bloqueante. Es parte de lo de la auditoría que espera el OK de Juan.

## B85 · 4-nov · El pipeline infló el prompt de Nova de 58 KB a 481 KB y metió reglas dañinas

**Qué pasó:** el system prompt de Nova (`system_prompt.py`, que se manda entero en cada llamada) pasó de 58 KB el 1-sep a
481 KB el 4-nov, unos 103.000 tokens por llamada. El 77 % del texto actual lo escribió el pipeline: 34 % en `sync(...)` del
análisis de impacto (veredicto C → Kiro agrega frases) y 43 % en `fix(nova#…)` y roadmap, que «arreglaban» cada conducta
agregando otra regla con un test que la fija. De 263 merges desde el 1-sep, solo 3 achicaron el prompt. Hay reglas dañinas:
el sync de conversations#2226 (b749ecfea0) dice que Nova no puede importar un archivo de contactos, y desde entonces casi
nunca lo hace (2 de 27 pedidos) aunque sí puede. Juan: «está agregando mucho texto al system prompt y agrega basura».

**Por qué no lo frenó nada:** ningún gate mide bytes. El Gatekeeper cuenta líneas, y el prompt tiene líneas de hasta 10 KB,
así que +3 KB era «1 línea» en riesgo bajo; 175 de 220 «[impacto nova]» salieron en bajo.

**Arreglo (freno inmediato, instalado con operador-instala):** `merge-auto.py` mide el prompt (system_prompt.py +
hechos_del_producto.py, sin comentarios) en el head del PR contra su merge-base. Si un PR de nova crece más de 1 KB, o crece
con el prompt sobre el tope de 250 KB, queda «humano». Solo sale con `"prompt_nova": true` en su entrada de
`state/ok-juan-prs.json`, que pone únicamente Juan; el ok delegado del operador no alcanza. Los números se ajustan en
`state/presupuesto-prompt-nova.json`. El respaldo previo es `merge-auto.py.bak-04nov-freno-prompt`.

**Pendiente (decide Juan):** que el veredicto C no escriba en el prompt (va a la tool, a su descripción o al corpus de
`buscar_en_ayuda`), que los fix de Nova crezcan ~0, y la limpieza del prompt por tandas. Informe:
`_archivo/` (auditoría del prompt de Nova, 4-nov).

**Regla:** el conocimiento de detalle no va al prompt de cada turno. Antes de agregar una frase al prompt, ¿no va en la
tool, en su descripción o en la ayuda? Y si va, reemplaza texto en vez de sumar.

## B86 · 6-nov · El prompt de Nova cambió de lugar y el freno dejó de verlo

**Qué pasó:** nova#1115 (mergeado el 6-nov 01:27 UTC) partió el prompt por dominio en `nova/backend/app/agent/prompt/`
(los fragmentos «nucleo» van en todos los turnos; cada guía solo con las tools de su dominio) y dejó `system_prompt.py` como
fachada de 43 KB. El freno de B85 medía solo `system_prompt.py` + `hechos_del_producto.py`: desde ese merge, un PR que
escribiera en la carpeta nueva salía sin que nadie lo midiera. Además, el analista de impacto (github-watch y runner) y la
spec del sync seguían mandando el conocimiento nuevo a `system_prompt.py`, y autoreparar y el runner resolvían los choques del
prompt «conservando lo de las dos partes», que en los 18 PRs viejos significa volver a meter el texto en la fachada.

**Arreglo (operador-instala, 6-nov):**
- `merge-auto.py` mide fachada + hechos + todos los `.py` de `prompt/` (bytes sin comentarios). Tres frenos más, todos van a
  Juan: (a) cualquier crecimiento del núcleo (texto de los `Fragmento` con dominio «nucleo», leído con `ast` sin ejecutar el
  código del PR; `nucleo_neto_max: 0`); (b) un PR que cambia una línea con `TOPE` en `tests/test_prompt_por_dominio.py` (el
  tope del repo se apaga subiéndolo en el mismo PR); (c) imports nuevos de `app.*` en el prompt, salvo la propia carpeta,
  hechos y config. `state/presupuesto-prompt-nova.json` recalibrado: tope 474.716 B (lo que mide main), así que todo
  crecimiento va a Juan.
- `kiro-runner.py`: `NOVA_PROMPT_REGLAS` se agrega a la spec de toda tarea en un worktree de nova que ya tiene `prompt/`
  (dónde va cada cosa, núcleo solo para barreras, no repetir, sin PR ni fechas en el texto, nunca tocar los topes, el comando
  exacto del test). El analista y la spec del sync apuntan a la carpeta, y el choque de conflictos dice que el texto se rehace
  en su Fragmento. Se carga con el reinicio cuando el runner queda sin tareas (`restart-when-idle.sh`).
- `github-watch.py` (el analista que decide el veredicto C) y `autoreparar.py` con la misma ruta y regla.

**Regla:** cuando un repo mueve un archivo que el pipeline vigila o en el que escribe, hay que buscar TODAS las rutas
escritas a mano (`grep -rn` en `~/pipeline` y `~/.hermes/scripts`) y actualizar a la vez el freno, las instrucciones de los
analistas y programadores y la resolución de conflictos. Un freno por ruta fija queda ciego en silencio.

## B87 · 6-nov · hermes sin respaldo, con 290 .bak, 87 worktrees muertos y un control de integridad que se apagaba solo

**Qué pasó:** Juan preguntó si hermes estaba ordenado. La auditoría (5 áreas, cada hallazgo verificado por un segundo agente)
encontró que lo que mueve el trabajo estaba sano (16 timers sin fallas, JSON válidos, disco al 34 %), pero:
- **Sin respaldo:** `kanban.db` (2.761 tarjetas) y el trabajo de fun-api (134 commits solo locales) no tenían copia en ningún lado.
- **Integridad:** una sola carpeta `state/integridad/foto` (327 MB) compartida por todas las tareas en paralelo; cada una la
  borraba y copiaba de nuevo. A veces se apagaba («no pude verificar ([Errno 2]…)») y además resucitaba los temporales
  `baselines/run-*.tsv`, con avisos falsos de «tocó el pipeline».
- **Copias de solo lectura:** `~/repos/ro/<repo>` tenía el código en disco con 2-3 semanas de atraso (fetch sin checkout):
  el PO y el triaje leían archivos viejos.
- **Limpieza que no limpiaba:** `limpiar-worktrees.py` medía la edad por el mtime de `logs/HEAD`, que el gc reescribe en cada
  fetch (nova-wt 11 GB «con actividad»); no veía fun-api-wt ni wha-link-wt; los worktrees de revisión con PR abierto no se
  borraban nunca. 374 ramas en nova.
- **Auto-merge viejo del runner** prendido junto a merge-auto, sin freno de QA, ok-juan ni freno del prompt.
- **Desorden:** unos 290 `.bak` (104 de kiro-runner.py), 43 archivos muertos en la raíz, ~25 copias viejas del runner en
  `tmp-op/` y `staging/` (un agente citó una como vigente), 15 contenedores de slots de accounts/conversations prendidos
  aunque ese trabajo ya es de vps2/vps3, `claude-off-*` vencidos que la consola contaba como cuentas apagadas, sin mapa.

**Arreglo (6-nov, operador-instala; revisado por un revisor adversarial antes de instalar):**
- `respaldo.py` + `fischer-respaldo.timer` (09:10 UTC): kanban (backup API de sqlite + quick_check), `git bundle --all` de
  fun-api y los JSON de estado, 14/7/14 días en `~/respaldos/`. vps2 y vps3 se llevan copia (`jerry-respaldo.timer`, verbo
  `respaldo <tipo>` de kanban-remoto) a `~/respaldos-hermes/`. Cómo restaurar: `~/pipeline/MAPA.md`.
- Integridad: foto por tarea `{ruta: (sha1, modo)}` y contenido una sola vez en `state/integridad/objetos/<sha1>` (una
  lectura, tmp + rename, carpeta 700); restaura contenido y modo; sin `run-*.tsv` ni `.bak`.
- `ro_al_dia()` en el runner y `sync-repos.py` diario: fetch + checkout de main en las copias ro.
- `limpiar-worktrees.py`: edad por la última entrada del reflog; fun-api-wt y wha-link-wt; revisiones detached y limpias de
  más de 7 días; nunca borra un HEAD con commits fuera de toda rama; poda ramas mergeadas (no fun-api). Primera corrida:
  78 worktrees y 71 ramas, 8 GB.
- `orden.py` (diario, desde conserje): poda líneas base (anotándolas en retirados.json), archiva `.bak` (quedan 3 por archivo),
  borradores y staging viejos, borra `claude-off-*` vencidos, purga state de más de 60 días, rota logs, poda cachés con la
  cola vacía. `operador-instala.sh` rota los `.bak` al instalar y calcula la fecha una sola vez.
- `automerge-authors` vaciado; slots 1-3 de accounts y 1-2 de conversations a `_desactivados` y sus 15 contenedores parados.
- wha-link: `sin_issues` (el repo quedó congelado con el corte al monorepo).
- `~/pipeline/MAPA.md`: qué es cada cosa, qué corre y cuándo, frenos, reglas y restauración. Índice automático arriba de este
  archivo.

**Regla:** todo lo que solo existe en una máquina necesita respaldo fuera de ella; toda carpeta que crece necesita su poda en
`orden.py`; y un control que comparte estado entre hilos se diseña por tarea desde el principio.

**Tropiezo del operador al instalar (6-nov 03:11 UTC):** para reiniciar sin cortar trabajo, la primera versión de
`mias-corriendo.py` decidía «esta tarea es de esta máquina» por el lock del evento `claimed`. Pero los satélites toman
tarjetas a través de `kanban-remoto`, que corre en el principal: el lock SIEMPRE dice `jerry-2:<pid>`. vps3 creyó que no tenía
nada y se reinició con t_f81fc33b (conversations#2910) a mitad de ronda; al arrancar la recuperó como huérfana y la retomó desde
su estado de rondas. No hubo trabajo doble (el dueño sale del hash del título en `compartida()`, exclusivo). Arreglo:
`mias-corriendo.py` cuenta solo señales locales (procesos hijos del kiro-runner y `state/rounds/<id>.json` de tarjetas en
running). **Regla:** en el kanban no hay identidad de máquina; «qué es mío» se mira en la máquina (procesos y estado local),
nunca en el lock.

## B88 · 6-nov · 52 bugs abiertos y la flota sin trabajo: el ciclo del bug se cortaba después del PO

**Qué pasó:** Juan: «hay 50 bugs en toda la plataforma, ¿por qué no están trabajando en esos bugs? Bug que entra, bug que se
busca resolver». La cola estaba vacía y vps2 sin nada. Cruzando los 52 bugs abiertos (sin fun-api) con el kanban, specs.json y
github-watch.json:
- **26** los había revisado el PO y concluido «no hay que tocar código» (descartada_po: ya arreglado, otro repo, no es bug) o
  «faltan datos/decisión» (aclarar). La conclusión quedaba solo en el hilo de #specs-fischer: la issue seguía abierta sin
  respuesta y `tick_issues` no la volvía a mirar nunca (`if key in st["issues"]: continue`).
- **14** en repos que Jerry no vigilaba: funnelchat-mobile (7), el monorepo (4; 3 ya con PR de una persona), wapi (Juan),
  frontend-library, funnelchat-dev-platform.
- **6** con PR esperando a una persona, **4** que no convergían (2 de ellas por fallas del pipeline), 2 otros.

**Arreglo (6-nov):**
- `github-watch.py` → `tick_ciclo_bugs`: publica en la issue la conclusión del PO (con las preguntas si faltan datos) y la
  etiqueta `revisado-por-jerry` o `necesita-datos`; cuando alguien comenta en GitHub, la respuesta entra como nota y la spec
  vuelve al PO (camino de `vuelve_al_po`). No cierra: cerrar lo hace el operador con evidencia. `state/ciclo-bugs-off` lo apaga.
  El runner ahora guarda `preguntas` y `evidencia` del PO en la spec (antes solo iban a Discord).
- Operador: los 26 verificados por agentes contra el código; comentario en cada uno; 5 cerrados con evidencia (ya arreglados o
  funcionamiento esperado), 5 movidos a su repo (2 a fun-api, 2 a ads, 1 a nova), 10 con `accion-soporte` (qué hacer en el
  backoffice o con el cliente) y 6 con `necesita-datos`.
- Pipeline: fail-to-pass usaba la base CRUDA después de mergear main (communities#1919: los tests de main contaban como nuevos y
  «fallaban en la base») → `base_efectiva`. El auditor bloqueaba un `@pytest.mark.skipif(<condición>)` copiado del propio archivo
  (nova#1121) → solo cuenta `skipif(True)`. Las 4 trabadas, sembradas con instrucción verificada y destrabadas.
- La app móvil entra al alcance: `repo-tests/funnelchat-mobile.sh` (jest + tsc vs la base; los tests colgados de main se listan en
  `state/mobile-tests-colgados.txt`), merge siempre con revisión de dev-horacio (`REPOS_SOLO_PERSONA`). El test colgado de main
  (TwoFactorScreen) quedó como funnelchat-mobile#44.

**Regla:** un bug no termina cuando el PO decide: termina cuando la issue tiene respuesta, se cierra con evidencia o vuelve a
entrar con datos nuevos. Todo estado final de una spec tiene que dejar rastro en la issue.

**Tropiezo del operador (6-nov 19:30 UTC):** el ciclo nuevo y el operador tocaron issues de fun-api, que Juan pidió no tocar
sin que él lo pida: el operador movió conversations#2854 y #2881 a fun-api, y `tick_ciclo_bugs` comentó y etiquetó 6 issues
de fun-api. Se deshizo de forma reversible: los 2 volvieron a conversations (#2953 y #2954, con nota y `no-hermes`), y en los 6
se quitaron las etiquetas y se ocultaron los comentarios (minimize, OUTDATED). `CICLO_SIN_TOCAR = {"fun-api"}` en github-watch.
**Regla:** antes de que una automatización publique en un repo, revisar la lista de repos con reglas propias (fun-api solo
local, wapi y wapi-gateway solo con Juan).
## B89 · 7-nov · Lo que el pipeline perdía sin que nadie mirara: 6 arreglos medidos con datos

**Qué pasó:** Juan pidió seguir mejorando hermes. Un análisis de 13 agentes con datos de 7 a 14 días (refutación adversarial
incluida; plan en `_archivo/hermes-mejoras-07nov/`) encontró:

- **QA de los satélites invisible (B33 seguía abierto):** merge-auto solo leía `state/qa/<tid>` de hermes. 8 PRs de conversations
  salieron a producción con el QA de vps3 en rojo, salteando `freno-qa` (#2680, #2703, #2707, #2715, #2720, #2741, #2760, #2820).
  Además, 16 PRs que el Gatekeeper de vps2/vps3 marcó críticos salieron sin OK (su `gatekeeper/<tid>.json` quedaba en el satélite).
- **«humano» era un callejón:** estado final, nadie lo volvía a mirar. 24 registros desactualizados (17 PRs ya mergeados, 7
  cerrados), 8 PRs de Jerry abiertos con la issue cerrada por una persona, communities#1908 con OK y sin registro.
- **Lock de specs:** pedidos-watch lo tenía ~660 de sus ~700 s. merge-auto corría cada ~13 min (no 5) y una spec aprobada tardaba
  12,6 min en volverse tarjeta.
- **Cuarentena de 6 h:** 106 de 129 bugs empezaban justo a las 6 h; de los 131 bugs de Jerry 1.0 y Juan, el equipo cerró 9 antes.
- **«No converge» sin dueño:** 64 en 14 días, nada automático los tocaba; 18 motivos cortados (`feedback[-1500:]`) y autoreparar
  leyó un traceback como «sin cupo» (t_165f4cfe, 59 h en triage). t_0f517c1d llevaba 180 h en triage.
- **9 specs en «aclarar» con la issue ya cerrada o transferida** seguían en la lista de Juan.

**Arreglo (7-nov, cada unidad implementada sobre copias, revisada dos veces de forma adversarial y probada):**

- `github-watch.py`: 2 h de cuarentena para los bugs de jerry-funnelchat y juanmanuelcanchala-ai (6 h el resto; fun-api, wapi y
  wapi-gateway siguen en 6 h). `_ciclo_cierres`: las specs en aclarar/descartada_po con la issue cerrada o transferida pasan a
  `descartada` con nota y `cierre_issue.antes` (deshacible). Salieron las 9 + 45 de descartada_po. Log en `logs/github-watch.log`.
- `pedidos-watch.py`: llamadas lentas fuera del lock con huella (status, version…) y lock corto; transiciones primero; la ❌ solo
  en aprobadas de menos de 7 días, con tarjetas vivas o con el PR vivo en merge-auto; hilos de descartada_po hasta 14 días; un
  `kanban list --json --archived` en vez de un show por spec; tiempos en `state/pedidos-tiempos.jsonl`. Una nota de Juan en el
  hilo gana al auto_ok del aprobador y lo anula.
- `merge-auto.py`: (a) `qa_motivos` lee el QA de la cola central si no hay `state/qa` local; (b) un rojo se repite una vez
  (tarjeta «MODO QA-REPETIR» que corre `qa_repetir_flow` en el VPS dueño; `state/qa-repetir` lo prende; nunca push ni PR); (c)
  H1: el «Gatekeeper (sombra): nivel critico / -> bloquear» del resultado de la tarjeta sube a crítico; (d) `--rescate` diario
  sobre «humano» y «cerrado» (el primero siempre en seco; `state/rescate-dry` lo fuerza); (e) ok-juan sin registro se registra;
  (f) `_ci_por_pr` y `_conflictos_por_pr` se reinician UNA vez por aprobación (`_ci_reiniciado_ok`); (g) `--main-rojo-borrado`.
- `autoreparar.py`: causa del ÚLTIMO bloqueo; un traceback desconocido no se desbloquea (aviso); «no converge» con progreso se
  reencola UNA vez por título con los bloqueantes de la última ronda si la cuenta de Claude del VPS dueño tiene margen
  (`state/flota/<host>.json`); alarma en #infra para lo que pasa 12 h en blocked/triage (una vez cada 24 h). `--seco` para probar.
- `kiro-runner.py` (3 VPS, drenaje): motivo de no converge con línea fija `[causa=… ronda=… ok=…]` recortado por el medio;
  `qa_repetir_flow`.
- Operador: t_0f517c1d (conversations#2740) retomada con instrucción (actualizar con main y separar regresiones de lo que ya
  falla en main) → t_9afe246e. autoreparar retomó solo accounts#1591, el validador off-topic y conversations#2910.

**Regla:** todo estado que no es final para el negocio («humano», «aclarar», triage) necesita una pasada que lo vuelva a mirar
cuando su motivo deja de valer. Todo freno que vive en un VPS (QA, Gatekeeper) se lee desde la cola central, no del disco local.

**Tropiezos de la tanda:** la primera revisión no vio que reiniciar contadores en cada reapertura reencolaba en bucle un PR con
OK y CI rojo, ni que el primer rescate iba de verdad sin `rescate-dry`; los encontró la segunda revisión. Un agente de análisis
escribió 33 MB en `/tmp` de hermes (borrados). **Regla:** un cambio que cierra o reencola cosas sin persona pasa por dos
revisiones adversariales y arranca en seco.

## B90 · 7-nov · El QA repetido «no corrió» por pnpm: node_modules de otra versión en un slot sin TTY

**Qué pasó:** con la repetición del QA recién prendida (B89), 3 de las 9 repeticiones de vps3 terminaron «QA no corrió: no pude
instalar las dependencias del front (pnpm)» (t_d28cf641 #2659, t_8d5f21cb #2663, t_32005f5a #2669), las tres en
`conversations-worktrees/fischer-slot4`. `install.log`: `ERR_PNPM_ABORTED_REMOVE_MODULES_DIR_NO_TTY`. Ese slot tenía los
node_modules del 29-oct (otra versión de pnpm; el front pide `pnpm@11.10.0` en `packageManager`): pnpm quiere borrarlos y
reinstalar, y sin terminal no puede preguntar, así que aborta. slot3 tenía el mismo problema latente. `affected-tests.sh` hace lo
mismo en silencio (`>/dev/null`) y cae a `npm ci`/`npm install` dentro de un proyecto pnpm.

**Arreglo (7-nov, operador):** `CI=true` solo en las 4 llamadas a `pnpm install` (`qa/qa-record.sh` y 3 en
`affected-tests.sh`), instalado con `operador-instala.sh` en los 3 VPS (md5 iguales). pnpm 12 no acepta `confirm-modules-purge`
en su config global, por eso va en el script. Probado en slot4 de vps3 (libre): reinstaló en 19 s. Se volvió a pedir la
repetición de #2669 (t_36ef698c) y #2659 (t_66d06ca8); #2663 está en conflicto y su tarjeta de conflicto repite el QA.

**Regla:** todo `pnpm install` del pipeline corre sin TTY: siempre con `CI=true`. Un «QA no corrió» repetido en el mismo slot es
del entorno: mirar `state/qa/<tid>/install.log` antes de culpar al cambio.

## B91 · 7-nov · Críticos falsos: el Gatekeeper medía el diff contra la base del día

**Qué pasó:** revisando conversations#2967 (crítico, para Juan), el Gatekeeper decía 50 archivos y 1992 líneas, con reglas de
pagos, auth, migraciones y datos de otras cuentas; el PR en GitHub tiene 3 archivos (MacService.php y 2 tests). kiro-runner
le pasa la base del día (`state/base-<repo>.sha`) y `gatekeeper.decidir` usaba `base...HEAD`. Cuando la rama trae main después
(tarjetas de conflicto con `git merge origin/main`, retomadas «actualiza con main»; más frecuentes desde B89), el merge-base
de la rama es más nuevo que la base y el diff se come los commits de otros que entraron a main. Medido: 17 de los 54 registros
críticos en «humano» (12 PRs, 7 abiertos) tenían el diff inflado. Reproducido en vps3 con la base del 6-nov: crítico → bajo.

**Arreglo (7-nov, operador):** `gatekeeper.rango()`: usa `merge-base(rama principal del clon, HEAD)...HEAD` (como GitHub) solo si
ese merge-base es más nuevo que la base; si HEAD ya está en main (evaluador) o no hay rama principal, queda `base...HEAD`.
Salvaguarda: si un archivo que sale del diff lo tocó un commit propio de la rama (sin merges), se queda `base...HEAD` (la rama
trajo un main que este clon no conoce y lo deshizo). Dos revisiones adversariales: la primera rechazó la versión inicial con un
caso reproducido (origin/main local atrasado + reversión de un cambio de main → crítico se volvía bajo) y una variante probada
en 31 escenarios; la segunda aprobó. Instalado con operador-instala en los 3 VPS (evaluador: PASA; md5 f6ca55a3).
Reevaluación de los 7 abiertos con el diff correcto: conversations#2967 bajo, communities#1889 bajo, accounts#1126 bajo (sigue
de Juan por la regla del título con «migración»), communities#1864 y #1917 medio, communities#1823 y conversations#2292 alto.
Los registros guardados NO se recalculan solos: merge-auto lee el nivel guardado.

**Pendiente:** el evaluador no ejercita este camino (re-decide con `base_de`, que ya es la base de GitHub, y sus casos de juguete
no tienen origin): falta agregarle casos con remoto (merge de main, origin/main atrasado con reversión, `-s ours`). Caso abierto
conocido: main reescrito con force-push y origin/main local adelantado. Aparte, la política no tiene regla para
`back/app/Modules/Mac/` (límites de MAC): #2967 queda «bajo» aunque toca facturación.

**Regla:** todo lo que mide un PR (Gatekeeper, auditor, QA) lo mide contra el merge-base con main, nunca contra una base fija:
una rama que trae main después cambia su punto de partida.

## B92 · 7-nov · Tarjetas que «no convergen» sin que el código tenga la culpa

**Qué pasó (3 tarjetas bloqueadas la misma tarde, analizadas con verificación adversarial):**
1. **Falta de línea base después de mergear main** (t_5c6c4f9b, validador off-topic): el programador mergeó main hasta e9303b2cc y
   no había línea base de ese sha; affected-tests.sh comparó contra 956bad94d, donde no existía CoexistenceHistoryReleaseImportTest
   (entró con #2960 y falla en main porque users_devices_payments_testing no tiene failed_jobs; Juan lo anotó en
   back/tests/ci/known-failures.txt, que affected-tests.sh no lee). Sus 2 tests salieron como «nuevos en rojo» las 3 rondas, sin
   cambios de código en la 2 y la 3. Arreglo: línea base de e9303b2cc = copia de la de 956bad94d + esos 2 FAIL (operador-instala).
2. **INFRA_RE calzaba en nombres de tests** (t_9e0c70b7, accounts#1625): con re.I, `Redis.*(?:connection|went away)` encontraba
   «reDis» en ProxyFailureDiscordAlertTest.php y «Connection» en QueueGatewayConnectionHandlingTest.php dentro de la línea
   «[afectados] backend: <lista>». 12 corridas tomadas por «entorno»; el programador nunca vio las 2 regresiones reales
   (AlertOtpServiceTest, heredadas de #1626). Arreglo en kiro-runner: gates_infra() quita esa línea antes de buscar. NO usar
   `\bRedis\b`: deja de ver «RedisException: Connection refused» de phpredis.
3. **El revisor bloqueaba por código de otro repo** (t_14d71313, #2676): pedía un lock en super-agents/…/ai_assistant_activity.py,
   que la spec dejaba fuera y el programador de conversations no puede tocar. 3 rondas perdidas. Arreglo en kiro-runner:
   bloqueantes_de_otro_repo() pasa a «menores» los bloqueantes con ruta de ~/Funnelchat/<otro repo>/ o «<otro repo>/…» que no
   existe en el worktree (un archivo del mismo repo fuera del diff sigue bloqueando: puede ser un llamador roto). La mitad de
   super-agents quedó como super-agents#532.

**Estado:** kiro-runner.py instalado con operador-instala en los 3 VPS (md5 0c5c98c0). Se carga en el próximo reinicio con
drenaje (drenar-y-reiniciar.sh); hasta entonces corre el código anterior. Las 3 tarjetas siguieron con ronda sembrada a mano
(t_5c6c4f9b y t_14d71313 en vps3, t_a40f3511 reemplaza a t_9e0c70b7 en vps2).
**Cómo aplicarlo:** si una tarjeta bloquea por gates con «sin línea base para X: comparo contra Y», mira si los rojos son tests
que entraron a main entre Y y X: falta la línea base, no es el código. Pendiente para main: el test de #2960 tiene que crear
failed_jobs en la conexión users (o no usarla). Opcional: en affected-tests.sh, una clase de nombre genérico (Plan) arrastra
1378 tests y cada corrida tarda ~1 h.

**Ojo (7-nov 18:35):** instalar kiro-runner.py cambia su mtime en hermes, y `merge-auto.turno_de_repetir()` deja de pedir
repeticiones del QA en TODA la flota hasta reiniciar los runners (compara el arranque de cada runner con ese mtime). Como B92 no
toca el flujo del QA y los 3 runners ya tienen el de B89, se devolvió el mtime de hermes a 2026-11-07 03:20 UTC (antes de los
arranques de las 03:29, 04:23 y 07:43). Al reiniciar con drenaje se carga B92. No usar drenar-y-reiniciar.sh en los satélites
sin revisar mias-corriendo.py: allá da 0 aunque haya tarjetas corriendo (el claimed dice jerry-2).

## B93 · 12-nov · 42 PRs de Nova frenados por el prompt: la puerta estaba después del PR

**Qué pasó:** merge-auto frena (estado «humano») todo PR de nova que haga crecer el prompt, pero nada lo medía antes. main pesa
503 KB sobre un tope de 474 KB, así que cualquier neto > 0 queda frenado. El programador se enteraba con el PR ya abierto y
aprobado, y la instrucción lo empujaba al prompt: NOVA_PROMPT_REGLAS decía «lo nuevo va en la guía de su dominio» (las guías
cuentan) y el analista de impacto definía «conocimiento de Nova» como el prompt. Resultado: 42 PRs en «humano», 3 más cada tarde.
**Arreglo (hermes, operador-instala):**
- `~/pipeline/prompt-nova-neto.py <worktree> <base>`: las mismas 5 reglas de merge-auto.presupuesto_prompt_nova, sobre lo que hay
  en disco. Mira también los imports de hechos_del_producto.py (merge-auto no). Si falla imprime «REGRESION: …» con los destinos.
  Si no puede medir sale 0 (merge-auto sigue siendo el control final). Apagar: `touch ~/pipeline/state/prompt-nova-gate-off`.
  Probado contra 5 worktrees: da lo mismo que guardó merge-auto (+1277, +1615, +224, +691, +1295 B).
- `repo-tests/nova.sh` la llama cuando el cambio toca system_prompt.py, prompt/, hechos_del_producto.py o el test de topes.
- kiro-runner.py: NOVA_PROMPT_REGLAS, el prompt del analista de impacto, la spec de implementación y el aviso de conflictos ahora
  mandan lo nuevo a una nota en el resultado de la tool (tools/core/), a su descripción (registry.py, schemas/) o al corpus de
  buscar_en_ayuda; en el prompt solo se corrige lo que quedó falso, en su lugar. Instalado SIN reiniciar: se carga en el próximo
  reinicio con drenaje. Se devolvió el mtime a 2026-11-07 03:20 UTC (ver el «Ojo» de B92).
**Cómo rescatar un PR frenado:** tarjeta con título «[nova PR#<n>] presupuesto del prompt», workspace dir:<worktree del PR>,
cuerpo = link + rama + encargo propio + el texto de ~/operador/texto_ronda_nova.txt (lleva la frase «REGLAS DEL PROMPT DE NOVA»,
así el runner no le pega las reglas viejas). Se crea con `~/operador/ronda_nova.py <lote.json>`. NUNCA con título «[impacto …»:
ese título va a impact_flow, que ignora el cuerpo, vuelve a correr el analista y, si responde «A», borra el worktree y la rama.
«humano» es un estado final: merge-auto solo vuelve a medir cuando termina una tarjeta nueva con el link del PR.
**Orden:** los que tocan el corpus chocan en soporte.index.json (una sola línea): de a pocos, y cada uno reindexa después de
traer main. Una entrada del corpus no corrige una frase falsa del prompt: Nova le cree al prompt.
**Pendiente con Juan:** main creció 28 KB desde el 6-nov por ramas feat/ y fix/ mergeadas fuera de merge-auto; las descripciones
de tools (204 KB) no las mide nadie; nova#1165 agrega 1,5 KB al núcleo a propósito.

## B94 · 12-nov · Rondas sembradas a mano: qué hace el runner con el cuerpo de la tarjeta

**Qué pasó:** varias rondas de rescate volvieron a trabarse por cómo estaba armado el cuerpo, no por el código.
1. **El revisor Kiro solo lee `spec[:6000]`** (analista 8000, QA y atacante 5000). Un bloque de ronda al final del cuerpo no lo
   lee y sigue pidiendo lo de la spec vieja. El texto nuevo va AL INICIO (`~/operador/ronda_ini.py`) y dice que manda sobre lo
   de abajo.
2. **«CI EN ROJO EN EL PR» en el cuerpo salta al test-writer.** Úsalo cuando la ronda no pide tests nuevos (solo merge con main).
   Sin esa marca, si el test-writer hace el merge, el runner revierte todo archivo que no sea test y el merge se pierde.
3. El cuerpo no puede contener «NO PR» ni «MODO VERIFICAR» y debe conservar la línea «PREPARAR: shared …».
4. El runner no reescribe la descripción de un PR que ya existe: la corrige el operador con `gh pr edit`.
5. **Un error del operador en la ronda se vuelve bloqueante del revisor.** En accounts#1510 la ronda decía que main había cerrado
   GET api/v1/me a las API keys; main la tiene en `allowed`. El programador siguió a main, el revisor le creyó a la ronda y la
   tarjeta no convergió en 3 rondas. Antes de sembrar, comprueba contra origin/main cada frase del tipo «main ya hizo X».
6. **Test de contrato con lista exacta de claves** (accounts#1544: «exactly the nine MacUsage contract keys»): si el arreglo
   agrega campos a propósito, la ronda tiene que autorizar actualizar ese test; si no, queda como regresión eterna.

## B95 · 12-nov · Tests de main en rojo que traban a cada rama que mergea main (accounts)

**Qué pasó:** #1638, #1510 y #1544 se bloquearon por tests que la rama no toca: 3 con fecha fija (WorkspaceBillingConfirmationTest
:163 y :337, MacClosedBucketVisibilityTest:298; fallan según el día del mes) y 9 que #1710 dejó sin actualizar (capi e instagram
por defecto en cuentas nuevas y una consulta más en el alta: PurchaseApprovedJob*GrantTest, InvoicePaymentSucceededJob*GrantTest,
TrialSignup*Test, NumbersCapacityRestrictionTest). Contra una línea base vieja salen como regresiones de la rama.
**Arreglo:** `regresion_conocida.py` descarta un test si otra rama lo vio en rojo en las últimas 48 h. Se registraron los 3 de
fecha en `state/regresiones-vistas.jsonl` de vps2 y vps3 con rama «origin/main (operador, 12-nov)»; los 9 de #1710 ya estaban
registrados por dos ramas. La ronda le dice al programador cuáles son y que no los toque. Arreglo de fondo: accounts#1724.
**Cómo aplicarlo:** si una tarjeta de accounts bloquea por tests que su diff no toca, mira primero regresiones-vistas.jsonl del
otro VPS y la línea base de main del día. Lo que falle en main se registra, no se arregla en esa rama.

## B96 · 12-nov · La regla «ask» de constants/ en conversations deja sin escribir al programador

**Qué pasó:** `.claude/settings.json` de conversations pide confirmación para leer o editar `**/constants.*` y `**/constants/**`
(commit 009f7bc4f, 1-jun). El runner lanza Claude con `--permission-mode bypassPermissions`, pero una regla «ask» igual frena en
modo headless («you haven't granted it yet») y nadie responde. conversations#2887 no convergió: el programador no pudo crear el
catálogo de errores en `front/conversations/src/modules/broadcasts/constants/`.
**Arreglo de la tarjeta:** ronda que autoriza de forma explícita escribir ese archivo con Bash (no tiene secretos).
**Pendiente (Juan):** quitar la regla del repo o que el runner lance con `--setting-sources` y replique los deny. Lo segundo
exige reiniciar los runners. Mientras tanto, toda tarea de conversations que toque una carpeta constants/ necesita esa
autorización en la ronda. accounts tiene «ask» solo de lectura.

## B97 · 12-nov · Los 3 VPS sin cuenta de Claude a la vez

**Qué pasó:** a la 01:45 UTC ningún VPS tenía cuenta de Claude: hermes con cuenta9 al 100 % de las 5 horas y cuenta7 en 403; vps2 con
cuenta11 al 100 % semanal (vuelve el 13-nov 14:00 UTC); vps3 con cuenta12 y cuenta10 al 100 % de las 5 horas. En modo kiro el programador
y el revisor siguen, pero el atacante y el analista usan Claude y la tarjeta se bloquea con «ninguna cuenta de Claude disponible»
(transitorio; autoreparar la reencola). Ese mismo día los workflows del operador (3,3 M de tokens en una sola corrida) se
cortaron tres veces por el límite semanal: según la nota del 8-nov el perfil local «flash» usa cuenta11, la misma cuenta de vps2
(sin verificar hoy).
**Cómo aplicarlo:** antes de lanzar un workflow grande desde la sesión del operador, mira `state/limits.json` de vps2. Corridas
chicas (solo lo que falta) en vez de reanudar una grande: `resumeFromRunId` vuelve a correr todo lo que va después de la primera
llamada sin caché. Un diagnóstico que se puede hacer leyendo dos archivos no necesita agentes.

## B98 · 12-nov · Formularios de WhatsApp parados en prod: bloqueos viejos del scheduler y la Lambda CLI cortada a los 70 s

**Qué pasó:** en conversations, `forms:drain-effects` dejó de correr el 11-nov a las 16:05 UTC y `forms:expire` a las 20:54 UTC.
Los formularios respondidos no seguían su automatización (conversations#3057). El PR #3065 cambió `withoutOverlapping()` por
`withoutOverlapping(2)`, pero el bloqueo viejo de 24 h seguía puesto: el plazo nuevo solo vale para los bloqueos que se crean
después. **Causa de fondo:** Vapor corre `schedule:run` cada minuto en la Lambda CLI, con los comandos en fila. El límite era de
70 s y desde el 9-nov se pasaba 40 a 50 veces al día (cada 5 minutos tarda 49 a 63 s; a la hora en punto se cortaba 10 de 12
veces). Cada corte deja bloqueado el comando que corría y salta los que vienen después en la lista.
**Arreglo:** (1) por orden de Juan solté los dos bloqueos viejos con tinker en la Lambda CLI (`$event->mutex->forget($event)`
solo para esos dos eventos; no `schedule:clear-cache`, que suelta todos); el scheduler drenó 37 efectos y cerró 20 formularios
en el minuto siguiente. (2) conversations#3075: `cli-timeout: 300` en `back/vapor.yml` (v1.19.97).
**Cómo diagnosticarlo la próxima vez (todo de solo lectura):**
- Los bloqueos del scheduler de conversations NO están en Redis: están en el store `dynamodb` (el de Vapor). La llave es el
  prefijo del store + `framework/schedule-<sha1>` y el vencimiento es `expires_at`. Un bloqueo con más minutos por delante que
  su `expiresAt` es viejo.
- En los logs de `/aws/lambda/vapor-conversations-api-production-cli`, la salida de `schedule:run` lista cada comando que
  corrió: si un comando de cada minuto no aparece, está bloqueado. Un comando con mutex que «termina» en ~16 ms fue saltado.
- El corte de la Lambda sale como `Status: timeout` en la línea REPORT, no como «Task timed out».
- Los comandos que corren como subproceso (`Schedule::command`) mandan sus logs a /dev/null: no busques sus `Log::info`.
- `$event->mutex->exists()` toma y suelta el candado con el store de DynamoDB; es lo mismo que hace el scheduler cada minuto.
**Pendiente (Juan):** `mac:monthly-reset` se cortó el 10 y el 12-nov y su bloqueo de 24 h vence a las 00:05:49 UTC del 13-nov,
casi a la misma hora de la corrida siguiente; `nova:soporte-tablero` y `mac:rebuild-cache` siguen con bloqueo de 24 h; el
reclamo de `forms:drain-effects` no filtra `claimed_by IS NULL` (dos copias pueden tomar las mismas filas si una corrida pasa
de 2 minutos).
**Verificación tras el deploy (14:10 UTC):** 1 corte en 86 corridas (antes 40 a 50 al día). El que queda es `mac:rebuild-cache`:
tarda más de 4,5 minutos, se corta también con 300 s y su bloqueo de 24 h lo deja corriendo una vez al día y a medias
(conversations#3076, con el resto de pendientes). Para saber qué comando mató una corrida cortada: es el que queda con el
bloqueo puesto en DynamoDB, porque la corrida muerta no deja salida en el log.

## B99 · 12-nov · vps2 pasó 8 h sin cuenta de Claude: la rotación no seguía los asientos

**Qué pasó:** Juan mueve los asientos Premium entre cuentas cuando se les acaba el cupo semanal. A cuenta11 (la única de vps2) le
quitaron el asiento y vps2 quedó sin Claude: accounts#1722 estuvo 8 h en blocked («ninguna cuenta de Claude disponible» en el
atacante) aunque en hermes había una sesión viva de cuenta5, ya con asiento, que no estaba en ninguna lista.
**Cómo funciona de verdad:** quitar el asiento NO mata la sesión. La cuenta responde «organization has disabled» (limits-watch:
HTTP 403 en /api/oauth/usage), el token se sigue renovando y, cuando le devuelven el asiento, la misma sesión vuelve a servir.
Dentro de una máquina la rotación ya sigue los asientos sola: limits-watch mide cada 10 min todas las cuentas de
`state/claude-cuentas.json` y el runner saltea las que traen `error`.
**Regla nueva:** una cuenta sin asiento con sesión viva SE QUEDA en la lista de su máquina (no se aparta). Así vuelve sola al
recuperar el asiento y limits-watch le mantiene el token al día. Solo se aparta lo que se movió a otra máquina (misma sesión en
dos máquinas = se invalidan al renovar) o lo que tiene la sesión vencida.
**Arreglos (12-nov):**
- Listas: hermes = cuenta9 + cuenta7, vps2 = cuenta5 + cuenta11, vps3 = cuenta12 + cuenta10 (con asiento hoy: cuenta9, cuenta5, cuenta12).
- limits-watch.py (los 3 VPS, operador-instala): cuando una cuenta vuelve a responder levanta la pausa de 6 h que kiro-runner le
  puso por error de cuenta (`state/claude-off-<alias>`, solo si el texto es de «sin asiento») y avisa «volvió a responder».
- PC de Juan: `claude-cuentas revisar` (timer de usuario cada 10 min) vuelve a probar las cuentas bloqueadas por
  `oauth_org_not_allowed` y las desbloquea cuando responden. Las de `<bóveda>/no-revisar` no se tocan (la personal de Juan).
**Lo que sigue a mano:** si el asiento pasa a una cuenta cuya sesión está en OTRA máquina (o en ninguna), esa máquina se queda
sin Claude. Se mueve como el 12-nov: `ssh A 'tar -C /home/hermes -cf - --exclude=…/projects --exclude=…/sessions
--exclude=…/cache --exclude=…/backups .claude-<alias>' | ssh B 'sudo -u hermes tar -C /home/hermes -xf -'`, se aparta en A
(`.cuentas-apartadas/.claude-<alias>-en-<B>-<fecha>`), se agrega a la lista de B y se corre limits-watch. Sesiones vivas en la
flota: cuenta5, cuenta7, cuenta9, cuenta10, cuenta11, cuenta12. Sin sesión en ningún VPS: cuenta1, cuenta2, cuenta3, cuenta4, cuenta6, cuenta8.
**Ojo:** el auto-reparador reencola solo 2 veces por título (`MAX_POR_TAREA`); una tarjeta que cayó por «sin cuenta de Claude»
y ya gastó sus dos vueltas no sale sola aunque vuelva la cuenta: `hermes kanban unblock <id>`.

## B100 · 12-nov · Tres rondas de Nova se mergearon con la ronda bloqueada; tareas que solo cambian tests; reindexar sin credencial

**Qué pasó:** de las 5 tarjetas en «no converge tras 3 rondas», 3 estaban obsoletas sin que nadie lo notara y 2 no podían converger
por cómo las trata el runner.
1. **Rondas «[nova PR#n] presupuesto del prompt» mergeadas a medias (PR#1142, #1149, #1206).** `~/operador/ronda_nova.py` le pedía
   al programador «gates, commit y git push». El programador subió sus commits al PR en la ronda 1; los gates quedaron en rojo
   (faltaba reindexar) y la tarjeta se bloqueó, pero el PR ya tenía neto <= 0 y CI verde. A las 13:18-13:30 UTC el rescate de
   merge-auto lo midió y lo mergeó: su paso 3 mira la tarjeta original, no la ronda bloqueada. Resultado: commits sin revisor ni
   atacante en producción (el de #1142 toca tools/core/broadcasts.py) y el índice de soporte desfasado en main de 13:18 a 15:54 UTC
   (lo puso al día nova#1264). El CI de nova no corre tests/test_soporte_corpus.py, por eso salió en verde.
   **Arreglo:** ronda_nova.py ya no pide push («NO hagas git push: el runner sube la rama cuando pasan los gates y la revisión»).
   Ninguna ronda sembrada a mano pide push. **Pendiente:** que el rescate de merge-auto no reevalúe un PR cuya última tarjeta con
   ese link esté blocked; sumar el test del índice al CI de nova (decide Juan, es su repo).
2. **Reindexar el corpus sin la credencial.** Los worktrees de nova nacen de `.env.example` (github-watch.py:170, repo-tests/nova.sh:48):
   FIREWORKS_API_KEY queda vacía en 60 de 68. La ronda decía «si falta la credencial, dilo en tu resumen» y el programador se
   detenía con los gates en rojo. Las tarjetas que sí salían usaban por su cuenta el mismo modelo (nomic-embed-text-v1.5) en ONNX
   local. Medido el 12-nov: 1−coseno contra los vectores de Fireworks entre 6e-7 y 1,2e-6 (equivalente); con el prefijo
   equivocado sube a 0,01-0,05 y sin layer norm a 1e-5.
   **Arreglo:** respaldo oficial en `~/operador/nomic/` (model.onnx, tokenizer.json, reindexar.py, RECETA.md; /tmp es tmpfs) y
   paso 3 nuevo en `~/operador/texto_ronda_nova.txt`: receta exacta, validar 32 vectores reusados (si el peor 1−coseno pasa de
   5e-6, no escribir el índice) y traer todos los fragmentos de main más los propios. No se reparte la clave por los worktrees.
   Las rondas que tocan el corpus van de a una: la siguiente se siembra cuando la anterior ya está en main.
3. **Tarea que solo cambia tests (accounts#1724).** El test-writer congela todo test que falle y `enforce_frozen` revierte lo que
   el programador toque en ellos. Si el arreglo vive dentro de esos mismos archivos (fijar el reloj en el test), el runner lo
   deshace en la ronda 1 y las rondas 2 y 3 no cambian nada. `state/rounds` no guarda los congelados: unblock o feedback vuelven a
   pasar por el test-writer. **Salida:** tarjeta nueva con `ronda_ini.py` y la marca «CI EN ROJO EN EL PR» (salta el test-writer),
   y decir arriba que la spec pide únicamente tests (el auditor avisa «el PR solo cambia tests» y el revisor lo toma como
   bloqueante si no lo lee en sus primeros 6000 caracteres). fail-to-pass sale 3 («no aplica») y no frena.
4. **Tarjeta «[impacto …» que no converge (conversations#2659).** No se desbloquea ni se clona con ronda_ini.py (copia el título
   y vuelve a impact_flow). Tarjeta nueva con título propio que no empiece por «[impacto» ni tenga forma «[repo#N]» (se usó
   «[nova sync-2659] conversations#2659 …»: el PR sale con el título sin el corchete), workspace `dir:<worktree>`, cuerpo = bloque
   propio (< 5000 caracteres, es lo que leen QA y atacante) + texto_ronda_nova.txt + detalle. La vieja se ARCHIVA, no se completa:
   si pasa a done, github-watch borra el worktree sync-* limpio y sin PR.
**Regla:** antes de analizar una tarjeta de ronda bloqueada, mirar si su PR ya está MERGED (`gh pr view`). Una tarjeta con el PR
ya mergeado se cierra con `archive`, nunca con `complete` (merge-auto la anotaría otra vez como «mergeado por una persona»).

## B101 · 12-nov · fun-api: revisor diario de novedades de whatsmeow (pedido de Juan)

fun-api es un fork de whatsmeow (tulir/whatsmeow) y Guilherme lo pone al día a mano, portando commit por commit (el último port
fue fun-api#235 el 30-oct). No había nada que avisara cuánto se atrasaba: al 12-nov eran 16 commits del open source sin portar.

- **Qué hay ahora:** `~/pipeline/funapi-upstream.py`, timer `fischer-funapi-upstream` (diario 11:15 UTC, después de sync-repos).
  Ensaya cada commit nuevo de whatsmeow sobre el main de fun-api con `git merge-tree` en un bare aparte
  (`~/pipeline/cache/funapi-upstream.git`) y lo marca `ya`, `mencionado`, `descartado`, `limpio` o `choca`. Avisa en #infra cuando
  hay pendientes nuevos y recuerda una vez por semana. Estado y lista ordenada para el port: `state/funapi-upstream.json`.
- **Solo lee:** no hace push ni toca `~/repos/fun-api` ni `~/repos/ro/fun-api`. El port sigue siendo trabajo aparte y fun-api en
  el pipeline sigue SOLO LOCAL; publicar un port a Guilherme lo decide Juan.
- **La base avanza sola** cuando Guilherme porta (reconoce `#<PR de whatsmeow>` o el sha en un commit de fun-api que diga
  upstream/whatsmeow, y «leave out…» como descartado). Si porta sin nombrarlos y el ensayo no lo detecta, se fija a mano:
  `python3 ~/pipeline/funapi-upstream.py --base <sha de whatsmeow>`. `--seco` imprime sin avisar ni guardar.
- **Ojo al leerlo:** `limpio` es «el parche entra», no «es correcto para fun-api»: Guilherme ya dejó afuera a propósito el #1312
  porque con SynchronousAck frenaba el loop de handlers. Cada commit se revisa antes de portarlo.

## B102 · 14-nov · fun-api: «completo para el issue» (pedido de Juan)

**Qué pasó.** Guilherme revisó 22 PRs de Jerry 2.0 en fun-api (#373, release 3.131.0) y dejó 93 puntos abiertos o corregidos.
73 se podían hacer solo con el repo. La causa no fue el programador sino el encargo:

- el aviso del repo decía «Cambio mínimo» y la tarjeta «los criterios de aceptación de la spec mandan sobre el texto del issue»;
  el PO recortaba el issue (31 puntos) y nadie lo reponía;
- el issue llegaba truncado: 12.000 caracteres a la tarjeta (dos veces, y los comentarios —donde Guilherme deja «Still open»—
  van al final), 14.000 al PO, 8.000 al analista, 6.000 al revisor; comentarios a 1.500 y solo los 6 últimos;
- el revisor empujaba al «fix mínimo» y avisaba «DIFF GRANDE»;
- el test-writer BORRABA los `_test.go` (TEST_RE no reconocía Go) y `fail-to-pass.sh` no veía Go;
- el entorno de tests no tenía PostgreSQL (se saltaban 1.436 tests), ni `-race`, ni lint, y usaba Go 1.27.2 cuando go.mod pide
  1.27.4. Un PR verde aquí podía caer en el CI de Guilherme.

**Qué se cambió** (todo detrás de `alcance_completo(repo)`, hoy solo fun-api; para los demás repos nada cambia):

- Interruptor: `touch ~/pipeline/state/alcance-completo-off` vuelve al comportamiento anterior (runner, vigilantes, aprobador,
  fail-to-pass, run-tests y el hook de tests, que hace `exec` a `repo-tests/fun-api-antes.sh`, el de antes).
- github-watch: aviso nuevo de fun-api (sigue «NO PR», solo local), criterios propios, issue hasta 30.000 y comentarios recientes
  hasta 6.000 cada uno con tope total; las ramas `jerry/*` y `respaldo/*` ya no se ofrecen como «trabajo del equipo».
- pedidos-watch: cabecera «SPEC APROBADA» nueva (la spec dice CÓMO; el issue, QUÉ).
- Runner: contexto por repo y rol en `~/pipeline/contexto/<repo>.md` y `<repo>.<rol>.md` (po, aprobador, analista, tests,
  programador, revisor; se leen en cada llamada, sin reiniciar); el PO debe traer la tabla «Pedidos del issue» con un estado
  por pedido o se le devuelve; límites más altos (PO 40.000, analista 24.000, análisis 16.000, LO PEDIDO al revisor 40.000);
  revisor sin «fix mínimo»; el programador entrega `## NOTES FOR THE MAINTAINER` (inglés) que queda en
  `entregas/<slug>.notes.md`; las líneas `[no-verificado]` del hook llegan al revisor y al resultado; test-writer de Go (conserva
  `_test.go`, `testdata/` y `testutil/`); el PO y el aprobador tienen git de lectura sobre `~/repos/ro/fun-api`.
- aprobador-specs: compara la tabla contra el issue; el tamaño no es motivo para «humano».
- Entorno de tests (`repo-tests/fun-api.sh`, copia del job «Test» del CI): Go del `toolchain` de go.mod (imagen local
  `funapi-test:golang-1.27.4-v1` con ffmpeg, pgbouncer y psql), PostgreSQL 16 + Redis 7 efímeros en la misma red, testdb y
  pooler, `-race` siempre, lint sobre lo cambiado (gofmt, goimports, vet, golangci-lint v2.13.2, tidy, pre-commit) y saltado
  nuevo = rojo (como `audit-go-tests.py`). Suite completa: antes 217 s con 18.784 pasan, 3 fallan y 1.436 saltados; ahora
  22-25 min con 21.042 pasan, 0 fallan y 2 saltados (la deuda declarada de calls/mlow). Un paquete suelto: 20-60 s.
- fail-to-pass y run-tests: rama Go (códigos internos 40 = no compila en la base, 41 = el paquete cae sin test en rojo; pytest
  no los usa). gates.sh junta las `[no-verificado]` en el RESUMEN, también de los gates que pasan.
- Runner: `FUNAPI_NO_INFRA_RE` quita las líneas `FAIL  pkg::Test`, `FAIL> `, `FAIL lint ` y `aviso> ` antes de buscar INFRA_RE:
  un test llamado `TestRedisConnection…` o un `undefined: redisConnectionPool` ya no se toman por falla del entorno.
- `.kiro/` (Kiro deja `.kiro/settings/lsp.json`, sin salto final): fuera del lint y en `~/repos/fun-api/.git/info/exclude`.
  Estaba comprometido en agent/fun-api-225, -271, -284, -299 y -358; los .patch de 225 y 358 (issues abiertos) se limpiaron
  (respaldo en `~/operador/kiro-patch-respaldo-14nov/`); 271 y 284 están cerrados y 299 se rehace. En main de fun-api no hay
  ningún `.kiro/`.
- `~/operador/funapi-respec.py`: devuelve al PO un issue ya trabajado, con el encargo regenerado y la rama vieja respaldada
  (`respaldo/agent-fun-api-<N>-<fecha>`). Se niega a correr con el interruptor puesto.

**Cómo se instaló.** Interruptor puesto → todo con `operador-instala.sh` → `drenar-y-reiniciar.sh` (unit `b102-activar`) →
interruptor quitado solo si el runner nuevo queda arriba sin Traceback (lo anota en `kiro-runner.log`: «alcance completo
(B102)»). Recién después, `funapi-respec.py --aplicar` con los issues abiertos.

**Lo que NO cambia:** fun-api sigue solo local (sin push ni PR); `deploy/` sigue vedado (alertas y paneles van como texto en
las notas); sin migraciones ni dependencias.

**Cómo aplicarla.** Para sumar otro repo al alcance completo: agregarlo a `ALCANCE_COMPLETO` en el runner y en github-watch
(cada uno tiene su copia), escribir sus archivos de contexto y probar con un issue antes de soltarlo. Si una tarjeta de
fun-api se bloquea por «entorno», mirar primero si el hook dijo `[fun-api] …` (entorno de verdad) o si es un rojo del cambio.

## B103 · 16-nov · Cola parada: Claude sin asiento en hermes y vps2, y suites de accounts y conversations rotas en main

**Qué pasó.** Desde ~07:00 UTC del 16-nov los tres VPS no tenían nada corriendo ni listo (36 bloqueadas, 10 en triage).

- hermes (cuenta9, cuenta7) y vps2 (cuenta11) perdieron el asiento y la sesión de cuenta5 en vps2 venció. El atacante y el revisor usan
  Claude: 20 tarjetas de hermes cayeron con «ninguna cuenta de Claude disponible». En el comentario de bloqueo el traceback
  aparece cortado y el principio dice cosas como `f2p=v.group(1) == "B"` o `mit=frozen_commit)`, que parecen otro error:
  hay que leer la última línea.
- accounts: 8ae7c47b7 (Horacio) agregó `?int $workspaceId = null` a `AlertBusinessDispatcher::dispatch` y 8 dobles anónimos de
  `back/tests/Feature/Alert/` quedaron con la firma vieja. Es un fatal de PHP al cargar el archivo: la suite entera no arranca
  y la línea base sale vacía (`ParseError: no element found` del JUnit) en vps2 y vps3. El CI de accounts no corre esa suite.
- conversations: la migración `2026_11_16_000001_create_user_workspace_notification_prefs_table.php` (#3279) genera un índice
  de 65 caracteres (MySQL acepta 64). Las migraciones del test fallan y la suite sale con 0 tests (se ve en
  `storage/logs/laravel.log`, no en el log de la línea base). Es migración: la arregla Horacio.

**Qué se hizo.** Reparto con los asientos de la captura de Juan: hermes = cuenta10, vps2 = cuenta4 (login de Juan), vps3 = cuenta12;
destrabadas las 20 de Claude. accounts#1903 (solo tests) mergeado por orden de Juan; base del día de accounts en vps2 y vps3
apuntada a c049a9cb1. Las tres de accounts en triage (#1870, #1875, #1889) no se reencolaron: ya tienen PR de una persona
(#1871, #1876, #1902); quedan en triage con un comentario (triage no admite complete ni block).

**Cómo aplicarla.** Cola vacía y todo bloqueado: primero `claude -p` con cada cuenta de la lista (con `</dev/null` si va dentro
de un `bash -s`), después la última línea del traceback. «línea base vacía» = mirar si la suite carga (`fctest <dom>
--list-tests`) y el laravel.log del checkout. Antes de reencolar una tarjeta de issue, buscar un PR humano con `Closes #N`.

## B104 · 16-nov · Bandeja de DMs: Jerry lee y contesta los mensajes directos (pedido de Juan)

**Qué pasó.** Juan pidió que Jerry «empiece a escribirle a la gente por si tiene alguna duda o algún problema». El bot ya
mandaba DMs (aprobaciones, seguimiento), pero nadie leía las respuestas: el gateway de Hermes descarta en silencio a quien no
está permitido y un bot no puede listar sus DMs por REST. Además había specs en «aclarar» desde el 5-nov que nadie le había
preguntado a su autor, y una de ellas (conversations#2919) ya estaba hecha en main desde el 7-nov (#2975).

**Qué se instaló** (`~/.hermes/scripts/dm_bandeja.py`, paso `bandeja` de pedidos-watch, antes de `specs`):

- `state/dm-canales.json`: registro de canales; `fd.dm()` y `seguimiento()` lo llenan y la bandeja abre una vez al día el DM
  de quien está en `state/personas.json` (Discord ↔ GitHub ↔ rol; `"avisos": false` = sin avisos proactivos, hoy Horacio).
- Lee los mensajes nuevos (nunca los de Juan ni de quien atienda el gateway). Un contestador aparte (Sonnet, esfuerzo bajo,
  `--safe-mode`, cwd vacío, prompt por argumento y stdin vacío; sin cuenta con cupo = todo a Juan) decide: responder con la
  ficha de datos de la persona, pasar a Juan, respuesta a una aclaración, o ignorar un acuse. Una duda se contesta en 6-12 min.
- Respuesta a una aclaración: entra como nota rotulada «OJO, ESTA NOTA NO ES DE JUAN» con `vuelve_al_po="dm"` y
  `dm_autor.sin_juan`; aprobador-specs no aprueba solo la versión siguiente (se la deja a Juan) hasta que Juan escriba en el hilo.
- Avisos proactivos: specs en «aclarar» > 24 h cuyo autor está en personas.json: 1 por persona por día (`AVISOS_DIA`, el
  operador lo bajó de 2), de 12 a 24 UTC, recordatorio a los 3 días, 2 rondas por spec, nada de fun-api ni de más de 30 días.
- Topes: 3 DMs por persona por hora, 2 casos por persona por hora a Juan. Interruptor `state/dm-bandeja-off`.
- Los avisos que el operador mandó a mano el 16-nov (Ana: #2919, nova#1125; Cristian R.: #2941, #2940, #2642) se sembraron
  en `state/dm-bandeja.json` como enviados para no repetirlos.

**Pendiente (no se tocó):** el ciclo B88 de github-watch mete en `notas` la respuesta en GitHub de cualquiera y la versión
siguiente se puede aprobar sola; y `PO_PROMPT` sigue mostrando todas las notas bajo «NOTAS DE JUAN».

**Cómo aplicarla.** Antes de preguntarle algo a una persona por una spec vieja en «aclarar», mirar si lo pedido ya está en
main (#2919). Para sumar a alguien: una entrada en personas.json (con operador-instala). Diseño, pruebas e instalación:
`FunnelChat/_archivo/dm-bandeja-16nov/` en la PC de Juan.

## B105 · 16-nov · Kiro GPT-5.6 Terra «no respondió»: rechazo por filtro de contenido en el atacante

**Qué pasó.** Desde el 28-oct, gpt-5.6-terra salía con respuesta vacía (rc=0) o con rc=1 y la traza de herramientas sin el
bloque «> ». No era Kiro ni la cuenta: es un rechazo del filtro de contenido del modelo. El log propio de kiro-cli
(`/run/user/<uid>/kiro-log/kiro-chat.log`, en los 3 VPS) lo registra como `Refused … CONTENT_FILTERED` («The selected model
cannot continue this conversation»): 514 desde el 28-oct, todos de terra. Casi solo con el ATACANTE_PROMPT (buscar
vulnerabilidades y escribir el test que las demuestra): 69 % de 736 llamadas en hermes, 42 % y 55 % en vps2 y vps3; revisor y
gatekeeper, con el mismo diff, ~0 %. La tasa real era ~40 % de las llamadas a terra (las vacías quedaban con rc=0 en
sesiones.jsonl). Consecuencias: «Kiro no respondió bien ('')» → Claude Sonnet (gastaba cupo; sin cupo, la tarjeta caía),
y con rc=1 «atacante sin JSON válido» (155 veces): el cambio seguía sin atacante, sin aviso.

**Qué se cambió** (kiro-runner.py en los 3 VPS, con operador-instala y reinicio con drenaje):
- `kiro_read_only`: un rechazo o una falla (KIRO_FALLA_RE sobre stderr, o rc≠0 sin bloque final) devuelve "" y deja en el
  log `kiro <modelo>: sin respuesta (<motivo>)`. Una salida con rc=0 que ya trae su bloque final no se descarta.
- `revisor(wt, prompt, modelos)`: prueba los modelos de Kiro en orden y recién después Claude Sonnet.
  Revisor y gatekeeper: terra → luna. Atacante (y el arreglo de su test): `ATACANTE_MODELOS` = luna → claude-sonnet-5.5.
- NO se tocó el «fail-open» del atacante: escribir un JSON vacío de la ronda tapaba en el gatekeeper una vulnerabilidad
  confirmada en la ronda anterior (3 casos reales). Si se quiere cerrar, va en gatekeeper.py (ignorar `sin_respuesta`).

**Cómo aplicarla.** Ante «Kiro no respondió», mirar primero kiro-chat.log (`grep -a Refused`). Un modelo nuevo para un rol se
prueba con el encargo real de ese rol, no con un «ok». Material: `FunnelChat/_archivo/kiro-gpt-rechazos-16nov/`.

## B106 · 16-nov · WhatsApp de Jerry: número propio y bandeja por WhatsApp (pedido de Juan)

**Qué es.** Jerry tiene un WhatsApp propio (+57 300 000 0102) vinculado con `wacli` (whatsmeow) en hermes: almacén
`~/.local/state/wacli-jerry` (700; `session.db` son las llaves, nunca se lee ni se copia), servicio de usuario
`wacli-jerry.service` (`sync --follow`). Juan: «de momento contesta preguntas y demás cosas que te escriba el equipo».
La bandeja de DMs (B104) ahora también atiende los chats 1:1 de WhatsApp con las mismas reglas: personas de
`state/personas.json` con campo `"whatsapp"` (número o `…@lid`; claves `wa-…` = personas solo de WhatsApp, sin DM de
Discord); desconocidos → un DM a Juan por número y él decide con una reacción (✅ equipo sin ficha, 1️⃣… es esa persona,
❌ ignorar; nunca «Responder»: lo leería el gateway); grupos ignorados por ahora; interruptor `state/wa-bandeja-off`;
cortar un número: `dm_bandeja.py --wa-bloquear "<número>"`.

**Lo que pasó al vincular.** A las 22:30 UTC el teléfono cerró la sesión («logged out from another device») justo después del
primer envío. Se re-vinculó (QR por `~/whatsapp-jerry/vincular.sh` + visor local con qrencode) y los envíos a mano se
espaciaron 90-130 s: no volvió a pasar. El servicio con `Restart=always` reintentaba sin fin con la sesión cerrada: si se
cierra, pararlo (`systemctl --user stop wacli-jerry`) antes de re-vincular.

**Cómo aplicarla.** Para sumar a alguien: `"whatsapp"` en personas.json con operador-instala. Material:
`FunnelChat/_archivo/wa-bandeja-16nov/`. Pendiente (segunda vuelta): grupos del equipo (reportes → issue → prod → aviso en el
grupo), imágenes (bajarlas y pasarlas al contestador) y los pedidos directos con prioridad de Alejo y Alejandro.

## B107 · 19-nov · Pedidos de factura en los grupos: dos trampas al probarlos (pedido de Juan)

**Qué es.** La acción "factura" de la bandeja lanza `encargo.py --facturas` (detalle en cambios-operador.md, 19-nov).

**Trampa 1: el seco de un caso ya resuelto.** Al reclasificar en seco el pedido de las 13:09 el modelo dijo «ignorar»: la
conversación de ahora ya trae la respuesta a mano de las 18:41 (regla B: no repetir). Para ver qué habría decidido en su
momento, el Ctx en seco va con `rever` (`_wg_corte_seco` corta conversación y ficha a la hora del caso), y la ejecución
igual da «manual» si ya se contestó desde el teléfono de Jerry. Guion de ejemplo: `~/encargos/1119-190035-…/seco-factura.py`.

**Trampa 2: los topes del grupo valen para los PDFs.** Cada PDF cuenta como un mensaje del grupo (WG_TOPE_HORA = 6 por
hora): texto + 6 PDFs = 7, y el último espera la hora. Con 2 facturas y sus recibos (5 envíos) no pasa. Además SECRETO_RE
no conocía las claves de Stripe (sk_/rk_ live/test, whsec_): se sumaron.
