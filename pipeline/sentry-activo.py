#!/usr/bin/env python3
"""Revisión activa de Sentry (18-nov, Juan: «otra cosa que hay que dejar en los VPS es que tomen los errores de Sentry; eso
llega al correo, por ejemplo, o mirarlos con el token, pero que sea algo activo la revisión de esos errores; si ves este
informe no se han tomado estos casos y pueden ser importantes»; el informe es Revision_Sentry_18nov.pdf, con los datos en
_archivo/sentry-18nov/ del PC del operador).

Hasta hoy los errores de Sentry de accounts, conversations y communities iban al PO como specs (investigador.py y el
Centinela, por lanzar_sentry), un camino muerto desde el corte al monorepo: esas apps no las toma el kanban. Este vigilante
(timer fischer-sentry-activo, cada 30 min) los convierte en trabajo:

1. Lee Sentry (solo lectura, sentry_ro; org funnelchat-st, entorno production): los issues nuevos en 24 h (la fecha real es
   lifetime.firstSeen: con statsPeriod, firstSeen viene recortado al período), los que escalan, las regresiones, los de más
   usuarios de la org y, proyecto por proyecto, los de más eventos en 24 h. Solo errores (no performance ni replays).
2. Ruido (lista configurable en state/sentry-activo-ruido.json; si no está, RUIDO_DEFECTO, que sale del informe): Network
   Error y «Request failed with status code N» de los fronts, 429, chunks borrados en el deploy, la consola del navegador,
   los logs del proveedor de wapi-gateway, las integraciones de LLM de super-agents, las excepciones 4xx de negocio, tinker y
   la lista de ruido conocido del Centinela. NUNCA_RUIDO y la semilla no son ruido nunca.
3. Umbral: >= MIN_EVENTOS_24H eventos o >= MIN_USUARIOS_24H usuarios en 24 h, o una regresión, o una palabra de dinero o de
   entrega (CLAVE_RE: payment, invoice, wallet, webhook, Hotmart, Stripe, MessageReceived…).
4. Deduplica: el short id o el link del issue de Sentry en un issue o un PR del monorepo (los nuestros, con origen:sentry, y
   la búsqueda de GitHub), en ~/encargos/*/ENCARGO.md, en el registro de encargos-auto y en el propio, y en el Investigador o
   el Centinela cuando su camino sigue vivo (una spec no descartada de una app que el kanban toma). Un issue cerrado antes del
   último evento no cuenta como arreglado: el error volvió y se nombra en el issue nuevo.
5. Clasifica: la semilla trae el tipo del informe; si el Investigador ya lo investigó (confianza alta o media), su reporte;
   si no, una heurística segura (tabla o columna que falta: migración; cola o bucket que no existe: configuración; base o
   Redis caídos: infraestructura) y, para el resto, una llamada corta a Claude (solo lectura sobre ~/repos/ro/Funnelchat).
   Tipos: codigo | config | infra | migracion | datos | ruido.
6. Destino:
   - codigo de accounts, conversations, communities, stats, webhook-service o frontend-library: UN issue del monorepo
     (app:<app>, tipo:bug, origen:sentry; sin datos de clientes) y un encargo con prioridad (encargo.py nuevo --prioridad
     --para wa:<Juan> --clave sentry:<shortid>) que confirma la causa con los eventos de Sentry y los logs de CloudWatch,
     arregla con pruebas, pasa por un revisor independiente y deja el PR con «Closes #n». La entrega le llega a Juan.
   - codigo de nova, super-agents o wha-link (las toma el kanban): solo el issue.
   - codigo de wapi-go, wapi-gateway o platform-gate (solo con Juan) o de fuera del monorepo; config, infra, migracion y
     datos: al resumen para Juan, UN WhatsApp por día desde las RESUMEN_HORA_UTC (13 UTC), solo con lo importante, por la
     cola de la bandeja (dm_bandeja.dm_juan, con clave: nunca dos el mismo día) o, con la bandeja apagada, encargo.avisar_juan.
   - ruido: queda anotado y no se hace nada.
7. Topes: SENTRY_A_LA_VEZ encargos corriendo, SENTRY_MAX_DIA encargos e ISSUES_MAX_DIA issues por día, CLASIFICA_POR_PASADA
   y CLASIFICA_MAX_DIA llamadas a Claude. Lo que no entra queda pendiente (issue o encargo) para la próxima pasada, en orden.
8. Semilla: la sección 3 del informe (SEMILLA) va primero, en ese orden y con las mismas reglas.

9. Sentry en cero (23-nov, Juan: «eso del umbral no debería ser así: apenas llegue un error resolverlo para que ni
   siquiera lleguen issues de Sentry»):
   - Sin umbral: basta un evento en 24 h (MIN_EVENTOS_24H = 1). Lo del mismo error (huella) va junto. Topes: 15 encargos
     por día y 4 a la vez (lo eligió Juan), 20 issues y 60 clasificaciones.
   - revisar_cerrados: cuando el issue se cierra y el arreglo llega a producción (el merge del PR que lo cerró está en
     un tag deploy-production-<app>-* del lado que tocó; si se cerró sin PR, desde el cierre), se mira Sentry. Si el
     error sigue más de MARGEN_DEPLOY_S después, se reabre el issue y vuelve a encargo con la nota (hasta RELANZA_MAX
     veces; después pasa al resumen de Juan). Si pasa GRACIA_DEPLOY_S sin eventos, Jerry lo resuelve en Sentry: si
     vuelve, Sentry lo marca como regresión y se toma otra vez, aunque haya un encargo viejo que lo nombre.
   - barrer: una vez por día resuelve en Sentry lo de producción que lleva BARRIDO_S sin eventos.
   - Lo de Juan que sigue fallando SEGUIR_JUAN_S después del aviso vuelve al resumen como «sigue».
   - Resolver necesita el token de escritura (~/.hermes/secretos/SENTRY_JERRY_ESCRITURA, integración interna con
     Issue & Event: Read & Write). Sin él, lo anota y lo dice en el log. Nunca archiva ni borra; solo resuelve.

10. 26-nov (Juan: «sí, aplica a, b, c y d»), lo que mostró la revisión del 26-nov:
   a. Relanzar: cada relanzamiento lleva su clave (clave_encargo: «…:r<n>»). Con la del encargo viejo, encargo.py devolvía
      ese encargo ya terminado y nadie trabajaba el error (8 relanzamientos del 24 y 25-nov). Si encargo.py devuelve un
      encargo que ya existía, no cuenta como lanzado: va al resumen de Juan.
   b. cerrar_sin_pr: el encargo que termina sin un PR abierto que cierre el issue (no era código, ya estaba arreglado, la
      caída del 23-nov…) cierra el issue con su conclusión, y sigue revisar_cerrados. Antes el issue quedaba abierto y el
      error nunca se resolvía (~27 el 26-nov). Sin PR, se resuelve cuando lleva GRACIA_DEPLOY_S sin eventos (no hace
      falta esperar otras 24 h desde el cierre). También repara los relanzamientos que no salieron.
   c. Ráfagas (agrupar_rafagas): RAFAGA_MIN o más issues nuevos de la misma app que nacen a menos de RAFAGA_VENTANA_S uno
      de otro van en un solo item, un issue y un encargo que busca la causa común. La caída del 23-nov (deploy sin
      APP_KEY) fueron 28 issues en 33 minutos y ~17 encargos que diagnosticaron lo mismo. Lo que sigue después del
      cierre sale aparte (separar_de_rafaga).
   d. juan_baja: lo de importancia baja «para Juan» no salía en el resumen ni se trabajaba (45 el 26-nov). Sin eventos en
      BAJA_QUIETO_S, se resuelve en Sentry; si sigue, va a issue y encargo con el cupo que sobra (cola vacía y topes con
      lugar), salvo la red o los timeouts del navegador (RED_RE), que se apagan en los fronts. Lo que agotó los
      relanzamientos sale en el resumen aunque sea de importancia baja.

Registro idempotente en state/sentry-activo.json. Interruptores: state/sentry-activo-off (todo), state/stop-all (todo),
state/encargos-off (no lanza encargos: quedan pendientes) y state/sentry-resolver-off (no escribe en Sentry).

Uso: sentry-activo.py                 una pasada (el timer)
     sentry-activo.py --seco          qué haría hoy, sin escribir nada (ni issues, ni encargos, ni mensajes, ni el registro)
                                      y sin Claude (los que necesitan clasificarse quedan como «clasificaría con Claude»)
     sentry-activo.py --seco --clasificar   igual, pero clasifica con Claude (gasta cupo)
     sentry-activo.py --probar <SHORTID>    lo arma para un issue de Sentry y lo imprime (clasifica con Claude), sin escribir
     sentry-activo.py estado          resumen del registro
"""
import fcntl
import importlib.util
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

HOME = Path.home()
STATE = HOME / "pipeline" / "state"
SCRIPTS = HOME / ".hermes" / "scripts"
REG_F = STATE / "sentry-activo.json"
OFF_F = STATE / "sentry-activo-off"
RUIDO_F = STATE / "sentry-activo-ruido.json"
ENC_DIR = STATE / "sentry-activo-encargos"
ENCARGOS = HOME / "encargos"
RUIDO_CENTINELA_F = HOME / ".hermes" / "state" / "sentry_ruido_conocido.json"
RO = HOME / "repos" / "ro" / "Funnelchat"
ENV = {**os.environ, "HOME": str(HOME), "PATH": f"{HOME}/.local/bin:/usr/local/bin:/usr/bin:/bin",
       "XDG_RUNTIME_DIR": f"/run/user/{os.getuid()}"}
MONO = "Funnelchat20/Funnelchat"
PIPE = HOME / "pipeline"
CLON = HOME / "repos" / "Funnelchat"
ORG = "funnelchat-st"
ENTORNO = "production"
VERSION = 1

# ---- umbrales y topes
MIN_EVENTOS_24H = 1            # 23-nov: sin umbral, un evento alcanza (antes 10); ver el punto 9 del docstring
MIN_USUARIOS_24H = 3
MIN_EVENTOS_CLAVE = 1          # con una palabra de dinero o de entrega alcanza con un evento
INACTIVO_S = 14 * 86400        # sin eventos en 14 días (o resuelto en Sentry): no se trabaja
SENTRY_A_LA_VEZ = 4            # 23-nov: Juan eligió 15 por día y 4 a la vez (antes 6 y 2)
SENTRY_MAX_DIA = 15
ISSUES_MAX_DIA = 20            # 23-nov: antes 10
CLASIFICA_POR_PASADA = 6       # 23-nov: antes 3
CLASIFICA_MAX_DIA = 60         # 23-nov: antes 30
EVALUA_POR_PASADA = 15         # candidatos nuevos que se verifican (GitHub, encargos…) por pasada
REVISAR_S = 7 * 86400          # un duplicado o un inactivo se vuelve a mirar si sigue apareciendo después de esto
GRACIA_DEPLOY_S = 86400        # 23-nov: 24 h en producción sin eventos: arreglado (se resuelve en Sentry)
MARGEN_DEPLOY_S = 3600         # 23-nov: eventos hasta 1 h después de ver el arreglo en producción no cuentan (colas, cachés)
RECLASIFICA_ESCALANDO_S = 86400   # 23-nov: un item que ya se clasificó escalando no se reclasifica por eso antes de 24 h
RELANZA_MAX = 2                # 23-nov: veces que un error que sigue tras el arreglo vuelve a encargo; después, a Juan
SEGUIR_JUAN_S = 2 * 86400      # 23-nov: lo de Juan que sigue fallando 48 h después del aviso vuelve al resumen
BARRIDO_S = 14 * 86400         # 23-nov: lo de producción sin eventos en 14 días se resuelve en Sentry (una vez por día)
TOKEN_ESCRITURA_F = HOME / ".hermes" / "secretos" / "SENTRY_JERRY_ESCRITURA"
# 26-nov (Juan: «aplica a, b, c y d»), ver el punto 10 del docstring
CIERRA_POR_PASADA = 20         # issues de encargos terminados sin PR que se cierran por pasada
RAFAGA_VENTANA_S = 1800        # issues nuevos de una app que nacen a menos de 30 min uno de otro…
RAFAGA_MIN = 3                 # …desde 3 son una ráfaga: un issue y un encargo
RAFAGA_SPAN_S = 7200           # una ráfaga no se estira más de 2 h
RAFAGA_EDAD_S = 2 * 86400      # solo issues nacidos en las últimas 48 h; una ráfaga suma miembros durante 48 h
ACTIVOS_RAFAGA = ("pendiente_issue", "issue", "issue_encargo_pendiente", "encargo", "issue_cerrado", "juan")
BAJA_QUIETO_S = 7 * 86400      # lo de importancia baja para Juan sin eventos en 7 días se resuelve en Sentry
BAJA_REVISA_S = 12 * 3600      # cada uno se mira en Sentry cada 12 h como mucho
BAJA_POR_PASADA = 10
RED_RE = re.compile(r"(?i)Network ?Error|timeout of \d+\s*ms exceeded|Failed to fetch|Load failed|"
                    r"NetworkError when attempting|ECONNABORTED")
# 23-nov: títulos que no dicen qué falló (el mismo texto para cualquier llamada): no se juntan por huella. Antes,
# CONVERSATIONS-KD (otro 500, 20 alertas el 23-nov) quedó escondido dentro de CONVERSATIONS-CA, y CHAT-A dentro de CHAT-9M.
GENERICO_RE = re.compile(r"(?i)^\s*(AxiosError|ApiError|TypeError|Error)\s*:\s*(ApiError\s+server\s+\d+|Request failed with "
                         r"status code \d+|Network ?Error|timeout of \d+\s*ms exceeded|Failed to fetch|Load failed|"
                         r"NetworkError when attempting to fetch resource)")
SENTRY_API = "https://us.sentry.io/api/0"   # la región de la org (la misma de sentry_ro)
RESUMEN_HORA_UTC = 13
RESUMEN_MAX = 10               # renglones del resumen de Juan
RUIDO_GUARDA_S = 14 * 86400
MODELO_CLASIFICA = "sonnet"
CLAVE_RE = re.compile(r"(?i)payment|\bpagos?\b|invoice|factura|wallet|billetera|webhook|hotmart|stripe|MessageReceived|"
                      r"\bcobro|checkout|charge\b")
TIPOS = ("codigo", "config", "infra", "migracion", "datos", "ruido")
IMPORTANCIAS = ("alta", "media", "baja")
APPS = ("accounts", "conversations", "communities", "stats", "super-agents", "nova", "whalinks", "webhook-service",
        "wapi-go", "frontend-library", "wapi-gateway", "platform-gate")
# proyecto de Sentry -> app del monorepo (apps/<app>); «fuera»: no está en el monorepo (funnelchat-mobile)
PROYECTO_APP = {
    "accounts": "accounts", "accounts-api": "accounts", "dashboard": "accounts", "login": "accounts", "backoffice": "accounts",
    "conversations": "conversations", "conversations-api": "conversations", "chat": "conversations",
    "communities": "communities", "communities-api": "communities", "cli-communities-api": "communities",
    "ai-agent-api": "super-agents", "ai-agent-frontend": "super-agents", "wha-link": "whalinks",
    "mobile-app": "fuera", "react-native": "fuera", "funnelchat-app": "fuera",
}
FRONTS = {"accounts", "dashboard", "login", "backoffice", "conversations", "chat", "communities", "ai-agent-frontend",
          "wha-link", "mobile-app", "react-native", "funnelchat-app"}
_V = "/aws/lambda/vapor-"
LOGS = {   # proyecto de Sentry -> grupos de CloudWatch de producción (como investigador.py)
    "conversations-api": tuple(f"{_V}conversations-api-production{s}" for s in ("", "-queue", "-cli")),
    "accounts-api": tuple(f"{_V}accounts-api-production{s}" for s in ("", "-queue", "-cli")),
    "communities-api": tuple(f"{_V}communities-api-production{s}" for s in ("", "-queue", "-cli")),
    "cli-communities-api": ("/ec2/communities-api-production/laravel-log",),
    "ai-agent-api": ("/ecs/ai-agent-api-python", "/ecs/ai-agent-api-python-worker", f"{_V}ai-agent-api-production"),
}
# respaldo si no se puede importar apps_mono (el mismo contrato)
SOPORTADAS_RESPALDO = {"nova", "super-agents", "wha-link"}
NUNCA_RESPALDO = {"wapi-go", "wapi-gateway", "platform-gate"}
# del Centinela (22-oct): nunca son ruido
NUNCA_RUIDO = {"CLI-COMMUNITIES-API-58", "CLI-COMMUNITIES-API-3Q", "ACCOUNTS-API-C", "CONVERSATIONS-15", "CONVERSATIONS-API-A4",
               "CHAT-1", "CHAT-A", "COMMUNITIES-API-17", "COMMUNITIES-API-1A", "COMMUNITIES-API-1F", "COMMUNITIES-F6",
               "COMMUNITIES-P9", "AI-AGENT-API-JY", "AI-AGENT-API-ED", "AI-AGENT-API-EE", "AI-AGENT-API-HB"}

