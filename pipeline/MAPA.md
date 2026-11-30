# Mapa de hermes (jerry-2, principal de Jerry 2.0)

Qué es cada cosa y dónde vive. Actualizado el 23-nov-2026. Si algo cambia de lugar, se corrige aquí en el mismo cambio.

## Nombres

- **Jerry 2.0:** el nombre del agente para el equipo (informes, Discord).
- **Fischer:** el nombre interno del pipeline. Lo llevan los units `fischer-*`, los prompts y las lecciones viejas. No se
  renombra: rompería timers, globs de integridad y prompts.
- **Hermes:** el framework de agentes (`~/.hermes`, `hermes kanban …`) y el nombre de este VPS en `ssh`. El hostname es `jerry-2`.

## Dónde vive cada pieza

| Pieza | Ruta | Notas |
| --- | --- | --- |
| Runner (toma tarjetas, programa, revisa, abre PRs) | `~/.hermes/scripts/kiro-runner.py` | Servicio `kiro-runner.service`. **No** está en `~/pipeline`. Log: `~/pipeline/kiro-runner.log` |
| Vigilantes (cron interno de hermes) | `~/.hermes/scripts/{github-watch,pedidos-watch,limits-watch,sync-repos,daily-report}.py` | Programados en `~/.hermes/cron/jobs.json` (ver abajo) |
| Bandeja de DMs (B104) | `~/.hermes/scripts/dm_bandeja.py` (paso `bandeja` de pedidos-watch) | Lee y contesta los DMs del bot; estado en `state/dm-bandeja.json`, `dm-canales.json` y `personas.json`; contestador como `fischer-dm-contestador-*`. Interruptor: `state/dm-bandeja-off` |
| WhatsApp de Jerry (B106) | `~/.local/bin/wacli`, almacén `~/.local/state/wacli-jerry`, servicio `wacli-jerry` | Número +57 300 000 0102; la bandeja (`dm_bandeja.py`) atiende los chats 1:1; vincular: `~/whatsapp-jerry/vincular.sh`. Interruptor: `state/wa-bandeja-off` |
| Cola (kanban) | `~/.hermes/kanban.db` | SQLite: tasks, task_comments, task_events, task_runs. Respaldo diario (abajo) |
| Gates, merge, centinela y demás timers | `~/pipeline/*.py`, `~/pipeline/*.sh` | Units en `~/.config/systemd/user/fischer-*` |
| Tests por repo | `~/pipeline/repo-tests/` | `fun-api.sh` copia el job «Test» del CI de fun-api (PostgreSQL, Redis, -race, lint); `fun-api-antes.sh` es el de antes y lo usa el interruptor (B102) |
| Contexto por repo (alcance completo) | `~/pipeline/contexto/<repo>.md` y `<repo>.<rol>.md` | Hoy solo fun-api (B102): qué es «completo para el issue» por rol (po, aprobador, analista, tests, programador, revisor). Se lee en cada llamada. Interruptor: `state/alcance-completo-off` |
| Estado del pipeline | `~/pipeline/state/` | Frenos, aprobaciones, reparto, cuentas (ver abajo) |
| Líneas base de la suite | `~/pipeline/baselines/` | `<repo>-<sha>.tsv`; `run-*.tsv` son temporales |
| Logs | `~/pipeline/logs/` | Se rotan a los 5 MB (`orden.py`) |
| Lecciones de operación | `~/pipeline/lecciones-operacion.md` | Índice arriba. Copia local en `FunnelChat/Fischer_Lecciones_Operacion.md` |
| Monorepo (desde el 17-nov) | `~/repos/Funnelchat`, `~/repos/ro/Funnelchat`, `~/repos/Funnelchat-wt/` | Donde vive todo el código de FunnelChat: ver «Monorepo» abajo |
| Clones de Laravel (checkout compartido + slots) | `~/Funnelchat/{accounts,communities,conversations,super-agents,funnelchat-dev-platform}` | Slots en `~/pipeline/slots.json`. Son los repos viejos, archivados desde el 17-nov |
| Otros clones y sus worktrees | `~/repos/<repo>` y `~/repos/<repo>-wt` | nova, fun-api, frontend-library (`frontend-library-wt`, `fl-wt`), wapi, wapi-gateway, wha-link; super-agents usa `sa-wt`. Salvo fun-api, son los repos viejos, archivados desde el 17-nov (su código vive en el monorepo) |
| Copias de solo lectura de main | `~/repos/ro/<repo>` | Worktrees `--detach`; se ponen en main cada día (`sync-repos.py`) y antes de cada uso del PO |
| Worktrees de revisión | `~/pipeline/review-wt/` | Se borran solos a los 7 días sin uso |
| Consola | `~/jerry-console/` | `jerry-console.service` en 127.0.0.1:3900 (túnel SSH). Vuelta atrás: `web.anterior/` |
| Respaldos | `~/respaldos/{kanban,fun-api,estado}/` | Copia fuera de hermes en vps2 y vps3: `~/respaldos-hermes/` |
| Papelera | `~/pipeline/archivo-bak/` | `.bak` viejos, borradores y copias; se vacía a los 60 días |
| Borradores del operador | `~/pipeline/tmp-op/`, `~/pipeline/state/staging/` | De paso: se archivan a los 14 días. Nunca son la versión vigente |

