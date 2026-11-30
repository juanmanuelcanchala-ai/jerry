# Jerry

Jerry es el agente de desarrollo de FunnelChat. Corre solo, día y noche, en un servidor Linux: recibe pedidos del equipo
por WhatsApp, correo, reuniones y GitHub; los programa con Claude Code; los pasa por revisiones automáticas; mergea y
despliega lo que pasa, lo verifica en producción y le avisa a quien lo pidió.

Este repo es una copia del Jerry real tal como estaba el 30 de noviembre de 2026, **sin secretos ni datos**. Sirve para
ver cómo está hecho y como base para montar uno propio. No es un instalador: el código tiene las rutas, los repos y las
apps de FunnelChat.

## Cómo trabaja

| Etapa | Qué hace | Dónde |
| --- | --- | --- |
| Recibe | Lee WhatsApp, Discord y el correo de Jerry; arma los pedidos y contesta | `hermes/scripts/dm_bandeja.py`, `pipeline/reuniones/correo-jerry.py` |
| | Vigila issues y PRs de GitHub | `hermes/scripts/github-watch.py` |
| | Entra a las reuniones de Meet, las transcribe y saca requerimientos | `pipeline/reuniones/` |
| | Saca ideas de producto de los grupos de WhatsApp | `pipeline/grupo-ideas.py` |
| Programa | Cada pedido es un «encargo»: Claude Code en una carpeta propia, con reglas y topes | `pipeline/encargo.py` |
| | Pedidos que llegan solos (reportes del equipo, Sentry, issues abandonadas) | `pipeline/encargos-auto.py`, `pipeline/sentry-activo.py`, `pipeline/backlog.py` |
| | Spec doble antes de programar: Claude y GPT en paralelo y un juez | `pipeline/spec_doble.py` |
| | Reparte encargos en otros servidores («talleres») y en máquinas de Instabox («flota») | `pipeline/talleres.py`, `flota/` |
| Revisa | Tests, lint, semgrep, gitleaks, dependencias | `pipeline/gates.sh`, `pipeline/fail-to-pass.sh` |
| | Auditor (tests quitados, migraciones), atacante (busca un test que rompa el cambio) y revisores | `pipeline/auditar-pr.py`, `pipeline/atacar-pr.py`, `pipeline/revisar-pr.py`, `pipeline/gatekeeper.py` |
| Sale a producción | Mergea y despliega los PRs listos de Jerry | `pipeline/pasada-prs.py`, `pipeline/mergear-pr.sh` |
| | Anota lo que llegó a producción y lo prueba con la cuenta de QA | `pipeline/prod-mono.py`, `pipeline/qa-postdeploy.py` |
| Vigila | Alarmas y logs de AWS, Sentry, caídas, rollback automático | `pipeline/centinela-*.py`, `pipeline/vigia-*.py` |
| | QA sintético diario de los 14 flujos críticos | `pipeline/qa/` |
| Avisa | Novedades al grupo, reporte diario, evaluador semanal, pedidos al equipo | `pipeline/novedades.py`, `hermes/scripts/daily-report.py`, `pipeline/evaluador-semanal.py`, `pipeline/equipo.py` |
| | Manda el estado a la Torre (el tablero web) y ejecuta sus órdenes | `consola/puente/puente.py` |

Los cuatro caminos a producción, de más a menos controlado:

1. **Pipeline original:** `github-watch` → PO → aprobador → `pedidos-watch` → `kiro-runner` (con todos los gates) → `merge-auto`.
2. **Encargos y pasada de PRs (el principal hoy):** `encargo.py` abre el PR → `pasada-prs` lo revisa, mergea y despliega →
   `prod-mono` lo anota → aviso por WhatsApp a quien lo pidió.
3. **Flota de Instabox:** entrega aprobada en la Torre → `importar-flota.py` abre el PR → `pasada-prs`.
4. **Personas:** merge a mano → workflow de deploy → `prod-mono` lo anota.

El detalle completo de cada pieza, cada timer y cada interruptor está en [`pipeline/MAPA.md`](pipeline/MAPA.md). Lo que
se aprendió operándolo está en [`pipeline/lecciones-operacion.md`](pipeline/lecciones-operacion.md).

## Qué hay en cada carpeta