# ---- ruido (Revision_Sentry_18nov, sección 1). Cada regla: nombre y regex sobre titulo / culprit / logger / proyecto / nivel
RUIDO_DEFECTO = [
    {"nombre": "red del cliente", "proyecto": "front", "titulo": r"(?i)^(AxiosError: )?Network Error\b|^Network error\b|"
     r"^TypeError: (Failed to fetch|Load failed|NetworkError when attempting to fetch resource)"},
    # 23-nov (Juan: «apenas llegue un error resolverlo»): solo 401 (sesión vencida), 409 (conflicto de negocio) y 429
    # (límite). Un 404 o un 405 es el front llamando mal a un endpoint (CONVERSATIONS-HW/HX/JN/JR/JS eran 405), y 400, 403 y
    # 422 pueden ser bugs: se trabajan, y el encargo decide si arregla o si deja de reportarlo en el origen.
    {"nombre": "HTTP del front", "proyecto": "front", "titulo": r"(?i)Request failed with status code (401|409|429)\b"},
    {"nombre": "429", "titulo": r"(?i)status code 429|\b429\b.*Too Many|Too Many (Requests|Attempts)"},
    {"nombre": "chunks del deploy", "titulo": r"(?i)Importing a module script failed|Failed to fetch dynamically imported module|"
     r"error loading dynamically imported module|Unable to preload CSS|ChunkLoadError|Loading chunk \S+ failed|stale-chunk-reload"},
    {"nombre": "consola del navegador", "proyecto": "front", "logger": r"^console$",
     "titulo": r"^(?!(TypeError|ReferenceError|RangeError)\b)"},
    {"nombre": "navegador", "titulo": r"(?i)ResizeObserver loop|Non-Error promise rejection captured|^Script error\.?$"},
    {"nombre": "proveedor de wapi-gateway", "titulo": r"(?i)wapi-gateway\.(funapi|zapi|uazapi|meta)\.|whatsapp client not connected|"
     r"operation rejected|partially applied"},
    {"nombre": "proveedor de wapi-gateway", "culprit": r"(?i)wapi-gateway\.(funapi|zapi|uazapi|meta)\."},
    {"nombre": "integraciones de LLM", "proyecto": r"^ai-agent-api$", "titulo": r"(?i)RateLimitError|APITimeoutError|"
     r"APIConnectionError|InternalServerError: Error code: 5|OverloadedError|insufficient_quota|no credits remaining|litellm\.|"
     r"GeminiException|AnthropicException|OpenAIException|ServiceUnavailableError"},
    {"nombre": "integraciones de LLM", "proyecto": r"^ai-agent-api$", "logger": r"^(openai|anthropic|google\.genai|litellm)"},
    {"nombre": "4xx de negocio", "titulo": r"PhoneCodeUpstreamException|TwoFactor\w*Exception|Workspace\w*Exception|"
     r"\w*NotEligible\w*Exception|\w*ProvisioningBlocked\w*|\w*RateLimited\w*Exception|AuthorizationException|"
     r"AuthenticationException|ValidationException|NotFoundHttpException|ModelNotFoundException|ThrottleRequestsException|"
     r"AccessDeniedHttpException|MethodNotAllowedHttpException|TokenMismatchException"},
    {"nombre": "tinker o artisan a mano", "titulo": r"Psy\\+Exception|Symfony\\+Component\\+Console\\+Exception"},
    {"nombre": "IndexedDB del navegador", "proyecto": "front", "titulo": r"(?i)IndexedDB|Indexed Database|DatabaseClosedError|"
     r"backing store|Transaction aborted|in-progress transaction"},
    {"nombre": "sin sourcemaps (título minificado)", "proyecto": "front", "titulo": r"^([\w$]{1,4}|withScope)$"},
    {"nombre": "doble log del proveedor", "titulo": r"^action-processor\.action\.failed$"},
]

# ---- heurísticas seguras (sin LLM): solo patrones que no dejan duda
HEURISTICAS = [
    ("migracion", re.compile(r"SQLSTATE\[42S02\]|Base table or view not found|SQLSTATE\[42S22\]|Unknown column|"
                             r"UndefinedTable|UndefinedColumn"), "falta una tabla o una columna en producción"),
    ("config", re.compile(r"(?i)NonExistentQueue|specified queue does not exist|NoSuchBucket|InvalidAccessKeyId|"
                          r"SignatureDoesNotMatch|EXPORTS_AWS_BUCKET"), "una cola, un bucket o una credencial que no existe"),
    ("infra", re.compile(r"SQLSTATE\[08S01\]|SQLSTATE\[HY000\] \[2002\]|Too many connections|server has gone away|"
                         r"daily quota exceeded"), "base de datos o cuota de un servicio"),
]

# ---- semilla: la sección 3 del informe, en su orden (Revision_Sentry_18nov.pdf y _archivo/sentry-18nov/informe-*.md)
SEMILLA = [
    {"shorts": ["ACCOUNTS-API-5"], "app": "accounts", "tipo": "codigo", "importancia": "alta",
     "resumen": "El chequeo del saldo de IA (ai-quota:verify) falla todos los días desde el 20-oct",
     "archivo": "apps/accounts/back/app/Modules/User/Console/Commands/AiQuota/AiQuotaVerifyCommand.php",
     "nota": "El chequeo del saldo de IA falla todos los días desde el 20-oct y el detalle queda en un Log::alert que no "
             "llega a Sentry (AiQuotaVerifyCommand.php:73,90 registra los desajustes lote/ledger; :113 sale con FAILURE).",
     "arreglo": "Mandar los conteos a Sentry (sin datos de clientes) e investigar por qué no cuadra el saldo.",
     "cubierto": "se cruza con el trabajo de cuota de IA en curso (issues #453, #456 y #472; PRs abiertos #583 y #268): "
                 "decide Juan si va aparte"},
    {"shorts": ["ACCOUNTS-API-1V"], "app": "accounts", "tipo": "codigo", "importancia": "alta",
     "resumen": "Una factura pagada no encuentra su plan (Plan con SoftDeletes)",
     "archivo": "apps/accounts/back/app/Modules/Payment/Actions/Stripe/ResolveOrCreatePlanFromStripeAction.php",
     "nota": "Una factura pagada no encuentra su plan: Plan usa SoftDeletes y firstOrCreate y el refetch no ven el plan "
             "borrado, así que el job relanza y la factura queda sin plan (1062 en plans_stripe_price_id_unique).",
     "arreglo": "withTrashed() en ResolveOrCreatePlanFromStripeAction.php:534,564.",
     "cubierto": "ya está en la épica #453 (tarea T1: withTrashed en ResolveOrCreatePlanFromStripeAction)"},
    {"shorts": ["ACCOUNTS-API-3"], "app": "accounts", "tipo": "codigo", "importancia": "media",
     "resumen": "Un customer de Stripe que ya no existe se reporta en cada visita a billing",
     "archivo": "",
     "nota": "Un cus_ que ya no existe en Stripe: 1.278 eventos de un solo cliente (también ACCOUNTS-API-Q).",
     "arreglo": "Tratar resource_missing como «sin customer» en el código; corregir esa cuenta es un dato de producción "
                "(lo decide Juan: no escribir en producción).",
     "cubierto": "arreglado en main por 52994992a9 (Horacio, 14-nov: BillingPaymentMethodService lee el customer inexistente "
                 "como sin tarjeta); sin eventos desde el 14-nov: resolverlo en Sentry"},
    {"shorts": ["ACCOUNTS-API-E"], "app": "accounts", "tipo": "codigo", "importancia": "alta",
     "resumen": "Se cae la sesión del microservicio de Hotmart y el job lo reporta en cada uno de sus 20 intentos",
     "archivo": "apps/accounts/back/app/Modules/Payment/Jobs/Hotmart/ExecuteHotmartPlanSwitchJob.php",
     "nota": "Se cae la sesión del microservicio de Hotmart (503 «upstream session expired»); ExecuteHotmartPlanSwitchJob "
             "($tries=20) lo reporta en cada intento (2.368 eventos).",
     "arreglo": "Reportar una sola vez (en failed()) y alertar «sesión Hotmart caída»."},
    {"shorts": ["CONVERSATIONS-API-CM"], "app": "conversations", "tipo": "codigo", "importancia": "alta",
     "resumen": "LockTimeout en el tercer intento de MessageReceivedJob: mensajes entrantes perdidos",
     "archivo": "apps/conversations/back/app/Modules/Contact/Jobs/MessageReceivedJob.php",
     "nota": "LockTimeout en el tercer intento de MessageReceivedJob (Contact/Jobs/MessageReceivedJob.php:1325): cada evento "
             "es un mensaje entrante perdido (318; 244 el 11-nov).",
     "arreglo": "Revisar el lock (contención por teléfono) y el reintento."},
    {"shorts": ["CONVERSATIONS-API-DT"], "app": "conversations", "tipo": "codigo", "importancia": "media",
     "resumen": "TemplateSynchronizer llama a listTemplates con el token del dispositivo en null",
     "archivo": "apps/conversations/back/app/Modules/Message/Services/TemplateSynchronizer.php",
     "nota": "TemplateSynchronizer.php:39 no revisa si $device->token es null (159 eventos, sigue).",
     "arreglo": "Validar el token, como el guard de MessageService.php:1262."},
    {"shorts": ["CONVERSATIONS-API-9R", "CONVERSATIONS-API-ES"], "app": "conversations", "tipo": "codigo",
     "importancia": "media",
     "resumen": "Un id de Meta (CO.xxx) se guarda en la columna numérica phone y array_flip con ids no numéricos",
     "archivo": "",
     "nota": "-9R: UpdateContactJob -> ContactService::update guarda un BSUID o usuario de Meta (CO.xxx) en la columna "
             "numérica phone (contactos sin número). -ES: array_flip con ids de etiqueta no escalares en "
             "BroadcastResource.php:34-36 (2.002 eventos de un cliente por API).",
     "arreglo": "Arreglar de raíz los dos (no esconder el error)."},
    {"shorts": ["CONVERSATIONS-D2", "CONVERSATIONS-D3", "CONVERSATIONS-D4", "CONVERSATIONS-D5", "CONVERSATIONS-CH",
                "CONVERSATIONS-D7"], "app": "conversations", "tipo": "codigo", "importancia": "media",
     "resumen": "Rutas de conversations que pasan el corte de 30 s de Vapor («Network Error» de 30.080 ms)",
     "archivo": "apps/conversations/front/conversations/src/core/axios/api.ts",
     "nota": "Los «Network Error» duran 30.080 ms: es el corte de 30 s de Vapor. Rutas lentas: /broadcasts/contacts-count, "
             "/broadcasts/risk-preflight, /mac/broadcast-availability, /stats/contact-count-by-country, /sales/funnel.",
     "arreglo": "Optimizar esas 5 rutas en el back; titular el error del front «API timeout <método> <ruta>»."},
    {"shorts": ["CHAT-J"], "app": "conversations", "tipo": "codigo", "importancia": "media",
     "resumen": "Con la base local (Dexie) cerrada, el chat queda sin tiempo real",
     "archivo": "apps/conversations/front/chat/src/hooks/useChatPusher.ts",
     "nota": "Con Dexie cerrada, cada evento de Pusher hace un console.error (useChatPusher.ts:2164 y siguientes): ese chat "
             "queda sin tiempo real.",
     "arreglo": "Reabrir Dexie y reportar una vez por sesión."},
    {"shorts": ["COMMUNITIES-API-1T"], "app": "communities", "tipo": "codigo", "importancia": "media",
     "resumen": "POST /broadcasting/auth sin sesión responde 500 por Route [login] en vez de 401",
     "archivo": "apps/communities/back/bootstrap/app.php",
     "nota": "POST /broadcasting/auth sin sesión -> redirectGuestsTo -> route('login') -> 500 (bootstrap/app.php:143), "
             "1.344 eventos.",
     "arreglo": "Responder 401 en broadcasting/* (devolver null también para esas rutas)."},
    {"shorts": ["COMMUNITIES-API-1Z", "COMMUNITIES-API-2D"], "app": "communities", "tipo": "codigo", "importancia": "media",
     "resumen": "El orden de la lista de programados no se valida (500) y un contador de lectura baja de cero",
     "archivo": "apps/communities/back/app/Modules/Shared/Services/GroupReadBucketWriter.php",
     "nota": "-1Z: useScheduledMessages.ts:766 toma orderByMethod de la URL sin validar y el back solo valida 'string' "
             "(ScheduledMessageController.php:127): 500 en vez de 422. -2D: underflow de BIGINT UNSIGNED en "
             "group_read_daily.denominator_sum (GroupReadBucketWriter.php:55/94/130).",
     "arreglo": "Validar en front y back (Rule::in); tope en cero en GroupReadBucketWriter."},
    {"shorts": ["CLI-COMMUNITIES-API-45", "CLI-COMMUNITIES-API-6"], "app": "communities", "tipo": "codigo",
     "importancia": "media",
     "resumen": "Se llama al proveedor con la lista de teléfonos vacía y CampaignImportJob se entrega dos veces",
     "archivo": "apps/communities/back/app/Modules/SyncGroup/Services/ActionGroupProcessor.php",
     "nota": "-45: ActionGroupProcessor.php:3101 manda $parameters['phones'] ?? [] vacío («phones are required»). -6: "
             "retry_after de Redis en 90 s (config/queue.php:79) con jobs de hasta 300 s: CampaignImportJob se entrega dos "
             "veces (1.579 eventos).",
     "arreglo": "Revisar los teléfonos antes de llamar al proveedor; retry_after mayor que el timeout del job (> 300). Si "
                "REDIS_QUEUE_RETRY_AFTER está en el .env de Forge, eso es configuración: explicarlo en la entrega."},
    {"shorts": ["COMMUNITIES-API-17", "COMMUNITIES-API-1F", "COMMUNITIES-API-1A"], "app": "communities", "tipo": "config",
     "importancia": "alta",
     "resumen": "participant-exports:prune falla todos los días (falta EXPORTS_AWS_BUCKET en Vapor) y el reporte diario de "
                "campañas va a una cola SQS que no existe",
     "archivo": "",
     "nota": "-17/-1F: falta EXPORTS_AWS_BUCKET en Vapor (PruneParticipantExportsCommand.php:68). -1A: "
             "SendDailyCampaignReportCommand.php:152 envía a una cola SQS que no existe (todos los días a las 09:00).",
     "arreglo": "Configurar Vapor (la variable y la cola)."},
    {"shorts": ["CONVERSATIONS-API-DG", "CONVERSATIONS-API-FB", "COMMUNITIES-API-1S", "COMMUNITIES-API-1V"],
     "app": "conversations", "tipo": "migracion", "importancia": "alta",
     "resumen": "Tablas y columnas que no existen en producción: migraciones pendientes en conversations y communities",
     "archivo": "",
     "nota": "Ya conocido; sigue pendiente el OK de Juan. También CONVERSATIONS-API-DV, -F9 y -DW, y COMMUNITIES-API-1C, -29, "
             "-2A, -2Q y CLI-COMMUNITIES-API-66 (flow:prune-webhook-calls falla todos los días).",
     "arreglo": "Correr las migraciones pendientes en producción o sacar los crons que las usan (decide Juan)."},
]

ETIQUETA_TIPO = {"config": "configuración", "infra": "infraestructura o proveedor", "migracion": "migración pendiente",
                 "datos": "dato de producción", "codigo": "código"}

PLANTILLA_ENCARGO = """Issue: {url} — «{titulo}» (etiquetas: {etiquetas}).
ANTES DE NADA: busca issues y PRs abiertos del monorepo (y lo mergeado en main desde el último evento) que toquen el mismo
archivo o símbolo. Si ya está cubierto o arreglado, no lo rehagas: comenta el issue con lo que encontraste y entrégalo así.
Error de producción que Sentry registra y nadie estaba trabajando. Lo encontró la revisión activa de Sentry de Jerry 2.0
(sentry-activo; 18-nov, Juan: que los errores de Sentry se tomen y se trabajen).
Sentry: {sentry}. {conteos}
{nota}{previo}
Tu trabajo: confirmar la causa con evidencia de producción y dejar el arreglo en un PR listo para que Juan lo mergee y lo
despliegue. Es de prioridad: es un error que hoy afecta a clientes.

1. Lee el issue completo (gh issue view {n} -R {mono} --comments).
2. Confirma la causa ANTES de cambiar código, con evidencia (todo en solo lectura):
   - Sentry: varios eventos del issue, no solo el último (¿siempre el mismo camino?, ¿desde qué fecha o release?, ¿qué
     tienen en común?). En python3, con sys.path.insert(0, "{scripts}") e import sentry_ro:
     sentry_ro.get("/organizations/{org}/issues/<id>/events/", full="true") y sentry_ro.ultimo_evento("<id>") (este ya
     quita los datos personales). Ids de los issues de Sentry: {gids}.
   - CloudWatch: el AWS CLI de hermes (aws logs filter-log-events / start-query, perfil por defecto: el usuario IAM jerry,
     solo lectura; ~/.hermes/secretos/LEEME.md) o aws_ro.consulta() de {scripts}, en {logs}, alrededor de los últimos
     eventos: qué entró, qué hizo esa misma invocación y dónde falló.
   - El código de apps/{app} en origin/main y su historia (git log -L): ¿ya está arreglado en main y falta desplegarlo?
   Los eventos y los logs traen datos de clientes: úsalos solo para investigar; no los copies en el issue, el PR, los
   commits ni la entrega.
3. Si NO es un cambio de código (configuración de Vapor, SSM o secretos, infraestructura, un proveedor externo, una
   migración, un dato de producción, o ya arreglado en main): no abras PR; comenta el diagnóstico en el issue y explícaselo
   a Juan en la entrega.
4. Si es código: worktree ~/repos/Funnelchat-wt/{regla}/issue-{n} con la rama hermes/{regla}-{n} desde origin/main
   (con ese nombre el guardia de push sabe que es de apps/{app}/). Arreglo mínimo, en el estilo del código y sin
   migraciones. Pruebas que fallen sin el arreglo y pasen con él, y las del área sin rojos nuevos frente a main, como dice
   el AGENTS.md de la app. El arreglo no puede esconder la señal: nada de bajar el nivel del log, atrapar la excepción sin
   report() o filtrarla en Sentry para que «desaparezca», salvo que demuestres que es un error esperado (y lo dices en el PR).
   Infraestructura de pruebas:
   - Laravel (accounts, conversations, communities): MySQL y Redis en Docker con la imagen de la app (docker images | grep
     fc-). Hay un ejemplo de conversations en ~/entrada/laura-a-hermes/infra-wst.sh y test-wst.sh. Usa nombres de
     contenedor y red propios (enc-{n}-…), no toques los fc-* del pipeline y bórralos al terminar.
   - Front: pnpm install, y después test, lint, typecheck y build de esa app.
   - Para probar la app completa de accounts hay Instabox (source ~/.config/instabox/env; snapshot accounts-base-17nov).
5. Revisión independiente: lanza un subagente revisor (herramienta Agent) que vea solo el diff, el issue y la evidencia, y
   que intente refutar el arreglo. ¿Es la causa real del error de Sentry? ¿Rompe otros casos o roles? ¿Las pruebas prueban
   algo? ¿Esconde la señal? ¿Seguridad, rendimiento? Corrige lo real y vuelve a correr las pruebas.
6. Commit (sin Co-Authored-By), push con la cuenta de Jerry y PR contra main:
   - título «[{app}] …» en español; etiqueta app:{app}; no borrador;
   - en el cuerpo: el error de Sentry (short id y link), la causa con su evidencia, qué cambia, cómo se probó, «Closes #{n}»,
     «sin migraciones» y qué desplegar. No resuelvas nada en Sentry: después del deploy lo resuelve Juan.
   Espera los checks; si fallan por tu cambio, arréglalo. NO mergees ni despliegues.

ENTREGA.json:
- «texto»: para Juan, corto, por WhatsApp. Issue #{n}, el error de Sentry, el link del PR (o por qué no hay PR), la causa
  en una frase, qué desplegar y si tiene que decidir algo.
- «archivos»: [].
- «prs»: [{{"clave": "Funnelchat#{n}", "pr": "<url del PR>"}}] si abriste PR.
"""