## Qué corre y cuándo

**Timers de systemd (usuario hermes):**

| Timer | Qué hace | Cada |
| --- | --- | --- |
| `fischer-merge` | `merge-auto.py`: merge y deploy de lo aprobado; freno del prompt de Nova | 5 min |
| `fischer-autoreparar` | Reencola tarjetas trabadas por causas conocidas | 15 min |
| `fischer-aprobador` | Aprueba specs | 5 min |
| `fischer-esfuerzo` | Ordena la cola por esfuerzo | 1 h |
| `fischer-dificultad` | Clasifica la dificultad de las issues de GitHub | 6 h |
| `fischer-investigador` | Investigaciones y specs nuevas | 2 h |
| `fischer-guardian` | Guardián del runner | 2 min |
| `fischer-conserje` | Procesos colgados, previews vencidos; una vez por día `limpiar-worktrees.py` y `orden.py` | 30 min |
| `fischer-respaldo` | `respaldo.py`: cola, fun-api y estado | diario 09:10 UTC |
| `fischer-mantenimiento` | Mantenimiento de código: `mantenimiento.py` mide la duplicación del monorepo (jscpd) y lanza un encargo con UN PR chico que la baja sin cambiar el comportamiento (registro `state/mantenimiento-prs.json`; apagar solo el PR: `state/mantenimiento-prs-off`) | lunes 11:00 UTC |
| `jerry-caracterizacion` | Caracterización: `caracterizacion.py` toma el flujo crítico con menos cobertura de `state/caracterizacion/flujos.json` y lanza un encargo con un PR solo de pruebas que fijan el comportamiento actual; uno a la vez, avance en `state/caracterizacion/avance.json` (`caracterizacion.py estado`); apagar: `state/caracterizacion-off` | lun-vie 11:30 UTC |
| `jerry-qa-sintetico` | QA sintético: `qa/qa-sintetico.py --todos` recorre con la cuenta de QA los 14 flujos críticos de `qa/sintetico/*.js` (crea y borra lo suyo, «QA Jerry sint …»), con un reintento; si un flujo que andaba falla 2 veces seguidas avisa a Juan con la captura y el último deploy y deja la línea en `state/incidentes.jsonl` para el Investigador («normalizado» al volver); resultados en `state/qa-sintetico/`; apagar: `state/qa-sintetico-off` | diario 10:30 UTC |
| `jerry-evaluador-semanal` | Evaluador semanal para Juan: `evaluador-semanal.py` mide a Jerry como sistema (DORA por app, aciertos, costo Claude/Kiro, cambios de prompt o modelo con 48 h antes/después y lo que empeoró) y le manda texto + PDF por WhatsApp; salidas en `state/evaluador-semanal/`; apagar: `state/evaluador-semanal-off` | lunes 12:15 UTC (reintento 15:15) |
| `jerry-optimizador-puente` | Optimizador de costos y latencia (28-nov): el agente vive en **jerry 5** (203.0.113.15, usuario `optimizador`: vigía cada 15 min sin modelo, investigaciones con Opus por claude-tarea, informe los lunes; solo llave AWS de lectura). `optimizador-puente.py` le empuja los repos y los datos (deploys, PRs, Sentry, Oracle), se trae los hallazgos: código → issue `optimizacion` + encargo (3/día); infra ≥ 200 USD/mes → aviso a Juan; el PDF del lunes → WhatsApp. Interruptores: `state/optimizador-puente-off`, `state/optimizador-encargos-off`; en jerry 5 `~/state/{vigia,investigar,informe}-off` | 10 min |
| `planes.py` (a mano, desde encargos) | Cambios de plan de clientes (29-nov): ver, trabadas, destrabar, confirmar y fallida por la API de admin de accounts con el usuario de Jerry (id 00000, token en secretos/FC_ACCOUNTS_ADMIN_TOKEN_JERRY). Lo usan los encargos de quien tiene "planes" en personas.json (Alejandro). En seco por defecto; `state/planes-off`; registro en state/planes.jsonl |
| `jerry-comando.py` (a mano, desde encargos) | Arreglos de datos en producción que no son plata (29-nov): corre un comando artisan `jerry:*` de accounts, conversations o communities que ya está en main y desplegado, por el workflow jerry-comando.yml del monorepo (Vapor CLI). En seco por defecto; `--si` solo después de un seco bien en 24 h. Rechaza lo que toca plata. Registro `state/jerry-comando.jsonl`, interruptor `state/jerry-comando-off`. Pruebas en pruebas/jerry-comando | a mano |
| `fischer-vigia-prod`, `fischer-verificar-prod` | Vigía de producción y verificación post-deploy | 1 y 5 min |
| `fischer-centinela-alarmas`, `fischer-centinela-aws` | Alarmas y logs de AWS (solo lectura) | 1 y 5 min |
| `jerry-centinela-rollback` | Rollback automático de producción: `centinela-rollback.py` aplica `rollback-policy.yml` a los deploys del monorepo (Sentry atribuible por frames, ráfaga de 5xx, vigía, P1, QA en producción); vuelve a desplegar el sha anterior de esa app (tag `rollback-*`) o abre un PR de revert (nova, pay, ads), frena la app en el camino rápido (`state/rollback-frenos/<app>.json`) hasta que sale el arreglo y avisa a Juan; estado `state/centinela-rollback.json`; apagar la ejecución: `state/rollback-auto-off`, todo: `state/centinela-rollback-off`; `--seco`, `--backtest --desde AAAA-MM-DD` | 2 min |
| `jerry-sentry-cerrar` | `sentry-cerrar.py`: resuelve en Sentry los issues cuyo arreglo (PR o verificación) lleva 72 h en producción sin eventos; solo arranca si existe `~/.hermes/secretos/SENTRY_WRITE_TOKEN` (event:write); estado `state/sentry-cerrar.json`; apagar: `state/sentry-cerrar-off`; `--seco` | 3 h |
| `fischer-salud-mensajeria` | Salud de mensajería | 30 min |
| `fischer-dominios` | Subdominios colgados | 6 h |
| `fischer-funapi-upstream` | Novedades de whatsmeow (open source) sin portar a fun-api: `funapi-upstream.py`, avisa en #infra; estado en `state/funapi-upstream.json` | 1 día (11:15 UTC) |
| `jerry-estado` | Foto de estado para la consola | 1 min |

