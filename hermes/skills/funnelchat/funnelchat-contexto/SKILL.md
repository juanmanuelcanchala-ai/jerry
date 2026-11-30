---
name: funnelchat-contexto
description: "Conocimiento de ingenieria de Funnelchat: repos, stacks, comandos de test/deploy, arquitectura, dominios, reglas y gotchas. Cargar antes de planear, implementar o revisar trabajo en cualquier repo de Funnelchat20."
version: 1.0.0
author: Juan Cano
metadata:
  hermes:
    tags: [funnelchat, context]
---

# Funnelchat — Base de conocimiento de ingeniería (semilla para Hermes)

> Fuente: README / CLAUDE.md / workflows / manifiestos de cada repo local (C:\Programacion\FunnelChat) + memoria persistente (claude-mem). Fecha de corte: 2026-10-02.
> Lo marcado **(inferido)** no está escrito literalmente en las fuentes. Ningún secreto incluido: donde aplica se indica "credencial en .env" o "credencial en secrets".
> Org GitHub: **Funnelchat20** (repos privados). Paquete npm privado: **@funnelchat-dev/frontend-library**.

---

## 0. Reglas operativas para Hermes (leer primero)

1. **Nunca** escribir en una BD que no sea del dominio dueño (ver §2.3). Lecturas de otros dominios = conexiones MySQL read-only.
2. **Nunca** llamar por HTTP a la API de otro dominio desde un backend Laravel/Python: comunicación entre dominios = **SQS** (envelope JSON, nunca phpserialize).
3. Backends Laravel locales: **siempre** `fcdev test <dom>` / `fcdev artisan <dom> ...`. Nunca `php artisan` en el host (no hay PHP en el host; resultados distintos).
4. Deploys de dominios Laravel (accounts, conversations, stats, communities, insights) son **manuales** (`workflow_dispatch`). Merge a `main` NO despliega. En **nova** y **super-agents/ia-panel**, merge/push a la rama de deploy SÍ despliega (ver cada repo).
5. **Staging de super-agents comparte la BD de producción.** Nada con migraciones va a staging.
6. Backend primero: un frontend que llega antes que su endpoint queda roto. No eliminar campos de un schema de respuesta en el mismo release.
7. Requieren revisión humana: auth, migraciones, contratos de API, infra, SQS, pagos, el pipeline que genera texto al contacto final, features de WhatsApp (skill `meta-compliance`: violarla "banea el número del cliente").
8. Los subagentes no commitean. `/code-review` antes de abrir PR (en super-agents "solo lo corre el usuario").
9. No ejecutar mutaciones en Stripe CLI, ni escrituras en prod (las hace un humano con tinker en Vapor).
10. Secretos: nunca imprimir valores; `.npmrc` y `.env` nunca se commitean.

---

## 1. Inventario de repos

| Repo local              | Remote                                                   | Rama base / deploy       | Tipo                                               | Deploy                               |
| ----------------------- | -------------------------------------------------------- | ------------------------ | -------------------------------------------------- | ------------------------------------ |
| nova                    | Funnelchat20/nova                                        | `main` (push = deploy)   | Python FastAPI + React (asistente IA "Nova") + MCP | GHCR → AWS ECS                       |
| personal-assistant      | Funnelchat20/nova (clon viejo)                           | —                        | mismo que nova, desactualizado                     | (no usar)                            |
| funnelchat-mcp          | Funnelchat20/nova-mcp-tool                               | `main`                   | MCP standalone histórico                           | GHCR → ECS (mismo servicio que nova) |
| accounts                | Funnelchat20/accounts                                    | `main`                   | Laravel 12 + 4 SPA React                           | Vapor + S3 (manual)                  |
| conversations           | Funnelchat20/conversations                               | `main`                   | Laravel 12 + 2 SPA React                           | Vapor + S3 (manual)                  |
| stats                   | Funnelchat20/stats                                       | `main`                   | Laravel 12 (stats-api) + SPA React                 | Vapor + S3/CloudFront (manual)       |
| communities             | Funnelchat20/communities                                 | `main`                   | Laravel 12 + SPA React                             | Vapor + S3 (manual)                  |
| insights                | Funnelchat20/insights                                    | `main`                   | Laravel 12 + SPA React (staff)                     | Vapor + S3/Cloudflare (manual)       |
| super-agents            | Funnelchat20/super-agents (upstream ai-agent-api-python) | `main` / `staging`       | Monorepo: back Python + panel + manage (Next)      | GHCR + SSH/compose + pm2 (manual)    |
| ia-panel                | Funnelchat20/ia-panel- (remote `mono` = super-agents)    | `production` / `staging` | Next 16 panel cliente agentes IA                   | SSH + pm2 (push)                     |
| new-frontend-library    | Funnelchat20/new-frontend-library                        | `production`             | Librería React (npm privado)                       | npm (tags/release)                   |
| wapi-gateway            | Funnelchat20/wapi-gateway                                | `production`             | SDK Composer proveedores WhatsApp                  | Packagist (inferido)                 |
| whalinks-api            | Funnelchat20/whalinks-api                                | `production`             | Laravel 11 links WhatsApp                          | Vapor (dispatch/Jira/release)        |
| communities-agent       | Funnelchat20/communities-agent                           | `main`                   | Agente IA + widget (inactivo desde 2026-04)        | sin CI                               |
| funnelchat-dev-platform | Funnelchat20/funnelchat-dev-platform                     | `main`                   | CLI `fcdev` (entorno local)                        | GitHub Pages (manual)                |
| docker-stack            | — (no es git)                                            | —                        | docker-compose legacy local                        | —                                    |
| tickets-agent           | — (git sin remote, rama `master`)                        | —                        | Agente RAG de soporte                              | VPS manual                           |

Directorios `nova-*`, `k-*`, `acc-*`, `conv-*`, etc. son worktrees/branches de estos repos.

---

## 2. Arquitectura transversal

### 2.1 Mapa de servicios

```
                 Usuarios (dashboard Funnelchat, *.funnelchat.io / .app)
                                 |
      SPAs React (S3 + CDN) -----+------ Nova widget / chat (ECS)  ---- MCP (mcp.funnelchat.app, ECS)
       accounts(auth,account,      |        | JWT passthrough (token Sanctum del usuario)
       dashboard,backoffice)       |        v
       conversations, chat,        |   APIs Laravel de dominio (Vapor / Lambda)
       communities, stats,         |   accounts | conversations | communities | stats | insights | wha-link
       insights                    |        ^  \__ SQS (colas <servicio>-api-{env}) __/
                                   |        |
   Panel IA (Next, pm2) ------ HTTP -> super-agents/back (FastAPI + LangGraph + Temporal, docker compose)
                                            <-> SQS: entra ai-agent-api-python-{env}; sale conversations-api-{env}, flow-api-{env}
   Proveedores WhatsApp (Z-API, Z-API Lite, UAZAPI, Funapi/whatsmeow, Meta Cloud)
        -> webhooks -> wapi (hub, sin BD) -> colas SQS de cada dominio ; webhook-service (Go) -> Redis + BD groups
        <- envío: siempre vía SDK funnelchat20/wapi-gateway
```

