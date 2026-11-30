#!/usr/bin/env python3
"""Centinela, alarmas de AWS (31-oct): cada minuto mira las alarmas centinela-* y los eventos de AWS, y avisa en #infra.

- Alarmas: DescribeAlarms con prefijo `centinela-` (las creó el operador el 31-oct; inventario y umbrales en
  _archivo/alertas-aws-31oct/). P1 = algo caído o a minutos de caerse: 🔴 con mención a Juan. P2 = degradación que pide acción
  el mismo día: 🟡 sin mención. Al volver a OK avisa 🟢 con la duración. Una P1 que sigue en ALARM se recuerda cada 2 h.
  Una alarma que pasa más de 2 h sin datos avisa una vez (dimensión rota o recurso borrado).
- Eventos que no son métricas (failover y reinicios de Aurora, instancias detenidas, tareas de ECS caídas, mantenimiento de
  AWS Health, certificados por vencer): EventBridge los deja en los grupos de logs /funnelchat/eventos-aws/p1 y /p2.
- Resumen diario a las 13:00 UTC (8:00 en Bogotá): «todo bien» o lo que no lo está: alarmas centinela por estado, todas las
  alarmas de la cuenta en ALARM, eventos de las últimas 24 h y las métricas clave de RESUMEN con su semáforo.
Estado en ~/pipeline/state/centinela-alarmas.json. Lo corre el timer fischer-centinela-alarmas. Solo lectura (aws_ro).
`--probar`: imprime sin avisar ni guardar. `--resumen`: arma el resumen diario ahora.
"""
import fcntl, json, re, sys, time
from datetime import datetime, timezone
from pathlib import Path

HOME = Path.home()
ST = HOME / "pipeline" / "state"
EST_F = ST / "centinela-alarmas.json"
sys.path.insert(0, str(HOME / ".hermes" / "scripts"))
sys.path.insert(1, str(HOME / "pipeline"))
import aws_ro as aws  # noqa: E402

PROBAR = "--probar" in sys.argv
PREFIJO = "centinela-"
GRUPOS_EVENTOS = {"P1": "/funnelchat/eventos-aws/p1", "P2": "/funnelchat/eventos-aws/p2"}
RECORDAR_P1_S = 2 * 3600
SIN_DATOS_S = 2 * 3600
HORA_RESUMEN = 13                      # UTC
EVENTOS_ATRAS_MAX_S = 3600             # si estuvo parado, no mira más de 1 h de eventos hacia atrás
ESTADO_ES = {"OK": "bien", "ALARM": "en alarma", "INSUFFICIENT_DATA": "sin datos"}
# Instancias EC2 de producción (la clave no puede listar EC2): para nombrar las del evento de cambio de estado
INSTANCIAS = {"i-057a5a5d8192540c7": "cli-communities-api", "i-0db37a84871a09839": "ai-agent-python-api",
              "i-0e9447af68c8e9ac3": "filemanager", "i-0723921c11f2247b4": "n8n", "i-083c0cb5f774831c2": "funnelchat-hq",
              "i-0de8e627ea3d5a0bd": "redirect", "i-078c15d6791bfa5eb": "jumpbox-vapor"}
# Métricas del resumen diario (día UTC anterior): centinela-resumen.json, junto a este script. Cada ítem trae sus consultas de
# GetMetricData y reglas por serie (la etiqueta de la serie contiene `serie`, o «*»): sentido alto|bajo|ignorar, umbrales ojo y mal.
RESUMEN_F = Path(__file__).with_name("centinela-resumen.json")


