#!/usr/bin/env python3
"""Centinela, nivel 6 (infraestructura): cada 5 min mira los logs de AWS de producción, sin agentes ni LLM.

La clave (usuario IAM `jerry`) solo lee CloudWatch Logs: las métricas, RDS, SQS, Lambda y ElastiCache le dan AccessDenied.
Por eso todo sale de los logs:
- Funciones de Vapor/Lambda de producción, el Forge de communities y ECS: timeouts, caídas por memoria, la base que rechaza
  conexiones o no responde, bloqueos, Redis, SQS, throttling de AWS y PHP Fatal. Cada señal se compara con lo normal de esa
  función, porque hay ruido de fondo constante (por ejemplo, RedisException en la cola de conversations).
- Funciones con mucho tráfico que dejan de recibir invocaciones 10 min seguidos (webhooks cortados, Lambda sin capacidad).
- Aurora (RDSOSMetrics, el monitoreo mejorado de flows, contacts-tags-messages y personal-assistant): capacidad (ACU) y CPU
  sostenidas, reinicios y bases que dejan de mandar datos. Logs de error de RDS: [ERROR] y reinicios.
- Alarmas P1/P2 que ya tiene AWS (las entregan las Lambdas alarm-notifier-*): se reenvían. Las P3 no: son ~100 por día.
Avisa en #infra (🔴 con mención a Juan, 🟡 sin mención), avisa cuando se normaliza y deja cada aviso en el informe (hallazgo).
Mira la última ventana de 5 min que terminó hace al menos 2 min (los logs llegan con atraso). Estado en
~/pipeline/state/centinela-aws.json. Lo corre el timer fischer-centinela-aws. Solo lectura (aws_ro). Logs Insights escanea
~1,7 GB por hora: unos US$ 6 por mes. `--probar [min]`: calcula e imprime sin avisar ni guardar (opcional: ventana en minutos).
22-oct: una vez por día, conteos de lo que Sentry no ve nunca (CONTADORES), con umbral. `--probar --contadores [h]`: solo
esos conteos sobre las últimas h horas (24 por defecto), impresos.
"""
import fcntl, json, re, sys, time
from datetime import datetime, timezone
from pathlib import Path

HOME = Path.home()
ST = HOME / "pipeline" / "state"
EST_F = ST / "centinela-aws.json"
sys.path.insert(0, str(HOME / ".hermes" / "scripts"))
sys.path.insert(1, str(HOME / "pipeline"))
import aws_ro as aws  # noqa: E402

PROBAR = "--probar" in sys.argv
VENTANA_S, ATRASO_S, MAX_ATRAS_S = 300, 120, 900   # si estuvo parado, no mira más de 15 min hacia atrás
QUIETAS = 3              # ventanas seguidas bajo la mitad del umbral para dar algo por normalizado
ALFA = 0.05              # lo normal de cada señal: promedio móvil por ventana (~100 min de memoria)
VECES_NORMAL = 4         # con ruido de fondo, una señal avisa recién al cuadruplicar lo normal
SILENCIO_MIN = 100       # el silencio se vigila solo en funciones con al menos tantas invocaciones por ventana
SILENCIO_VENTANAS = 2
GRUPOS_CADA_S = 6 * 3600
OTROS = {"/aws/lambda/zapi-webhook-production", "/aws/lambda/meta-webhook-production", "/aws/lambda/hotmart-microservice-prod",
         "/aws/lambda/hotmart-microservice-ingest-prod", "/aws/lambda/hotmart-microservice-watchdog-prod",
         "/ec2/communities-api-production/laravel-log", "/ec2/sync-group-api-production/laravel-log", "/ecs/ai-agent-api-python",
         "/ecs/ai-agent-api-python-worker", "/ecs/nova-mcp-tool", "/ecs/personal-assistant"}