- Auth: **accounts** emite tokens **Sanctum**; los otros backends Laravel comparten `personal_access_tokens` vía la conexión `users` (BD `users_devices_payments`). `fcdev login` da un token de demo válido para todos.
- Nova y el MCP reenvían el bearer del usuario a las APIs (JWT passthrough). Nova en canales usa un token de servicio.
- Panel IA: cookie `token` puesta por la plataforma (NextAuth eliminado en panel desde v2.1.0); `manage` sí usa NextAuth 5 contra la Laravel Auth API.

### 2.2 Puertos locales (fcdev / domains.yml)

| Dominio              | Backend                  | Frontends                                                |
| -------------------- | ------------------------ | -------------------------------------------------------- |
| communities          | 8001                     | 5173                                                     |
| conversations        | 8002                     | 5180 conversations, 5181 chat                            |
| accounts             | 8003                     | 5190 account, 5191 auth, 5192 dashboard, 5193 backoffice |
| wapi                 | 8004                     | —                                                        |
| webhook-service (Go) | 8005                     | —                                                        |
| wha-link             | 8006                     | —                                                        |
| notification-api     | 8007                     | —                                                        |
| stats                | 8008                     | 5200                                                     |
| insights             | 8009                     | 5210                                                     |
| nova backend         | 8000 (docker host 8010)  | 5173                                                     |
| super-agents back    | 8000 (compose host 8108) | panel/manage 3000                                        |
| tickets-agent        | 127.0.0.1:8781           | —                                                        |

Infra local fcdev: MySQL 8 (3306), Redis 7 (6379), red `fc-shared-net`. Worktrees: puerto `max(port+100, 8101, …)`; frontends de worktree usan `53XX` (no +100). Todos los worktrees comparten la misma BD.

### 2.3 Bases de datos (propiedad y accesos)

| BD (MySQL salvo indicado)                                | Dueño (RW)                                                    | Lectores read-only                                                                                                                                                                                                 |
| -------------------------------------------------------- | ------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `users_devices_payments`                                 | accounts                                                      | conversations (`users`), communities, stats (escribe solo `dashboards`, `dashboard_charts`), insights, wha-link, super-agents (Users DB)                                                                           |
| `contacts_tags_messages`                                 | conversations                                                 | accounts (carve-out: escribe `mac_cycle_history`, `mac_user_debt`), communities, stats, insights, super-agents (MySQL principal compartida: NUNCA migrar/escribir `contacts`, `messages`, `tags`, `custom_fields`) |
| `flows`                                                  | conversations                                                 | stats, insights, super-agents (Flow DB)                                                                                                                                                                            |
| `groups`                                                 | communities (+ webhook-service escribe contadores)            | accounts, stats, insights                                                                                                                                                                                          |
| `whalinks`                                               | wha-link / whalinks-api                                       | conversations (`WA_LINK`; ojo, la conexión correcta es `WHALINK`), stats, insights                                                                                                                                 |
| Postgres + pgvector (`ai_knowledge`)                     | super-agents                                                  | —                                                                                                                                                                                                                  |
| Postgres conversaciones de Nova (`CONVERSATIONS_DB_URL`) | nova (incluye auditoría MCP `mcp_call_log`, `mcp_connection`) | —                                                                                                                                                                                                                  |
| Temporal persistence (RDS, desde 2026-05-25)             | super-agents                                                  | —                                                                                                                                                                                                                  |

Regla: si a un lector le falta una columna, **la migración va en el dominio dueño**.

### 2.4 Colas SQS (patrón `<nombre>-{env}`)

- accounts emite: `group-api`, `communities-api` (→ communities), `message-api`, `notification-api` (`MacGraceStateChangedJob` → conversations → Pusher), `device-api` (legacy, al propio monolito).
- conversations escucha: `ai-agent-api`, `contact-api`, `message-api`, `broadcast-api`, `flow-api`, `chat-api`, `notification-api` (las legacy siguen vivas porque wapi, device-api, ai-agent-api e import-export-api aún envían).
- communities emite: `contact-api` (→ conversations), `sync-group-api`, `scheduled-messages-api`; colas propias: `communities-api`, `group-api`, `sync-group-api`, `scheduled-messages-api`, `group-wha-link`.
- super-agents: entra `ai-agent-api-python-{env}`; sale `conversations-api-{env}`, `flow-api-{env}`.
- whalinks-api: `->onQueue('whalinks-api-' . app()->environment())` obligatorio.
- wapi (local) despacha a colas `contact/message/group/conversations/communities/accounts/scheduled-messages/group-message-status-api-local`.
- Los jobs cross-dominio deben tener **FQCN idéntico** en emisor y consumidor.
- Bug histórico (super-agents): en prod solo estaba `SQS_QUEUE_URL`; `get_queue_url` devolvía None y `StartFlowJob` descartaba mensajes en silencio. Fix: derivar URLs de colas salientes desde la URL base.

### 2.5 Entornos

| Entorno    | Dónde                                                                       | Notas                                                                                                                     |
| ---------- | --------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------- |
| local      | fcdev (contenedor PHP por dominio) / docker-stack legacy                    | Tests Laravel con SQLite en memoria (fcdev)                                                                               |
| test       | Vapor env `test` (conversations, accounts vapor.yml, whalinks)              | No todos los workflows lo ofrecen; frontend a `test` falla en conversations (inferido); stats backend sin `test`          |
| staging    | Vapor `staging`, S3 staging, servidor staging (super-agents/ia-panel)       | super-agents staging = BD de prod. stats front en staging pega a APIs de PROD (environment.ts commiteado como production) |
| canary     | solo whalinks-api                                                           | BD propia                                                                                                                 |
| production | Vapor (Lambda), S3+CDN, ECS (nova/MCP), servidor compose+pm2 (super-agents) |                                                                                                                           |

Dominios públicos verificados en fuentes: `assistant.funnelchat.app` (Nova), `mcp.funnelchat.app`, `insights-api[-staging].funnelchat.app`, `whalink-api[-staging|-test].funnelchat.app`, `agent-chat-v2.funnelchat.app` (activo; `agent-chat.funnelchat.app` v1 congelado desde 2026-08-20), túneles dev `<slug>-<dominio>.dev.funnelchat.io`. Insights exige dominio `.funnelchat.io` (cookie de sesión).

### 2.6 Convenciones comunes

