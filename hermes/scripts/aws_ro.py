"""Lectura de AWS para Fischer (cuenta 000000000000, us-east-1). SOLO lectura: CloudWatch Logs y, desde el 31-oct, métricas y
alarmas de CloudWatch (cw), sin llamadas que escriban.

Clave: ~/.hermes/aws-centinela.env (AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY, AWS_REGION), aparte de ~/.hermes/.env para que la
usen solo el Centinela y el Investigador. Es del usuario IAM `jerry` (19-oct): lee logs y, desde el 31-oct, métricas y alarmas
de CloudWatch; RDS, SQS, Lambda y ElastiCache le dan AccessDenied. Firma SigV4 con la biblioteca estándar (sin boto3), como sentry_ro.
"""
import hashlib, hmac, json, os, pwd, re, time, urllib.error, urllib.request
from datetime import datetime, timezone
from pathlib import Path

HOME = Path(pwd.getpwuid(os.getuid()).pw_dir)
CLAVE_F = HOME / ".hermes" / "aws-centinela.env"
# StopQuery solo cancela una consulta propia de Logs Insights que tardó demasiado
LECTURA = {"DescribeLogGroups", "DescribeLogStreams", "FilterLogEvents", "GetLogEvents", "StartQuery", "GetQueryResults", "StopQuery"}
# 31-oct: métricas y alarmas (política Jerry-CloudWatchMetricsReadOnly), para centinela-alarmas.py
LECTURA_CW = {"DescribeAlarms", "DescribeAlarmHistory", "GetMetricData", "ListMetrics"}
REINTENTAR = {"ThrottlingException", "ServiceUnavailableException", "LimitExceededException"}


def _clave():
    k = {n: v.strip().strip('"') for n, v in re.findall(r"^(AWS_[A-Z_]+)=(.*)$", CLAVE_F.read_text(), re.M)}
    if not k.get("AWS_ACCESS_KEY_ID") or not k.get("AWS_SECRET_ACCESS_KEY"):
        raise RuntimeError(f"faltan AWS_ACCESS_KEY_ID o AWS_SECRET_ACCESS_KEY en {CLAVE_F}")
    return k


def _post(servicio, target, tipo, cuerpo):
    """POST JSON firmado con SigV4 a la API de `servicio`. Reintenta el throttling y los 5xx."""
    k = _clave()
    region = k.get("AWS_REGION") or "us-east-1"
    host = f"{servicio}.{region}.amazonaws.com"
    datos = json.dumps(cuerpo).encode()
    for intento in range(5):
        t = datetime.now(timezone.utc)
        dia, instante = t.strftime("%Y%m%d"), t.strftime("%Y%m%dT%H%M%SZ")
        cab = {"content-type": tipo, "host": host, "x-amz-date": instante, "x-amz-target": target}
        if k.get("AWS_SESSION_TOKEN"):
            cab["x-amz-security-token"] = k["AWS_SESSION_TOKEN"]
        firmadas = ";".join(sorted(cab))
        canonica = "\n".join(("POST", "/", "", "".join(f"{n}:{cab[n]}\n" for n in sorted(cab)), firmadas,
                              hashlib.sha256(datos).hexdigest()))
        alcance = f"{dia}/{region}/{servicio}/aws4_request"
        llave = ("AWS4" + k["AWS_SECRET_ACCESS_KEY"]).encode()
        for parte in (dia, region, servicio, "aws4_request"):
            llave = hmac.new(llave, parte.encode(), hashlib.sha256).digest()
        a_firmar = "\n".join(("AWS4-HMAC-SHA256", instante, alcance, hashlib.sha256(canonica.encode()).hexdigest()))
        cab["authorization"] = (f"AWS4-HMAC-SHA256 Credential={k['AWS_ACCESS_KEY_ID']}/{alcance}, SignedHeaders={firmadas}, "
                                f"Signature={hmac.new(llave, a_firmar.encode(), hashlib.sha256).hexdigest()}")
        req = urllib.request.Request(f"https://{host}/", data=datos, method="POST", headers=cab)
        try:
            with urllib.request.urlopen(req, timeout=40) as r:
                return json.loads(r.read().decode() or "{}")
        except urllib.error.HTTPError as e:
            err = json.loads(e.read().decode() or "{}")
            tipo_err = (err.get("__type") or "").split("#")[-1]
            if (tipo_err in REINTENTAR or e.code >= 500) and intento < 4:
                time.sleep(1.5 * 2 ** intento)
                continue
            raise RuntimeError(f"aws {servicio} {target.split('.')[-1]}: {e.code} {tipo_err} "
                               f"{(err.get('message') or err.get('Message') or '')[:200]}")
    raise RuntimeError(f"aws {servicio} {target.split('.')[-1]}: throttling persistente")


