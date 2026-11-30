"""Infraestructura y disponibilidad: AWS Cost Explorer (UnblendedCost diario por servicio, días UTC), CloudWatch
describe-alarm-history (centinela-*, guarda 30 días), vigia-prod-dias.json (18 chequeos) y hallazgos de
produccion.jsonl. Todo de solo lectura con el IAM jerry. La disponibilidad por dominio también sale de aquí.
"""

import collections
import datetime as dt
import json
import subprocess


def _aws(ctx, args, timeout=120):
    r = subprocess.run([ctx.ruta("aws")] + args + ["--output", "json"], capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError("aws %s: %s" % (args[0], (r.stderr or "")[-200:]))
    return json.loads(r.stdout or "{}")


def costos(ctx, lunes):
    ini = dt.date.fromisoformat(str(lunes))
    fin = ini + dt.timedelta(days=7)
    d = _aws(ctx, ["ce", "get-cost-and-usage", "--time-period", "Start=%s,End=%s" % (ini, fin), "--granularity", "DAILY",
                   "--metrics", "UnblendedCost", "--group-by", "Type=DIMENSION,Key=SERVICE"])
    por = collections.Counter()
    estimado = False
    for r in d.get("ResultsByTime", []):
        estimado = estimado or bool(r.get("Estimated"))
        for g in r.get("Groups", []):
            por[g["Keys"][0]] += float(g["Metrics"]["UnblendedCost"]["Amount"])
    return por, estimado


CORTOS = {"Amazon Relational Database Service": "RDS", "Amazon Simple Storage Service": "S3", "AWS Lambda": "Lambda",
          "Amazon Simple Queue Service": "SQS", "EC2 - Other": "EC2 (otros)", "Amazon Elastic Compute Cloud - Compute": "EC2",
          "Amazon API Gateway": "API Gateway", "AmazonCloudWatch": "CloudWatch", "Kiro": "Kiro"}


def alarmas(ctx, a, b):
    if (ctx.ahora.replace(tzinfo=None) - a).days > 29:
        return None
    pref = ctx.cfg["alarmas"]["prefijo"]
    items, token = [], None
    while True:
        args = ["cloudwatch", "describe-alarm-history", "--history-item-type", "StateUpdate",
                "--start-date", a.strftime("%Y-%m-%dT%H:%M:%SZ"), "--end-date", b.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "--max-items", "1000"]
        if token:
            args += ["--starting-token", token]
        d = _aws(ctx, args)
        items += [i for i in d.get("AlarmHistoryItems", []) if i.get("AlarmName", "").startswith(pref)
                  and "to ALARM" in i.get("HistorySummary", "")]
        token = d.get("NextToken")
        if not token:
            return items


def vigia(ctx, lunes):
    try:
        d = json.load(open(ctx.ruta("vigia")))
    except (OSError, ValueError):
        return None
    ini = dt.date.fromisoformat(str(lunes))
    dias = [str(ini + dt.timedelta(days=i)) for i in range(7)]
    if not all(x in d for x in dias):
        return None
    tot = collections.defaultdict(lambda: [0, 0, 0])
    for x in dias:
        for svc, v in d[x].items():
            t = tot[svc]
            t[0] += v.get("ok", 0)
            t[1] += v.get("total", 0)
            t[2] += v.get("caido_s", 0)
    return tot


def medir(ctx, sem):
    M, D = {}, {}
    fallos = []
    lunes, a, b = sem["lunes"], sem["a"], sem["b"]
    try:
        por, estimado = costos(ctx, lunes)
        total = sum(por.values())
        kiro = sum(v for k, v in por.items() if k == ctx.cfg["aws"]["kiro"])
        M["infra.aws_usd"] = round(total, 2)
        M["infra.aws_sin_kiro_usd"] = round(total - kiro, 2)
        M["infra.aws_kiro_usd"] = round(kiro, 2)
        for k, corto in CORTOS.items():
            M["infra.aws_" + corto.lower().replace(" ", "_").replace("(", "").replace(")", "") + "_usd"] = round(por.get(k, 0), 2)
        D["aws_top"] = [[CORTOS.get(k, k), round(v, 2)] for k, v in por.most_common(8)]
        D["aws_estimado"] = estimado
    except Exception as e:  # una parte que falla no tumba las otras
        fallos.append("Cost Explorer: %s" % str(e)[:120])
        for k in ("infra.aws_usd", "infra.aws_sin_kiro_usd"):
            M[k] = {"sin_medicion": "Cost Explorer no respondió en la corrida"}
    try:
        it = alarmas(ctx, a, b)
        if it is None:
            M["infra.alarmas_p1"] = {"sin_medicion": "AWS guarda el historial de alarmas 30 días"}
            M["infra.alarmas_p2"] = {"sin_medicion": "AWS guarda el historial de alarmas 30 días"}
        else:
            p1 = [i for i in it if i["AlarmName"].startswith("centinela-P1")]
            p2 = [i for i in it if i["AlarmName"].startswith("centinela-P2")]
            M["infra.alarmas_p1"] = len(p1)
            M["infra.alarmas_p2"] = len(p2)
            c1 = collections.Counter(i["AlarmName"] for i in p1)
            c2 = collections.Counter(i["AlarmName"] for i in p2)
            D["alarmas_p1"] = c1.most_common(3)
            D["alarmas_p2"] = c2.most_common(3)
            if p2:
                nombre, n = c2.most_common(1)[0]
                if n / len(p2) > ctx.cfg["alarmas"]["ruido_parte"]:
                    D["p2_ruido"] = {"alarma": nombre, "n": n}
    except Exception as e:
        fallos.append("CloudWatch: %s" % str(e)[:120])
        for k in ("infra.alarmas_p1", "infra.alarmas_p2"):
            M[k] = {"sin_medicion": "CloudWatch no respondió en la corrida"}
    v = vigia(ctx, lunes)
    if v is None:
        for k in ("infra.disponibilidad", "infra.minutos_caidos"):
            M[k] = {"sin_medicion": "el vigía no tiene los 7 días de la semana (arrancó el 20-oct)"}
    else:
        ok = sum(t[0] for t in v.values())
        tot = sum(t[1] for t in v.values())
        M["infra.disponibilidad"] = round(100.0 * ok / tot, 3) if tot else None
        M["infra.minutos_caidos"] = round(sum(t[2] for t in v.values()) / 60.0)
        caidos = sorted(((s, round(t[2] / 60.0)) for s, t in v.items() if t[2] >= 60), key=lambda x: -x[1])
        D["caidos"] = caidos[:5]
        for dom, svcs in ctx.cfg["vigia_a_dominio"].items():
            o = sum(v[s][0] for s in svcs if s in v)
            t = sum(v[s][1] for s in svcs if s in v)
            if t:
                M["%s.disponibilidad" % dom] = round(100.0 * o / t, 3)
                M["%s.minutos_caidos" % dom] = round(sum(v[s][2] for s in svcs if s in v) / 60.0)
    try:
        ta = a.replace(tzinfo=dt.timezone.utc).timestamp()
        tb = b.replace(tzinfo=dt.timezone.utc).timestamp()
        n = 0
        for l in open(ctx.ruta("produccion")):
            if '"hallazgo"' not in l:
                continue
            e = json.loads(l)
            if e.get("evento") == "hallazgo" and ta <= float(e.get("ts") or 0) < tb and \
                    str(e.get("fuente") or "").startswith(("centinela", "investigador")):
                n += 1
        M["infra.hallazgos"] = n
    except OSError as e:
        fallos.append("produccion.jsonl: %s" % e)
    D["fallos_parciales"] = fallos
    if len(fallos) >= 2 and v is None:
        raise RuntimeError("; ".join(fallos))
    return {"metricas": M, "detalle": {"infra": D}}