- **Ramas (dominios Laravel):** trunk-based sobre `main`; siempre `git checkout main && git pull origin main && git checkout -b <rama>`. Con issue: `{type}-{n}` (`feat-123`, `hotfix-789`); sin issue: `{type}/{slug}`. Tipos: feat, fix, hotfix, chore, refactor.
- **Commits:** `feat-123: desc`, `feat: desc`, `SUP-265: desc` (ticket Jira/JSM), `DOCS: desc`. En inglés en los Laravel; super-agents y nova escriben en español con Conventional Commits con scope (`fix(panel):`). Las docs de los Laravel piden trailer Co-Authored-By — confirmar con el equipo antes de añadirlo (inferido: preferencia variable por autor).
- **PR:** usar `.github/pull_request_template.md`. Issue–PR Gate (explícito en stats): `Closes #n` obligatorio, comentario `RESOLUCIÓN:` al cerrar, exención `N/A — sin-impacto-usuario` + label `sin-impacto-usuario`.
- **Flujo OpenSpec** (`npm i -g @fission-ai/openspec@latest`; `openspec/config.yaml`, `specs/`, `changes/`): `/implement` para features (architect → backend-dev/frontend-dev → qa-agent + security-auditor); `/opsx:apply` solo para cambios triviales. **Fast Lane**: un módulo/proyecto, sin migración, sin cambio de contrato, sin eventos/auth nuevos, ≤5 archivos.
- **Hotfix:** rama desde `main`, sin architect/QA, solo security-auditor; seguimiento QA retroactivo a las 48 h (ofrecer `/schedule`).
- **Bugs:** traza en prod → script que lo rompa en local → fix → PR.
- **Lecturas de prod/staging:** skill `db-tunnel` (read-only; `.claude/db/config.env` gitignoreado, generado con `fcdev claude-setup`). Logs: skill/plugin `cloudwatch-logs`.
- **notion-sync.yml** (accounts, conversations, stats, insights, super-agents, ia-panel, nova): refleja issues con label bug y PRs con "Closes #n" en la base Notion "Support Bug Tracker"; solo actualiza filas que ya tienen la URL del issue; al cerrar llena resolución con el último comentario.
- **Sentry** etiqueta muchos issues automáticamente (ai-agent-api-python: ~47 % de issues vienen de Sentry); severidades `criticidad:*`.
- **Frontend:** pnpm (aunque algunos README digan npm), React 19 + Vite 6 + TS + Tailwind v4 + TanStack Query + Zustand + MSW v2 + Vitest. Tests nuevos con MSW (no `vi.mock`). Colores por tokens CSS, sin hex (insights).
- **npm privado:** instalar requiere `NPM_TOKEN` / `.npmrc` (credencial en .env; `fcdev npm-token`). Nunca commitear `.npmrc`.
- **Laravel Vapor gotchas comunes:**
  - Configuración real en `back/.env.<env>.encrypted` (versionado); el entorno de Vapor solo guarda `APP_ENV` y `LARAVEL_ENV_ENCRYPTION_KEY` (al menos en conversations). Añadir variables al env de Vapor "no hace nada" → hay que descifrar/modificar/recifrar el archivo.
  - El build de Vapor corre `event:cache` pero no `config:cache` (conversations): tras cambiar config el endpoint puede seguir viendo valores viejos; refrescar con `vapor command <env> --command="config:cache"` o añadirlo a build.
  - Presupuesto de variables de entorno Vapor (~2000 chars) al tope en accounts: no añadir env vars; hardcodear en `config/services.php` con `env('X', match(env('APP_ENV')) {...})` (ver `docs/VAPOR_ENV_BUDGET.md`).
  - Vapor rechaza claves AWS reservadas.
  - Migración vía workflow (`migrate_path`) en conversations se colgó ~43 min en prod (2026-09-14) y hubo que cancelar: vigilar migraciones sobre tablas grandes.
  - Orden de despliegue entre servicios importa: p. ej. desplegar el endpoint receptor (conversations) antes de activar el emisor (Nova), o la pérdida es silenciosa.

---

## 3. Dominios Laravel

### 3.1 accounts

- **Propósito:** identidad y billetera: cuentas, agentes (`owner_id`), auth Sanctum, planes/suscripciones, devices WhatsApp, pagos Hotmart + Stripe, dashboards, news. Consolida user-api, device-api, payment-api, dashboards-api, news-api.
- **Stack:** Laravel 12, PHP ^8.2 (runtime Vapor `php-8.5:al2023`), Sanctum 4, Pest 3, spatie/laravel-data, stripe-php, Sentry, Nightwatch, Pint, Boost. Aurora MySQL, Redis, SQS, Pusher. Front: 4 apps independientes `front/{auth,account,backoffice,dashboard}` (React 19, TS 5.8, Vite 6.4, pnpm@10.15.0). Node 22.
- **Comandos:**
  - `cd back && cp .env.example .env && fcdev artisan accounts key:generate && fcdev artisan accounts migrate`
  - Tests: `fcdev test accounts [-- --filter X]` · Lint: `vendor/bin/pint --dirty --format agent`
  - Front (`front/<app>`): `pnpm install`, `pnpm dev`, `pnpm build`, `pnpm test`, `pnpm lint`
- **Deploy:** `deploy.yml` manual; project = backend|auth|account|backoffice|dashboard, env = staging|production. Backend → Vapor (`accounts-api`); front → S3 por app (escribe `src/constants/environment.ts`, Sentry solo account+prod). Sin invalidación CloudFront en el workflow (inferido: TTL o manual).
- **Dependencias:** BD propia `users_devices_payments`; RO `groups`, `contacts_tags_messages` (carve-out `mac_*`, deploy coordinado con conversations). Webhooks: Hotmart `POST /api/payments/hotmart`, Stripe `/api/payments/stripe/webhook`. WhatsApp solo vía wapi-gateway. Corre los rollups que lee insights.
- **Gotchas:**
  - Rutas centralizadas `routes/api.php` → `routes/api/*.php`; `/api/v1` es alias back-compat.
  - Tokens con `tokenable_type='App\User'`: no cambiar sin coordinación (los otros dominios dependen).
  - Migraciones sin `->after()` / `->before()`.
  - No correr varios `php artisan test` en paralelo en el mismo contenedor (deadlocks). Su suite hace `migrate:fresh` sobre `users_devices_payments_testing` (rompe la de insights si corren a la vez).
  - Webhooks de pago: tests obligatorios de firma válida/inválida, idempotencia (`processed_stripe_events`) y E2E del job.
  - Columna `devices.connected` no refleja el estado real del proveedor; providers: 1 ZApi, 2 Meta, 3 FunApi, 4 ZApiLite.

### 3.2 conversations