def logs(accion, **cuerpo):
    """Llamada a la API JSON de CloudWatch Logs."""
    if accion not in LECTURA:
        raise ValueError(f"aws_ro: {accion} no es de solo lectura")
    return _post("logs", f"Logs_20140328.{accion}", "application/x-amz-json-1.1", cuerpo)


def cw(accion, **cuerpo):
    """Llamada a la API de métricas y alarmas de CloudWatch (protocolo JSON 1.0). Las fechas van en epoch (segundos)."""
    if accion not in LECTURA_CW:
        raise ValueError(f"aws_ro: {accion} no es de solo lectura")
    return _post("monitoring", f"GraniteServiceVersion20100801.{accion}", "application/x-amz-json-1.0", cuerpo)


def grupos(prefijo=None):
    """Nombres de los grupos de logs (todos, o los que empiezan con `prefijo`)."""
    out, tok = [], None
    while True:
        cuerpo = {"limit": 50}
        if prefijo:
            cuerpo["logGroupNamePrefix"] = prefijo
        if tok:
            cuerpo["nextToken"] = tok
        r = logs("DescribeLogGroups", **cuerpo)
        out += [g["logGroupName"] for g in r.get("logGroups", [])]
        tok = r.get("nextToken")
        if not tok:
            return out


def eventos(grupo, desde, hasta, patron=None, limite=500, paginas=20):
    """Eventos de un grupo entre dos instantes (epoch en segundos; `hasta` queda afuera). `patron` = filterPattern de CloudWatch.
    En los grupos grandes FilterLogEvents devuelve páginas vacías mientras busca: se corta a las `paginas` páginas."""
    out, tok = [], None
    for _ in range(paginas):
        cuerpo = {"logGroupName": grupo, "startTime": int(desde * 1000), "endTime": int(hasta * 1000) - 1,
                  "limit": min(10000, limite - len(out))}
        if patron:
            cuerpo["filterPattern"] = patron
        if tok:
            cuerpo["nextToken"] = tok
        r = logs("FilterLogEvents", **cuerpo)
        out += r.get("events", [])
        tok = r.get("nextToken")
        if not tok or len(out) >= limite:
            break
    return out[:limite]


def consulta(grupos_, desde, hasta, query, espera_s=150):
    """Logs Insights sobre muchos grupos (de a 50 por consulta, en paralelo). Devuelve (filas, bytes escaneados).
    Cuesta US$ 0,005 por GB escaneado: se escanea todo lo de la ventana, aunque el filtro descarte casi todo."""
    pendientes = [logs("StartQuery", logGroupNames=grupos_[i:i + 50], startTime=int(desde), endTime=int(hasta) - 1,
                       queryString=query, limit=10000)["queryId"] for i in range(0, len(grupos_), 50)]
    filas, escaneado, limite_t = [], 0, time.time() + espera_s
    while pendientes:
        if time.time() > limite_t:
            for q in pendientes:
                try:
                    logs("StopQuery", queryId=q)
                except Exception:
                    pass
            raise RuntimeError(f"Logs Insights no terminó en {espera_s} s")
        time.sleep(2)
        for q in list(pendientes):
            r = logs("GetQueryResults", queryId=q)
            if r["status"] in ("Scheduled", "Running"):
                continue
            pendientes.remove(q)
            if r["status"] != "Complete":
                raise RuntimeError(f"Logs Insights: la consulta terminó en {r['status']}")
            escaneado += int(float((r.get("statistics") or {}).get("bytesScanned") or 0))
            filas += [{c["field"]: c["value"] for c in f} for f in r.get("results", [])]
    return filas, escaneado