**Cron interno de hermes** (`~/.hermes/cron/jobs.json`, lo corre `hermes-gateway`): `github-watch.py` cada 5 min (issues,
PRs, análisis de impacto en Nova), `pedidos-watch.py` cada 2 min (Discord), `limits-watch.py` cada 10 min (cupos de
Claude y Kiro), `sync-repos.py` diario 10:30 UTC (main al día, copias ro), `daily-report.py` diario 04:59 UTC.

**Satélites** (vps2 = jerry-3 accounts, vps3 = jerry-4 conversations): su propio runner; hablan con la cola solo por la llave
restringida `kanban_principal` (`~/.local/bin/kanban-remoto <quien>`: verbos de kanban, `freno`, `estado`, `respaldo <tipo>`).
Reparto en `state/reparto.json`.

**Bolsa de Kiro** (desde el 21-nov, en vps4 = jerry-5): las cuentas de Kiro son de todas las VPS. El delegado (`~/claude-model-gateway/kiro-delegate.mjs`) pide una con `~/.local/bin/kiro-bolsa tomar`. La bolsa presta la de más créditos libres descontando lo ya prestado, y el delegado la suelta con lo gastado. `kiro-bolsa estado` muestra saldos y préstamos de todas las VPS. Se apaga por VPS con `~/.config/kiro-bolsa/off`. Si vps4 no responde, elige entre las copias de `~/.kiro-cuentas`. Detalle en `/opt/kiro-bolsa/LEEME.md` de vps4.

## state/: lo que importa

- **Frenos:** `stop-all` (todo), `solo-pedidos`, `no-push`, `drenar`, `freno-qa`, `merge-auto-off`, `limpieza-off`,
  `orden-off`. Un `*.motivo` al lado es solo una nota.
- **Aprobaciones de Juan:** `ok-juan-prs.json` (lo lee merge-auto; `"prompt_nova": true` solo lo pone Juan).
- **Presupuesto del prompt de Nova:** `presupuesto-prompt-nova.json`.
- **Cuentas:** `claude-cuentas.json` (las que usa este VPS), `limits.json` (cupos que mide limits-watch),
  `claude-off-<alias>` (cuenta en pausa hasta el timestamp de la primera palabra; los vencidos se borran solos).
  `limites.json` es otra cosa: topes de tareas en paralelo (normal/turbo).
- **Integridad:** `integridad/permitidos.json` (huellas que instaló el operador), `retirados.json` (archivos retirados a
  propósito), `objetos/` (contenido de la foto, por sha1), `alterados/` (lo que un programador cambió y se restauró).
- **Auto-merge viejo del runner:** apagado (`automerge-authors` vacío desde el 6-nov). El merge lo hace solo `merge-auto.py`.
- **B89 (7-nov):** `rescate-dry` (el rescate diario de «humano» va en seco; el primero siempre en seco), `rescate-ultimo.json`
  (lo que hizo o haría), `qa-repetir` (prende la repetición del QA rojo; tarjetas «MODO QA-REPETIR»), `pedidos-tiempos.jsonl`
  (segundos por paso y lock de specs de pedidos-watch), `flota/<host>.json` (foto por minuto de cada VPS; la lee autoreparar
  para el cupo de Claude). Logs nuevos: `logs/github-watch.log`. Detalle en la lección B89.
- **B90 (7-nov):** todo `pnpm install` del pipeline va con `CI=true` (sin TTY, pnpm aborta si el slot tiene node_modules de otra versión). Detalle en la lección B90.
- **B91 (7-nov):** el Gatekeeper mide el diff contra el merge-base con la rama principal (`gatekeeper.rango()`), no contra la base del día; los niveles guardados antes no se recalculan. Detalle en la lección B91.
- **B92 (7-nov):** tarjetas que no convergen sin culpa del código: línea base faltante tras mergear main, INFRA_RE calzando en nombres de tests (gates_infra ya no mira la lista de [afectados]) y bloqueantes del revisor sobre otro repo (pasan a menores). kiro-runner instalado; se carga en el próximo drenaje. Detalle en la lección B92.