- **Propósito:** contactos (tags, custom fields, kanban, imports, IA), mensajes, plantillas Meta, broadcasts, flows visuales, notificaciones Pusher, whalinks. Consolida contact-, message-, broadcast-, flow-, chat-, notification-api.
- **Stack:** Laravel 12, PHP ^8.3 (Vapor prod/staging `php-8.3:al2`, test `php-8.5:al2023`), Pest 3, Sanctum, wapi-gateway ^0.7.2, OpenAI PHP, Pusher, Scramble. Front: `front/conversations` (5180) y `front/chat` (5181), React 19 + ReactFlow + ECharts/Recharts. Node 22.
- **Comandos:** `fcdev up conversations`, `fcdev test conversations`, `fcdev artisan conversations test --filter X`. Front: `pnpm dev|build|lint`; tests `npx vitest run` (sin script `test`).
- **Deploy:** manual; project = backend|conversations|chat|conversations+backend, env = test|staging|production. Backend Vapor; front S3 (inyecta `pusherKeys.ts` por entorno, falla si vacío). Workflow soporta `migrate_path` para correr una migración puntual.
- **Dependencias:** BD propias `contacts_tags_messages` y `flows`; RO `users`. HTTP saliente permitido: z-api, file-manager, Pusher, nodo HTTP de flow (tipo 19, con mitigación SSRF). ai-agent-api solo vía SQS. Puente Nova soporte: `POST /api/v1/nova/support/turno` con header `X-Internal-Key` (middleware devuelve 404 si la clave no está configurada, 401 si es incorrecta).
- **Gotchas:**
  - `front/conversations` usa `"@funnelchat-dev/frontend-library": "link:../../../new-frontend-library"` y CI usa `--frozen-lockfile` → verificar antes de desplegar (inferido: puede romper CI).
  - pnpm distinto por app (conversations pnpm@11.10.0, chat pnpm@10.15.0).
  - ~24 fallos preexistentes en `Feature/Message` y `Feature/Contact`.
  - `isNonPhoneIdentifier()` (BSUID Meta) debe estar alineado con wapi-gateway `isBsuid()` (test diferencial).
  - Skill `meta-compliance` obligatoria en features WhatsApp.

### 3.3 stats

- **Propósito:** analítica y dashboards (tableros de tarjetas); en transición de "UI que agrega 4 APIs" a backend propio **stats-api** (42 endpoints en 7 familias; Nova al 100 % en stats-api, 28 rutas).
- **Stack:** front SPA React 19 + ECharts + react-grid-layout (package.json aún se llama `conversations-frontend`), Node 20 + pnpm 10 (pnpm 9 falla). Back Laravel 12, PHP ^8.3, Pest, Pint.
- **Comandos:** `cd front && pnpm install && pnpm dev` (5200), `pnpm build`, `pnpm test`, `pnpm lint`. Back: `fcdev up stats` (8008), `fcdev test stats`, health `curl -s localhost:8008/api/v1/health/ready`. Corte por familia: `VITE_STATS_API_FAMILIES=dashboards,contacts|all pnpm build` (en dev también `localStorage.stats_api_families`).
- **Deploy:** manual; project = frontend|backend|both, env = test|staging|production. Front S3 + invalidación CloudFront. Back: `pint --test`, smoke `route:list` + `config:cache`, `vapor deploy`. Desde rama: `gh workflow run deploy.yml --ref <rama> -f project=backend -f environment=staging`. `vapor.yml` sin `test` y sin hook de migrate.
- **Dependencias:** escribe solo `dashboards`/`dashboard_charts` (BD users); RO contacts, groups, flows, whalinks; proxy server-to-server al servicio Python de agentes (`AiAgentClient`). Nova y nova-mcp-tool consumen sus endpoints.
- **Gotchas:**
  - Añadir valores a un enum existente **no es seguro** (p. ej. `category_type = 6` → `list_dashboard_charts` de Nova da 500). Añadir columnas sí.
  - Paths idénticos en ambos backends durante la transición; ramas de remoción en conversations/communities **no se mergean** sin gate CloudWatch de 30 días.
  - Suite Pest no corre en CI (necesita schemas de 4 dominios). Test de scope de tenant obligatorio por endpoint de agregación.
  - Handlers MSW: URL absoluta o `*/path`.
  - Front en staging/test apunta a APIs de PROD.
  - `fcdev` puede colgarse sin TTY → `docker exec fc-stats php artisan test --filter X`.
  - Docs desfasadas (README/TECHNICAL mencionan `id: null`, npm, environment.js).

### 3.4 communities

- **Propósito:** dominio Groups: grupos, campañas, participantes, mensajes programados, links públicos de campaña. Consolida group-api, sync-group-api, group-whalinks, scheduled-messages-api, campaigns.
- **Stack:** Laravel 12, PHP ^8.2 (Vapor `php-8.4:al2`), Horizon 5, Pest 3, wapi-gateway ^0.11.0, MySQL 8, Redis 7. Front React 19 + shadcn, pnpm@10.15.0, size-limit. Playwright E2E solo para QA humano. Node 22.
- **Comandos:** `fcdev doctor`, `fcdev init`, `fcdev up communities` (8001), `fcdev test communities`, `fcdev shell communities`. Front: `npm run dev` (5173), `npx vitest run`, `npm run size`, `npm run lint`/`format`.
- **Deploy:** manual; project = backend|frontend|ambos, env = staging|production. Vapor BD `groups`; front S3 (sin sourcemaps, sin invalidación CloudFront). Sin notion-sync.
- **Dependencias:** RW `groups`; RO `users`, `contacts_tags_messages`. Consume `GroupMessageDeliveryResultWebhookJob` de wapi (SQS); webhooks Z-API en `/webhook/{group,message,connection,reaction,pollVote}`. Recibe de accounts por `group-api`/`communities-api`.
- **Gotchas:**
  - Único dominio con **ServiceProvider + `routes.php` por módulo** (prefijo `api/v1`).
  - Carpeta real `Tests/e2e/` (mayúscula) aunque docs digan `tests/e2e/`.
  - Directorio basura `back;C/` en raíz (inferido: path Windows mal escapado).
  - Suite backend no corre hoy (incompatibilidad de firma `TestCase` vs `RefreshDatabase`).
  - `link:` a frontend-library + `--frozen-lockfile` (mismo riesgo que conversations, inferido).
  - Legacy con `DB::raw()` y `dangerouslySetInnerHTML`: no copiar como patrón.
  - TECHNICAL §10 describe entornos efímeros por PR que no existen (inferido: aspiracional).

### 3.5 insights (FunnelInsights)