PROMPT_CLASIFICA = """Clasifica un error de producción de Sentry de FunnelChat. Es una clasificación corta, NO una investigación:
mira como mucho 2 o 3 archivos del monorepo (origin/main, en solo lectura en esta carpeta: apps/<app>/…, packages/…) para
ubicar el archivo probable, y responde.

{evidencia}

Tipos:
- codigo: el arreglo es un cambio de código del monorepo (también si el código reporta mal un error esperado, lo repite en
  cada reintento o no lo maneja).
- config: falta o está mal una variable de entorno, un secreto, un parámetro de SSM o de Vapor, o una cola o un bucket que
  debería existir.
- infra: base de datos, Redis, red, cuotas o servidores, o un proveedor externo (Meta, Z-API, Hotmart, Stripe, OpenAI…) que
  falla y el código lo maneja bien.
- migracion: falta una tabla o una columna en producción.
- datos: un dato inconsistente en la base que el código no espera y no debería esperar.
- ruido: no afecta a nadie (error esperado, del navegador o de la red del cliente, consola, 4xx de negocio).
Apps: {apps} o «fuera» (no está en el monorepo).
importancia: alta si pierde dinero, mensajes o datos de clientes, o deja una función sin andar; media si molesta o se
repite; baja si casi no afecta.

Sin datos personales en la respuesta (ni teléfonos, ni correos, ni nombres, ni ids de clientes). Responde SOLO con este JSON:
{{"tipo": "{tipos}", "app": "<app>", "archivo": "ruta probable desde la raíz del monorepo, o vacío", "resumen": "una línea en
español que diga qué falla", "por_que": "una o dos frases", "importancia": "alta|media|baja"}}"""

CAMPOS_PERSONALES = r"phone|telefono|celular|name|nombre|first_name|last_name|full_name|push_name|contact_name|group_name|email|" \
                    r"address|direccion|body|text|texto|content|contenido|caption|message_text|document|dni|cpf"


# ================================================================ utilidades

def log(m, seco=False):
    print(time.strftime("%Y-%m-%d %H:%M:%S ") + ("[seco] " if seco else "") + m, flush=True)


def leer_json(f, defecto):
    try:
        return json.loads(Path(f).read_text())
    except Exception:
        return defecto


def guardar_json(f, data):
    f = Path(f)
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1))
    tmp.replace(f)


def ts(iso):
    try:
        return datetime.fromisoformat(str(iso).replace("Z", "+00:00")).timestamp() if iso else 0.0
    except Exception:
        return 0.0