## Reglas para el operador

- Un archivo del pipeline (`~/pipeline/*.py|*.sh|*.yml`, `repo-tests/*`, `~/.hermes/scripts/*.py`) se cambia SOLO con
  `~/pipeline/operador-instala.sh <nuevo> <destino>`. Si no, la integridad lo revierte. Deja 3 respaldos al lado; el resto
  va a `archivo-bak/`.
- El runner no se reinicia en caliente: `~/pipeline/restart-when-idle.sh` (espera a que no haya tareas corriendo).
- Para retirar un archivo vigilado (`*.py`/`*.sh` de `~/pipeline`, líneas base): anotarlo antes en
  `state/integridad/retirados.json`.
- Nada de migraciones; wapi y wapi-gateway solo con Juan; nunca imprimir secretos.

## Restaurar un respaldo

- **Cola:** `systemctl --user stop kiro-runner hermes-gateway`, luego
  `gunzip -c ~/respaldos/kanban/kanban-<fecha>.db.gz > ~/.hermes/kanban.db` (borrar antes `kanban.db-wal` y `-shm`), y arrancar.
- **fun-api:** `git -C ~/repos/fun-api fetch ~/respaldos/fun-api/fun-api-<fecha>.bundle 'refs/heads/*:refs/heads/*'`
  (o `git clone` del bundle en una carpeta nueva).
- **Estado:** `tar -xzf ~/respaldos/estado/estado-<fecha>.tar.gz -C ~/pipeline` (pisa los JSON de `state/`).
- Si hermes se perdió entero: los mismos archivos están en vps2 y vps3, en `/home/hermes/respaldos-hermes/`.

## Monorepo Funnelchat20/Funnelchat (desde el 17-nov)

Todo el código de FunnelChat vive aquí; los repos viejos (accounts, conversations, communities, nova, super-agents,
wha-link, frontend-library, wapi, wapi-gateway, y desde el 27-nov pay y ads) están archivados; pay y ads viven en apps/pay y
apps/ads. Fuera quedan, entre otros, fun-api, funnelchat-mobile, insights, file-manager, developers-portal y user-api.