| Carpeta | En el servidor va en | Qué tiene |
| --- | --- | --- |
| `hermes/` | `~/.hermes/` | `SOUL.md` (quién es y cómo contesta), `config.yaml` de Hermes, `cron-jobs.json` (los 5 crons internos), `scripts/` (bandeja, vigilantes, runner) y `skills/` propias |
| `pipeline/` | `~/pipeline/` | Todo lo demás: encargos, gates, merge, centinela, QA, reportes, reuniones y ~1.500 pruebas en `pruebas/` |
| `systemd/` | `~/.config/systemd/user/` | 45 timers y sus servicios (`fischer-*` y `jerry-*`) |
| `bin/` | `~/.local/bin/` | Comandos propios: `claude-tarea` (pide cupo de Claude), `jerry-aviso`, `kanban-remoto`, `notion-read`, `fctest`… |
| `consola/` | `~/jerry-console/` | El puente hacia la Torre y el agente que saca la foto de estado |
| `flota/` | `~/operador/instabox-flota/` | La herramienta que lanza agentes en paralelo en máquinas de Instabox |

Jerry corre sobre [Hermes Agent](https://github.com/NousResearch/hermes-agent) (versión 0.21.5). «Fischer» es el nombre
interno del pipeline: aparece en las unidades `fischer-*` y en los prompts.

## Qué no está

- **Secretos:** `~/.fc_secrets`, `~/.hermes/secretos/`, archivos `.env` y las sesiones de Claude, Kiro, AWS y GitHub.
- **Estado y datos:** `pipeline/state/` (con el `personas.json` y el `wa-grupos.json` reales), logs, la cola
  (`kanban.db`), respaldos, entregas, grabaciones y transcripciones de reuniones, y el registro de cambios del operador.
- **Programas de terceros:** Hermes Agent, Claude Code, Kiro CLI, wacli (WhatsApp), uv, gh, aws y oci.
- **La web de la consola**, que en el servidor solo está compilada, y **la Torre**, que es otro repo.
- **Los servidores satélite** (jerry-3 a jerry-5): usan la misma base; esta copia es la del principal.

## Qué se cambió

Los datos reales se reemplazaron por datos de ejemplo: teléfonos, IDs de WhatsApp y Discord, correos y apellidos del
equipo, nombres de clientes que aparecían en las pruebas, IDs de Notion, de Google Docs y de artifacts, códigos de Meet,
IPs y la cuenta de AWS. Un mismo valor real siempre pasa al mismo valor falso, así que las pruebas siguen dando lo mismo
que con los datos reales.

## Montarlo

1. Un servidor Linux (Debian o Ubuntu) con un usuario `hermes` que corra servicios sin sesión abierta:
   `loginctl enable-linger hermes`.
2. Instalar Hermes Agent, Claude Code, `gh`, `uv`, Python 3.13, Node 22 y Docker (para los tests de las apps). Para
   WhatsApp, wacli con un número propio.
3. Copiar cada carpeta a su lugar (tabla de arriba) y clonar los repos en `~/repos/`.
4. Crear los secretos. Viven en `~/.fc_secrets` (formato `CLAVE=valor`), en `~/.hermes/*.env` y en
   `~/.hermes/secretos/` (un archivo por secreto). Los que más usa el código:
   - Servicios: `GITHUB_TOKEN`, `SENTRY_TOKEN`, `SENTRY_WRITE_TOKEN`, `NOTION_TOKEN`, `INSTABOX_API_KEY`, `TORRE_KEY`.
   - Modelos: `ANTHROPIC_API_KEY`, `FIREWORKS_API_KEY`, `OPENAI_WHISPER_KEY`, `CLAUDE_RESERVAS_KEY`.
   - FunnelChat: `QA_PROD_EMAIL`, `QA_PROD_PASSWORD`, `FC_BD_CONTACTOS_RO`, `FC_ACCOUNTS_ADMIN_TOKEN_JERRY`,
     `NOVA_ADMIN_KEY_JERRY`, `GMAIL_JERRY_APP_PASSWORD`.
   - Para ver qué lee un script, busca en él `fc_secrets`, `secretos/` o `.env`.
5. Escribir lo propio: `pipeline/state/personas.json` (quién es quién y por dónde se le escribe; hay un ejemplo en
   `pipeline/pruebas/bandeja/personas.json`), los grupos de WhatsApp y el `SOUL.md`.
6. Pasar las pruebas: `pipeline/pruebas/correr.sh` (corren sin red y sin tocar el estado real).
7. `systemctl --user daemon-reload` y prender los timers de a uno. `pipeline/fischer frena` para todo;
   `pipeline/fischer sigue` lo vuelve a arrancar. Casi todo tiene además su interruptor en `state/<nombre>-off`.

Un cambio a un archivo del pipeline se instala con `pipeline/operador-instala.sh <nuevo> <destino>`: si no, el control de
integridad lo revierte.