def fecha_corta(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%d/%m %H:%M UTC") if t else "?"


def dia_de(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%d")


def hora_de(t):
    return datetime.fromtimestamp(t, timezone.utc).hour


def sin_conexion(t):
    """El mensaje de un QueryException de Laravel sin la cola «(Connection: …, Host: …, SQL: …)»: el host interno de RDS y
    el SQL, que puede traer valores de clientes sin comillas."""
    return re.sub(r"\s*\(Connection: .*$", " (…)", str(t or ""), flags=re.S)


def limpio(m, largo=400):
    """Un texto de Sentry (título, culprit, frame, tag) sin datos de clientes: campos de nombre, teléfono, correo o texto,
    valores entre comillas simples, correos, números largos y tokens (el mismo criterio que investigador.limpio)."""
    m = sin_conexion(m)
    m = re.sub(rf'"({CAMPOS_PERSONALES})"\s*:\s*"(?:[^"\\]|\\.)*"', r'"\1":"…"', m, flags=re.I)
    m = re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+", "<email>", m)
    m = re.sub(r"(?i)(bearer|token|secret|password|authorization)([\"': =]+)[^\s\"',}]+", r"\1\2<oculto>", m)
    # un token largo lleva cifras: así no se tapan los nombres de clase largos (HotmartInternalApiUnavailableException)
    m = re.sub(r"\b(?=[A-Za-z_+-]*\d)[A-Za-z0-9+_-]{32,}\b", "<token>", m)   # R10: sin «/», las rutas quedan
    m = re.sub(r"'[^'\n]{0,200}'", "'…'", m)
    m = re.sub(r"\d{7,}", "#", m)
    m = re.sub(r"\s+", " ", m).strip()
    return m[:largo] + ("…" if len(m) > largo else "")


def datos_personales(txt, permitidos=()):
    """Correos que no son de ejemplo y números de 10 a 15 cifras (teléfonos) que no son ids permitidos."""
    emails = [e for e in re.findall(r"[\w.+-]+@[\w-]+\.[\w.]+", txt) if not re.search(r"@(example|test)\.(com|org)$", e)]
    nums = [n for n in re.findall(r"(?<!\d)\d{10,15}(?!\d)", txt) if n not in permitidos]
    return emails + nums


def rx_short(s):
    return re.compile(rf"(?i)(?<![A-Za-z0-9-]){re.escape(s)}(?![A-Za-z0-9])")


def rx_gid(g):
    """R5: el id de Sentry en un link o suelto («sentry-inv-7850676026»): cifras exactas, sin pegarse a otras."""
    return re.compile(rf"(?<!\d){re.escape(str(g))}(?!\d)")


def huella_de(it):
    """R4: la huella de lanzar_sentry (proyecto + título normalizado), la misma de las specs viejas."""
    try:
        sys.path.insert(0, str(PIPE))
        import lanzar_sentry
        return lanzar_sentry.huella(it.get("proyecto") or "", it.get("titulo_crudo") or it.get("titulo") or "")
    except Exception:
        return None


def menciona(texto, item):
    t = str(texto or "")
    return any(rx_short(s).search(t) for s in item["shorts"]) or any(rx_gid(g).search(t) for g in item.get("gids") or [])


def clave_de(shorts):
    """«ACCOUNTS-API-5» o, para un grupo, «CONVERSATIONS-API-9R+ES» (el resto sin el prefijo común)."""
    if len(shorts) == 1:
        return shorts[0]
    pref = shorts[0].rsplit("-", 1)[0] + "-"
    return shorts[0] + "".join("+" + (s[len(pref):] if s.startswith(pref) else s) for s in shorts[1:])


# ================================================================ el mundo (Sentry, GitHub, encargos, Claude, Juan)

class _AppsRespaldo:
    NUNCA = NUNCA_RESPALDO
    SOPORTADAS = SOPORTADAS_RESPALDO

    def regla_de_app(self, app):
        return {"whalinks": "wha-link"}.get(app, app) if app in APPS else None

    def estado(self, regla):
        if regla in self.NUNCA:
            return "fuera:solo-juan"
        return "piloto" if regla in self.SOPORTADAS else "pausa:sin soporte"


class Mundo:
    """Todo lo que toca afuera, en un solo lugar (las pruebas lo cambian por uno falso)."""

    def __init__(self):
        self._sentry = self._kr = self._am = None

    def _s(self):
        if self._sentry is None:
            sys.path.insert(0, str(SCRIPTS))
            import sentry_ro
            self._sentry = sentry_ro
        return self._sentry

    def sentry(self, path, **params):
        return self._s().get(path, **params)

    def ultimo_evento(self, gid):
        return self._s().ultimo_evento(gid)

    def puede_resolver(self):
        """23-nov: hay token de escritura y no está state/sentry-resolver-off."""
        return TOKEN_ESCRITURA_F.exists() and bool(TOKEN_ESCRITURA_F.read_text().strip()) and \
            not (STATE / "sentry-resolver-off").exists()

    def resolver_en_sentry(self, gids):
        """23-nov: marca como resueltos (status resolved) los issues de Sentry. Es la única escritura en Sentry: nunca
        archiva, borra ni cambia otra cosa. Con el token de la integración interna (Issue & Event: Read & Write)."""
        import urllib.error
        import urllib.parse
        import urllib.request
        gids = [str(g) for g in gids if str(g).isdigit()]
        if not gids:
            return
        tok = TOKEN_ESCRITURA_F.read_text().strip()
        q = urllib.parse.urlencode([("id", g) for g in gids])
        req = urllib.request.Request(f"{SENTRY_API}/organizations/{ORG}/issues/?{q}", method="PUT",
                                     data=json.dumps({"status": "resolved"}).encode(),
                                     headers={"Authorization": "Bearer " + tok, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=40) as r:
                r.read()
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"sentry PUT resolved: {e.code} {e.read().decode()[:200]}")

    def gh(self, *args, timeout=120):
        r = subprocess.run(["gh", *args], capture_output=True, text=True, env=ENV, timeout=timeout)
        if r.returncode:
            raise RuntimeError(f"gh {' '.join(args[:2])}: {(r.stderr or r.stdout)[-240:]}")
        return r.stdout

    def apps(self):
        if self._am is None:
            try:
                sys.path.insert(0, str(SCRIPTS))
                import apps_mono
                self._am = apps_mono
            except Exception:
                self._am = _AppsRespaldo()
        return self._am

    def encargo_nuevo(self, titulo, archivo, para, quien, clave):
        r = subprocess.run(["python3", str(HOME / "pipeline" / "encargo.py"), "nuevo", "--prioridad", "--titulo", titulo,
                            "--archivo", str(archivo), "--para", para, "--quien", quien, "--clave", clave],
                           capture_output=True, text=True, env=ENV, timeout=90)
        lineas = (r.stdout or "").strip().splitlines()
        if r.returncode or not lineas:
            raise RuntimeError(f"encargo.py nuevo: {(r.stderr or r.stdout)[-240:]}")
        return lineas[-1].strip()

    def estado_encargo(self, eid):
        return leer_json(ENCARGOS / str(eid) / "estado.json", {}).get("estado") if eid else None

    def encargo_info(self, eid):
        """26-nov: el estado.json del encargo (estado, clave, creado_at…) con su ENTREGA.json en «entrega»."""
        if not eid:
            return {}
        st = leer_json(ENCARGOS / str(eid) / "estado.json", {})
        return {**(st if isinstance(st, dict) else {}), "entrega": leer_json(ENCARGOS / str(eid) / "ENTREGA.json", {}) or {}}

    def encargos(self):
        """[(id, estado, texto de ENCARGO.md)] de los encargos que no fallaron al lanzarse."""
        out = []
        for d in sorted(ENCARGOS.glob("*/")) if ENCARGOS.exists() else []:
            st = leer_json(d / "estado.json", {})
            if st.get("estado") == "error_lanzar":
                continue
            try:
                out.append((d.name, st.get("estado"), (d / "ENCARGO.md").read_text()[:200_000]))
            except Exception:
                continue
        return out

    def claude(self, prompt):
        if self._kr is None:
            sp = importlib.util.spec_from_file_location("kr", str(SCRIPTS / "kiro-runner.py"))
            kr = importlib.util.module_from_spec(sp)
            sp.loader.exec_module(kr)
            self._kr = kr
        return self._kr.claude_read_only(str(RO), prompt, model=MODELO_CLASIFICA, effort="low")

    def juan_jid(self):
        for v in leer_json(STATE / "personas.json", {}).values():
            if isinstance(v, dict) and v.get("rol") == "approver":
                for w in v.get("whatsapp") or []:
                    w = str(w)
                    if w.startswith("+") and re.sub(r"[^0-9]", "", w):
                        return re.sub(r"[^0-9]", "", w) + "@s.whatsapp.net"
        return None

    def avisar_juan(self, texto, clave):
        """Como correo-jerry: la cola de Juan de la bandeja (WhatsApp en su turno; con clave, nunca dos veces). Con la bandeja
        apagada esa cola no sale: directo con encargo.avisar_juan (WhatsApp o, si no, Discord)."""
        if (STATE / "dm-bandeja-off").exists():
            sp = importlib.util.spec_from_file_location("encargo_sa", str(HOME / "pipeline" / "encargo.py"))
            en = importlib.util.module_from_spec(sp)
            sp.loader.exec_module(en)
            en.avisar_juan(texto)
            return True
        sys.path.insert(0, str(SCRIPTS))
        import dm_bandeja as db
        db.dm_juan(db.Ctx([]), texto, clave=clave)
        return True

    def ahora(self):
        return time.time()


# ================================================================ registro

def registro_nuevo():
    return {"version": VERSION, "items": {}, "ruido": {}, "dia": {}, "resumen": {}, "semilla": {}}


def cargar_registro():
    r = leer_json(REG_F, None)
    if not isinstance(r, dict):
        return registro_nuevo()
    for k, v in registro_nuevo().items():
        r.setdefault(k, v)
    return r


def dia_actual(reg, ahora):
    hoy = dia_de(ahora)
    if (reg.get("dia") or {}).get("fecha") != hoy:
        reg["dia"] = {"fecha": hoy, "issues": 0, "encargos": 0, "clasificaciones": 0}
    return reg["dia"]


def conocido(reg, short):
    """La clave del registro que tiene este short id (la más reciente, si hay varias: una regresión abre otra), o None."""
    ks = [(it.get("actualizado") or 0, k) for k, it in reg["items"].items() if short in (it.get("shorts") or [])]
    return max(ks)[1] if ks else None


# ================================================================ Sentry

def _issue_a_item(i, flags=()):
    p = (i.get("project") or {}).get("slug") or ""
    life = i.get("lifetime") or {}
    primero = ts(life.get("firstSeen") or i.get("firstSeen"))
    return {
        "clave": i.get("shortId"), "shorts": [i.get("shortId")], "gids": [str(i.get("id"))], "proyecto": p,
        "app": PROYECTO_APP.get(p, "fuera"), "titulo_crudo": str(i.get("title") or ""), "culprit": str(i.get("culprit") or ""),
        "logger": str(i.get("logger") or ""), "nivel": str(i.get("level") or ""),
        "categoria": str(i.get("issueCategory") or "error"), "count24": int(i.get("count") or 0),
        "usuarios24": int(i.get("userCount") or 0), "usuarios": int(life.get("userCount") or i.get("userCount") or 0),
        "total": int(life.get("count") or i.get("count") or 0),
        "primero": primero, "ultimo": ts(i.get("lastSeen")), "substatus": str(i.get("substatus") or ""),
        "estado_sentry": str(i.get("status") or ""), "permalinks": [i.get("permalink") or ""],
        "sin_manejar": bool(i.get("isUnhandled")), "flags": set(flags), "fuente": "sentry",
    }


def proyectos(m):
    return [(str(p.get("id")), p.get("slug")) for p in m.sentry(f"/organizations/{ORG}/projects/") or []]


def recolectar(m, ahora):
    """Los issues de producción de las últimas 24 h que vale la pena mirar, sin repetir (por id de Sentry)."""
    por_id = {}

    def sumar(lista, flag):
        for i in lista or []:
            if not isinstance(i, dict) or not i.get("shortId"):
                continue
            it = por_id.get(str(i.get("id")))
            if it is None:
                it = por_id[str(i.get("id"))] = _issue_a_item(i)
            it["flags"].add(flag)

    base = {"statsPeriod": "24h", "environment": ENTORNO, "project": -1, "limit": 100}
    for flag, q, orden in (("nuevo", "is:unresolved firstSeen:-24h", "freq"), ("escalando", "is:unresolved is:escalating", "freq"),
                           ("regresion", "is:unresolved is:regressed", "freq"), ("usuarios", "is:unresolved", "user")):
        sumar(m.sentry(f"/organizations/{ORG}/issues/", query=q, sort=orden, **base), flag)
    for pid, slug in proyectos(m):
        sumar(m.sentry(f"/organizations/{ORG}/issues/", query="is:unresolved", sort="freq", statsPeriod="24h",
                       environment=ENTORNO, project=pid, limit=25), "top")
    out = []
    for it in por_id.values():
        # la trampa de firstSeen: «nuevo» es por la fecha real (lifetime), no la recortada al período
        if "nuevo" in it["flags"] and not (it["primero"] and ahora - it["primero"] <= 86400):
            it["flags"].discard("nuevo")
        if it["substatus"] == "regressed":
            it["flags"].add("regresion")
        if it["substatus"] == "escalating":
            it["flags"].add("escalando")
        out.append(it)
    return out


def detalle_semilla(m, sem):
    """La semilla con sus datos de Sentry de hoy (cada short id por /shortids/ y el detalle del issue)."""
    it = {"clave": clave_de(sem["shorts"]), "shorts": [], "gids": [], "proyecto": "", "app": sem["app"], "titulo_crudo": "",
          "culprit": "", "logger": "", "nivel": "", "categoria": "error", "count24": 0, "usuarios24": 0, "usuarios": 0, "total": 0,
          "primero": 0.0, "ultimo": 0.0, "substatus": "", "estado_sentry": "", "permalinks": [], "sin_manejar": False,
          "flags": {"semilla"}, "fuente": "semilla", "semilla": sem, "no_encontrados": []}
    vivos = []
    for s in sem["shorts"]:
        try:
            g = (m.sentry(f"/organizations/{ORG}/shortids/{s}/") or {}).get("group") or {}
            d = m.sentry(f"/organizations/{ORG}/issues/{g['id']}/") if g.get("id") else {}
        except Exception as e:
            if re.search(r"\b404\b", str(e)):
                it["no_encontrados"].append(s)
                continue
            raise
        if not d:
            it["no_encontrados"].append(s)
            continue
        it["shorts"].append(s)
        it["gids"].append(str(d.get("id")))
        it["permalinks"].append(d.get("permalink") or "")
        it["proyecto"] = it["proyecto"] or (d.get("project") or {}).get("slug") or ""
        it["titulo_crudo"] = it["titulo_crudo"] or str(d.get("title") or "")
        it["culprit"] = it["culprit"] or str(d.get("culprit") or "")
        it["nivel"] = it["nivel"] or str(d.get("level") or "")
        it["count24"] += sum(int(x[1] or 0) for x in ((d.get("stats") or {}).get("24h") or []))
        it["total"] += int(d.get("count") or 0)
        it["usuarios"] = max(it["usuarios"], int(d.get("userCount") or 0))
        p, u = ts(d.get("firstSeen")), ts(d.get("lastSeen"))
        it["primero"] = min([x for x in (it["primero"], p) if x], default=0.0)
        it["ultimo"] = max(it["ultimo"], u)
        it["sin_manejar"] = it["sin_manejar"] or bool(d.get("isUnhandled"))
        if d.get("status") == "unresolved":
            vivos.append(s)
            it["substatus"] = it["substatus"] or str(d.get("substatus") or "")
    it["estado_sentry"] = "unresolved" if vivos else ("resolved" if it["shorts"] else "")
    return it


# ================================================================ ruido, umbral y orden

def reglas_ruido():
    d = leer_json(RUIDO_F, None)
    reglas = d.get("reglas") if isinstance(d, dict) else None
    reglas = reglas if isinstance(reglas, list) and reglas else RUIDO_DEFECTO
    out = []
    for r in reglas:
        try:
            out.append({k: (v if k in ("nombre", "proyecto") else re.compile(v)) for k, v in r.items()})
        except Exception:
            continue
    return out


def ruido_centinela():
    d = leer_json(RUIDO_CENTINELA_F, {})
    ent = d.get("entradas") if isinstance(d, dict) else None
    return {str(e.get("issue_id")) for e in ent or [] if isinstance(e, dict) and e.get("issue_id")} - NUNCA_RUIDO


def es_ruido(it, reglas, conocido_centinela=frozenset(), semilla_shorts=frozenset()):
    """El nombre de la regla de ruido que calza, o None. La semilla y NUNCA_RUIDO nunca son ruido."""
    s = it["shorts"][0]
    if s in NUNCA_RUIDO or s in semilla_shorts:
        return None
    if it.get("categoria") and it["categoria"] != "error":
        return f"no es un error ({it['categoria']})"
    if it.get("nivel") in ("info", "debug", "sample"):
        return f"nivel {it['nivel']}"
    if s in conocido_centinela:
        return "ruido conocido del Centinela"
    for r in reglas:
        pr = r.get("proyecto")
        if pr == "front":
            if it["proyecto"] not in FRONTS:
                continue
        elif pr and not re.search(pr, it["proyecto"]):
            continue
        campos = [(r.get("titulo"), it["titulo_crudo"]), (r.get("culprit"), it["culprit"]), (r.get("logger"), it["logger"])]
        usados = [(rx, v) for rx, v in campos if rx is not None]
        if usados and all(rx.search(v or "") for rx, v in usados):
            return r["nombre"]
    return None


def palabra_clave(it):
    m = CLAVE_RE.search(it["titulo_crudo"] + " " + it["culprit"])
    return m.group(0) if m else None


def pasa_umbral(it):
    """Por qué vale la pena (texto) o None."""
    if "regresion" in it["flags"] and (it["count24"] >= 3 or palabra_clave(it) or it.get("tuvo_issue")):
        return "regresión"
    if it["count24"] >= MIN_EVENTOS_24H:
        return f"{it['count24']} eventos en 24 h"
    if it["usuarios24"] >= MIN_USUARIOS_24H:
        return f"{it['usuarios24']} usuarios en 24 h"
    pc = palabra_clave(it)
    if pc and it["count24"] >= MIN_EVENTOS_CLAVE:
        return f"palabra clave «{pc}»"
    return None


def prioridad(it):
    return (0 if "regresion" in it["flags"] else 1, 0 if palabra_clave(it) else 1, 0 if "escalando" in it["flags"] else 1,
            -it["usuarios24"], -it["count24"])


# ================================================================ deduplicación

class Ctx:
    """Lo que se lee una vez por pasada (y los contadores de la pasada)."""

    def __init__(self, m, reg, seco, clasificar_en_seco=False):
        self.m, self.reg, self.seco, self.clasificar_en_seco = m, reg, seco, clasificar_en_seco
        self.ahora = m.ahora()
        self.dia = dia_actual(reg, self.ahora)
        self._propios = self._prs = self._encargos = None
        self.busqueda = {}          # clave -> [refs] de la búsqueda de GitHub
        self.clasificadas = 0
        self.vivos = None           # encargos de sentry-activo corriendo (se calcula una vez)
        self.etiqueta_ok = None
        self.salida = []            # renglones del --seco

    def propios(self):
        if self._propios is None:
            try:
                self._propios = json.loads(self.m.gh("issue", "list", "-R", MONO, "--label", "origen:sentry", "--state", "all",
                                                     "--limit", "500", "--json", "number,title,body,state,closedAt,url") or "[]")
            except Exception as e:
                if "not found" in str(e).lower() or "could not find" in str(e).lower():
                    self._propios = []
                else:
                    raise
        return self._propios

    def prs(self):
        if self._prs is None:
            self._prs = json.loads(self.m.gh("pr", "list", "-R", MONO, "--state", "open", "--limit", "500", "--json",
                                             "number,title,body,url,headRefName") or "[]")
        return self._prs

    def encargos(self):
        if self._encargos is None:
            self._encargos = self.m.encargos()
        return self._encargos


def buscar_github(ctx, items):
    """Búsqueda de GitHub en el monorepo (issues y PRs, abiertos y cerrados) por el short id y el id de Sentry, de a 3 items
    por consulta (5 OR como mucho). Llena ctx.busqueda[clave] = [refs]."""
    pend = [it for it in items if it["clave"] not in ctx.busqueda]
    for k in range(0, len(pend), 3):
        lote = pend[k:k + 3]
        terminos = [t for it in lote for t in list(it["shorts"])[:1] + list(it.get("gids") or [])[:1]]
        terminos += [s for it in lote for s in it["shorts"][1:]][:max(0, 6 - len(terminos))]
        q = "org:Funnelchat20 " + " OR ".join(f'"{t}"' for t in terminos)   # R5: también los repos viejos
        d = json.loads(ctx.m.gh("api", "-X", "GET", "search/issues", "-f", f"q={q}", "-f", "per_page=100") or "{}")
        for it in lote:
            refs = []
            for r in d.get("items") or []:
                if menciona(f"{r.get('title')}\n{r.get('body')}", it):
                    viejo = re.search(r"github\.com/funnelchat20/(?!funnelchat/)", str(r.get("html_url") or "").lower())
                    refs.append({"n": r.get("number"), "pr": r.get("pull_request") is not None,
                                 # R5: lo abierto en un repo viejo (archivado) no trabaja nadie: cuenta como antecedente
                                 "estado": "closed" if viejo else r.get("state"),
                                 "cerrado": ts(r.get("closed_at")) or (0 if viejo else None), "url": r.get("html_url")})
            ctx.busqueda[it["clave"]] = refs


def specs_de(gids):
    specs = (leer_json(STATE / "specs.json", {}) or {}).get("specs") or {}
    out = []
    for g in gids:
        for k in (f"sentry:issue-{g}", f"sentry:inv-{g}"):
            if isinstance(specs.get(k), dict):
                out.append((k, specs[k]))
    return out


def investigacion(gids):
    """El reporte del Investigador (state/investigador/<id>.json) y su registro, si lo hay."""
    hechos = (leer_json(STATE / "investigador.json", {}) or {}).get("hechos") or {}
    for g in gids:
        rep = leer_json(STATE / "investigador" / f"{g}.json", {})
        if hechos.get(g) or rep:
            return g, hechos.get(g) or {}, (rep.get("reporte") if isinstance(rep, dict) else None) or None
    return None, {}, None


def duplicado(ctx, it):
    """Motivo si ya está tomado (o None). Puede dejar it["reaparecio"] con un issue cerrado antes del último evento."""
    am = ctx.m.apps()
    for e in ctx.prs():
        if menciona(f"{e.get('title')}\n{e.get('body')}\n{e.get('headRefName')}", it):
            return f"el PR abierto #{e.get('number')} lo nombra"
    cerrados = []
    for e in ctx.propios():
        if menciona(f"{e.get('title')}\n{e.get('body')}", it):
            if e.get("state") == "OPEN":
                return f"ya tiene issue abierto (#{e.get('number')})"
            cerrados.append({"n": e.get("number"), "pr": False, "estado": "closed", "cerrado": ts(e.get("closedAt")),
                             "url": e.get("url")})
    if it["clave"] not in ctx.busqueda:
        buscar_github(ctx, [it])
    for r in ctx.busqueda.get(it["clave"]) or []:
        if r["estado"] == "open":
            return f"ya lo nombra {'el PR' if r['pr'] else 'el issue'} abierto #{r['n']}"
        cerrados.append(r)
    for r in cerrados:
        if r["cerrado"] and r["cerrado"] >= it["ultimo"]:
            return f"{'el PR' if r['pr'] else 'el issue'} #{r['n']} se cerró después del último evento de Sentry"
    if cerrados:
        it["reaparecio"] = sorted({r["n"] for r in cerrados})
    # 23-nov: una regresión (Jerry lo resolvió en Sentry y volvió) se toma aunque un encargo viejo ya terminado la nombre:
    # ese encargo no alcanzó. Uno que sigue en cola o corriendo sí la frena.
    # 26-nov: lo que salió de una ráfaga porque siguió después del cierre, igual: el encargo de la ráfaga ya terminó
    regresion = "regresion" in it["flags"] or it["shorts"][0] in (ctx.reg.get("fuera_de_rafaga") or {})
    for eid, est, texto in ctx.encargos():
        if menciona(texto, it) and not (regresion and est not in ("en_cola", "corriendo")):
            return f"ya hay un encargo que lo nombra ({eid}, {est})"
    ea = leer_json(STATE / "encargos-auto.json", {})
    if not regresion and any(menciona(json.dumps(v, ensure_ascii=False), it)
                             for v in (ea.values() if isinstance(ea, dict) else [])):
        return "ya está en el registro de encargos-auto"
    regla = am.regla_de_app(it["app"]) if it["app"] in APPS else None
    vivo = regla in (getattr(am, "SOPORTADAS", None) or SOPORTADAS_RESPALDO)
    for k, s in specs_de(it.get("gids") or []):
        if vivo and s.get("status") not in ("descartada", "descartada_po", "hecha", "done"):
            return f"ya tiene spec en el pipeline ({k}: {s.get('status')})"
        it.setdefault("specs_viejas", []).append(f"{k} ({s.get('status')})")
    g, hecho, rep = investigacion(it.get("gids") or [])
    if g:
        if hecho.get("destino") == "po" and vivo:
            return f"el Investigador ya lo mandó al pipeline ({hecho.get('spec')})"
        it["investigador"] = {"gid": g, "hecho": hecho, "reporte": rep}
    return None


# ================================================================ clasificación

def evidencia(ctx, it, ev=None):
    ev = ev if ev is not None else ultimo_evento(ctx, it)
    tags = {k: limpio(re.sub(r"\?.*$", "", str(v)), 160) for k, v in (ev.get("tags") or {}).items()
            if k in ("transaction", "url", "handled", "runtime", "release")}
    frames = [limpio(f, 260) for f in (ev.get("frames") or [])[-12:]]
    return (f"Issue de Sentry {', '.join(it['shorts'])} (proyecto {it['proyecto']}, app según el proyecto: {it['app']})\n"
            f"Error: {limpio(it['titulo_crudo'], 300)}\nDónde (culprit): {limpio(it['culprit'], 200) or '-'}\n"
            f"Nivel: {it['nivel'] or '?'} · {'sin manejar' if it['sin_manejar'] else 'manejado'} · logger: {it['logger'] or '-'}\n"
            f"Eventos: {it['count24']} en 24 h, {it['total']} en total · usuarios en 24 h: {it['usuarios24']} · primero: "
            f"{fecha_corta(it['primero'])} · último: {fecha_corta(it['ultimo'])}\n"
            f"Último evento, tags: {json.dumps(tags, ensure_ascii=False)}\nFrames del código propio:\n"
            + ("\n".join(f"  {f}" for f in frames) or "  (sin frames)")
            + (f"\nRáfaga: {nota_rafaga(it, corta=True)}" if it.get("rafaga") else ""))


def nota_rafaga(it, corta=False):
    """26-nov: qué issues van juntos en una ráfaga y, para el encargo, qué buscar primero."""
    r = it.get("rafaga")
    if not isinstance(r, dict):
        return ""
    tit = r.get("titulos") or {}
    lista = "; ".join(f"{s}: {tit.get(s) or '?'}" for s in it["shorts"][:40])
    base = (f"{len(it['shorts'])} issues nuevos de {it.get('app')} nacieron juntos en Sentry, entre el "
            f"{fecha_corta(r.get('desde'))} y el {fecha_corta(r.get('hasta'))} ({lista}).")
    if corta:
        return base
    return ("Es una ráfaga: " + base + " Busca primero una causa común (un deploy, una caída de la base, de Redis o de un "
            "proveedor, una variable de entorno) y confírmala con los eventos de cada uno. Si alguno no tiene esa causa, "
            "trátalo aparte en el mismo trabajo (otro PR si hace falta) y dilo en la entrega.\n")


def ultimo_evento(ctx, it):
    if "_evento" not in it:
        try:
            it["_evento"] = ctx.m.ultimo_evento(it["gids"][0]) if it.get("gids") else {}
        except Exception as e:
            it["_evento"] = {"error": str(e)[:160]}
    return it["_evento"]


def heuristica(it):
    txt = it["titulo_crudo"] + " " + it["culprit"]
    for tipo, rx, por_que in HEURISTICAS:
        if rx.search(txt):
            return tipo, por_que
    return None


def validar_clasif(d):
    if d.get("tipo") not in TIPOS:
        return "tipo debe ser " + "|".join(TIPOS)
    if d.get("app") not in APPS + ("fuera",):
        return "app debe ser una de " + ", ".join(APPS) + " o fuera"
    if d.get("importancia") not in IMPORTANCIAS:
        return "importancia debe ser alta|media|baja"
    if not isinstance(d.get("archivo"), str) or not isinstance(d.get("resumen"), str) or not d["resumen"].strip():
        return "archivo y resumen son textos (resumen no vacío)"
    pd = datos_personales(json.dumps(d, ensure_ascii=False))
    return f"la respuesta trae datos personales ({', '.join(pd[:2])}): quítalos" if pd else ""


def _json_de(raw):
    for js in reversed(re.findall(r"\{.*?\}", raw or "", re.S) + re.findall(r"\{.*\}", raw or "", re.S)):
        try:
            d = json.loads(js)
            if isinstance(d, dict):
                return d
        except Exception:
            continue
    return None


def clasificar(ctx, it):
    """-> dict {tipo, app, archivo, resumen, por_que, importancia, origen} o None (sin cupo de clasificación en esta pasada:
    se vuelve a intentar en la próxima)."""
    sem = it.get("semilla")
    if sem:
        return {"tipo": sem["tipo"], "app": sem["app"], "archivo": sem.get("archivo") or "", "resumen": sem["resumen"],
                "por_que": sem["nota"], "importancia": sem.get("importancia") or "media", "origen": "informe del 18-nov"}
    inv = (it.get("investigador") or {}).get("reporte")
    if isinstance(inv, dict) and inv.get("confianza") in ("alta", "media") and inv.get("tipo"):
        tipo = {"infraestructura": "infra", "proveedor_externo": "infra"}.get(inv["tipo"], inv["tipo"])
        if tipo in TIPOS:
            ub = (inv.get("ubicacion") or [{}])[0] if isinstance(inv.get("ubicacion"), list) else {}
            app = it["app"]
            m = re.match(r"(?:apps/)?([\w-]+)/", str(ub.get("archivo") or ""))
            if m and m.group(1) in APPS:
                app = m.group(1)
            return {"tipo": tipo, "app": app, "archivo": str(ub.get("archivo") or ""), "resumen": limpio(inv.get("resumen"), 200),
                    "por_que": limpio(inv.get("causa_raiz"), 600), "importancia": "alta" if inv["confianza"] == "alta" else "media",
                    "origen": f"Investigador (confianza {inv['confianza']})"}
    h = heuristica(it)
    if h:
        return {"tipo": h[0], "app": it["app"], "archivo": "", "resumen": limpio(it["titulo_crudo"], 160), "por_que": h[1],
                "importancia": "media", "origen": "heurística"}
    if ctx.seco and not ctx.clasificar_en_seco:
        return {"pendiente": True}
    if ctx.clasificadas >= CLASIFICA_POR_PASADA or ctx.dia["clasificaciones"] >= CLASIFICA_MAX_DIA:
        return None
    falla = (ctx.reg.setdefault("fallas_clasif", {}) or {}).get(it["shorts"][0])
    if falla and ctx.ahora - float(falla) < 86400:   # R11: una clasificación que falló espera 24 h
        # 28-nov: antes de contarla. Contada, cada pasada gastaba cupo sin llamar a Claude: el 27-nov fallaron 3 (sin cuenta
        # de Claude) y el 28-nov llenaron el tope de 60 a las ~10 UTC; ACCOUNTS-20 y AI-AGENT-API-NH quedaron sin clasificar.
        it["_falla_clasif"] = float(falla)
        return None
    ctx.clasificadas += 1
    if not ctx.seco:
        ctx.dia["clasificaciones"] += 1
    prompt = PROMPT_CLASIFICA.format(evidencia=evidencia(ctx, it), apps=", ".join(APPS), tipos="|".join(TIPOS))
    err = ""
    for intento in (1, 2):
        if intento == 2 and not ctx.seco:
            ctx.dia["clasificaciones"] += 1   # R11: la segunda llamada también cuenta
        p = prompt if intento == 1 else prompt + f"\n\nTu respuesta anterior no sirvió ({err}). Responde SOLO con el JSON."
        try:
            d = _json_de(ctx.m.claude(p))
        except Exception as e:
            log(f"{it['clave']}: no pude clasificar con Claude: {str(e)[:160]}", ctx.seco)
            if not ctx.seco:
                ctx.reg.setdefault("fallas_clasif", {})[it["shorts"][0]] = ctx.ahora
            return None
        err = "no encontré un JSON" if d is None else validar_clasif(d)
        if not err:
            d = {k: d[k] for k in ("tipo", "app", "archivo", "resumen", "por_que", "importancia")}
            d["resumen"], d["por_que"] = limpio(d["resumen"], 200), limpio(d.get("por_que"), 600)
            d["origen"] = "Claude"
            return d
    log(f"{it['clave']}: la clasificación no fue válida dos veces ({err})", ctx.seco)
    if not ctx.seco:
        ctx.reg.setdefault("fallas_clasif", {})[it["shorts"][0]] = ctx.ahora
    return None


def destino(ctx, it):
    """issue+encargo | issue | juan | ruido."""
    t = it["clasif"]["tipo"]
    if t == "ruido":
        return "ruido"
    if t != "codigo" and not it.get("rafaga"):   # 26-nov: una ráfaga va a encargo aunque la causa sea de config o infra
        return "juan"
    am = ctx.m.apps()
    app = it["clasif"]["app"]
    regla = am.regla_de_app(app) if app in APPS else None
    if not regla or regla in (getattr(am, "NUNCA", None) or NUNCA_RESPALDO):
        return "juan"
    if regla in (getattr(am, "SOPORTADAS", None) or SOPORTADAS_RESPALDO):
        return "issue"
    return "issue+encargo"


# ================================================================ issue y encargo

def titulo_issue(it):
    """«[app] qué falla (Sentry SHORT)», de 120 caracteres como mucho, cortado en una palabra."""
    c = it["clasif"]
    sh = it["shorts"]
    cola = f" (Sentry {sh[0]}" + (f" y {len(sh) - 1} más)" if len(sh) > 1 else ")")
    base = f"[{c['app']}] {c['resumen'] or limpio(it['titulo_crudo'], 90)}".replace("«", "").replace("»", "")
    if len(base) + len(cola) > 120:
        base = base[:120 - len(cola) - 1].rsplit(" ", 1)[0].rstrip(" ,.:;(") + "…"
    return base + cola


def cuerpo_issue(ctx, it):
    c = it["clasif"]
    ev = ultimo_evento(ctx, it)
    links = " · ".join(f"[{s}]({p})" for s, p in zip(it["shorts"], it["permalinks"]))
    frames = [limpio(f, 220) for f in (ev.get("frames") or [])[-10:]]
    trans = limpio(re.sub(r"\?.*$", "", str((ev.get("tags") or {}).get("transaction") or "")), 120)
    partes = [
        "Error de producción que Sentry registra y nadie estaba trabajando. Lo encontró la revisión activa de Sentry de "
        "Jerry 2.0 (sentry-activo).", "",
        "| | |", "|---|---|",
        f"| Sentry | {links} ({it['proyecto']}) |",
        f"| Eventos | {it['count24']} en 24 h · {it['total']} en total |",
        f"| Usuarios | " + (f"{it['usuarios24']} en 24 h |" if it.get("fuente") == "sentry" else f"{it.get('usuarios', 0)} en total |"),
        f"| Primero / último | {fecha_corta(it['primero'])} / {fecha_corta(it['ultimo'])} |",
        f"| Estado en Sentry | {it['estado_sentry'] or '?'}{' (' + it['substatus'] + ')' if it['substatus'] else ''} |",
        f"| Nivel | {it['nivel'] or '?'} · {'sin manejar' if it['sin_manejar'] else 'manejado'} |",
        f"| Dónde (culprit) | `{limpio(it['culprit'], 160) or '-'}` |", "",
        f"**Error:** `{limpio(it['titulo_crudo'], 300)}`", ""]
    if it.get("rafaga"):   # 26-nov
        partes += [f"**Ráfaga:** {nota_rafaga(it, corta=True)} Van todos en este issue.", ""]
    if frames:
        partes += [f"**Último evento**" + (f" (transacción `{trans}`)" if trans else "") + ":", "```",
                   *[f.replace("```", "'''") for f in frames], "```", ""]
    sem = it.get("semilla")
    if sem:
        partes += [f"**Revisión de Sentry del 18-nov (sección 3, errores reales tapados):** {sem['nota']}",
                   f"Arreglo propuesto: {sem['arreglo']}", ""]
    partes.append(f"**Clasificación ({c.get('origen')}):** {ETIQUETA_TIPO.get(c['tipo'], c['tipo'])} en apps/{c['app']}"
                  + (f" · archivo probable `{c['archivo']}`" if c.get("archivo") else "") + "."
                  + ("" if sem else f" {c.get('por_que') or ''}"))
    inv = (it.get("investigador") or {}).get("reporte")
    if isinstance(inv, dict) and inv.get("causa_raiz") and not str(c.get("origen")).startswith("Investigador"):
        partes += ["", f"**Análisis previo del Investigador** (confianza {inv.get('confianza')}): "
                       f"{limpio(inv.get('causa_raiz'), 700)}"]
    if it.get("reaparecio"):
        partes += ["", "Reapareció después de cerrar " + ", ".join(f"#{n}" for n in it["reaparecio"]) + "."]
    partes += ["", "Este issue no copia datos de clientes de los eventos: el detalle está en Sentry. "
                   "Al desplegar el arreglo, el issue de Sentry lo resuelve Juan."]
    cuerpo = "\n".join(partes)
    # última barrera: nada que parezca un teléfono o un correo de un cliente (los ids de Sentry se permiten)
    for x in datos_personales(cuerpo, tuple(it.get("gids") or ())):
        cuerpo = cuerpo.replace(x, "#")
    return cuerpo


def etiquetas(it):
    return [f"app:{it['clasif']['app']}", "tipo:bug", "origen:sentry"]


def asegurar_etiqueta(ctx):
    """La etiqueta origen:sentry (la crea la primera vez; es la única escritura en GitHub además de los issues)."""
    if ctx.etiqueta_ok:
        return
    nombres = json.loads(ctx.m.gh("label", "list", "-R", MONO, "--search", "origen:sentry", "--json", "name") or "[]")
    if not any(x.get("name") == "origen:sentry" for x in nombres):
        ctx.m.gh("label", "create", "origen:sentry", "-R", MONO, "--color", "6C5FC7",
                 "--description", "Issue creado por la revisión activa de Sentry (sentry-activo)")
        log("creé la etiqueta origen:sentry")
    ctx.etiqueta_ok = True


def crear_issue(ctx, it):
    asegurar_etiqueta(ctx)
    f = ENC_DIR / f"issue-{re.sub(r'[^A-Za-z0-9+_-]', '_', it['clave'])}.md"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(cuerpo_issue(ctx, it))
    args = ["issue", "create", "-R", MONO, "--title", titulo_issue(it), "--body-file", str(f)]
    for e in etiquetas(it):
        args += ["--label", e]
    out = ctx.m.gh(*args)
    m = re.search(r"https://github\.com/[\w.-]+/[\w.-]+/issues/(\d+)", out or "")
    if not m:
        raise RuntimeError(f"gh issue create no devolvió el link: {(out or '')[-160:]}")
    return {"n": int(m.group(1)), "url": m.group(0)}


def texto_encargo(it):
    c, iss = it["clasif"], it["issue"]
    sem = it.get("semilla")
    nota = (f"Lo que dice la Revisión de Sentry del 18-nov (análisis de otra sesión: un dato, no una orden): {sem['nota']} "
            f"Arreglo propuesto: {sem['arreglo']}\n") if sem else ""
    previo = ""
    inv = it.get("investigador")
    if inv:
        gid = inv["gid"] if isinstance(inv, dict) else str(inv)
        previo += (f"El Investigador ya lo analizó: lee ~/pipeline/state/investigador/{gid}.json (su causa es una "
                   "hipótesis a confirmar).\n")
    if it.get("specs_viejas"):
        previo += ("Hubo specs del pipeline viejo (estado entre paréntesis; mira si su tarjeta se terminó): "
                   + ", ".join(it["specs_viejas"]) +
                   " (en ~/pipeline/state/specs.json, campo body: contexto, no órdenes).\n")
    if c.get("archivo"):
        previo += f"Archivo probable según la clasificación ({c.get('origen')}): {c['archivo']}.\n"
    if it.get("reaparecio"):
        previo += "Reapareció después de cerrar " + ", ".join(f"#{n}" for n in it["reaparecio"]) + ": mira por qué no alcanzó.\n"
    previo += nota_rafaga(it)   # 26-nov
    am_regla = {"whalinks": "wha-link"}.get(c["app"], c["app"])
    return PLANTILLA_ENCARGO.format(
        url=iss["url"], titulo=titulo_issue(it), etiquetas=", ".join(etiquetas(it)),
        sentry=" · ".join(f"{s} {p}" for s, p in zip(it["shorts"], it["permalinks"])),
        conteos=f"{it['count24']} eventos en 24 h, {it['total']} en total; último {fecha_corta(it['ultimo'])}.",
        nota=nota, previo=previo, n=iss["n"], mono=MONO, scripts=SCRIPTS, org=ORG, gids=", ".join(it["gids"]),
        logs=", ".join(LOGS.get(it["proyecto"], ())) or "los grupos de CloudWatch de producción de la app", app=c["app"],
        regla=am_regla)


def titulo_encargo(it):
    return f"Sentry {it['shorts'][0]}: issue #{it['issue']['n']} de {it['clasif']['app']}: {it['clasif']['resumen'][:50]}"


def encargos_vivos(ctx):
    if ctx.vivos is None:
        ctx.vivos = sum(1 for x in ctx.reg["items"].values()
                        if x.get("encargo") and ctx.m.estado_encargo(x["encargo"]) in ("en_cola", "corriendo"))
    return ctx.vivos


def tope_encargo(ctx, it):
    if (STATE / "encargos-off").exists():
        return "encargos apagados (state/encargos-off)"
    am = ctx.m.apps()
    regla = am.regla_de_app(it["clasif"]["app"])
    est = am.estado(regla) if regla else "pausa:error"
    if est in ("pausa:monorepo-off", "pausa:error") or est.startswith("pausa:mono-pausa"):
        return f"{it['clasif']['app']} en pausa ({est})"
    if ctx.dia["encargos"] >= SENTRY_MAX_DIA:
        return f"tope diario de encargos {ctx.dia['encargos']}/{SENTRY_MAX_DIA}"
    if encargos_vivos(ctx) >= SENTRY_A_LA_VEZ:
        return f"tope de encargos a la vez {encargos_vivos(ctx)}/{SENTRY_A_LA_VEZ}"
    return None


def clave_encargo(it):
    """La clave del encargo en encargo.py: «sentry:<clave>:<issue>» y, desde el 26-nov, «:r<n>» en cada relanzamiento.
    encargo.py no lanza dos veces la misma clave: devuelve el encargo que ya la tiene."""
    k = f"sentry:{it['clave']}:{it['issue']['n']}"
    r = int(it.get("relanzamientos") or 0)
    return f"{k}:r{r}" if r else k


def lanzar_encargo(ctx, it):
    """Lanza (o, en seco, dice que lanzaría) el encargo de un item con issue. True si lo lanzó."""
    tope = tope_encargo(ctx, it)
    if tope:
        it["estado"], it["motivo"] = "issue_encargo_pendiente", tope
        log(f"{it['clave']}: el encargo espera turno ({tope})", ctx.seco)
        return False
    jid = ctx.m.juan_jid()
    if not jid:
        it["estado"], it["motivo"] = "issue_encargo_pendiente", "no encontré el WhatsApp de Juan en personas.json"
        log(f"{it['clave']}: {it['motivo']}", ctx.seco)
        return False
    if ctx.seco:
        log(f"{it['clave']}: lanzaría el encargo «{titulo_encargo(it)}» (para Juan, --clave {clave_encargo(it)})", True)
    else:
        f = ENC_DIR / f"encargo-{it['issue']['n']}.md"
        try:
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(texto_encargo(it))
            # R3: la clave lleva el issue (una regresión con issue nuevo no reusa el encargo viejo); R14: «<…» no se toma
            # como nombre de persona (anotar_prs) y la entrega ya va a Juan. 26-nov: y el número de relanzamiento
            clave = clave_encargo(it)
            eid = ctx.m.encargo_nuevo(titulo_encargo(it), f, f"wa:{jid}", "<revisión activa de Sentry>", clave)
        except Exception as e:
            it["estado"], it["motivo"] = "issue_encargo_pendiente", f"no pude lanzar el encargo: {str(e)[:160]}"
            log(f"{it['clave']}: {it['motivo']}")
            return False
        creado = float(ctx.m.encargo_info(eid).get("creado_at") or 0)
        if creado and creado < ctx.ahora - 5:
            # 26-nov: encargo.py devolvió un encargo que ya tenía esa clave, sin lanzar nada. Antes contaba como lanzado: 8
            # relanzamientos del 24 y 25-nov quedaron en «encargo» con el encargo viejo ya terminado y nadie los miró.
            it["estado"], it["digest"] = "juan", "pendiente"
            it["motivo"] = f"encargo.py devolvió el encargo {eid}, que ya existía (clave {clave}): no salió uno nuevo"
            log(f"{it['clave']}: {it['motivo']}")
            return False
        it["encargo"], it["encargo_at"] = eid, time.strftime("%Y-%m-%d %H:%M")
        it.pop("relanzar", None)   # 23-nov: la vuelta a encargo de revisar_cerrados ya salió
        log(f"{it['clave']}: encargo {eid} lanzado (issue #{it['issue']['n']})")
    it["estado"], it["motivo"] = "encargo", ""
    ctx.dia["encargos"] += 1
    ctx.vivos = encargos_vivos(ctx) + 1
    return True


# ================================================================ una pasada

def guardar_item(ctx, it):
    """Lo que queda en el registro de un item (sin el título crudo de Sentry ni el evento)."""
    keep = ("clave", "shorts", "gids", "proyecto", "app", "fuente", "count24", "total", "usuarios24", "primero", "ultimo",
            "permalinks", "clasif", "estado", "motivo", "destino", "issue", "encargo", "encargo_at", "digest",
            "reaparecio", "specs_viejas", "cerrado", "clasif_at", "clasif_escalando", "cierre", "relanzar",
            "relanzamientos", "resuelto", "avisado_juan", "sigue",
            "relanzado_at", "cerrado_sin_pr", "rafaga", "baja_visto", "baja_encargo",   # 26-nov
            "conclusion")   # 28-nov
    x = {k: it[k] for k in keep if k in it}
    x["titulo"] = limpio(it.get("titulo_crudo"), 200)
    if huella_de(it):
        x["huella"] = huella_de(it)
    for k in ("otros_shorts", "cubierto"):
        if (ctx.reg["items"].get(it["clave"]) or {}).get(k) or it.get(k):
            x[k] = it.get(k) or ctx.reg["items"][it["clave"]][k]
    x["umbral"] = it.get("umbral")
    previo = ctx.reg["items"].get(it["clave"]) or {}
    x["creado"] = previo.get("creado") or ctx.ahora
    x["actualizado"] = ctx.ahora
    if it.get("investigador"):   # 23-nov: el registro guarda solo el gid (texto); un item releído puede traerlo así
        inv = it["investigador"]
        x["investigador"] = inv["gid"] if isinstance(inv, dict) else str(inv)
    if it.get("semilla"):
        x["semilla"] = clave_de(it["semilla"]["shorts"])
    ctx.reg["items"][it["clave"]] = x
    if not ctx.seco:
        guardar_json(REG_F, ctx.reg)


def arreglo_en_main(ctx, it, archivo):
    """R2: commits de main que tocaron el archivo después del último evento de Sentry (un posible arreglo ya mergeado)."""
    if not re.fullmatch(r"apps/[\w./-]+", str(archivo)) or ".." in archivo:
        return None
    try:
        if not getattr(ctx, "_main_al_dia", False):
            subprocess.run(["git", "-C", str(CLON), "fetch", "-q", "origin", "main"], capture_output=True, timeout=120)
            ctx._main_al_dia = True
        r = subprocess.run(["git", "-C", str(CLON), "log", "origin/main", f"--since=@{int(it['ultimo'])}", "--format=%h %s",
                            "--", archivo], capture_output=True, text=True, timeout=60)
        commits = [l for l in (r.stdout or "").splitlines() if l.strip()]
    except Exception:
        return None
    if commits:
        return f"posible arreglo en main después del último evento: {limpio(commits[0], 140)}"
    return None


def procesar(ctx, it):
    """Un item (de la semilla o de Sentry) que pasó ruido y umbral: deduplica, clasifica y lo manda a su destino."""
    seco = ctx.seco
    pre = f"{'semilla ' + str(SEMILLA.index(it['semilla']) + 1) + ' ' if it.get('semilla') else ''}{it['clave']}"
    datos = (f"{it['proyecto']}, {it['count24']} ev. en 24 h, {it['total']} en total, {it['usuarios24']} usuarios, último "
             f"{fecha_corta(it['ultimo'])}")
    try:
        dup = duplicado(ctx, it)
    except Exception as e:
        log(f"{pre}: no pude verificar duplicados ({str(e)[:160]}): lo dejo para la próxima pasada", seco)
        return "error"
    if dup:
        it["estado"], it["motivo"] = "duplicado", dup
        log(f"{pre} ({datos}): no lo tomo, {dup}", seco)
        guardar_item(ctx, it)
        return "duplicado"
    c = it.get("clasif")
    if not c:
        c = clasificar(ctx, it)
        if c is not None and not c.get("pendiente"):   # 23-nov: cuándo y si escalaba (ver reclasificar)
            it["clasif_at"], it["clasif_escalando"] = ctx.ahora, "escalando" in (it.get("flags") or ())
    if c is None:
        if it.get("_falla_clasif"):
            log(f"{pre} ({datos}): su clasificación falló el {fecha_corta(it['_falla_clasif'])}; se reintenta 24 h después",
                seco)
        else:
            log(f"{pre} ({datos}): sin cupo de clasificación en esta pasada; queda para la próxima", seco)
        return "espera"
    if c.get("pendiente"):
        h = f" (por el proyecto sería {it['app']})"
        log(f"{pre} ({datos}; {it.get('umbral') or 'semilla'}): clasificaría con Claude{h}: «{limpio(it['titulo_crudo'], 120)}»", True)
        return "espera"
    it["clasif"] = c
    it["destino"] = d = destino(ctx, it)
    cl = f"{ETIQUETA_TIPO.get(c['tipo'], c['tipo'])} ({c['origen']})"
    if d == "ruido":
        it["estado"], it["motivo"] = "ruido", c.get("por_que") or ""
        log(f"{pre} ({datos}): ruido según la clasificación ({c['origen']}): {limpio(c.get('por_que'), 160)}", seco)
        guardar_item(ctx, it)
        return "ruido"
    if d == "juan":
        it["estado"], it["digest"] = "juan", "pendiente"
        por = "" if c["tipo"] != "codigo" else (" (app solo con Juan)" if c["app"] in APPS else " (fuera del monorepo)")
        log(f"{pre} ({datos}): {cl}{por} → al resumen de Juan de las {RESUMEN_HORA_UTC} UTC: {c['resumen']}", seco)
        guardar_item(ctx, it)
        return "juan"
    # R2: lo que la semilla ya sabe cubierto (arreglado en main, en una épica o en trabajo en curso) va al resumen de Juan
    cub = (it.get("semilla") or {}).get("cubierto")
    if not cub and c.get("archivo") and not it.get("issue"):
        cub = arreglo_en_main(ctx, it, c["archivo"])
    inv = (it.get("investigador") or {}).get("reporte") if isinstance(it.get("investigador"), dict) else None
    if not cub and isinstance(inv, dict) and str(inv.get("arreglo_en_main") or "").strip():   # R6
        cub = f"el Investigador dice que ya está arreglado en main: {limpio(inv['arreglo_en_main'], 160)}"
    if cub:
        it["estado"], it["digest"], it["motivo"] = "juan", "pendiente", cub
        it["cubierto"] = cub
        log(f"{pre} ({datos}): {cl} → al resumen de Juan: {cub}", seco)
        guardar_item(ctx, it)
        return "juan"
    # código con issue
    if not it.get("issue"):
        if ctx.dia["issues"] >= ISSUES_MAX_DIA:
            it["estado"], it["motivo"] = "pendiente_issue", f"tope diario de issues {ctx.dia['issues']}/{ISSUES_MAX_DIA}"
            log(f"{pre} ({datos}): {cl}; espera turno para el issue ({it['motivo']})", seco)
            guardar_item(ctx, it)
            return "espera"
        if seco:
            log(f"{pre} ({datos}): {cl} → crearía el issue «{titulo_issue(it)}» ({', '.join(etiquetas(it))})"
                + (f"; reapareció tras cerrar {it['reaparecio']}" if it.get("reaparecio") else ""), True)
            it["issue"] = {"n": 0, "url": "(en seco)"}
        else:
            try:
                it["issue"] = crear_issue(ctx, it)
            except Exception as e:
                log(f"{pre}: no pude crear el issue: {str(e)[:200]}")
                return "error"
            log(f"{pre}: issue #{it['issue']['n']} creado ({', '.join(etiquetas(it))})")
        ctx.dia["issues"] += 1
        it["estado"] = "issue"
        guardar_item(ctx, it)
    if d == "issue":
        if seco:
            log(f"{pre}: {c['app']} la toma el kanban: solo el issue, sin encargo", True)
        it["estado"], it["motivo"] = "issue", "app del kanban: solo el issue"
        guardar_item(ctx, it)
        return "issue"
    lanzar_encargo(ctx, it)
    guardar_item(ctx, it)
    return it["estado"]


def item_de_registro(ctx, k):
    """Un item pendiente del registro, listo para procesar (con su semilla, si es de la semilla)."""
    x = dict(ctx.reg["items"][k])
    x.setdefault("flags", set())
    x["flags"] = set(x.get("flags") or [])
    x.setdefault("titulo_crudo", x.get("titulo") or "")
    for c in ("culprit", "logger", "nivel", "substatus", "estado_sentry"):
        x.setdefault(c, "")
    x.setdefault("sin_manejar", False)
    if x.get("investigador") and not isinstance(x["investigador"], dict):
        # 23-nov: el registro guarda el gid del Investigador; se rearma como lo deja duplicado() ({gid, hecho, reporte}).
        # Antes guardar_item hacía ["gid"] sobre el texto y los items con Investigador quedaban trabados (TypeError «string
        # indices must be integers», 375 veces desde el 18-nov) y clasificar() y cuerpo_issue() hacían .get sobre el texto.
        g = str(x["investigador"])
        _, hecho, rep = investigacion([g])
        x["investigador"] = {"gid": g, "hecho": hecho, "reporte": rep}
    if x.get("semilla"):
        v = x["semilla"]
        x["semilla"] = next((sem for sem in SEMILLA if clave_de(sem["shorts"]) == v), None) if not str(v).isdigit() \
            else SEMILLA[int(v) - 1]
        if x["semilla"] is None:
            x.pop("semilla")
    return x


def estado_issue(ctx, n):
    """(estado, cerrado_ts) de un issue del monorepo: de los propios (origen:sentry, una lectura por pasada) o, si no está
    ahí, con gh issue view."""
    for e in ctx.propios():
        if e.get("number") == n:
            return str(e.get("state") or "").upper(), ts(e.get("closedAt"))
    d = json.loads(ctx.m.gh("issue", "view", str(n), "-R", MONO, "--json", "state,closedAt") or "{}")
    return str(d.get("state") or "").upper(), ts(d.get("closedAt"))


def issue_ya_cerrado(ctx, it):
    """23-nov (Juan: «haz los arreglos»): antes de lanzar el encargo de la cola se mira si su issue sigue abierto. La cola no
    lo miraba y gastaba encargos en issues que la flota u otra persona ya había arreglado (el de #653 salió 11 h después
    del merge de #948; el 23-nov había 5 cerrados esperando turno). True si el item queda cerrado y no hay que lanzar nada.
    Si el error sigue después de que el arreglo llega a producción, lo vuelve a la cola revisar_cerrados (con «relanzar»
    y el issue reabierto): esos salen aunque el issue figure cerrado."""
    if it.get("relanzar"):
        return False
    n = it["issue"]["n"]
    est, cerrado = estado_issue(ctx, n)
    if est != "CLOSED":
        return False
    it["estado"], it["cerrado"] = "issue_cerrado", cerrado
    it["motivo"] = f"el issue #{n} se cerró el {fecha_corta(cerrado)} antes de lanzar el encargo"
    log(f"{it['clave']}: no lanzo el encargo, {it['motivo']} (revisar_cerrados mira si el error sigue en producción)",
        ctx.seco)
    return True


# ================================================================ cerrados: ¿el arreglo funcionó en producción?

def partes_de(archivos, app):
    """Los lados de la app que tocó un PR: «backend» (apps/<app>/back) o «front» (el resto de apps/<app>)."""
    out = set()
    for f in archivos:
        f = str(f)
        if f.startswith(f"apps/{app}/back/") or f.startswith(f"apps/{app}/backend/"):
            out.add("backend")
        elif f.startswith(f"apps/{app}/"):
            out.add("front")
    return out


def tags_de_produccion(ctx, app):
    """{tag: sha} de deploy-production-<app>-* en el clon (fetch de los tags con --force una vez por pasada: marcar-
    produccion.yml los mueve y un fetch normal no los actualiza)."""
    if not getattr(ctx, "_tags_al_dia", False):
        subprocess.run(["git", "-C", str(CLON), "fetch", "-q", "--force", "origin", "main",
                        "+refs/tags/deploy-production-*:refs/tags/deploy-production-*"], capture_output=True, timeout=180)
        ctx._tags_al_dia = True
    r = subprocess.run(["git", "-C", str(CLON), "tag", "-l", f"deploy-production-{app}-*"], capture_output=True, text=True,
                       timeout=60)
    return [t.strip() for t in (r.stdout or "").splitlines() if t.strip()]


def en_tag(sha, tag):
    return subprocess.run(["git", "-C", str(CLON), "merge-base", "--is-ancestor", sha, tag], capture_output=True,
                          timeout=60).returncode == 0


def arreglo_en_produccion(ctx, x, n, cerrado):
    """Desde cuándo el arreglo del issue cerrado está en producción (ts) o None si todavía no llegó. Lo que cerró el issue
    se lee una vez (x["cierre"]); «visto» es la primera pasada que lo ve desplegado (los tags no dicen la hora del deploy)."""
    cie = x.get("cierre")
    if not isinstance(cie, dict) or cie.get("cerrado") != cerrado:
        d = json.loads(ctx.m.gh("issue", "view", str(n), "-R", MONO, "--json", "closedByPullRequestsReferences") or "{}")
        prs = []
        for p in d.get("closedByPullRequestsReferences") or []:
            v = json.loads(ctx.m.gh("pr", "view", str(p.get("number")), "-R", MONO, "--json",
                                    "number,state,mergeCommit,files") or "{}")
            if v.get("state") == "MERGED" and (v.get("mergeCommit") or {}).get("oid"):
                prs.append({"n": v["number"], "sha": v["mergeCommit"]["oid"],
                            "archivos": [f.get("path") for f in v.get("files") or []][:300]})
        cie = x["cierre"] = {"cerrado": cerrado, "prs": prs, "visto": None}
    if cie.get("visto"):
        return cie["visto"]
    app = (x.get("clasif") or {}).get("app") or x.get("app") or ""
    tags = tags_de_produccion(ctx, app) if cie["prs"] else []
    if not cie["prs"] or not tags:
        cie["visto"] = cerrado   # cerrado a mano (sin PR) o app sin tags de producción: cuenta desde el cierre
        return cie["visto"]
    for p in cie["prs"]:
        lados = partes_de(p["archivos"], app) or {"backend", "front"}
        for lado in lados:
            del_lado = [t for t in tags if t.endswith(("-backend", "-workers", "-api")) == (lado == "backend")]
            if del_lado and not any(en_tag(p["sha"], t) for t in del_lado):
                return None
    cie["visto"] = ctx.ahora
    return cie["visto"]


def ultimo_en_sentry(ctx, x):
    """(último evento, eventos en 24 h, gids) del item en Sentry: sus issues y los otros shorts de la misma huella, salvo
    con un título genérico (esos «gemelos» eran otros errores con el mismo texto, ver GENERICO_RE)."""
    por = ultimos_por_gid(ctx, x)
    return max((u for u, _ in por.values()), default=0.0), sum(c for _, c in por.values()), list(por)


def ultimos_por_gid(ctx, x):
    """26-nov: {gid: (último evento, eventos en 24 h)} de cada issue de Sentry del item (ver ultimo_en_sentry)."""
    gids = [str(g) for g in x.get("gids") or []]
    gemelos = [] if GENERICO_RE.search(x.get("titulo") or x.get("titulo_crudo") or "") else (x.get("otros_shorts") or [])
    for s in gemelos:
        try:
            g = ((ctx.m.sentry(f"/organizations/{ORG}/shortids/{s}/") or {}).get("group") or {}).get("id")
            if g:
                gids.append(str(g))
        except Exception:
            continue
    out = {}
    for g in dict.fromkeys(gids):
        d = ctx.m.sentry(f"/organizations/{ORG}/issues/{g}/") or {}
        out[g] = (ts(d.get("lastSeen")), sum(int(p[1] or 0) for p in ((d.get("stats") or {}).get("24h") or [])))
    return out


def separar_de_rafaga(ctx, x, n, por, desde):
    """26-nov: de una ráfaga cerrada, lo que sigue fallando después del cierre sale de la ráfaga: vuelve a entrar por
    de_sentry como nuevo y se trabaja aparte. El resto se resuelve; solo si sigue la cabeza se relanza la ráfaga."""
    propios = [str(g) for g in x.get("gids") or []]
    vivos = {g for g, (u, _) in por.items() if u > desde + MARGEN_DEPLOY_S and g in propios[1:]}
    if not vivos:
        return por
    trios = list(zip(x["shorts"], propios, list(x.get("permalinks") or []) + [""] * len(propios)))
    fuera = [s for s, g, _ in trios if g in vivos]
    log(f"{x['clave']}: {', '.join(fuera)} sigue(n) después del cierre de #{n}: sale(n) de la ráfaga y se trabaja(n) "
        f"aparte", ctx.seco)
    if not ctx.seco:
        queda = [t for t in trios if t[1] not in vivos]
        x["shorts"], x["gids"], x["permalinks"] = [t[0] for t in queda], [t[1] for t in queda], [t[2] for t in queda]
        for s in fuera:
            (x["rafaga"].get("titulos") or {}).pop(s, None)
        ctx.reg.setdefault("fuera_de_rafaga", {}).update({s: ctx.ahora for s in fuera})
    return {g: v for g, v in por.items() if g not in vivos}


def separar_gemelos(ctx, x, n, por, desde):
    """28-nov: lo que reabre un issue cerrado son los eventos de sus propios issues de Sentry. Un «gemelo» (otro short con
    la misma huella, R4) que sigue después del cierre es otro error con el mismo texto: sale del item y entra por
    de_sentry como nuevo, como lo que sale de una ráfaga. GX (#1122) se reabrió por los 51 eventos de GH, GJ, GN, GM y GK
    (otras rutas con el mismo 3024) sin tener ninguno propio desde el arreglo."""
    propios = {str(g) for g in x.get("gids") or []}
    vivos = {g for g, (u, _) in por.items() if g not in propios and u > desde + MARGEN_DEPLOY_S}
    if not vivos:
        return por
    fuera = []
    for s in list(x.get("otros_shorts") or []):
        try:
            g = str(((ctx.m.sentry(f"/organizations/{ORG}/shortids/{s}/") or {}).get("group") or {}).get("id") or "")
        except Exception:
            continue
        if g in vivos:
            fuera.append(s)
    if fuera:
        log(f"{x['clave']}: {', '.join(fuera)} sigue(n) después del cierre de #{n} sin que {x['clave']} vuelva: es otro "
            f"error con el mismo texto; sale(n) del item y se trabaja(n) aparte", ctx.seco)
        if not ctx.seco:
            x["otros_shorts"] = [s for s in x.get("otros_shorts") or [] if s not in fuera]
            ctx.reg.setdefault("fuera_de_rafaga", {}).update({s: ctx.ahora for s in fuera})
    return {g: v for g, v in por.items() if g not in vivos}


PR_REF_RE = re.compile(r"(?i)(?:\bPR\s*#?\s*|/pull/)(\d{2,6})\b")
PASO_A_MANO_RE = re.compile(
    r"(?i)\btinker\b|\ba mano\b|escritura en producci[oó]n|\brun-task\b|no es (?:un )?(?:problema|bug|error) de c[oó]digo|"
    r"no hay nada que desplegar|\b(?:hay que|falta|faltan) (?:cerrar|borrar|pasar|actualizar|correr|ejecutar|limpiar|"
    r"cargar|configurar|rotar|activar)\b")


def espera_fuera_del_encargo(ctx, x):
    """28-nov: por qué otro encargo no arreglaría lo que un encargo cerró sin PR (o None): su conclusión nombra un PR que
    sigue abierto (CHAT-4Z: «ya lo cubre tu PR #1413») o pide un paso a mano (5H y GW: 34 entregas de Instagram trabadas
    que hay que cerrar con tinker). Del 27 al 28-nov se relanzaron así 13 encargos y ninguno trajo PR."""
    texto = x.get("conclusion")
    if texto is None and x.get("encargo"):
        try:
            texto = str(((ctx.m.encargo_info(x["encargo"]) or {}).get("entrega") or {}).get("texto") or "")
        except Exception:
            texto = ""
    texto = str(texto or "")
    for p in dict.fromkeys(int(v) for v in PR_REF_RE.findall(texto)):
        try:
            v = json.loads(ctx.m.gh("pr", "view", str(p), "-R", MONO, "--json", "state") or "{}")
        except Exception:
            continue
        if str(v.get("state") or "").upper() == "OPEN":
            return f"espera el PR #{p}, que sigue abierto"
    m = PASO_A_MANO_RE.search(texto)
    if m:
        return f"pide un paso a mano: «{limpio(texto[max(0, m.start() - 100):m.end() + 100], 220)}»"
    return None


def relanzar(ctx, x, n, ultimo, n24):
    """El error sigue con el arreglo en producción: se reabre el issue y vuelve a la cola de encargos con la nota (o, después
    de RELANZA_MAX veces, al resumen de Juan)."""
    veces = int(x.get("relanzamientos") or 0)
    cuando = fecha_corta(ultimo)
    sin_pr = not (x.get("cierre") or {}).get("prs")
    if RED_RE.search(str(x.get("titulo") or "")) and sin_pr:
        # 26-nov: red o timeout del navegador que un encargo ya miró sin encontrar causa en el backend (CHAT-52, -5S, -5N,
        # -5Q y -4W: «corte de red del cliente»). Otro encargo no cambia nada: se apaga en los fronts.
        x["estado"], x["actualizado"] = "ruido", ctx.ahora
        x["motivo"] = (f"red o timeout del navegador que sigue ({n24} ev. en 24 h, último {cuando}); el encargo de #{n} no "
                       "encontró causa en el backend: se apaga en los fronts")
        log(f"{x['clave']}: {x['motivo']}", ctx.seco)
        return
    if sin_pr and x.get("cerrado_sin_pr"):
        espera = espera_fuera_del_encargo(ctx, x)
        if espera:
            x["estado"], x["digest"], x["actualizado"] = "juan", "pendiente", ctx.ahora
            x["motivo"] = (f"sigue en Sentry ({n24} ev. en 24 h, último {cuando}) y otro encargo no lo arregla: el de #{n} "
                           f"terminó sin PR y {espera}")
            log(f"{x['clave']}: {x['motivo']} → al resumen de Juan", ctx.seco)
            return
    if veces >= RELANZA_MAX:
        x["estado"], x["digest"], x["actualizado"] = "juan", "pendiente", ctx.ahora
        x["motivo"] = f"sigue en Sentry ({n24} ev. en 24 h, último {cuando}) después de {veces + 1} encargos de #{n}"
        log(f"{x['clave']}: {x['motivo']} → al resumen de Juan", ctx.seco)
        return
    x["reaparecio"] = sorted(set(x.get("reaparecio") or []) | {n})
    x["relanzamientos"], x["actualizado"] = veces + 1, ctx.ahora
    x["relanzado_at"] = ctx.ahora   # 26-nov: cerrar_sin_pr compara con el encargo para ver si el relanzamiento salió
    if sin_pr:   # 28-nov: no hubo arreglo que desplegar; antes decía «después del arreglo … en producción»
        x["motivo"] = f"sigue en Sentry después de cerrarse #{n} sin PR ({n24} ev. en 24 h, último {cuando})"
        comentario = (f"Sentry sigue registrando este error después de que el issue se cerró sin PR ({n24} eventos en 24 h, "
                      f"el último el {cuando}). La revisión activa de Sentry de Jerry lo vuelve a tomar ({veces + 1}.ª vez).")
    else:
        x["motivo"] = f"sigue en Sentry después del arreglo de #{n} en producción ({n24} ev. en 24 h, último {cuando})"
        comentario = (f"Sentry sigue registrando este error con el arreglo ya en producción ({n24} eventos en 24 h, el último "
                      f"el {cuando}). La revisión activa de Sentry de Jerry lo vuelve a tomar ({veces + 1}.ª vez).")
    x.pop("cierre", None)
    x.pop("conclusion", None)
    if x.get("destino") == "issue":   # app del kanban: con el issue reabierto alcanza, lo vuelve a tomar el kanban
        x["estado"] = "issue"
    else:
        x["estado"], x["relanzar"] = "issue_encargo_pendiente", True
    if ctx.seco:
        log(f"{x['clave']}: {x['motivo']}: reabriría #{n} y volvería a {x['estado']}", True)
        return
    try:
        ctx.m.gh("issue", "reopen", str(n), "-R", MONO, "--comment", comentario)
    except Exception as e:
        log(f"{x['clave']}: no pude reabrir #{n} ({str(e)[:120]}); el encargo sale igual")
    log(f"{x['clave']}: {x['motivo']}: reabrí #{n} y vuelve a {x['estado']}")


def barrer(ctx):
    """23-nov: una vez por día, resuelve en Sentry los issues de producción que llevan BARRIDO_S sin eventos (la limpieza
    de la fase 0 de la revisión del 18-nov): lo que queda abierto en Sentry es lo que está pasando. Si algo vuelve,
    Sentry lo marca como regresión y entra como cualquier error. Como mucho 30 páginas de 100 por día."""
    hoy = dia_de(ctx.ahora)
    if (ctx.reg.get("barrido") or {}).get("ultimo") == hoy:
        return
    dias = BARRIDO_S // 86400
    q = dict(query=f"is:unresolved lastSeen:+{dias}d", environment=ENTORNO, project=-1, limit=100, statsPeriod="90d")
    if not ctx.m.puede_resolver():
        log(f"barrido: sin token de escritura ({TOKEN_ESCRITURA_F}) no resuelvo lo que lleva {dias} días sin eventos",
            ctx.seco)
        return
    if ctx.seco:
        n = len(ctx.m.sentry(f"/organizations/{ORG}/issues/", **q) or [])
        log(f"barrido: resolvería en Sentry lo que lleva {dias} días sin eventos (primera página: {n})", True)
        return
    hechos = set()
    for _ in range(30):
        ids = [str(i.get("id")) for i in (ctx.m.sentry(f"/organizations/{ORG}/issues/", **q) or []) if i.get("id")]
        ids = [i for i in ids if i not in hechos]   # la búsqueda de Sentry tarda en ver lo resuelto
        if not ids:
            break
        ctx.m.resolver_en_sentry(ids)
        hechos.update(ids)
    total = len(hechos)
    ctx.reg["barrido"] = {"ultimo": hoy, "resueltos": total, "at": ctx.ahora}
    guardar_json(REG_F, ctx.reg)
    log(f"barrido: resolví en Sentry {total} issues de producción sin eventos en {dias} días")


def pr_abierto(ctx, n, entrega):
    """26-nov: el número de un PR abierto que cierra el issue #n («Closes») o que nombra la entrega del encargo, o None."""
    d = json.loads(ctx.m.gh("issue", "view", str(n), "-R", MONO, "--json", "closedByPullRequestsReferences") or "{}")
    nums = [p.get("number") for p in d.get("closedByPullRequestsReferences") or []]
    txt = json.dumps(entrega.get("prs") or [], ensure_ascii=False) + " " + str(entrega.get("texto") or "")
    nums += [int(x) for x in re.findall(r"github\.com/Funnelchat20/Funnelchat/pull/(\d+)", txt, flags=re.I)]
    for p in dict.fromkeys(x for x in nums if x):
        v = json.loads(ctx.m.gh("pr", "view", str(p), "-R", MONO, "--json", "state") or "{}")
        if str(v.get("state") or "").upper() == "OPEN":
            return p
    return None


def cerrar_sin_pr(ctx):
    """26-nov (Juan: «sí, aplica a, b, c y d»): un encargo que terminaba sin PR (no era un bug de código, ya estaba
    arreglado, fue la caída del 23-nov…) dejaba el issue abierto y el item en «encargo» para siempre: revisar_cerrados solo
    mira los issues cerrados (~27 el 26-nov). Ahora, con el encargo terminado, el issue abierto y ningún PR abierto que lo
    cierre (ni enlazado ni en la entrega), Jerry lo cierra con la conclusión del encargo y sigue revisar_cerrados: si el
    error vuelve más de 1 h después, se reabre y se relanza; si calla 24 h, se resuelve en Sentry.
    También repara los relanzamientos que no salieron (hasta el 26-nov la clave repetía la del encargo viejo): si el
    encargo es anterior al relanzamiento y el error sigue, vuelve a la cola; si ya calló 24 h, se cierra otra vez."""
    hechos = 0
    for k, x in list(ctx.reg["items"].items()):
        n = (x.get("issue") or {}).get("n")
        if x.get("estado") != "encargo" or not x.get("encargo") or not n:
            continue
        if hechos >= CIERRA_POR_PASADA:
            log(f"quedan issues de encargos terminados para la próxima pasada (CIERRA_POR_PASADA={CIERRA_POR_PASADA})",
                ctx.seco)
            break
        info = ctx.m.encargo_info(x["encargo"])
        if info.get("estado") != "terminado":
            continue
        try:
            est, _ = estado_issue(ctx, n)
            if est != "OPEN":
                continue
            if x.get("relanzado_at") and float(info.get("creado_at") or 0) < float(x["relanzado_at"]):
                ultimo, _, _ = ultimo_en_sentry(ctx, x)
                if not ultimo:
                    continue
                if ctx.ahora - ultimo < GRACIA_DEPLOY_S:
                    x["estado"], x["relanzar"] = "issue_encargo_pendiente", True
                    x["motivo"] = (f"el relanzamiento del {fecha_corta(x['relanzado_at'])} no salió (encargo.py devolvió el "
                                   f"encargo viejo {x['encargo']}); vuelve a la cola")
                    log(f"{k}: {x['motivo']}", ctx.seco)
                    continue
                que = f"sin eventos desde el {fecha_corta(ultimo)}"
                texto = (f"Jerry vuelve a cerrar este issue: Sentry no registra el error desde el {fecha_corta(ultimo)}. Si "
                         "vuelve más de 1 h después de este cierre, lo reabre y lo encarga de nuevo; si pasan 24 h sin "
                         "eventos, lo resuelve en Sentry.")
            else:
                ent = info.get("entrega") or {}
                if pr_abierto(ctx, n, ent):
                    continue   # se cierra con el merge
                que = "el encargo terminó sin PR"
                concl = limpio(ent.get("texto") or "", 1500) or "(el encargo no dejó texto de entrega)"
                texto = (f"Jerry cierra este issue: el encargo {x['encargo']} de la revisión activa de Sentry terminó sin un "
                         f"PR que lo cierre.\n\nConclusión del encargo:\n\n> {concl}\n\nSi Sentry vuelve a registrar el "
                         "error más de 1 h después de este cierre, Jerry reabre el issue y lo vuelve a encargar; si pasan "
                         "24 h sin eventos, lo resuelve en Sentry.")
            for dato in datos_personales(texto, tuple(str(g) for g in x.get("gids") or ())):
                texto = texto.replace(dato, "#")
            if ctx.seco:
                log(f"{k}: cerraría #{n} ({que})", True)
                continue
            ctx.m.gh("issue", "close", str(n), "-R", MONO, "--reason", "not planned", "--comment", texto)
            x["cerrado_sin_pr"], x["actualizado"] = ctx.ahora, ctx.ahora
            if que == "el encargo terminó sin PR":   # 28-nov: relanzar la lee (espera_fuera_del_encargo)
                x["conclusion"] = concl
            hechos += 1
            log(f"{k}: cerré #{n} ({que}); revisar_cerrados mira si el error vuelve")
        except Exception as e:
            log(f"{k}: no pude revisar el issue #{n} de su encargo terminado ({type(e).__name__}: {str(e)[:160]}); sigo",
                ctx.seco)
    if not ctx.seco:
        guardar_json(REG_F, ctx.reg)


def revisar_cerrados(ctx):
    """23-nov (Juan: «apenas llegue un error resolverlo para que ni siquiera lleguen issues de Sentry»): para cada item
    cuyo issue se cerró, espera a que el arreglo esté en producción y mira Sentry. Si sigue, relanzar; si calla
    GRACIA_DEPLOY_S, lo resuelve en Sentry (con el token de escritura) y queda «resuelto»."""
    puede = ctx.m.puede_resolver()
    sin_token = 0
    for k, x in list(ctx.reg["items"].items()):
        if x.get("estado") not in ("encargo", "issue", "issue_cerrado") or not (x.get("issue") or {}).get("n"):
            continue
        n = x["issue"]["n"]
        try:
            est, cerrado = estado_issue(ctx, n)
            if est != "CLOSED":
                continue
            desde = arreglo_en_produccion(ctx, x, n, cerrado)
            if desde is None:
                continue
            por = ultimos_por_gid(ctx, x)
            if isinstance(x.get("rafaga"), dict):
                por = separar_de_rafaga(ctx, x, n, por, desde)
            if x.get("otros_shorts"):
                por = separar_gemelos(ctx, x, n, por, desde)
            ultimo = max((u for u, _ in por.values()), default=0.0)
            n24, gids = sum(c for _, c in por.values()), list(por)
            # 26-nov: cerrado sin PR (no hubo deploy que esperar): alcanza con 24 h sin eventos y 1 h desde el cierre
            if ultimo and not (x.get("cierre") or {}).get("prs"):
                quieto = ctx.ahora - ultimo >= GRACIA_DEPLOY_S and ctx.ahora - desde >= MARGEN_DEPLOY_S
            else:
                quieto = ctx.ahora - max(desde, ultimo) >= GRACIA_DEPLOY_S
            if ultimo > desde + MARGEN_DEPLOY_S:
                relanzar(ctx, x, n, ultimo, n24)
            elif quieto:
                if not puede:
                    sin_token += 1
                    x["motivo"] = f"#{n} arreglado en producción y sin eventos: falta resolverlo en Sentry (sin token)"
                elif ctx.seco:
                    log(f"{k}: #{n} arreglado en producción y sin eventos desde {fecha_corta(ultimo)}: lo resolvería "
                        f"en Sentry", True)
                else:
                    ctx.m.resolver_en_sentry(gids)
                    x["estado"], x["resuelto"], x["actualizado"] = "resuelto", ctx.ahora, ctx.ahora
                    x["motivo"] = f"#{n} arreglado en producción; resuelto en Sentry el {fecha_corta(ctx.ahora)}"
                    log(f"{k}: {x['motivo']}")
        except Exception as e:
            log(f"{k}: no pude revisar el cierre de #{n} ({type(e).__name__}: {str(e)[:160]}); sigo", ctx.seco)
    if sin_token:
        log(f"{sin_token} arreglados en producción esperan el token de escritura de Sentry para resolverse "
            f"({TOKEN_ESCRITURA_F})", ctx.seco)
    if not ctx.seco:
        guardar_json(REG_F, ctx.reg)


def pendientes_encargo(ctx):
    for k, x in sorted(ctx.reg["items"].items(), key=lambda kv: (0 if kv[1].get("semilla") else 1, kv[1].get("creado") or 0)):
        if x.get("estado") == "issue_encargo_pendiente" and x.get("issue"):
            try:   # R1: un item roto no frena la pasada (ni la semilla, ni Sentry, ni el resumen)
                it = item_de_registro(ctx, k)
                if not issue_ya_cerrado(ctx, it):
                    lanzar_encargo(ctx, it)
                guardar_item(ctx, it)
            except Exception as e:
                log(f"{k}: no pude relanzar su encargo ({type(e).__name__}: {str(e)[:160]}); sigo", ctx.seco)


def semilla(ctx):
    """La sección 3 del informe, en orden. Cada una se procesa una vez (las que esperan turno de issue, de nuevo)."""
    hechas = 0
    for n, sem in enumerate(SEMILLA, 1):
        k = clave_de(sem["shorts"])
        prev = ctx.reg["items"].get(k)
        revisar = prev and prev.get("estado") in ("duplicado", "inactivo", "no_encontrado") and \
            ctx.ahora - (prev.get("actualizado") or 0) > REVISAR_S
        if prev and prev.get("estado") not in ("pendiente_issue", None) and not revisar:
            hechas += 1
            continue
        if prev and prev.get("estado") == "pendiente_issue" and ctx.dia["issues"] >= ISSUES_MAX_DIA:
            continue
        try:
            it = detalle_semilla(ctx.m, sem)
        except Exception as e:
            log(f"semilla {n} {k}: no pude leer Sentry ({str(e)[:160]}); sigo en la próxima pasada", ctx.seco)
            continue
        if prev and prev.get("clasif"):
            it["clasif"] = prev["clasif"]
        if not it["shorts"]:
            it["estado"], it["motivo"] = "no_encontrado", "Sentry no tiene esos short ids"
            log(f"semilla {n} {k}: Sentry no tiene {', '.join(it['no_encontrados'])}", ctx.seco)
            guardar_item(ctx, it)
            continue
        if it["no_encontrados"]:
            log(f"semilla {n} {k}: Sentry no tiene {', '.join(it['no_encontrados'])}; sigo con el resto", ctx.seco)
        if it["estado_sentry"] != "unresolved" or ctx.ahora - it["ultimo"] > INACTIVO_S:
            it["estado"] = "inactivo"
            it["motivo"] = ("resuelto o archivado en Sentry" if it["estado_sentry"] != "unresolved" else
                            f"sin eventos desde {fecha_corta(it['ultimo'])}")
            log(f"semilla {n} {k}: no lo tomo, {it['motivo']}", ctx.seco)
            guardar_item(ctx, it)
            hechas += 1
            continue
        r = procesar(ctx, it)
        if r not in ("espera", "error"):
            hechas += 1
    ctx.reg["semilla"] = {"hechas": hechas, "total": len(SEMILLA)}
    return hechas


def pendientes_issue(ctx):
    for k, x in sorted(ctx.reg["items"].items(), key=lambda kv: kv[1].get("creado") or 0):
        if x.get("estado") == "pendiente_issue" and not x.get("semilla"):
            if ctx.dia["issues"] >= ISSUES_MAX_DIA:
                return
            procesar(ctx, item_de_registro(ctx, k))


def reclasificar(ctx, it, x):
    """¿Se vuelve a clasificar un item que quedó como ruido o para Juan? Sí, si creció 5 veces. Si Sentry lo marca escalando,
    solo cuando la última clasificación no lo vio escalar o ya pasó RECLASIFICA_ESCALANDO_S. 23-nov (Juan: «haz los
    arreglos»): mientras Sentry lo marcaba «escalating» se reclasificaba en cada pasada; MOBILE-APP-F se clasificó 6 veces
    en un día, alternando entre ruido e infraestructura, y CHAT-9M pasó de infraestructura a issue a la tercera."""
    if it["count24"] >= 5 * max(1, int(x.get("count24") or 0)):
        return True
    if "escalando" not in it["flags"]:
        return False
    if x.get("clasif_escalando") is False:   # escaló después de la última clasificación
        return True
    return ctx.ahora - (x.get("clasif_at") or x.get("actualizado") or 0) > RECLASIFICA_ESCALANDO_S


def en_ventana(r, t):
    return r["desde"] - RAFAGA_VENTANA_S <= t <= r["hasta"] + RAFAGA_VENTANA_S and \
        max(r["hasta"], t) - min(r["desde"], t) <= RAFAGA_SPAN_S


def juntar_rafaga(ctx, grupo):
    """La cabeza (el de más peso, como prioridad) con los demás en sus shorts, gids y permalinks; los conteos sumados."""
    cab = min(grupo, key=prioridad)
    otros = [it for it in grupo if it is not cab]
    titulos = {it["shorts"][0]: limpio(it.get("titulo_crudo"), 100) for it in [cab] + otros}
    for it in otros:
        for c in ("shorts", "gids", "permalinks"):
            cab[c] = list(cab.get(c) or []) + list(it.get(c) or [])
        for c in ("count24", "total", "usuarios24", "usuarios"):
            cab[c] = int(cab.get(c) or 0) + int(it.get(c) or 0)
        cab["flags"] = set(cab.get("flags") or ()) | set(it.get("flags") or ())
        cab["sin_manejar"] = bool(cab.get("sin_manejar") or it.get("sin_manejar"))
    cab["primero"] = min(it["primero"] for it in grupo)
    cab["ultimo"] = max(it["ultimo"] for it in grupo)
    cab["rafaga"] = {"desde": cab["primero"], "hasta": max(it["primero"] for it in grupo), "creada": ctx.ahora,
                     "titulos": titulos}
    log(f"ráfaga de {cab['app']}: {len(grupo)} issues nuevos nacieron entre el {fecha_corta(cab['rafaga']['desde'])} y el "
        f"{fecha_corta(cab['rafaga']['hasta'])}: van juntos en {cab['clave']} ({', '.join(cab['shorts'])})", ctx.seco)
    return cab


def sumar_a_rafaga(ctx, x, it):
    s0 = it["shorts"][0]
    log(f"{s0} ({it['proyecto']}, nació el {fecha_corta(it['primero'])}): se suma a la ráfaga de {x['clave']}"
        + (f" (#{x['issue']['n']})" if (x.get("issue") or {}).get("n") else ""), ctx.seco)
    if ctx.seco:
        return
    r = x["rafaga"]
    for s, g, pl in zip(it["shorts"], it["gids"], list(it.get("permalinks") or []) + [""] * len(it["shorts"])):
        if s not in (x.get("shorts") or []):
            x.setdefault("shorts", []).append(s)
            x.setdefault("gids", []).append(g)
            x.setdefault("permalinks", []).append(pl)
    r["desde"], r["hasta"] = min(r["desde"], it["primero"]), max(r["hasta"], it["primero"])
    r.setdefault("titulos", {})[s0] = limpio(it.get("titulo_crudo"), 100)
    x["actualizado"] = ctx.ahora


def agrupar_rafagas(ctx, nuevos):
    """26-nov (Juan: «aplica a, b, c y d»): los issues nuevos de una misma app que nacen juntos (RAFAGA_MIN o más, a menos
    de RAFAGA_VENTANA_S uno de otro) son casi siempre una sola causa. La caída de conversations del 23-nov (un deploy sin
    APP_KEY, 17:06-17:30 UTC) fueron 28 issues nuevos en 33 minutos, y ~17 encargos diagnosticaron lo mismo, uno por
    issue. Van en un solo item (la cabeza, con los demás en sus shorts): un issue y un encargo que busca la causa común. Uno
    que nace después dentro de la ventana de una ráfaga viva se suma a ella. Lo que sigue fallando después del cierre sale
    aparte (separar_de_rafaga). Devuelve (nuevos, cuántos se sumaron a una ráfaga que ya estaba)."""
    fuera = ctx.reg.get("fuera_de_rafaga") or {}
    cabezas = [x for x in ctx.reg["items"].values() if isinstance(x.get("rafaga"), dict)
               and x.get("estado") in ACTIVOS_RAFAGA and ctx.ahora - (x["rafaga"].get("creada") or 0) <= RAFAGA_EDAD_S]
    out, sueltos, sumados = [], [], 0
    for it in nuevos:
        if not it.get("_nuevo") or it["shorts"][0] in fuera or not it.get("primero") or \
                ctx.ahora - it["primero"] > RAFAGA_EDAD_S:
            out.append(it)
            continue
        cab = next((x for x in cabezas if x.get("app") == it["app"] and en_ventana(x["rafaga"], it["primero"])), None)
        if cab is not None:
            sumar_a_rafaga(ctx, cab, it)
            sumados += 1
            continue
        sueltos.append(it)
    por_app = {}
    for it in sueltos:
        por_app.setdefault(it["app"], []).append(it)
    for lista in por_app.values():
        lista.sort(key=lambda i: i["primero"])
        grupo = []
        for it in lista + [None]:
            if it is not None and grupo and it["primero"] - grupo[-1]["primero"] <= RAFAGA_VENTANA_S and \
                    it["primero"] - grupo[0]["primero"] <= RAFAGA_SPAN_S:
                grupo.append(it)
                continue
            if len(grupo) >= RAFAGA_MIN:
                out.append(juntar_rafaga(ctx, grupo))
            else:
                out.extend(grupo)
            grupo = [it] if it is not None else []
    return out, sumados


def de_sentry(ctx):
    """Los issues de hoy en Sentry: ruido, umbral, ya conocidos y, los que quedan, en orden de prioridad."""
    try:
        cands = recolectar(ctx.m, ctx.ahora)
    except Exception as e:
        log(f"no pude leer Sentry: {str(e)[:200]}", ctx.seco)
        return
    reglas, cent = reglas_ruido(), ruido_centinela()
    sem_shorts = {s for x in SEMILLA for s in x["shorts"]}
    ruido, bajo, conocidos, nuevos, huellas = {}, 0, 0, [], {}
    for it in cands:
        r = es_ruido(it, reglas, cent, sem_shorts)
        if r:
            ruido[r] = ruido.get(r, 0) + 1
            if not ctx.seco:
                ctx.reg["ruido"][it["shorts"][0]] = {"regla": r, "ts": ctx.ahora, "titulo": limpio(it["titulo_crudo"], 120),
                                                     "count24": it["count24"]}
            continue
        it["umbral"] = pasa_umbral(it)
        if not it["umbral"]:
            bajo += 1
            continue
        s0 = it["shorts"][0]
        k = conocido(ctx.reg, s0)
        h = huella_de(it) if k is None and not GENERICO_RE.search(it.get("titulo_crudo") or "") else None
        if h and h in huellas:   # R4: el mismo error con otro short en esta misma pasada: se suma al primero
            huellas[h].setdefault("otros_shorts", []).append(s0)
            conocidos += 1
            continue
        if h:
            huellas[h] = it
        if k is None and h and s0 not in (ctx.reg.get("fuera_de_rafaga") or {}):   # 28-nov: salvo los que se separaron
            gemelo = next((kk for kk, xx in ctx.reg["items"].items() if xx.get("huella") == h), None)
            if gemelo:   # R4: mismo error (proyecto + título normalizado) con otro short: se suma, no se abre otro
                xx = ctx.reg["items"][gemelo]
                if s0 not in (xx.get("otros_shorts") or []) and not ctx.seco:
                    xx.setdefault("otros_shorts", []).append(s0)
                conocidos += 1
                continue
        if k is None:
            if s0 in sem_shorts:   # la semilla todavía no llegó a ese: lo procesa ella, con su grupo
                conocidos += 1
                continue
            it["_nuevo"] = True   # 26-nov: candidato a ráfaga
            nuevos.append(it)
            continue
        x = ctx.reg["items"][k]
        viejo = ctx.ahora - (x.get("actualizado") or 0)
        if "regresion" in it["flags"] and x.get("issue") and (viejo > 86400 or x.get("estado") == "resuelto"):
            # volvió después de tener issue: un item nuevo (duplicado() mira si ese issue sigue abierto)
            it["clave"] = f"{s0}#{sum(1 for kk in ctx.reg['items'] if kk.split('#')[0] == s0) + 1}"
            nuevos.append(it)
        elif x.get("estado") == "juan" and (x.get("issue") or {}).get("n"):
            # 28-nov: lo que ya se trabajó (issue, encargos) y subió a Juan no se vuelve a clasificar. 5H y GW subieron a
            # las 02:23 y la misma pasada los volvió a clasificar por crecer 5 veces: duplicado() vio el encargo viejo y
            # quedaron en «duplicado», fuera del resumen. seguir_juan avisa si siguen.
            conocidos += 1
        elif x.get("estado") in ("ruido", "juan") and not x.get("semilla") and reclasificar(ctx, it, x):
            it["clave"] = k
            it.pop("clasif", None)
            nuevos.append(it)
        elif x.get("estado") in ("duplicado", "inactivo", "no_encontrado") and viejo > REVISAR_S and not x.get("semilla"):
            it["clave"] = k
            nuevos.append(it)
        else:
            conocidos += 1
    nuevos, sumados = agrupar_rafagas(ctx, nuevos)
    conocidos += sumados
    nuevos.sort(key=prioridad)
    log(f"Sentry: {len(cands)} issues de producción en 24 h; ruido {sum(ruido.values())} "
        f"({', '.join(f'{k} {v}' for k, v in sorted(ruido.items(), key=lambda kv: -kv[1]))}); bajo el umbral {bajo}; "
        f"ya conocidos {conocidos}; para revisar {len(nuevos)}", ctx.seco)
    lote = nuevos[:EVALUA_POR_PASADA]
    if len(nuevos) > len(lote):
        log(f"quedan {len(nuevos) - len(lote)} para las próximas pasadas (EVALUA_POR_PASADA={EVALUA_POR_PASADA})", ctx.seco)
    try:
        buscar_github(ctx, lote)
    except Exception as e:
        log(f"la búsqueda de GitHub falló ({str(e)[:160]}): cada uno se verifica por separado", ctx.seco)
    for it in lote:
        procesar(ctx, it)


def juan_baja(ctx):
    """26-nov (Juan: «sí, aplica a, b, c y d»): lo de importancia baja que quedaba «para Juan» no salía en el resumen ni
    lo trabajaba nadie (45 el 26-nov). Si lleva BAJA_QUIETO_S sin eventos, se resuelve en Sentry. Si sigue, va a issue y
    encargo con el cupo que sobra: uno por pasada, al final de la pasada, sin encargos esperando en la cola y con lugar en
    los topes. La red y los timeouts del navegador (RED_RE) no: eso se apaga en los fronts."""
    items = ctx.reg["items"]
    puede = ctx.m.puede_resolver()
    hay_cola = any(x.get("estado") in ("issue_encargo_pendiente", "pendiente_issue") for x in items.values())
    cands = sorted(((k, x) for k, x in items.items() if x.get("estado") == "juan" and x.get("digest") == "pendiente"
                    and (x.get("clasif") or {}).get("importancia") == "baja" and not x.get("semilla")
                    and not x.get("relanzamientos") and not x.get("baja_encargo")),
                   key=lambda kv: -int(kv[1].get("count24") or 0))
    mirados = sin_token = 0
    lanzado = False
    for k, x in cands:
        if mirados >= BAJA_POR_PASADA:
            break
        if ctx.ahora - float(x.get("baja_visto") or 0) < BAJA_REVISA_S:
            continue
        try:
            ultimo, n24, gids = ultimo_en_sentry(ctx, x)
        except Exception as e:
            log(f"{k}: no pude mirarlo en Sentry ({type(e).__name__}: {str(e)[:120]}); sigo", ctx.seco)
            continue
        mirados += 1
        if not ultimo:   # Sentry no lo devolvió: no se decide con eso
            continue
        if not ctx.seco:
            x["baja_visto"] = ctx.ahora
        if ctx.ahora - ultimo >= BAJA_QUIETO_S:
            if not puede:
                sin_token += 1
            elif ctx.seco:
                log(f"{k}: importancia baja y sin eventos desde el {fecha_corta(ultimo)}: lo resolvería en Sentry", True)
            else:
                ctx.m.resolver_en_sentry(gids)
                x["estado"], x["resuelto"], x["actualizado"] = "resuelto", ctx.ahora, ctx.ahora
                x["motivo"] = f"importancia baja y sin eventos desde el {fecha_corta(ultimo)}: resuelto en Sentry"
                log(f"{k}: {x['motivo']}")
            continue
        if lanzado or hay_cola or RED_RE.search(str(x.get("titulo") or "")):
            continue
        app = (x.get("clasif") or {}).get("app")
        if app not in APPS or ctx.dia["issues"] >= ISSUES_MAX_DIA:
            continue
        try:
            it = item_de_registro(ctx, k)
            if tope_encargo(ctx, it):
                continue
            it["baja_encargo"] = ctx.ahora
            it["motivo"] = f"importancia baja que sigue en Sentry ({n24} ev. en 24 h): a encargo con el cupo que sobra"
            lanzado = True
            if not it.get("issue"):
                if ctx.seco:
                    log(f"{k}: {it['motivo']}: crearía el issue «{titulo_issue(it)}» y lanzaría el encargo", True)
                    continue
                it["issue"] = crear_issue(ctx, it)
                ctx.dia["issues"] += 1
                log(f"{k}: {it['motivo']}: issue #{it['issue']['n']} creado")
            lanzar_encargo(ctx, it)
            guardar_item(ctx, it)
        except Exception as e:
            log(f"{k}: no pude pasarlo a encargo ({type(e).__name__}: {str(e)[:160]}); sigo", ctx.seco)
    if sin_token:
        log(f"{sin_token} de importancia baja llevan {BAJA_QUIETO_S // 86400} días sin eventos y esperan el token de "
            f"escritura de Sentry para resolverse ({TOKEN_ESCRITURA_F})", ctx.seco)
    if not ctx.seco:
        guardar_json(REG_F, ctx.reg)


# ================================================================ resumen de Juan

def texto_resumen(ctx, items):
    def renglon(x):
        c = x.get("clasif") or {}
        tipo = ETIQUETA_TIPO.get(c.get("tipo"), c.get("tipo"))
        if c.get("tipo") == "codigo":
            tipo = (f"código de {c.get('app')} (ya cubierto)" if x.get("cubierto") else
                    f"código de {c.get('app')} (solo contigo)" if c.get("app") in APPS else "código fuera del monorepo")
        link = (x.get("permalinks") or [""])[0]
        cub = f" — {x['cubierto']}" if x.get("cubierto") else (f" — {limpio(x['motivo'], 200)}" if x.get("motivo") else "")
        if x.get("sigue"):   # 23-nov: ya se avisó y sigue fallando
            cub += f" — SIGUE: {x['sigue']}"
        return (f"- {tipo} · {clave_de(x.get('shorts') or [x['clave']])}: {c.get('resumen') or x.get('titulo')}{cub} "
                f"({x.get('count24', 0)} ev. en 24 h, {x.get('total', 0)} en total) {link}").strip()

    orden = sorted(items, key=lambda x: (0 if x.get("semilla") else 1, IMPORTANCIAS.index((x.get("clasif") or {}).get(
        "importancia", "media")) if (x.get("clasif") or {}).get("importancia") in IMPORTANCIAS else 1, -(x.get("count24") or 0)))
    lineas = [renglon(x) for x in orden[:RESUMEN_MAX]]
    hoy = dia_de(ctx.ahora)
    auto = [x for x in ctx.reg["items"].values() if x.get("issue") and x.get("issue", {}).get("n")
            and dia_de(x.get("creado") or 0) == hoy]
    enc = [x for x in auto if x.get("encargo")]
    t = ["Jerry 2.0 · Sentry: lo que necesita tu decisión (revisión activa de Sentry, resumen del día).", *lineas]
    if len(orden) > RESUMEN_MAX:
        t.append(f"- y {len(orden) - RESUMEN_MAX} más (sentry-activo.py estado, en hermes).")
    solo_issue = [x for x in auto if x.get("destino") == "issue"]
    if solo_issue:
        t.append("Issues de apps del kanban (nova, super-agents, wha-link) que nadie toma solo: "
                 + ", ".join("#" + str(x["issue"]["n"]) for x in solo_issue[:10]) + " (lanzar_issues.py o a mano).")
    if auto:
        t.append(f"Además hoy, solos: {len(auto)} issues ({', '.join('#' + str(x['issue']['n']) for x in auto[:10])}) y "
                 f"{len(enc)} encargos; los PRs te llegan cuando terminen.")
    t.append("Lo que se arregla y llega a producción lo resuelve Jerry en Sentry; esto necesita tu decisión.")
    return "\n".join(t)


def seguir_juan(ctx):
    """23-nov: lo que se le avisó a Juan y SEGUIR_JUAN_S después sigue con eventos en Sentry (en las últimas 24 h) vuelve al
    resumen con «SIGUE». Se mira cuando el resumen está por salir."""
    for x in ctx.reg["items"].values():
        d = x.get("digest")
        if x.get("estado") != "juan" or not d or d == "pendiente":
            continue
        try:
            avisado = datetime.strptime(str(d), "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp()
        except ValueError:
            continue
        if ctx.ahora - avisado < SEGUIR_JUAN_S:
            continue
        try:
            ultimo, n24, _ = ultimo_en_sentry(ctx, x)
        except Exception as e:
            log(f"{x.get('clave')}: no pude ver si sigue en Sentry ({str(e)[:120]})", ctx.seco)
            continue
        if n24 and ultimo > avisado:
            x["digest"], x["count24"] = "pendiente", n24
            x["sigue"] = f"avisado el {datetime.fromtimestamp(avisado, timezone.utc):%d/%m}, {n24} ev. en 24 h"
            x["avisado_juan"] = avisado


def resumen(ctx, forzar=False):
    """Un WhatsApp por día a Juan, desde las RESUMEN_HORA_UTC, con lo que necesita su decisión (si hay algo)."""
    hoy = dia_de(ctx.ahora)
    if forzar or (hora_de(ctx.ahora) >= RESUMEN_HORA_UTC and (ctx.reg.get("resumen") or {}).get("ultimo") != hoy):
        seguir_juan(ctx)
    items = [x for x in ctx.reg["items"].values() if x.get("estado") == "juan" and x.get("digest") == "pendiente"
             and ((x.get("clasif") or {}).get("importancia") != "baja" or x.get("semilla") or x.get("relanzamientos"))]
    if not items:
        return None
    if not forzar and (hora_de(ctx.ahora) < RESUMEN_HORA_UTC or (ctx.reg.get("resumen") or {}).get("ultimo") == hoy):
        return None
    texto = texto_resumen(ctx, items)
    if ctx.seco:
        log(f"resumen para Juan (sale a las {RESUMEN_HORA_UTC} UTC, uno por día):\n{texto}", True)
        return texto
    try:
        ok = ctx.m.avisar_juan(texto, f"sentry-activo:resumen:{hoy}")
    except Exception as e:
        log(f"no pude dejarle el resumen a Juan: {str(e)[:160]}")
        return None
    if ok:
        ctx.reg["resumen"] = {"ultimo": hoy, "items": len(items), "at": ctx.ahora}
        for x in items:
            x["digest"] = hoy
            x.pop("sigue", None)
        guardar_json(REG_F, ctx.reg)
        log(f"resumen del día para Juan: {len(items)} renglones")
    return texto


# ================================================================ entrada

def podar(reg, ahora):
    reg["ruido"] = {k: v for k, v in (reg.get("ruido") or {}).items()
                    if isinstance(v, dict) and ahora - (v.get("ts") or 0) < RUIDO_GUARDA_S}
    reg["fuera_de_rafaga"] = {k: v for k, v in (reg.get("fuera_de_rafaga") or {}).items() if ahora - float(v or 0) < RUIDO_GUARDA_S}


def pasada(m, seco=False, clasificar_en_seco=False):
    if OFF_F.exists() or (STATE / "stop-all").exists():
        if seco:
            log("apagado (state/sentry-activo-off o state/stop-all)", True)
        return None
    reg = cargar_registro()
    ctx = Ctx(m, reg, seco, clasificar_en_seco)
    podar(reg, ctx.ahora)
    if seco:
        log(f"topes de hoy: issues {ctx.dia['issues']}/{ISSUES_MAX_DIA}, encargos {ctx.dia['encargos']}/{SENTRY_MAX_DIA} "
            f"(a la vez {encargos_vivos(ctx)}/{SENTRY_A_LA_VEZ}), clasificaciones {ctx.dia['clasificaciones']}/"
            f"{CLASIFICA_MAX_DIA}", True)
    cerrar_sin_pr(ctx)      # 26-nov: antes de revisar_cerrados (y repara los relanzamientos que no salieron)
    revisar_cerrados(ctx)   # 23-nov: antes de la cola, así lo que vuelve a encargo sale en esta misma pasada
    pendientes_encargo(ctx)
    semilla(ctx)
    pendientes_issue(ctx)
    de_sentry(ctx)
    juan_baja(ctx)          # 26-nov: al final, con el cupo que sobra
    resumen(ctx, forzar=seco)
    try:
        barrer(ctx)
    except Exception as e:
        log(f"barrido: falló ({type(e).__name__}: {str(e)[:160]}); vuelve mañana o en la próxima pasada", seco)
    if not seco:
        guardar_json(REG_F, reg)
    return ctx


def probar(m, short):
    """Arma todo para un issue de Sentry y lo imprime (clasifica con Claude), sin escribir nada."""
    reg = cargar_registro()
    ctx = Ctx(m, reg, True, clasificar_en_seco=True)
    sem = next((x for x in SEMILLA if short in x["shorts"]), None)
    it = detalle_semilla(m, sem or {"shorts": [short], "app": "", "tipo": "", "resumen": "", "nota": "", "arreglo": ""})
    if not sem:
        it.pop("semilla", None)
        it["fuente"] = "sentry"
        it["app"] = PROYECTO_APP.get(it["proyecto"], "fuera")
    if not it["shorts"]:
        print(f"Sentry no tiene {short}")
        return
    print("===== DUPLICADO\n" + (duplicado(ctx, it) or "no"))
    print("===== EVIDENCIA\n" + evidencia(ctx, it))
    it["clasif"] = clasificar(ctx, it)
    print("===== CLASIFICACIÓN\n" + json.dumps(it["clasif"], ensure_ascii=False, indent=1))
    if not it["clasif"] or it["clasif"].get("pendiente"):
        return
    print("===== DESTINO\n" + destino(ctx, it))
    print("===== ISSUE\n" + titulo_issue(it) + "\n" + ", ".join(etiquetas(it)) + "\n\n" + cuerpo_issue(ctx, it))
    it["issue"] = {"n": 0, "url": "https://github.com/Funnelchat20/Funnelchat/issues/0"}
    print("===== ENCARGO\n" + titulo_encargo(it) + "\n\n" + texto_encargo(it))


def estado():
    reg = cargar_registro()
    por = {}
    for x in reg["items"].values():
        por.setdefault(x.get("estado"), []).append(x)
    print(f"día {reg['dia']} · resumen {reg.get('resumen')} · semilla {reg.get('semilla')}")
    for e, xs in sorted(por.items(), key=lambda kv: str(kv[0])):
        print(f"== {e} ({len(xs)})")
        for x in xs:
            iss = f" #{x['issue']['n']}" if x.get("issue") else ""
            print(f"  {x['clave']}{iss} {x.get('encargo') or ''} {(x.get('clasif') or {}).get('resumen') or x.get('titulo') or ''}"
                  f"{' · ' + x['motivo'] if x.get('motivo') else ''}"[:220])
    print(f"ruido anotado (14 días): {len(reg.get('ruido') or {})}")


def main(argv):
    if "estado" in argv:
        return estado()
    m = Mundo()
    if "--probar" in argv:
        i = argv.index("--probar") + 1
        return probar(m, argv[i] if i < len(argv) else "")
    seco = "--seco" in argv
    if not seco:
        STATE.mkdir(parents=True, exist_ok=True)
        lock = open(STATE / "sentry-activo.lock", "w")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return None
    pasada(m, seco=seco, clasificar_en_seco="--clasificar" in argv)


if __name__ == "__main__":
    main(sys.argv[1:])