| Pieza | Ruta | Notas |
| --- | --- | --- |
| Clon | `~/repos/Funnelchat` | No se trabaja encima. `diff.relative=true`; `core.hooksPath` absoluto (`.git/hooks`), así el pre-push vale también en los worktrees |
| Copia de solo lectura | `~/repos/ro/Funnelchat` | Worktree `--detach` en origin/main (lo pone al día `sync-repos.py`): para leer main sin tocar el clon |
| Worktrees | `~/repos/Funnelchat-wt/<regla>/<nombre>` | Uno por tarea. Encargos: rama `hermes/<app>-<n>`; runner: `agent/…`. `~/Funnelchat/mono-wt` (etapa 2: Laravel con slots) todavía no existe |
| Guardia de push | `~/pipeline/pre-push-mono.sh` (hook pre-push del clon) | Solo ramas `agent/*` o `hermes/*`, sin force, solo archivos bajo `apps/<app>/` y nada de `.github/`. Nunca wapi-go, wapi-gateway ni platform-gate. `agent/*` solo en las apps de SOPORTADAS; un encargo (`JERRY_ENCARGO`) empuja `hermes/*` de cualquier otra app; la flota, con `apps_mono.py permiso-flota` |
| Apps e interruptores | `~/.hermes/scripts/apps_mono.py` | Lista de apps: `tools/monorepo/repos.json` de main (caché de 1 h en `state/apps-mono.json`). Etapa 1: SOPORTADAS = nova, super-agents, wha-link. En `state/`: `mono-entrada-<app>` (entrada automática), `mono-merge-<app>` (solo con la etapa 3), `mono-pausa-<app>`, `monorepo-off` (todo). `python3 ~/.hermes/scripts/apps_mono.py json` muestra el estado de cada app |
| Entrada de issues | `github-watch.py` | **Cerrada para todas las apps:** «Funnelchat» tiene `sin_issues` y no hay ningún `mono-entrada-<app>`. Una tarjeta del monorepo solo entra a mano (`~/pipeline/lanzar_issues.py`, piloto, tope 1 por app) |
| Merge | `merge-auto.py` (`MERGE_MONO_ETAPA = 1`) | Etapa 1: merge-auto no mergea nada del monorepo; todo PR queda en «humano» con aviso a Juan. El que sí mergea es `pasada-prs` (abajo) |
| Pasada de PRs | `~/pipeline/pasada-prs.py`, timer `jerry-pasada-prs` (12:20 a 22:20 UTC, cada 2 h) | PRs listos de Jerry (`agent/*`, `hermes/*`; hasta 5 por pasada y 4 pasadas por día): lanza un encargo «de Juan» que revisa AWS y Sentry, pide un revisor y un video, mergea con squash (jerry-funnelchat) y despliega. Deja fuera migraciones, wapi-go, wapi-gateway, platform-gate, `.github/`, `tools/` y los PRs de más de una app. Apagar: `state/pasada-prs-off` |
| Flota de Instabox | `~/pipeline/importar-flota.py`, timer `jerry-importar-flota` (5 min) | Entrega aprobada en Torre (`DECISION.json` con el sha256 del parche) → PR en el monorepo; después la mergea pasada-prs |
| Producción | `~/pipeline/prod-mono.py`, timer `fischer-prod-mono` (10 min) | PR con promesa, mergeado y con una corrida en verde de `<app>-deploy.yml` → evento «produccion» en `state/produccion.jsonl` → aviso de la bandeja. nova no tiene `nova-deploy.yml` (despliega `nova-build-image.yml`): pendiente. Apagar: `state/prod-mono-off` |
| QA después del deploy | `~/pipeline/qa-postdeploy.py`, timer `jerry-qa-postdeploy` (2 min) | 28-nov: todo PR mergeado del monorepo (cualquier autor y app) que llega a producción (tag `deploy-production-<app>-<parte>` con su merge; nova/wapi-go/webhook-service por la corrida) tiene su verificación con la cuenta de QA, una por deploy; la del camino rápido no se duplica (misma plantilla, `texto_verificacion`). Resultado por PR (ok/falla/no_verificable) en `state/qa-postdeploy.json` y `.jsonl`; falla de Jerry → corrección hacia adelante (rama nueva desde main), de otra persona → aviso a Juan. `qa-postdeploy.py estado`. Apagar: `state/qa-postdeploy-off` (solo acciones: `qa-postdeploy-acciones-off`). |
| QA sintético | `~/pipeline/qa/qa-sintetico.py`, guiones en `~/pipeline/qa/sintetico/`, timer `jerry-qa-sintetico` (diario 10:30 UTC) | 28-nov: login, chat, contactos, etiquetas, campos, automatizaciones, envíos masivos, whalinks, comunidades, superagentes, Nova, métricas, configuración y ads, en serie con el lock de qa-prod (por flujo). `--todos`, `--flujo X`, `--app <app>` (humo después de un deploy), `--seco`, `--listar`, `--sin-avisos`. Estado por flujo `state/qa-sintetico/estado.json`, historial `historial.jsonl`, última corrida `ultima.json`; evidencia (captura, video, resultado) solo de lo que falló, 14 días. Sus caídas entran al Investigador (fuente `qa-sintetico`). Pruebas: `pruebas/qa-sintetico`. Apagar: `state/qa-sintetico-off` |
| Auditor y atacante | `~/pipeline/auditar-pr.py`, `~/pipeline/atacar-pr.py` (los lanza pasada-prs en el camino rápido) | 28-nov: con el CI, el auditor determinista (tests quitados/saltados/sin aserciones en todas las apps, migraciones, dependencias; state/auditor-pr) y el atacante (Kiro GPT: hallazgos con un test que falla en el head, corrido solo en Docker o en una caja sin red; state/atacante-pr). Lo que bloquea o confirma vuelve a Jerry en la misma ronda; el merge espera hasta 9 min desde el head; después, corrección hacia adelante. `--revisor` pone a prueba un «cambios» y deja un aval que mergear-pr.sh respeta. Interruptores state/auditor-off y state/atacante-off. Pruebas: pruebas/atacante-auditor. |
| Segundo revisor | `~/pipeline/revisar-pr.py N --segundo` (lo lanza pasada-prs en el camino rápido; a mano: `pasada-prs.py --segundo-revisor N…`) | 29-nov (Juan, decisión 1): antes de dejarle a Juan un PR que no es crítico (nivel del gatekeeper distinto de `critico`) porque el revisor pide aprobación sin nombrar a nadie ni un paso fuera del PR, porque dio «cambios» con 2 correcciones hechas o porque el CI sigue en rojo después de la corrección, lo revisa Claude Opus por la reserva (sin cupo, Kiro claude-opus-5.5; motor de spec_doble), 2 a la vez. Aprueba → sigue el camino rápido (mergear-pr.sh acepta su aprobado de ese sha; CI ajeno: se vuelve a correr una vez); «cambios» → 3.ª corrección; «solo_juan», sin aprobar o 3 intentos fallidos → Juan. Veredicto en `state/veredictos/segundo-pr-<N>-<sha12>.json`, registro `state/segundo-revisor.jsonl`, tope 80 por día. Apagar: `state/segundo-revisor-off`. Pruebas: pruebas/bandeja/test_segundo_revisor.py y pruebas/atacante-auditor (test_segundo_revisor_pr, test_mergear_segundo). |
| Vigía de main | `~/pipeline/vigia-main-mono.py`, timer `fischer-vigia-main-mono` (5 min) | Un commit en main que no viene de un PR pone `state/monorepo-off` y avisa en #infra; se destraba con `--visto <sha>` y borrando monorepo-off |
| Tests de Laravel | `~/.local/bin/fctest`, `~/pipeline/slot.py` | Los slots fcdev montan los clones viejos (`~/Funnelchat/<dom>`). Desde el 23-nov, fctest y `slot.py env <dir> <dom>` salen 3 con un aviso si el directorio es del monorepo y ningún slot de ese dominio lo cubre, o si corren en un encargo (`JERRY_ENCARGO`) fuera de un slot y del clon viejo. Hasta la etapa 2: communities se prueba en el CI del PR (`communities-ci.yml`); la suite completa de accounts y conversations (`<app>-backend-tests.yml`) **no corre en el PR** (ahí `accounts-instagram-ci.yml` y `conversations-social-ci.yml` prueban un subconjunto): se lanza a mano con `gh workflow run <app>-backend-tests.yml --ref <rama>`. Pendiente para la etapa 2: fail-to-pass lee el 3 de fctest como «no aplica» y testdb-sync se corta por `set -u`; antes de los slots del monorepo, que ese 3 cuente como fallo de entorno |
| Satélites | vps2, vps3 | Tienen clon y ro, pero `Funnelchat-wt` vacío y el runner del 17-nov. `reparto.json` manda el monorepo a jerry-2: hoy todo lo del monorepo corre en hermes |