def hora(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%H:%M")


def dur(seg):
    seg = int(seg)
    if seg >= 2 * 86400:
        return f"{seg // 86400} días {seg % 86400 // 3600} h"
    return f"{seg // 3600} h {seg % 3600 // 60} min" if seg >= 3600 else f"{seg // 60} min" if seg >= 60 else f"{seg} s"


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
        hallazgo.anotar("centinela-alarmas", titulo, detalle, "", impacto)
    except Exception as e:
        print("no pude anotar:", e)


def alarmas(**filtro):
    out, tok = [], None
    while True:
        cuerpo = dict(filtro, MaxRecords=100, AlarmTypes=["MetricAlarm", "CompositeAlarm"])
        if tok:
            cuerpo["NextToken"] = tok
        r = aws.cw("DescribeAlarms", **cuerpo)
        out += r.get("MetricAlarms", []) + r.get("CompositeAlarms", [])
        tok = r.get("NextToken")
        if not tok:
            return out


def contexto(a):
    """La descripción de la alarma trae un JSON (como las P2/P3 de Ana): severity, service, note, resource_name."""
    try:
        c = json.loads(a.get("AlarmDescription") or "{}")
    except ValueError:
        c = {"note": a.get("AlarmDescription") or ""}
    sev = c.get("severity") or (re.match(r"centinela-(P\d)-", a["AlarmName"], re.I) or [None, "P2"])[1].upper()
    return sev, c


def valores(a):
    """«valores 763, 700, 640 · umbral 600» a partir de StateReasonData."""
    try:
        d = json.loads(a.get("StateReasonData") or "{}")
    except ValueError:
        d = {}
    vs = d.get("recentDatapoints") or []
    def f(x):
        return f"{x:,.0f}".replace(",", ".") if abs(x) >= 100 else f"{x:.2f}".rstrip("0").rstrip(".")
    partes = []
    if vs:
        partes.append("valores " + ", ".join(f(v) for v in vs[-5:]))
    if d.get("threshold") is not None:
        partes.append("umbral " + f(d["threshold"]))
    return " · ".join(partes) or (a.get("StateReason") or "")[:160]


def linea_alarma(a, sev, c):
    quien = c.get("resource_name") or c.get("service") or ""
    nota = c.get("note") or ""
    return f"- **{a['AlarmName']}**{' (' + quien + ')' if quien else ''}: {nota} ({valores(a)})"


def revisar_alarmas(est, ahora, rojos, amarillos, verdes, recordar):
    vistas = est.setdefault("alarmas", {})
    actuales = alarmas(AlarmNamePrefix=PREFIJO)
    nombres = set()
    for a in actuales:
        n = a["AlarmName"]; nombres.add(n)
        sev, c = contexto(a)
        estado, desde = a["StateValue"], float(a.get("StateUpdatedTimestamp") or ahora)
        v = vistas.get(n) or {"estado": None}
        if estado == "ALARM" and v["estado"] != "ALARM":
            (rojos if sev == "P1" else amarillos).append(linea_alarma(a, sev, c))
            v.update(alarma_desde=desde, recordada=ahora)
            if sev == "P1":
                anotar(f"AWS: {n}", f"{c.get('note', '')} ({valores(a)}) desde {hora(desde)} UTC.")
        elif estado == "ALARM" and sev == "P1" and ahora - v.get("recordada", ahora) >= RECORDAR_P1_S:
            recordar.append(f"- **{n}** sigue en alarma hace {dur(ahora - v.get('alarma_desde', desde))} ({valores(a)})")
            v["recordada"] = ahora
        elif estado == "OK" and v["estado"] == "ALARM":
            verdes.append(f"- **{n}** volvió a la normalidad después de {dur(ahora - v.get('alarma_desde', desde))}")
        if estado == "INSUFFICIENT_DATA" and ahora - desde >= SIN_DATOS_S and not v.get("sin_datos_avisada"):
            amarillos.append(f"- **{n}** lleva {dur(ahora - desde)} sin datos: el recurso se borró o la métrica cambió de nombre")
            v["sin_datos_avisada"] = True
        elif estado != "INSUFFICIENT_DATA":
            v.pop("sin_datos_avisada", None)
        v["estado"], v["sev"] = estado, sev
        vistas[n] = v
    for n in set(vistas) - nombres:
        vistas.pop(n)
    return actuales


def texto_evento(ev):
    fuente, tipo, d = ev.get("source", ""), ev.get("detail-type", ""), ev.get("detail") or {}
    if fuente == "aws.rds":
        return f"Aurora **{d.get('SourceIdentifier', '?')}**: {d.get('Message', tipo)}"
    if fuente == "aws.ec2" and "State-change" in tipo:
        iid = d.get("instance-id", "?")
        return f"EC2 **{INSTANCIAS.get(iid, iid)}** pasó a **{d.get('state', '?')}**"
    if fuente == "aws.ecs":
        cont = ", ".join(f"{x.get('name')} salió con {x.get('exitCode')}" for x in d.get("containers", []) if x.get("exitCode"))
        return (f"ECS **{d.get('group', '?')}**: tarea detenida ({d.get('stoppedReason') or d.get('stopCode') or 'sin motivo'}"
                f"{'; ' + cont if cont else ''})")
    if fuente == "aws.health":
        desc = ((d.get("eventDescription") or [{}])[0].get("latestDescription") or "").strip().split("\n")[0][:300]
        ent = ", ".join(e.get("entityValue", "") for e in (d.get("affectedEntities") or [])[:5])
        ini = d.get("startTime", "")
        return (f"AWS Health **{d.get('service', '')} · {d.get('eventTypeCode', tipo)}**"
                f"{' (' + ent + ')' if ent else ''}{' desde ' + ini if ini else ''}: {desc}")
    if tipo == "AWS API Call via CloudTrail":
        quien = ((d.get("userIdentity") or {}).get("arn") or "").split("/")[-1]
        rp = d.get("requestParameters") or {}
        sobre = rp.get("functionName") or rp.get("name") or rp.get("queueUrl", "").split("/")[-1] or rp.get("uUID") or ""
        return f"**{d.get('eventName', '?')}** sobre **{sobre}**{' por ' + quien if quien else ''}"
    if fuente == "aws.acm":
        return f"Certificado **{d.get('CommonName', '?')}** vence en {d.get('DaysToExpiry', '?')} días"
    return f"{fuente} · {tipo}: {', '.join(ev.get('resources') or [])[:200]}"


def revisar_eventos(est, ahora, rojos, amarillos):
    e = est.setdefault("eventos", {"hasta": int(ahora) - 300, "vistos": {}, "dia": []})
    desde = max(e["hasta"], int(ahora) - EVENTOS_ATRAS_MAX_S)
    hasta = int(ahora) - 5
    for sev, grupo in GRUPOS_EVENTOS.items():
        try:
            evs = aws.eventos(grupo, desde, hasta, limite=200)
        except RuntimeError as err:
            if "ResourceNotFound" in str(err):
                continue
            raise
        for x in evs:
            try:
                ev = json.loads(x["message"])
            except ValueError:
                continue
            if ev.get("id") in e["vistos"]:
                continue
            e["vistos"][ev.get("id")] = int(ahora)
            t = texto_evento(ev)
            (rojos if sev == "P1" else amarillos).append("- " + t)
            e["dia"].append([int(ahora), sev, t[:200]])
            if sev == "P1":
                anotar(f"AWS: {re.sub(r'[*]', '', t)[:100]}", re.sub(r"[*]", "", t))
    e["hasta"] = hasta
    e["vistos"] = {k: t for k, t in e["vistos"].items() if ahora - t < 2 * 86400}
    e["dia"] = [x for x in e["dia"] if ahora - x[0] < 86400]


def resumen(est, ahora, centinelas):
    hoy = datetime.fromtimestamp(ahora, timezone.utc).strftime("%d-%m")
    mal, ojo, bien = [], [], []
    por_estado, urgente = {}, False
    for a in centinelas:
        por_estado.setdefault(a["StateValue"], []).append(a["AlarmName"])
        if a["StateValue"] == "ALARM":
            sev, c = contexto(a)
            urgente |= sev == "P1"
            (mal if sev == "P1" else ojo).append(f"- **{a['AlarmName']}** ({sev}) en alarma: {c.get('note', '')[:140]}")
    sin = por_estado.get("INSUFFICIENT_DATA", [])
    if sin:
        ojo.append(f"- {len(sin)} alarma(s) centinela sin datos: {', '.join(sorted(sin)[:6])}{'…' if len(sin) > 6 else ''}")
    otras = [a for a in alarmas(StateValue="ALARM") if not a["AlarmName"].startswith(PREFIJO)
             and not re.search(r"-test\b|-test-|staging|ephemeral|canary", a["AlarmName"])]
    for a in sorted(otras, key=lambda a: a.get("StateUpdatedTimestamp") or 0):
        hace = dur(ahora - float(a.get("StateUpdatedTimestamp") or ahora))
        ojo.append(f"- alarma vieja **{a['AlarmName']}** en alarma hace {hace}"
                   f"{' (no avisa a nadie)' if not a.get('AlarmActions') else ''}")
    for t, sev, txt in (est.get("eventos") or {}).get("dia", []):
        urgente |= sev == "P1"
        (mal if sev == "P1" else ojo).append(f"- {hora(t)} UTC {txt}")
    try:
        items = json.loads(RESUMEN_F.read_text())
    except (OSError, ValueError) as e:
        items = []
        ojo.append(f"- no pude leer {RESUMEN_F.name}: {str(e)[:100]}")
    fin = int(ahora // 86400 * 86400)
    for it in items:
        try:
            r = aws.cw("GetMetricData", StartTime=fin - 86400, EndTime=fin, MetricDataQueries=it["queries"])
        except Exception as e:
            ojo.append(f"- {it['etiqueta']}: no pude leer la métrica ({str(e)[:80]})")
            continue
        peor, textos, hubo = "bien", [], False
        for res in r.get("MetricDataResults", []):
            lab, vals = res.get("Label") or res.get("Id"), res.get("Values") or []
            regla = next((g for g in it["reglas"] if g["serie"] == "*" or g["serie"].lower() in lab.lower()), None)
            if not vals or not regla or regla["sentido"] == "ignorar":
                continue
            hubo = True
            v = max(vals) if regla["sentido"] == "alto" else min(vals)
            if regla["sentido"] == "alto":
                nivel = "mal" if v >= regla["mal"] else "ojo" if v >= regla["ojo"] else "bien"
            else:
                nivel = "mal" if v < regla["mal"] else "ojo" if v < regla["ojo"] else "bien"
            peor = max(peor, nivel, key=["bien", "ojo", "mal"].index)
            textos.append((nivel, v, regla.get("nombre") or lab))
        if not hubo:
            ojo.append(f"- {it['etiqueta']}: sin datos de ayer")
            continue
        def num(v):
            return f"{v:,.0f}".replace(",", ".") if abs(v) >= 100 else f"{v:.2f}".rstrip("0").rstrip(".")
        if peor == "bien":
            sentido = next((g["sentido"] for g in it["reglas"] if g["sentido"] != "ignorar"), "alto")
            n, v, nom = (max if sentido == "alto" else min)(textos, key=lambda x: x[1])
            linea = f"{num(v)}{it.get('unidad', '')}" + (f" ({nom})" if len(textos) > 1 else "")
        else:
            malos = [(v, nom) for n, v, nom in textos if n != "bien"]
            linea = "; ".join((f"{nom}: " if len(textos) > 1 else "") + f"{num(v)}{it.get('unidad', '')}" for v, nom in malos)
        {"mal": mal, "ojo": ojo, "bien": bien}[peor].append(f"- {it['etiqueta']}: {linea}")
    total = len(centinelas)
    ok = len(por_estado.get("OK", []))
    if not mal and not ojo:
        cab = f"✅ **AWS {hoy}: todo bien.** {ok}/{total} alarmas centinela en OK, sin eventos en 24 h."
    else:
        cab = (f"{'🔴' if mal else '🟡'} **AWS {hoy}: {len(mal) + len(ojo)} cosa(s) para mirar.** "
               f"{ok}/{total} alarmas centinela en OK.")
    partes = [cab]
    if mal:
        partes.append("**Mal:**\n" + "\n".join(mal))
    if ojo:
        partes.append("**Ojo:**\n" + "\n".join(ojo))
    if bien:
        partes.append("**Bien:**\n" + "\n".join(bien))
    return "\n\n".join(partes), urgente


def main():
    lock = open(ST / "centinela-alarmas.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return
    primera = not EST_F.exists()
    est = {} if primera else json.loads(EST_F.read_text())
    ahora = time.time()
    rojos, amarillos, verdes, recordar, notas = [], [], [], [], []
    centinelas = []
    try:
        centinelas = revisar_alarmas(est, ahora, rojos, amarillos, verdes, recordar)
    except Exception as e:
        notas.append(f"alarmas: {str(e)[:200]}")
    try:
        revisar_eventos(est, ahora, rojos, amarillos)
    except Exception as e:
        notas.append(f"eventos: {str(e)[:200]}")
    if primera:
        avisar(f"🛰️ **Centinela de alarmas de AWS activo**: cada minuto mira {len(centinelas)} alarmas centinela-* y los eventos "
               f"de AWS (Aurora, EC2, ECS, Health, certificados). Resumen diario a las {HORA_RESUMEN}:00 UTC."
               + ("\nYa estaba pasando:\n" + "\n".join(rojos + amarillos) if rojos or amarillos else ""), mencion=bool(rojos))
    else:
        if rojos:
            avisar("🔴 **AWS**:\n" + "\n".join(rojos))
        partes = [t + "\n".join(ls) for t, ls in (("🟡 **AWS**:\n", amarillos), ("🟢 **Se normalizó (AWS)**:\n", verdes),
                                                  ("⏳ **Sigue en alarma (AWS)**:\n", recordar)) if ls]
        if partes:
            avisar("\n\n".join(partes), mencion=False)
    hoy = datetime.fromtimestamp(ahora, timezone.utc).strftime("%Y-%m-%d")
    toca = datetime.fromtimestamp(ahora, timezone.utc).hour >= HORA_RESUMEN and est.get("resumen_dia") != hoy
    if "--resumen" in sys.argv or (toca and not primera):
        try:
            texto, hay_mal = resumen(est, ahora, centinelas)
            avisar(texto, mencion=hay_mal)
            if "--resumen" not in sys.argv:
                est["resumen_dia"] = hoy
        except Exception as e:
            notas.append(f"resumen: {str(e)[:200]}")
    if primera:
        est["resumen_dia"] = hoy if datetime.fromtimestamp(ahora, timezone.utc).hour >= HORA_RESUMEN else None
    est["_ultima"] = int(ahora)
    if not PROBAR:
        t = EST_F.with_suffix(".tmp")
        t.write_text(json.dumps(est, ensure_ascii=False, indent=1))
        t.replace(EST_F)
    if rojos or amarillos or verdes or recordar or notas:
        print(datetime.now(timezone.utc).isoformat(timespec="seconds"), f"{len(centinelas)} alarmas",
              f"avisos: {len(rojos)} rojos, {len(amarillos)} amarillos, {len(verdes)} normalizados, {len(recordar)} recordados",
              ("notas: " + "; ".join(notas)) if notas else "")


if __name__ == "__main__":
    main()