# señal: (qué pasa, textos que la delatan, umbral 🟡, umbral 🔴 con mención o None), por grupo y ventana de 5 min
SENALES = {
    "timeout": ("timeouts de la función", ("Task timed out after",), 3, 20),
    "caida": ("la función se cae (memoria o runtime)", ("Runtime exited with error", "Runtime.OutOfMemory", "Allowed memory size of"), 3, 20),
    "db_llena": ("la base rechaza conexiones («Too many connections»)", ("Too many connections",), 1, 10),
    "db_caida": ("no llega a la base de datos", ("SQLSTATE[HY000] [2002]", "MySQL server has gone away", "Lost connection to MySQL server",
                                                 "SQLSTATE[08006]"), 5, 30),
    "db_bloqueos": ("bloqueos en la base (deadlocks, lock wait)", ("Deadlock found", "Lock wait timeout exceeded"), 20, None),
    "redis": ("Redis falla", ("RedisException", "read error on connection", "Redis server went away", "OOM command not allowed",
                              "READONLY You can't write"), 10, 200),
    "sqs": ("SQS falla", ("SqsException", "AWS.SimpleQueueService"), 10, 200),
    "throttling": ("AWS frena las llamadas (throttling)", ("Rate exceeded", "ThrottlingException", "TooManyRequestsException"), 10, 100),
    "php_fatal": ("PHP Fatal error", ("PHP Fatal error",), 5, None),
    "rds_error": ("[ERROR] en el log de la base", ("[ERROR]",), 1, None),
    "rds_reinicio": ("la base se reinició", ("ready for connections",), 1, 1),
}
SOLO_RDS = {"rds_error", "rds_reinicio"}   # solo en los logs de error de RDS (en las apps esos textos significan otra cosa)
PATRONES = sorted({p for _, ps, _, _ in SENALES.values() for p in ps})
QUERY = ('fields @message | stats sum(strcontains(@message, "REPORT RequestId")) as inv, '
         + ", ".join(f"sum(strcontains(@message, {json.dumps(p)})) as p{i}" for i, p in enumerate(PATRONES)) + " by @log | limit 10000")
# 22-oct: lo que Sentry no ve nunca, contado una vez por día sobre el día UTC anterior: (qué es, grupos, texto, umbral en 24 h).
# Umbrales iniciales sobre lo medido el 22-oct (pending 255 en 3 días, overflow 64.377 en 3 días con 33 dueños, timeouts de
# Lambda 107 en 4 días que en el front se ven solo como «Network Error»): revisarlos después de una semana.
LOG_COMMUNITIES = "/ec2/communities-api-production/laravel-log"
CONTADORES = {
    "campana_pendiente": ("action-processor.plan.pending_campaign_changes_apply_failed (columna sin migrar)", (LOG_COMMUNITIES,),
                          "pending_campaign_changes_apply_failed", 20),
    "lead_overflow": ("lead-scoring.buffer.overflow", (LOG_COMMUNITIES,), "lead-scoring.buffer.overflow", 5000),
    "accion_fallida": ("action-processor.action.failed", (LOG_COMMUNITIES,), "action-processor.action.failed", 100),
    "max_reintentos": ("*.max-retries-exceeded", (LOG_COMMUNITIES,), "max-retries-exceeded", 50),
    "timeout_communities": ("timeouts de Lambda (REPORT … Status: timeout) en communities-api",
                            ("/aws/lambda/vapor-communities-api-production",), "Status: timeout", 10),
    "timeout_conversations": ("timeouts de Lambda (REPORT … Status: timeout) en conversations-api",
                              ("/aws/lambda/vapor-conversations-api-production",), "Status: timeout", 10),
}
DEADLOCK_JOBS, DEADLOCK_UMBRAL = ("participant-lid-reconcile", "wid-backfill", "mark-duplicates"), 50   # deadlock 1213 por job
CONTADORES_DESDE_MIN = 10   # el conteo del día anterior sale en la primera pasada desde las 00:10 UTC (los logs llegan tarde)
ALARMAS = {"ApproximateNumberOfMessagesVisible": "la cola de SQS acumula mensajes sin procesar",
           "ServerlessDatabaseCapacity": "la base está usando mucha capacidad", "ACUUtilization": "la base usa casi toda su capacidad",
           "CPUUtilization": "CPU alta", "Throttles": "Lambda rechaza invocaciones", "Errors": "errores de la función"}