**Los 4 caminos a producción.** Solo el primero pasa por los gates deterministas (gates.sh, fail-to-pass, auditor,
gatekeeper), y es el que hoy casi no trabaja en el monorepo.

1. **Pipeline original:** github-watch → PO → aprobador → pedidos-watch → kiro-runner (gates) → merge-auto. En el monorepo
   la entrada está cerrada y merge-auto no mergea (etapa 1).
2. **Encargos y pasada de PRs (el principal):** encargo.py abre el PR `hermes/<app>-<n>` (pasa por pre-push-mono) →
   pasada-prs mergea y despliega → prod-mono lo anota → aviso por WhatsApp a quien lo pidió.
3. **Flota de Instabox:** entrega → Torre `/propuestas` → importar-flota abre o actualiza el PR → pasada-prs.
4. **Personas y la sesión de la PC** (cuenta de Juan): merge a mano → `<app>-deploy.yml` → prod-mono lo anota si hay promesa.

## Encargos (17-nov)

- pipeline/encargo.py: trabajo libre con Claude Code en hermes (carpeta ~/encargos/<id>, unidad jerry-encargo-<id>), entrega
  por WhatsApp a quien lo pidió y PRs anotados en avisar-en-prod.json. Estado: python3 ~/pipeline/encargo.py estado.
  Apagar: state/encargos-off.