- **Propósito:** observabilidad interna (solo staff, gate `can:admin`) de la flota de devices WhatsApp: sesión, uptime, rotación, desconexiones, shadow bans, salud por proveedor. Salió del módulo `metrics` de accounts (2026-08). Rama activa: módulo "Nova en vivo".
- **Stack:** Laravel ^12, PHP ^8.3, Sanctum (tokens de accounts), Pest ^3, Pint, Redis, Sentry, Vapor. Front pnpm@10.15.0, Node 20, React 19, Vite 6, TanStack Query, React Router 6, shadcn local, Recharts v3, i18next, MSW, Vitest, ESLint 9.
- **Comandos:** back `fcdev up insights` (8009), health `/api/v1/health` y `/health/ready`; tests `fcdev artisan accounts migrate --env=testing --force` y luego `fcdev test insights`. Front: `export NPM_TOKEN=...` (credencial local en `~/.funnelchat-dev-platform/`), `pnpm dev` (5210), `pnpm test`, `pnpm build`, `pnpm lint`.
- **Deploy:** manual; project = frontend|backend|both (backend primero), env = test|staging|production. Front S3 + Cloudflare (no CloudFront aunque README lo diga). Back Vapor; el workflow falla si `back/vapor.yml` tiene `id: null`.
- **Dependencias:** 5 conexiones MySQL read-only (`users_devices_payments`, `groups`, `contacts_tags_messages`, `flows`, `whalinks`). Front llama a `insights_api` y `user_api` (accounts `/user`, `/plans`); 401 → login de accounts.
- **Gotchas:**
  - No es dueño de ninguna tabla; `ReadOnlyModel` lanza excepción en escrituras. Migraciones van en accounts.
  - `device_logs` > 4,4 M filas: prohibido `WHERE created_at BETWEEN` → filtrar por rango de id (`DeviceLogIdRangeResolver`).
  - `users.payment_status` no indica quién paga: fuente real `payments`; `payments.plan_id` no es FK.
  - Enums (`WhatsAppProviderEnum`) son contrato con accounts: proveedor nuevo no replicado = filas perdidas en silencio.
  - No correr su suite en paralelo con la de accounts.
  - Respuestas sin envoltorio `data`; no importar UI de frontend-library; colores solo por tokens `--chart-*`/`--status-*`.
  - Variable de conexión correcta `WHALINK` (no `WA_LINK`). Staging de API llegó a responder 404 en health (2026-09-04).
  - Agregar migración, writer o scheduler = cambio de arquitectura (revisión humana). PR template copiado de conversations (desactualizado).

### 3.6 whalinks-api (wha-link)

- **Propósito:** API REST de "whalinks" (links de WhatsApp): CRUD, tracking de clics, analítica por dispositivo, UTMs, estadísticas en tiempo real por Pusher. Proyecto Vapor `direct-links`; en domains.yml figura como `wha-link` (`Funnelchat20/wha-link`) — relación exacta no confirmada (inferido: mismo servicio o sucesor).
- **Stack:** Laravel ^11.9, PHP ^8.4 en composer (docs dicen 8.3, runtime Vapor `php-8.3:al2`, CI 8.4: inconsistente). Sanctum 4, Nightwatch, vapor-core, spatie/data, hashids, Sentry, Boost, Pint, PHPUnit 11.
- **Comandos:** `composer install && npm install`, `cp .env.example .env`, `php artisan key:generate`, `php artisan migrate`, `php artisan db:seed`, `php artisan serve`, worker `php artisan queue:work --queue=whalinks-api-local`, tests `php artisan test [--filter=X]`, lint `vendor/bin/pint --dirty`.
- **Deploy:** `deploy.yml` por `workflow_dispatch` (dev/test/staging/canary/production), `repository_dispatch` `deploy-branch-to-{staging,test,canary}` desde Jira (rama = issue key) y `release: published` (staging → production automático). Production solo desde tag/release; deploy manual a prod exige actor en `vars.DEPLOY_USERS`. `recreate-dev/test-environment.yml` (cron) redeploya `production` a dev/test si nadie desplegó (semana / 24 h).
- **Ramas/PR:** base `production` (+ `test`). `create-issue-branch.yml` (desde Jira) crea rama `FP-xxx`, commit vacío y Draft PR. `jira-labels-on-pr-events.yml` (solo ramas `FP-*`) pone labels `code-review-requested` / `changes-requested` / `code-review-approved` en Jira.
- **Dependencias:** MySQL `whalinks` (dueño) + conexión `*_USER` a `users_devices_payments`; SQS `whalinks-api-{env}`, S3, Pusher (`private-whalinks.{user_id}`), Sentry.
- **Gotchas:** scope de queries siempre por `user_id`/`owner_id`; filesystem read-only y timeout Lambda 15 min (I/O por S3, procesar en chunks); `info()`/`logger()` en vez de `Log::`.

---

## 4. Nova (asistente IA) y MCP

### 4.1 nova (repo canónico)

- **Propósito:** monorepo de Nova, asistente IA global de Funnelchat (chat + widget embebible + canal WhatsApp) y su servidor MCP; ambos comparten el `TOOL_REGISTRY`.
- **Stack:** `nova/backend` Python ≥3.12, uv, FastAPI, LangGraph/LangChain (langchain-anthropic, langchain-openai para Fireworks — modelo actual DeepSeek V4.1 Flash para juez/canario/compactación —, langchain-google-genai), psycopg/Postgres, pytest. `nova/frontend` React 19, Vite 6, Tailwind v4, TS ~5.7, zustand, `tests-e2e/`. `nova/widget` (`widget.ts` + esbuild). `nova-mcp-tool` Python ≥3.11, `mcp==1.28.1` pineado, PyJWT.
- **Comandos:**
  - `cd nova/backend && cp .env.example .env && uv sync && uv run uvicorn app.main:app --reload --port 8000` (health `GET /health`); tests `uv run pytest` (inferido).
  - `cd nova/frontend && npm install && npm run dev` (5173), `npm run build`, `npm run typecheck` (sin lint).
  - `cd nova/widget && npm run build` → `dist/widget.js`.
  - Docker: `docker compose up -d` (backend host 8010) + `docker network connect docker-stack_default personal-assistant-backend`.
  - Front necesita `.npmrc` para frontend-library (credencial local, gitignoreado).
- **Deploy:** `build-image.yml` en push a `main` → `ghcr.io/funnelchat20/personal-assistant:latest` → patch del task-def `personal-assistant-ecs-task` → `update-service --force-new-deployment` (ECS us-east-1) → espera `services-stable` → `verificar-deploy.sh` compara `GET /version` (`GIT_SHA`) con el commit en `https://assistant.funnelchat.app`. Luego `mcp-build-image.yml` (`workflow_run` tras el anterior) publica `ghcr.io/funnelchat20/nova-mcp-tool` y redepliega su servicio ECS (log group `/ecs/nova-mcp-tool`). Workflows de solo lectura: `logs.yml` (CloudWatch), `mcp-diagnose.yml`, `diagnostico-credenciales.yml` (solo sha256).
- **Ramas/PR:** base `main`; solo main despliega (merge = deploy ECS automático). Ramas `feat/*`, `fix/*`, `chore/*`, `ci/*`, `diag/*`. Hay ruleset en `main`: algunas cuentas no pueden mergear → abrir PR y que un humano mergee. Cambios de env/secrets del task-def los gestiona infra (registrando nuevas revisiones).
- **Dependencias:** JWT passthrough a APIs Laravel (`COMMUNITIES_API_URL`, `AI_AGENT_API_URL`, `CONVERSATIONS_API_URL`, `USER_API_URL`; en MCP además `DEVICES_`, `WHALINK_`, `FILEMANAGER_API_URL`). Postgres propio (`CONVERSATIONS_DB_URL`, credencial en .env; en dev se reusa el pgvector de docker-stack). Notion (FAQ soporte), GitHub (intake de issues), Fireworks, Gemini, Anthropic. Puente de soporte con conversations (`SOPORTE_BANDEJA_ACTIVA`).
- **Gotchas:**
  - Nombres internos siguen siendo "personal-assistant" (imagen, task-def, contenedor, pyproject).
  - Gemini por endpoint OpenAI-compatible muere con 400 "missing a thought_signature" en loops de tools — y las tools ya se ejecutaron. Usar SDK nativo.
  - El MCP se dispara por `workflow_run`: antes quedaba siempre un deploy atrás de Nova.
  - Dockerfile del MCP tiene lista de COPY explícita: un módulo nuevo no agregado rompe en producción (lo vigila `test_dockerfile_copia_todos_los_modulos`).
  - El MCP expone ~396 tools; filtrar con `MCP_TOOLSET=core` (~120) o `MCP_READONLY=1`. En prod se expone `full`.
  - Tools más frágiles (histórico): manipulación de flows (`update_flow_from_spec`, `create_flow_from_spec`, `update_flow`) y `update_or_create_contact`; las escrituras fallan ~4-5× más que las lecturas → validar defensivamente.
  - Regresión de recursion limit tras un deploy afectó tráfico real antes del smoke test: correr smoke inmediatamente post-deploy.
  - Docs de diseño en `nova/docs/` (architecture, auth, endpoints-map, canal-whatsapp, live-sync, onboarding-v2, live-voice).