def es_prod(n):
    if n.startswith("/aws/lambda/vapor-"):
        return "-production" in n
    if n.startswith("/aws/rds/cluster/") and n.endswith("/error"):
        return not re.search(r"test|restore|restaur", n)
    return n in OTROS


def corto(g):
    g = re.sub(r"^/aws/lambda/(vapor-)?", "", g)
    g = re.sub(r"^/aws/rds/cluster/(.+)/error$", r"base \1", g)
    g = re.sub(r"^/ec2/(.+)/laravel-log$", r"\1 (Forge)", g)
    return re.sub(r"^/ecs/(.+)$", r"\1 (ECS)", g)


def dur(seg):
    seg = int(seg)
    return f"{seg // 3600} h {seg % 3600 // 60} min" if seg >= 3600 else f"{seg // 60} min {seg % 60} s" if seg >= 60 else f"{seg} s"


def hora(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%H:%M")


def avisar(texto, mencion=True):
    if PROBAR:
        print(("[con mención] " if mencion else "[sin mención] ") + texto)
        return
    try:
        import fischer_discord as fd
        ch = json.loads((ST / "discord-channels.json").read_text())["infra"]
        fd.post(ch, texto, mention=fd.leer("specs").get("approver") if mencion else None)
    except Exception as e:
        print("no pude avisar:", e)


def anotar(titulo, detalle, impacto="Infraestructura de producción"):
    if PROBAR:
        return
    try:
        import hallazgo
        hallazgo.anotar("centinela-aws", titulo, detalle, "", impacto)
    except Exception as e:
        print("no pude anotar:", e)


def limpio(m):
    """Un renglón técnico de ejemplo para Discord: la clase del error y el mensaje del log, sin el SQL, valores entre comillas,
    números largos (teléfonos, ids) ni emails. Nunca el contexto del log, que puede traer datos de clientes."""
    m = m.strip()
    try:
        d = json.loads(m)
    except ValueError:
        d = None
    if isinstance(d, dict):
        ctx = d.get("context") if isinstance(d.get("context"), dict) else {}
        exc = ctx.get("exception") if isinstance(ctx.get("exception"), dict) else {}
        clase = ctx.get("error_class") or exc.get("class") or ""
        m = str(d.get("message") or "")
        if clase and clase not in m:
            m += f" ({clase})"
    m = re.split(r" \(Connection: |,? SQL: ", m)[0]
    m = re.sub(r"'[^']*'|\"[^\"]*\"", "'…'", m)
    m = re.sub(r"\d{6,}", "#", re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+", "<email>", m))
    m = re.sub(r"\s+", " ", m).strip()
    return m[:160] + ("…" if len(m) > 160 else "")


def ejemplo(g, patron, desde, hasta):
    try:
        ev = aws.eventos(g, desde, hasta, patron=json.dumps(patron), limite=1)
        return limpio(ev[0]["message"]) if ev else ""
    except Exception:
        return ""


def grupos_prod(est):
    """Grupos de logs de producción y de las alarmas P1/P2 (se vuelven a listar cada 6 h: aparecen funciones nuevas)."""
    g = est.get("_grupos") or {}
    if time.time() - g.get("ts", 0) > GRUPOS_CADA_S:
        todos = aws.grupos()
        g = {"ts": int(time.time()), "logs": sorted(n for n in todos if es_prod(n)),
             "alarmas": sorted(n for n in todos if re.match(r"/aws/lambda/alarm-notifier-p[12]-", n))}
        est["_grupos"] = g
    return g["logs"], g["alarmas"]


def senales(est, grupos, cuentas, desde, hasta, nuevos, verdes, recordar):
    """Cada señal de cada grupo se activa al pasar su umbral (o 4 veces lo normal) y se normaliza tras 3 ventanas quietas."""
    ss, ahora = est.setdefault("senales", {}), int(time.time())
    factor, mins = (hasta - desde) / VENTANA_S, round((hasta - desde) / 60)
    for k in [k for k in ss if k.split("|")[0] not in grupos or k.split("|")[-1] not in SENALES]:
        ss.pop(k)
    for g in grupos:
        c = cuentas.get(g, {})
        for s, (que, ps, u_am, u_rojo) in SENALES.items():
            if (s in SOLO_RDS) != g.startswith("/aws/rds/"):
                continue
            k, n = f"{g}|{s}", sum(c.get(p, 0) for p in ps)
            e = ss.get(k) or {"base": 0.0}
            tasa, piso = n / factor, VECES_NORMAL * e["base"]
            rojo = u_rojo is not None and tasa >= max(u_rojo, piso)
            normal = f" (lo normal: ~{e['base']:.0f})" if e["base"] >= 1 else ""
            act = e.get("activo")
            if act:
                act["total"] += n
                if rojo and act["nivel"] != "rojo":
                    act["nivel"] = "rojo"
                    nuevos.append(("rojo", f"- **{corto(g)}** · {que}, empeoró: {n} en {mins} min{normal}"))
                if tasa < max(u_am, piso) / 2:
                    act["quietas"] += 1
                    if act["quietas"] >= QUIETAS:
                        verdes.append(f"- **{corto(g)}** · {que}: se normalizó después de {dur(hasta - act['desde'])} ({act['total']} en total)")
                        e.pop("activo")
                else:
                    act["quietas"] = 0
                    if ahora - act["aviso"] >= 86400:
                        act["aviso"] = ahora
                        recordar.append(f"- **{corto(g)}** · {que}: sigue desde hace {dur(hasta - act['desde'])} ({act['total']} en total)")
            elif n and tasa >= max(u_am, piso):
                e["activo"] = {"desde": int(desde), "nivel": "rojo" if rojo else "amarillo", "total": n, "quietas": 0, "aviso": ahora}
                ej = ejemplo(g, max(ps, key=lambda p: c.get(p, 0)), desde, hasta)
                nuevos.append(("rojo" if rojo else "amarillo",
                               f"- **{corto(g)}** · {que}: {n} en {mins} min{normal}" + (f". Ej.: «{ej}»" if ej else "")))
            else:
                e["base"] = round(e["base"] + ALFA * (tasa - e["base"]), 3)
            if e.get("activo") or e["base"] >= 0.01:
                ss[k] = e
            else:
                ss.pop(k, None)


def silencio(est, grupos, cuentas, desde, hasta, nuevos, verdes):
    """Funciones con mucho tráfico que dejan de recibir invocaciones: webhooks cortados o Lambda sin capacidad."""
    ii, factor = est.setdefault("inv", {}), (hasta - desde) / VENTANA_S
    for g in [g for g in ii if g not in grupos]:
        ii.pop(g)
    vigilados = [g for g in grupos if g.startswith("/aws/lambda/") and not g.endswith("-cli")]
    callados = [g for g in vigilados if (ii.get(g) or {}).get("base", 0) >= SILENCIO_MIN and not cuentas.get(g, {}).get("inv")]
    if len(callados) > len([g for g in vigilados if (ii.get(g) or {}).get("base", 0) >= SILENCIO_MIN]) / 2:
        print(f"{len(callados)} funciones sin invocaciones a la vez: parece un atraso de CloudWatch Logs, no se evalúa el silencio")
        return
    for g in vigilados:
        tasa = cuentas.get(g, {}).get("inv", 0) / factor
        e = ii.setdefault(g, {"base": tasa, "ceros": 0})
        if tasa == 0 and e["base"] >= SILENCIO_MIN:
            e["ceros"] += 1
            if e["ceros"] == SILENCIO_VENTANAS:
                e["desde"] = int(desde) - VENTANA_S * (SILENCIO_VENTANAS - 1)
                nuevos.append(("rojo", f"- **{corto(g)}** dejó de recibir invocaciones hace ~{round((hasta - e['desde']) / 60)} min "
                                       f"(lo normal: ~{e['base']:.0f} cada 5 min)"))
        else:
            if e.get("desde"):
                verdes.append(f"- **{corto(g)}** volvió a recibir invocaciones después de {dur(hasta - e['desde'])}")
            e.pop("desde", None)
            e["ceros"] = 0
            e["base"] = round(e["base"] + ALFA * (tasa - e["base"]), 1)


def uptime_s(txt):
    m = re.match(r"(?:(\d+) days?, )?(\d+):(\d+):(\d+)", str(txt or ""))
    return int(m[1] or 0) * 86400 + int(m[2]) * 3600 + int(m[3]) * 60 + int(m[4]) if m else None


def aurora(est, desde, hasta, nuevos, verdes):
    """Monitoreo mejorado de Aurora (RDSOSMetrics, una muestra por minuto): capacidad y CPU sostenidas, reinicios y bases mudas."""
    muestras = {}
    for ev in aws.eventos("RDSOSMetrics", desde, hasta, limite=3000):
        try:
            d = json.loads(ev["message"])
        except ValueError:
            continue
        inst = d.get("instanceID") or ""
        if inst and "test" not in inst:
            muestras.setdefault(inst, []).append((ev["timestamp"], d))
    rr = est.setdefault("rds", {})
    for inst in sorted(set(rr) | set(muestras)):
        e = rr.setdefault(inst, {"mudas": 0})
        ms = [d for _, d in sorted(muestras.get(inst, []), key=lambda x: x[0])]
        if not ms:
            e["mudas"] += 1
            if e["mudas"] == 2:
                nuevos.append(("amarillo", f"- **base {inst}**: no llegan datos de su monitoreo hace ~10 min (¿está caída?)"))
            if e["mudas"] > 288:   # un día sin datos: la borraron o le apagaron el monitoreo
                rr.pop(inst)
            continue
        if e["mudas"] >= 2:
            verdes.append(f"- **base {inst}**: volvieron a llegar datos de su monitoreo")
        e["mudas"] = 0
        ups = [u for u in (uptime_s(d.get("uptime")) for d in ms) if u is not None]
        seq = ([e["uptime"]] if e.get("uptime") is not None else []) + ups
        if any(b < a - 120 for a, b in zip(seq, seq[1:])):
            nuevos.append(("rojo", f"- **base {inst}** se reinició (lleva {dur(ups[-1])} encendida)"))
        if ups:
            e["uptime"] = ups[-1]
        u = ms[-1]
        for clave, valores, u_am, u_rojo, que, etiqueta in (
                ("acu", [float(d.get("acuUtilization") or 0) for d in ms], 80, 95, "usa casi toda su capacidad máxima", "capacidad (ACU)"),
                ("cpu", [float((d.get("cpuUtilization") or {}).get("total") or 0) for d in ms], 90, None, "tiene la CPU al máximo", "CPU")):
            def sostenido(umbral):
                return sum(v >= umbral for v in valores) >= 0.8 * len(valores)
            act = e.get(clave)
            if sostenido(u_am):
                if act:
                    act["quietas"] = 0
                    continue
                e[clave] = {"desde": int(desde), "quietas": 0}
                detalle = f"{max(valores):.0f} %" + (f" ({u.get('serverlessDatabaseCapacity')} de {u.get('maxConfiguredAcu')} ACU)"
                                                     if clave == "acu" else "")
                nuevos.append(("rojo" if u_rojo is not None and sostenido(u_rojo) else "amarillo",
                               f"- **base {inst}** {que}: {detalle}, sostenido en la ventana"))
            elif act:
                act["quietas"] += 1
                if act["quietas"] >= QUIETAS:
                    verdes.append(f"- **base {inst}** · {etiqueta}: se normalizó después de {dur(hasta - act['desde'])}")
                    e.pop(clave)


def alarmas_aws(est, grupos_alarma, desde, hasta, nuevos):
    """Alarmas P1/P2 que ya tiene AWS: las Lambdas alarm-notifier-* dejan «[ok] delivered <alarma> (<recurso>)»."""
    vistas, ahora = est.setdefault("alarmas", {}), int(time.time())
    for g in grupos_alarma:
        prioridad = re.search(r"alarm-notifier-(p\d)-", g)[1].upper()
        for ev in aws.eventos(g, desde, hasta, patron='"delivered"', limite=200):
            m = re.search(r"delivered (\S+) \(([^)]*)\)", ev["message"])
            if not m or ahora - vistas.get(m[1], 0) < 1800:   # la misma alarma, como mucho una vez cada 30 min
                continue
            vistas[m[1]] = ahora
            que = next((v for k, v in ALARMAS.items() if k in m[1]), "")
            nuevos.append(("rojo" if prioridad == "P1" else "amarillo",
                           f"- AWS disparó la alarma **{m[1]}** ({prioridad}{', ' + que if que else ''})"))
    for k in [k for k, t in vistas.items() if ahora - t > 7 * 86400]:
        vistas.pop(k)


def contar(desde, hasta):
    """22-oct: conteos de CONTADORES, action.failed por failure_reason y deadlocks 1213 por job entre desde y hasta.
    Devuelve (conteos, motivos, deadlocks, bytes escaneados). Son ~0,5 GB por día del log de communities más las dos Lambdas."""
    grupos = sorted({g for _, gs, _, _ in CONTADORES.values() for g in gs})
    claves = list(CONTADORES)
    q = ("fields @message | stats " + ", ".join(f"sum(strcontains(@message, {json.dumps(CONTADORES[k][2])})) as c{n}"
                                                for n, k in enumerate(claves)) + " by @log | limit 100")
    filas, escaneado = aws.consulta(grupos, desde, hasta, q, espera_s=280)
    conteos = dict.fromkeys(claves, 0)
    for f in filas:
        g = f["@log"].split(":", 1)[-1]
        for n, k in enumerate(claves):
            if g in CONTADORES[k][1]:
                conteos[k] += int(float(f.get(f"c{n}") or 0))
    q = ('filter @message like "action-processor.action.failed" | parse @message /"failure_reason":"(?<motivo>[^"]{1,80})"/ '
         '| stats count() as n by motivo | sort n desc | limit 8')
    f1, b1 = aws.consulta([LOG_COMMUNITIES], desde, hasta, q, espera_s=280)
    q = ('filter @message like "1213" and @message like "Deadlock" | parse @message /(?<job>' + "|".join(DEADLOCK_JOBS)
         + ')/ | stats count() as n by job')
    f2, b2 = aws.consulta([LOG_COMMUNITIES], desde, hasta, q, espera_s=280)
    motivos = [(limpio(f.get("motivo") or "(sin failure_reason)"), int(float(f["n"]))) for f in f1]
    deadlocks = {f["job"]: int(float(f["n"])) for f in f2 if f.get("job")}
    return conteos, motivos, deadlocks, escaneado + b1 + b2


def texto_contadores(etiqueta, conteos, motivos, deadlocks):
    """Las líneas del aviso diario; ⚠ donde se pasa el umbral. Devuelve (texto, cuántos pasan el umbral)."""
    lineas, pasan = [], 0
    for k, (que, _, _, umbral) in CONTADORES.items():
        malo = conteos.get(k, 0) > umbral
        pasan += malo
        lineas.append(f"- {'⚠ ' if malo else ''}{que}: {conteos.get(k, 0):,} (umbral {umbral:,})".replace(",", "."))
        if k == "accion_fallida" and motivos:
            lineas.append("  por failure_reason: " + " · ".join(f"{m} {n}" for m, n in motivos[:5]))
    for job in DEADLOCK_JOBS:
        n = deadlocks.get(job, 0)
        pasan += n > DEADLOCK_UMBRAL
        lineas.append(f"- {'⚠ ' if n > DEADLOCK_UMBRAL else ''}deadlock 1213 en {job}: {n} (umbral {DEADLOCK_UMBRAL})")
    return f"📊 **Nivel 6, lo que Sentry no ve ({etiqueta})**:\n" + "\n".join(lineas), pasan


def contadores_dia(est, ahora):
    """Una vez por día, los conteos del día UTC anterior: aviso sin mención y hallazgo si algo pasa su umbral."""
    hoy0 = int(ahora // 86400 * 86400)
    dia = datetime.fromtimestamp(hoy0 - 86400, timezone.utc).strftime("%Y-%m-%d")
    if est.get("_contadores_dia") == dia or ahora - hoy0 < CONTADORES_DESDE_MIN * 60:
        return
    est["_contadores_dia"] = dia
    conteos, motivos, deadlocks, escaneado = contar(hoy0 - 86400, hoy0)
    texto, pasan = texto_contadores(f"{dia[8:10]}/{dia[5:7]}, 24 h", conteos, motivos, deadlocks)
    hist = est.setdefault("contadores", {})
    hist[dia] = {**conteos, **{f"deadlock_{j}": n for j, n in deadlocks.items()}}
    for k in sorted(hist)[:-7]:
        hist.pop(k)
    if pasan:   # 22-oct (operador): sin aviso los días en que todo está bajo su umbral
        avisar(texto, mencion=False)
        anotar(f"Nivel 6: {pasan} conteo(s) del {dia} pasan su umbral", re.sub(r"\*\*", "", texto))
    return escaneado


def main():
    if PROBAR and "--contadores" in sys.argv:   # 22-oct: prueba de los conteos diarios, sin estado ni avisos
        i = sys.argv.index("--contadores") + 1
        h = int(sys.argv[i]) if i < len(sys.argv) and sys.argv[i].isdigit() else 24
        hasta = int(time.time()) - ATRASO_S
        t0 = time.time()
        conteos, motivos, deadlocks, escaneado = contar(hasta - h * 3600, hasta)
        print(texto_contadores(f"últimas {h} h", conteos, motivos, deadlocks)[0])
        print(f"{escaneado / 1e9:.2f} GB escaneados en {time.time() - t0:.0f} s")
        return
    lock = open(ST / "centinela-aws.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return
    primera = not EST_F.exists()
    est = {} if primera else json.loads(EST_F.read_text())
    ahora = time.time()
    hasta = int((ahora - ATRASO_S) // VENTANA_S * VENTANA_S)
    desde = max(int(est.get("_hasta") or hasta - VENTANA_S), hasta - MAX_ATRAS_S)
    if PROBAR:
        i = sys.argv.index("--probar") + 1
        if i < len(sys.argv) and sys.argv[i].isdigit():
            desde = hasta - int(sys.argv[i]) * 60
    if hasta <= desde:
        return
    nuevos, verdes, recordar, notas = [], [], [], []
    try:
        grupos, grupos_alarma = grupos_prod(est)
        filas, escaneado = aws.consulta(grupos, desde, hasta, QUERY)
    except Exception as e:
        print(datetime.now(timezone.utc).isoformat(timespec="seconds"), "no pude leer AWS:", str(e)[:300])
        f = est.setdefault("_falla", {"desde": int(ahora), "n": 0})
        f["n"] += 1
        f["motivo"] = str(e)[:200]
        if f["n"] == 3:
            avisar(f"🟡 **Centinela de AWS**: no puedo leer los logs de AWS hace ~15 min ({f['motivo']}). Mientras tanto no hay "
                   "aviso de la base, Redis, SQS ni Lambda.", mencion=False)
        guardar(est, ahora)
        return
    if (est.pop("_falla", None) or {}).get("n", 0) >= 3:
        verdes.append("- el Centinela de AWS volvió a leer los logs")
    cuentas = {f["@log"].split(":", 1)[-1]: {"inv": int(float(f.get("inv") or 0)),
                                              **{p: int(float(f.get(f"p{i}") or 0)) for i, p in enumerate(PATRONES)}} for f in filas}
    senales(est, grupos, cuentas, desde, hasta, nuevos, verdes, recordar)
    silencio(est, grupos, cuentas, desde, hasta, nuevos, verdes)
    for nombre, paso in (("Aurora", lambda: aurora(est, desde, hasta, nuevos, verdes)),
                         ("alarmas", lambda: alarmas_aws(est, grupos_alarma, desde, hasta, nuevos))):
        try:
            paso()
        except Exception as e:
            notas.append(f"{nombre}: {str(e)[:150]}")
    if not PROBAR:   # 22-oct: conteos diarios de lo que Sentry no ve (una vez por día; si falla, se reintenta la pasada siguiente)
        try:
            escaneado += contadores_dia(est, ahora) or 0
        except Exception as e:
            # revisión 22-oct: hasta 3 intentos por día. Con una falla fija cada pasada volvía a escanear ~2 GB y, con espera_s
            # de 280 s por consulta, podía tener tomado el lock y saltear las pasadas normales del nivel 6
            f = est.get("_contadores_falla") or {}
            f = f if f.get("dia") == est.get("_contadores_dia") else {"dia": est.get("_contadores_dia"), "n": 0}
            f["n"] += 1
            est["_contadores_falla"] = f
            if f["n"] < 3:
                est.pop("_contadores_dia", None)
            notas.append(f"conteos diarios (intento {f['n']} de 3): {str(e)[:150]}")
    rojos = [l for nivel, l in nuevos if nivel == "rojo"]
    amarillos = [l for nivel, l in nuevos if nivel != "rojo"]
    for _, linea in nuevos:
        texto = re.sub(r"\*\*|^- ", "", linea)
        anotar(texto[:120], f"{texto} Ventana {hora(desde)}–{hora(hasta)} UTC.")
    if primera:
        bases = len(est.get("rds", {}))
        texto = (f"🛰️ **Centinela de AWS (nivel 6) activo**: cada 5 min mira {len(grupos)} grupos de logs de producción, {bases} "
                 f"bases Aurora y {len(grupos_alarma)} notificador(es) de alarmas P1/P2.")
        if nuevos:
            texto += "\nYa estaba pasando:\n" + "\n".join(l for _, l in nuevos)
        avisar(texto, mencion=False)
    else:
        if rojos:
            avisar("🔴 **Infraestructura (AWS)**:\n" + "\n".join(rojos))
        partes = [t + "\n".join(ls) for t, ls in (("🟡 **Infraestructura (AWS)**:\n", amarillos), ("🟢 **Se normalizó (AWS)**:\n", verdes),
                                                  ("⏳ **Sigue pasando (AWS)**:\n", recordar)) if ls]
        if partes:
            avisar("\n\n".join(partes), mencion=False)
    est["_hasta"] = hasta
    hoy = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    c = est.get("_costo") if (est.get("_costo") or {}).get("dia") == hoy else {"dia": hoy, "gb": 0.0}
    c["gb"] = round(c["gb"] + escaneado / 1e9, 3)
    est["_costo"] = c
    guardar(est, ahora)
    if not PROBAR:
        import externos   # causas externas para el Centinela: historial de lo que estuvo activo
        externos.foto()
    activas = sum(1 for e in est.get("senales", {}).values() if e.get("activo"))
    print(datetime.now(timezone.utc).isoformat(timespec="seconds"), f"ventana {hora(desde)}–{hora(hasta)}", f"{len(grupos)} grupos",
          f"{escaneado / 1e6:.0f} MB (hoy {c['gb']} GB)", f"activas: {activas}",
          f"avisos: {len(nuevos)} nuevos, {len(verdes)} normalizados" if nuevos or verdes else "",
          ("notas: " + "; ".join(notas)) if notas else "")


def guardar(est, ahora):
    if PROBAR:
        return
    est["_ultima"] = int(ahora)
    t = EST_F.with_suffix(".tmp")
    t.write_text(json.dumps(est, ensure_ascii=False, indent=1))
    t.replace(EST_F)


if __name__ == "__main__":
    main()