- pipeline/encargos-auto.py (timer fischer-encargos-auto, 5 min): reportes del equipo (promesas Funnelchat#N) de apps que el
  pipeline no toma -> encargo con prioridad. Registro state/encargos-auto.json; log logs/encargos-auto.log.
  Apagar: state/encargos-auto-off.
- pipeline/backlog.py (30-nov; timer jerry-backlog, 10 min): issues abiertas del monorepo que nadie trabaja (30 días, sin PR, sin encargo, ni de encargos-auto ni de sentry-activo) -> encargo sin prioridad `--solo-taller` (nunca en hermes), solo con lugar libre en state/talleres.json y Claude caben >= 10; 3 por pasada, 40 por día. Registro state/backlog.json; log logs/backlog.log; `backlog.py --seco` lista qué lanzaría. Apagar: state/backlog-off (spec doble: state/backlog-spec-off).
- pipeline/spec_doble.py (28-nov): justo antes de cada encargo de encargos-auto (las 3 fuentes), la spec del issue con Claude
  Opus y GPT (Kiro gpt-5.6-sol/terra) en paralelo, en solo lectura sobre ~/repos/ro/Funnelchat, y un juez Opus que las junta
  (unidad jerry-spec-<n>-<hora>, tope RuntimeMaxSec). Queda como comentario de Jerry en el issue (marca «<!-- jerry:spec-doble»)
  y en state/specs-doble/issue-<n>.md (la lee revisar-pr.py). El programador la toma con `spec_doble.py esperar <n>`; el QA y
  30-nov (optimizador): sin cupo de Kiro (claude-tarea caben --kiro = 0 o salida 75) la mitad GPT la escribe Claude Opus por la reserva (motor_gpt_respaldo; apagar: state/spec-doble-respaldo-off). Lo mismo el atacante de pasada-prs (atacar-pr.py llamar_claude_respaldo; apagar: state/atacante-respaldo-off). Ver cambios-operador.md.
  el atacante con `spec_doble.py ver --pr <N> [--qa]`. Tiempos: state/specs-doble/corridas.jsonl y esperas.jsonl
  (`spec_doble.py estado`); log logs/spec-doble.log. Apagar: state/spec-doble-off (solo el comentario: spec-doble-publicar-off).

- pipeline/talleres.py (30-nov): los TALLERES. Un encargo de código de una app (encargo.taller_elegible) se ofrece a los
  satélites de state/talleres.json ({"jerry-3": {"max": n, "apps": ["*"], "qa": false, "activo": true}}); el taller lo
  toma por su llave (kanban-remoto <taller> → «encargo tomar|latido|entregar», «bd-ro …»), lo corre con
  ~/pipeline/taller-encargos.py (timer taller-encargos, usuario hermes) y devuelve ENTREGA/AVANCE/evidencia; encargo.py
  espera y entrega como siempre. Cola: state/talleres-cola.json. Ver: talleres.py estado. Tope: talleres.py poner <t> <n>.
  Apagar: state/talleres-off (o taller-off-<taller>; en el satélite state/taller-off). Copia de lo de los satélites e
  instalador (se corre desde la PC): ~/pipeline/talleres/. --solo-taller (backlog.py): nunca corre en hermes.
  2.ª tanda (30-nov ~02:30): también encargos SIN app que no nombran nada solo de hermes (SIN_APP_HERMES_RE), con sus
  adjuntos de WhatsApp en adjuntos/; DEVOLVER.md los devuelve a hermes; Jerry 1.0 = taller liviano jerry-1 (solo_lectura,
  monorepo por «encargo monorepo» = bundle; instalar-taller.sh --liviano jerry-1; activo false hasta claude-reservas).
## WhatsApp, correo, encargos y modo operador (17 y 18-nov)

| Pieza | Ruta | Notas |
| --- | --- | --- |
| Bandeja al instante | `~/pipeline/bandeja-al-instante.py`, servicio `jerry-bandeja-al-instante` | Corre `dm_bandeja.py --pasada` apenas llega algo a WhatsApp (HEARTBEAT de wacli, 6 s de espera); cada 12 s con trabajo, 60 s en reposo. Apagar: `state/bandeja-al-instante-off` |
| Avisos a Juan | `dm_bandeja.py` (cola `juan_wa` de `state/dm-bandeja.json`) | Por WhatsApp; Juan decide con reacciones (✅/❌/1️⃣–9️⃣). Volver a Discord: `state/juan-por-discord` |
| Encargos por DM | `dm_bandeja.py` (acción «encargo») → `pipeline/encargo.py` | Equipo por WhatsApp/Discord y Juan por WhatsApp (`--de-juan`). Topes: 8 por persona al día, 40 Juan. Seguimientos: `AGREGADO.md` (corriendo) o `--sigue-a` (terminado). Apagar: `state/encargos-dm-off` |
| Correo del equipo | `~/pipeline/reuniones/correo-jerry.py`, timer `fischer-correo-jerry` (1 min) | jerry@funnelchat.com: cada correo del equipo es un encargo y se contesta en el mismo hilo. Apagar: `state/correo-equipo-off` |
| Modo operador | `REGLAS_OPERADOR` de `encargo.py` | Un encargo de Juan por su WhatsApp, escrito por él (sin nada reenviado), puede cambiar a Jerry (personas.json, listas, scripts, servicios) con copia → pruebas → `operador-instala.sh` → verificación → `cambios-operador.md`. Los demás encargos tienen prohibido cambiar a Jerry; operador-instala.sh frena un error honesto, pero no es una frontera (todo corre como hermes) |
| Pruebas del pipeline | `~/pipeline/pruebas/correr.sh [copia.py …] [-- args de pytest]` | ~570 pruebas de la bandeja, los encargos y el correo, contra los archivos vivos o copias candidatas. Aisladas: sin red y con /home y /run/user tapados (unshare) |
| Reiniciar un servicio | `~/pipeline/reiniciar-servicio.sh <unidad>` | Sin cortar trabajo: kiro-runner se drena; la bandeja, wacli-jerry y hermes-gateway esperan el lock de las pasadas. Log: `logs/reiniciar-servicio.log` |
| Registro de cambios | `~/pipeline/cambios-operador.md` | Qué se cambió, cuándo, por pedido de quién y cómo se deshace. Instalaciones: `logs/operador-instala.log` |
| Facturas (19-nov) | `~/pipeline/facturacion.py` + acción "factura" de `dm_bandeja.py` + `encargo.py --facturas` | Pedidos de factura en los grupos: encargo que busca el pago en Stripe/Hotmart (solo lectura), baja factura y recibo a `<encargo>/facturas/` (manifiesto `.facturacion.json`) y los manda al grupo; lo que decide Juan va en «para_juan». Tope 10 por grupo y día. Apagar: `state/facturas-off` |
| Novedades (18-nov) | `~/pipeline/novedades.py`, timer `jerry-novedades` (15 min), estado `state/novedades.json` | Lo que sale a producción → encargo que decide como la PO y arma la tarjeta → grupo «🔥⚡️NOVEDADES FUNNELCHAT». Desde el 22-nov con `state/novedades-auto` encendido: se publica sin el ✅ de Juan (con avisos de jerga o largo va antes a Juan). Apagar: `state/novedades-off` 23-nov: sin tope de encargos por día (solo A_LA_VEZ=2 y 1 h entre publicaciones), horario 6:00-18:59 de Colombia (HORAS_UTC 11-23); el filtro ya no descarta «sin tipo», «sin migración»/«cache» ni PRs de varias apps (los juzga el PO); familias (feat-N/issue) no corren a la vez; descarte con "reintentar": true se re-mira a los 2 días (hasta 3). Ver cambios-operador.md 23-nov 19:40. 23-nov 20:00: los encargos de novedades corren en el satélite jerry-3 (state/novedades-satelite; los toma por kanban-remoto «novedad tomar/entregar»; ~/encargos-novedades/; sin el archivo, vuelven a encargo.py en hermes). |
| Pedidos a Alexa (25-nov) | `~/pipeline/alexa.py`, timer `jerry-alexa` (1 min), estado `state/alexa.json`, log `logs/alexa.log` | Marketing, diseño y landing pública: el encargo escribe «para_alexa» en ENTREGA.json y Jerry se lo pide a Alexa en el grupo «Jerry <> Alexa» arrobándola; lo que ella contesta (texto y archivos) le llega a quien lo pidió. Sin ida y vuelta automática. Apagar: `state/alexa-off`. Grupo y números en `state/alexa-config.json` (pisa CONFIG). |
| Jerry y el equipo (29-nov) | `~/pipeline/equipo.py`, timer `jerry-equipo` (1 min), estado `state/equipo.json`, log `logs/equipo.log` | Decisión 4 de Juan («Sí, con límites»). Los encargos lo usan con «para_equipo» (pedirle una decisión a alguien de personas.json o recordarle un plazo; recordatorio a las 24 h, como mucho 2; la respuesta, que reconoce la bandeja con «responde_pedido», le llega a quien lo pidió), «correos» (correo nuevo solo a @funnelchat.com) y «avisar_cuando» (issue cerrada, reabierta o en producción; también por correo). Nunca a Juan, plata ni accesos (eso va a «para_juan»). Topes: 4 mensajes por persona y 30 en total por día; 20 correos por día y 5 por dirección. Interruptores: `state/equipo-pedidos-off`, `state/equipo-correo-off` y `state/equipo-avisos-off`. Ver: `equipo.py estado` |
| Habilidades del 25-nov | `bd-ro.py` (lectura de producción para encargos: accounts, conversations, communities, flows; log logs/bd-ro.log), `gdoc.py` (Google Docs/Sheets/Slides; lo privado necesita ~/.hermes/meet-sesion-jerry.json), wa_medios baja .html/.md/.docx/.xlsx…, dm_bandeja `estimado_prod()` (⏱️ en el «👀 Ya lo reviso») y cobros = encargo. Material: ~/operador/capac-25nov |
| Artifacts de claude.ai (25-nov) | `artifact-leer.py <link> --carpeta DIR`: baja los artifacts compartidos con la organización (lienzos de diseño: canvas.json + .dc.html; páginas: index.html) y arma CONTENIDO.md. Usa la herramienta Artifact de Claude Code por claude-tarea (cuenta de reservas, sonnet, solo Artifact y ToolSearch); en -p viene apagada y se prende con CLAUDE_CODE_ARTIFACT=1. Log en logs/artifact-leer.log (sin el ?sk=). Tests: pruebas/bandeja/test_artifact_leer.py. Regla en encargo.py. |
| Conocimiento de producto (25-nov) | `conocimiento/` (README.md = índice): notas verificadas contra el código para que los encargos expliquen sin investigar de cero. Hoy: facturacion-reposo-y-cancelaciones.md (reposo dormant Stripe/Hotmart/manual, cancelaciones, botones del backoffice). Regla en encargo.py; test pruebas/bandeja/test_conocimiento.py. |
| Ideas de los grupos de WhatsApp (26-nov) | `grupo-ideas.py` (timer jerry-grupo-ideas, cada 30 min): los grupos de `state/wa-grupos.json` con `"ideas": true` (hoy el Comité tech, en modo «contexto»: se lee y nunca se contesta). Junta los mensajes nuevos (audios y videos transcritos con wa_medios), el PO del runner saca las ideas de producto y deja `reuniones/<id>-wa-<grupo>/requerimientos.json` (fuente «whatsapp»); requerimientos.py las pasa al tablero de la Torre como «propuesto» y Ana decide. Cursor en `state/grupo-ideas.json`, log en logs/grupo-ideas.log, apagar con `state/grupo-ideas-off`. Pruebas: pruebas/reuniones-tablero/test_grupo_ideas.py |
| Posible caída (28-nov) | `~/pipeline/salud-plataforma.py [--json] [--host dominio]` + `_wg_parece_caida`/`_wg_caida_revisar` de `dm_bandeja.py` | Si alguien pregunta en un grupo si FunnelChat está caído (o manda ERR_NAME_NOT_RESOLVED, 502…), la bandeja revisa en el acto las 20 partes del vigía, el DNS en 3 resolvedores, las alarmas P1 y los deploys de la última hora (~10 s), contesta con lo que encontró y lanza un encargo con prioridad máxima; nunca issue ni «Estimado». Si algo falla: «🔴 Posible caída» a Juan al instante. Pruebas: `pruebas/bandeja/test_caida.py` |
| Notion | `~/.local/bin/notion-read` | Solo lectura de toda la organización menos 1:1s y ausencias: `buscar`, `pagina <id o link>`, `query`, `bases`. Token en `~/.fc_secrets` |


## Vigía de salud (23-nov)
- `~/pipeline/vigia-salud.py`, timer `jerry-vigia-salud` (cada 5 min). Avisa p1 (en #infra con mención y por WhatsApp a Juan) si `state/flota/<host>.json` tiene más de 10 min, y «volvió» cuando se recupera. Una vez por día avisa de los vigilantes que llevan más de 24 h fallando (tabla en `state/vigia-salud-tabla.json`). Interruptor: `state/vigia-salud-off`. Sale también en el reporte diario.