### 4.2 personal-assistant

Clon antiguo del mismo remote `Funnelchat20/nova` (rama `feat/nova-constructor-de-agentes`, ~420 commits detrás de main; workflows antiguos sin verificación `/version`; MCP sin modo admin/auditoría). **No hacer cambios nuevos aquí** (inferido). Contiene `docs/memoria-de-nova.md` (spec de memorias por usuario) que no aparece en nova. Un push a `main` desde cualquier clon dispara el mismo CD.

### 4.3 funnelchat-mcp (nova-mcp-tool standalone)

- **Propósito:** repo histórico del servidor MCP de Nova (stdio o streamable-http con OAuth 2.1 + PKCE), prod `https://mcp.funnelchat.app`. El código vigente vive en `nova/nova-mcp-tool` (inferido: este repo está reemplazado; rama local `feat/mcp-grants-433` con grants persistentes/revocación).
- **Comandos:** `uv run --directory ../personal-assistant/backend --with mcp python ../../funnelchat-mcp/server.py` (cambiar backend con `FUNNELCHAT_BACKEND`); vars `FUNNELCHAT_TOKEN`, `MCP_READONLY` (credencial en .env); contenedor :8000 `MCP_TRANSPORT=streamable-http`; tests `uv run pytest tests/` (inferido).
- **Deploy:** `build-image.yml` en push a `main` → misma imagen GHCR `nova-mcp-tool` y mismo servicio ECS que el monorepo → **riesgo de pisar la imagen del monorepo** (inferido). `deploy/nova-mcp-tool.taskdef.json` (512 CPU / 1024 MB, puerto 8000), `deploy/HANDOFF.md` (ALB, target group HTTP:8000, health `GET /health`, DNS + ACM).
- **Gotchas:** `/mcp` es JSON-RPC por POST, no sirve de health check (usar `/health`). `AI_AGENT_API_URL` debe apuntar a prod (default `localhost:8108`). `mcp==1.28.1` pineado porque el OAuth stateless depende de su comportamiento.

---

## 5. Superagentes (IA de WhatsApp)

### 5.1 super-agents (monorepo)

- **Propósito:** monorepo de superagentes: backend de IA que corre los agentes de WhatsApp (`back/`), panel del cliente (`front/panel/`) y panel interno (`front/manage/`). Remotes: `origin` super-agents, `upstream` ai-agent-api-python.
- **Stack:** back Python ≥3.13, uv, FastAPI ≥0.120, LangGraph ≥1.0.6, LangChain ≥1.2.5, LiteLLM, Temporal ≥1.7, SQLAlchemy 2, Alembic (2 cadenas: MySQL y PostgreSQL/pgvector), boto3/SQS; versión en `back/VERSION`; ruff + mypy strict. Agentes con StateGraph: `enterprise` y `owner`. `front/panel` (paquete `ai-agent`): Next 16, React 19, Tailwind 4, Jest, frontend-library ^1.203.5. `front/manage` (`ai-manage`): Next 16, NextAuth, sin tests. Node 24, pnpm. **Prohibido** npm, yarn, `pnpm add`, `uv add`, `pip install` (cambios de deps = revisión humana, inferido).
- **Comandos:**
  - `cd back && uv sync --extra test`; `uv run uvicorn app.main:app --reload` (8000; compose host 8108); worker `uv run python tools/sqs_worker.py`.
  - Tests `uv run pytest -m unit -q` (markers estrictos: unit, integration, e2e, slow, database). Lint `uv run ruff check .`; tipos `uv run mypy app/ --strict`.
  - Migraciones `uv run alembic upgrade head` (MySQL) / `uv run alembic -c alembic.postgres.ini upgrade head`.
  - Front (`front/panel` o `front/manage`): `pnpm install --frozen-lockfile`, `pnpm dev` (3000), `pnpm build`, `pnpm lint`, `pnpm test` (solo panel). **No correr pnpm en la raíz** (crea `node_modules` espurio).
  - `back/docker-compose.yml`: API, workers SQS, ~9 workers Temporal (sales, scheduling, smart-followup, capture-steps, message-debounce, document-reprocess, website-scraping, …), Postgres, LocalStack 4566, Temporal 7233, Temporal UI 8088, OTel, Prometheus 9090.
- **Deploy:** `deploy.yml` manual con checkboxes backend/panel/manage y env staging|production. Backend: imagen `ghcr.io/funnelchat20/ai-agent-api-python` (tag `latest`/`staging` + sha) → SSH: copia `docker-compose.prod.yml`, `compose pull`, alembic en contenedor `--rm` (migraciones antes de reiniciar workers), `up -d`, poda imágenes > 168 h. Frontends: SSH → `git checkout -f -B $BRANCH`, `pnpm install && pnpm build && pm2 reload`. Fallo → issue con label `deploy-failure`. GitHub Environments aún no creados (requiere admin).
- **CI:** `test.yml` en PR y push a `main`/`staging` con filtros de path: back = pytest unit + auditorías (`audit_interface_compatibility`, `audit_classifier_prompts`, `audit_doc_rot`) + ruff sobre cambiados; front = eslint `--max-warnings 0` sobre cambiados, tests informativos (baseline en rojo), `pnpm build`.
- **sync-upstreams.yml:** cron L–V 11:00 UTC reporta deriva; con `apply=true` copia `ai-agent-api-python@production` → `back/`, `ia-panel-@production` → `front/panel/`, `ai-manage@main` → `front/manage/` y abre PR `chore/sync-upstreams` (nunca commitea a main ni despliega).
- **Cutover pendiente:** el README dice que el cutover de deploys aún no se hizo; el commit que archiva los repos legacy está solo en `chore/retirar-los-repos-legacy` (sin merge). Mientras tanto, producción del panel sale de `ia-panel-@production` (inferido) y del backend de `ai-agent-api-python` (inferido).
- **Ramas/PR:** `main` (prod), `staging`; `feat/*`, `fix/*`, `chore/*`; Conventional Commits con scope. Fast Lane vs `/implement` con OpenSpec.
- **Gotchas:**
  - **Staging comparte BD de producción**: a staging solo ramas sin migraciones.
  - "Modo cascarón": no meter reglas de un tenant/modelo en prompts compartidos ni en `ai_system_instructions`.
  - Tipos Pydantic ↔ TypeScript mantenidos a mano (sin cliente generado).
  - Acceso RO a prod: `.claude/db/tunnel-up.sh` + `query-prod.sh` con `config.env` (credencial en .env, gitignoreado).
  - Docs: `docs/TECHNICAL.md`, `PRODUCT.md`, `WORKFLOW.md`, `CODE-LESSONS.md`, `DEPLOYMENT.md`, `back/CLAUDE.md`, `front/panel/CLAUDE.md`.

### 5.2 ia-panel (Funnelchat20/ia-panel-)

- **Propósito:** repo standalone del panel del cliente para configurar/monitorear agentes IA; mismo código que `super-agents/front/panel/` pero **sin ancestro git común** (el monorepo reescribió historia; portar cambios a mano o vía sync-upstreams). Hoy difieren en ~44 archivos.
- **Stack:** Next 16.1, React 19.2, TS 5, Tailwind 4, TanStack Query 5, Zustand 5, Zod 3, shadcn, next-intl, Jest 29; frontend-library ^1.191.0. pnpm 9+, Node 24.
- **Comandos:** `pnpm install`, `pnpm dev` (3000; `predev` verifica backend), `pnpm build`, `pnpm lint`, `pnpm test`, `pnpm exec tsc --noEmit`. Local: API `localhost:8108/api`, Laravel Auth `localhost:8098`.
- **Deploy:** `deploy.yml` en push a `production` → SSH: `git pull`, `pnpm install --frozen-lockfile`, `pnpm build`, `pm2 reload`. `deploy-staging.yml` igual con `staging`. `test.yml` en PR a `production` (tsc + jest).
- **Ramas:** default `production`, + `staging`; PRs `feat/*`, `fix/*` hacia `production`.
- **Gotchas:** CLAUDE.md dice NextAuth pero README/TECHNICAL confirman auth por cookie (NextAuth eliminado). Duplicados v1/v2 activos (`conversation-steps-config`, `inactivity-followups-config`, `http-actions-config-v2`). Bump a una versión de frontend-library no publicada rompe el install (404) — publicar primero, bump después.

### 5.3 communities-agent

- **Propósito:** agente conversacional + widget embebible para Communities (onboarding, campañas, mensajes programados, analítica, carga CSV/Excel). Inactivo desde 2026-04-21 (inferido); patrones heredados por Nova.
- **Stack:** backend Python ≥3.12 (Docker 3.13), uv, FastAPI, LangChain/LangGraph + Anthropic, sse-starlette, slowapi, pandas. Frontend React 19, Vite 6, Vitest (npm). Widget TS + esbuild.
- **Comandos:** `cd backend && uv sync && uv run uvicorn app.main:app --reload --port 3001` (config/Docker usan 8000), `uv run pytest` (marker `integration` llama al LLM). Front `npm install && npm run dev` (5173), `npm run build`, tests `npx vitest` (inferido). `docker-compose up`.
- **Deploy:** sin workflows (CI guardado localmente sin pushear por falta de scope `workflow`).
- **Dependencias:** Communities API con passthrough del Bearer del usuario (stateless, sin privilegios propios); `openapi-spec.json` = contrato Communities API.
- **Gotchas (AUDIT.md):** cliente httpx por request, CORS `*`, upload sin validar token/tamaño, `postMessage` con `"*"`, token en localStorage, sin rate limit efectivo.

---

## 6. Librerías y plataforma

### 6.1 new-frontend-library (`@funnelchat-dev/frontend-library`)

- **Propósito:** librería React compartida (layout, sidebar, menús, onboarding, chat, audio, errores, PremiumLimit*), npm privado (`access: restricted`).
- **Stack:** JS + PropTypes (sin TS), Vite 6, Storybook 8.6, Tailwind 4 (peer), peers React ^18.2 || ^19. Salida `dist/index.es.js`, `index.umd.js`, `style.css`. Husky pre-commit `format`. CI Node 22.
- **Comandos:** `pnpm install`, `pnpm dev` / `pnpm storybook` (6006), `pnpm build`, `pnpm lint`, `pnpm format`. Sin tests.
- **Release:** rama `chore/release-X.Y.Z` → bump `package.json` → PR a `production` → tag/release (inferido de nombres). Tag `*-alpha` → `pnpm publish --tag alpha`; tag `*-beta` → `--tag beta`; GitHub Release creado → estable (`latest`). Cada publicación manda `repository_dispatch` (`funnelchat-library-{alpha-,beta-,}release`) a communities y conversations. Versión vigente en `origin/production` ~1.203.x (el checkout local suele estar atrasado: hacer pull).
- **Consumidores:** accounts (4 apps), conversations, communities (`link:` local), stats, ia-panel, super-agents/panel, nova/frontend. insights **no** la usa para UI.
- **Gotchas:** exportar solo desde `lib/index.js`; cada componente con `.stories.jsx`; PropTypes obligatorio; UI en español; soportar entornos test/staging/production y roles admin/agente. Tags con prefijos inconsistentes (`V1.203.5` vs `1.203.6`): cuidar orden semver; hubo saltos/correcciones de versión. README nombra un paquete antiguo (doc-rot).

### 6.2 wapi-gateway (SDK Composer `funnelchat20/wapi-gateway`)

- **Propósito:** unifica proveedores WhatsApp (Z-API, Z-API Lite, UAZAPI, Funapi/Whatsmeow Bridge, Meta Cloud) vía Facade `WapiGateway::messages(ProviderEnum::X)` / `::instances(...)`. Sin rutas.
- **Stack:** PHP ^8.2, Laravel ^11|^12, guzzle, spatie/laravel-data, sentry-laravel; dev phpunit + testbench.
- **Comandos:** en host `composer require funnelchat20/wapi-gateway`, `php artisan vendor:publish --tag=wapi-config` (migración `device_logs` solo en user-api: `--tag=wapi-migrations`). Tests `composer test` (`tests/Unit`). Sin linter.
- **Deploy:** sin workflows; versiones v0.x vía Packagist (inferido: tag → Packagist). Base `production`; PRs `feat/*`, `fix/*`, `refactor/*`; ramas con clave Jira (`FP-164`).
- **Consumidores:** accounts, conversations (^0.7.2), communities (^0.11.0), wapi (inferido).
- **Gotchas:** UAZAPI deprecado (ignora `typing`). Meta BSUID (desde 2026-07-29): destino en `recipient` **o** `to`, nunca ambos; `isBsuid()` al menos tan permisivo como `ContactService::isNonPhoneIdentifier()` de conversations; error 131062 → `unsupported_for_bsuid`, no reintentar. `configureProxy` nunca lanza (error en `error`). Meta `sendLink` preview best-effort → usar `sendButtonLink` para tarjeta controlada. Raíz llena de scripts/auditorías sueltos (ruido).

### 6.3 funnelchat-dev-platform (CLI `fcdev`)

- **Propósito:** onboarding y entorno local de los dominios (MySQL + Redis compartidos + contenedor PHP por dominio, Podman/Docker/OrbStack).
- **Instalar:** `gh repo clone Funnelchat20/funnelchat-dev-platform && pipx install -e .`; requiere `gh auth login` y `NPM_TOKEN`. Tests `pytest`. Python ≥3.10; paquete `fc/` (`python -m fc`), comando único `fcdev`.
- **Comandos clave:**
  - Diagnóstico: `help`, `doctor`, `status`.
  - `init [--branch] [--all]`: clona, genera `back/compose.yml` y `back/.env`, levanta infra, composer install, key:generate, migrate (mantener/reset/reset+seed), `npm ci` en frontends.
  - Ciclo: `up|down [dom]`, `logs <dom> [-f]`, `shell <dom>`, `artisan <dom> ...`, `composer <dom> ...`, `test <dom>` (canónico), `update [dom]`, `regen-env`, `add-domain`, `remove-domain`.
  - Credenciales: `login [-e]` (token Sanctum demo), `npm-token`.
  - WhatsApp: `instance create` (instancia Z-API de prueba con webhooks al túnel de wapi), `instance credentials`.
  - Túnel Cloudflare: `tunnel provision <slug>` (admin), `tunnel run` (dev), `tunnel reset-token`.
  - Infra: `infra up|down|status|logs|regen-sql`.
  - Worktrees: `take <dom> <issue> [--front|--front-app]` (rama `fix/issue-<n>`, `ISSUE_CONTEXT.md`, lanza Claude con permisos saltados — en un servidor autónomo, evaluar antes de usar), `worktree new|from-issue|ls|where|exec|rm` (vendor en volumen propio por worktree).
  - Otros: `service up|status` (webhook-service Go), `repo list|clone|pull`, `claude-setup` (plugins: db-tunnel, funnelchat-design, fcdev, cloudwatch-logs, meta-compliance; `.claude/db/`; `.mcp.json`), `index <dom> [--install-hooks]`; en stats se mencionan `fcdev sweep` / `fcdev delegate` (cross-repo).
- **domains.yml:** fuente de verdad de dominios, puertos, BDs y colas (ver §2.2–2.4); repos auxiliares `new-frontend-library`, `nova`; servicio `webhook-service` (Go, 8005, `go run scripts/local-server.go`).
- **Deploy:** `pages.yml` (push a `main` en `docs/manual/**` → GitHub Pages, privado de la org); `manual-version-check.yml` (tag `v*`: el manual debe declarar la versión).
- **Gotchas:** ruta de webhooks en wapi = `received-and-delivery` (`received` sola → 404). `LARAVEL_ENV=local` obligatorio en webhook-service o se rompe wapi → webhook-service → communities. `REDIS_PREFIX` compartido para que los jobs de wapi lleguen. Fix reciente para CRLF en entrypoints en Windows.

### 6.4 docker-stack (legacy, sin git)

- docker-compose del ecosistema antiguo de microservicios (wapi, flow-api, contact-api, message-api, device-api, chat-api, user-api, file-manager, group-api, notification-api, communities-panel/api, old-panel PHP 7, broadcast-api, import-export-api, ai-agent-api, sync-group-api, scheduled-messages-api, conversations + worker). BDs: mysql (db, db2:3307), `pgvector/pgvector:pg17` (5432), redis, mailhog, localstack (s3/sqs/ses). Código montado desde `${ROOT_APP}/<servicio>`. `docker compose up -d [servicio]` (inferido). Ojo: aquí la BD de flows se llama `flow` (fcdev: `flows`). Reemplazado en gran parte por fcdev (inferido); Nova en dev se conecta a su red `docker-stack_default`.

### 6.5 tickets-agent (prototipo)

- **Propósito:** agente de soporte RAG sobre tickets resueltos con escalamiento a humano; API OpenAI-compatible.
- **Stack:** Python ≥3.11 (docs con 3.13), anthropic, FastAPI, httpx, numpy, pydantic 2; índice SQLite (`data/tickets.db`), coseno + BM25 fusionados por RRF.
- **Comandos:** `uv venv .venv --python 3.13`, `uv pip install --python .venv -e ".[dev]"`, `cp .env.example .env`; CLI `tickets-agent ingest <path> [--reset] [--distill] [--agent-names]`, `search`, `ask`, `eval samples/banco-de-pruebas.jsonl`; `tickets-agent serve` (127.0.0.1:8781); tests `python -m pytest -q` (60, sin red).
- **Endpoints:** `POST /v1/chat/completions` (SSE), `/v1/search`, `/v1/ingest` con Bearer (credencial en .env).
- **Deploy:** VPS por túnel SSH, sin CI.
- **Gotchas:** corpus actual inventado → **no debe hablar con clientes**. El consumidor debe escuchar `x_tickets_agent.handoff` o el cliente espera a un humano que nunca llega. `RETRIEVAL_MIN_SCORE=0.65` depende del modelo de embeddings; cambiar embeddings exige `ingest --reset`.

---

## 7. Checklists rápidos para Hermes

**Antes de tocar un repo**

- `git fetch && git checkout <rama base> && git pull` (base: `main` en Laravel/nova/super-agents; `production` en ia-panel, new-frontend-library, wapi-gateway, whalinks-api).
- Leer `CLAUDE.md` del repo (y `back/CLAUDE.md`, `front/*/CLAUDE.md` si existen) y `docs/TECHNICAL.md`.
- Identificar si el cambio cruza dominios (BD ajena, cola SQS, contrato API, enum compartido) → revisión humana.

**Antes de abrir PR**

- Tests del dominio (`fcdev test <dom>`, `uv run pytest -m unit`, `pnpm test`/`npx vitest run`) + lint (`pint --dirty`, `ruff`, `pnpm lint`).
- Frontend: `pnpm build` (tsc) pasa; dependencias de frontend-library publicadas en npm.
- PR con template, `Closes #n` o `N/A — sin-impacto-usuario` + label.
- Documentar orden de despliegue si depende de otro servicio.

**Despliegue**

- Laravel: `gh workflow run deploy.yml --ref <rama> -f project=<x> -f environment=staging` → verificar health → production solo con aprobación humana.
- Nova: merge a `main` = deploy automático; verificar `GET /version` y smoke test inmediatamente.
- super-agents: workflow manual; nunca migraciones a staging.
- Tras cambiar config en Vapor: verificar que la app la ve (config cache).

**Diagnóstico**

- Logs: CloudWatch (workflows `logs.yml` en nova; plugin `cloudwatch-logs`). Errores: Sentry. BD: `db-tunnel` read-only.
- 404 en endpoint protegido por clave interna en conversations = clave no cargada (config cache / archivo cifrado), no ruta inexistente.
- Install falla con 404 de `@funnelchat-dev/frontend-library@X` = versión no publicada.
