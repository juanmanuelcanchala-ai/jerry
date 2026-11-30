"""Causas externas para el Centinela: antes de culpar a un deploy, ¿había algo de afuera fallando a esa hora?

foto() guarda en state/externos.json los problemas activos de afuera del código con su inicio y la última vez que se vieron:
- Salud de mensajería (state/salud-mensajeria.json): errores, latencia y tráfico de Z-API, Meta, Uazapi y Z-API Lite,
  olas de desconexión, posibles baneos.
- Centinela de AWS (state/centinela-aws.json): señales de logs (base, Redis, SQS, throttling...), funciones calladas y Aurora.
- Página pública de estado de AWS (health.aws.amazon.com), solo eventos de us-east-1 o globales.
La llaman salud-mensajeria, centinela-aws y el Centinela en cada pasada, así no se pierde un problema que se cerró rápido.

en(t, fin_deploy, texto, repo) devuelve los que estaban activos en el instante t (con 15 min de margen), empezaron antes de que
terminara el deploy (si empezó después, puede ser culpa del deploy) y pueden explicar ese error (ver en()).
"""
import json, os, pwd, re, time, urllib.request
from datetime import datetime
from pathlib import Path

HOME = Path(pwd.getpwuid(os.getuid()).pw_dir)
ST = HOME / "pipeline" / "state"
EXT_F = ST / "externos.json"
MARGEN_S = 900
GUARDAR_DIAS = 7
AWS_HEALTH = "https://health.aws.amazon.com/public/currentevents"
SENAL_AWS = {"timeout": "timeouts", "caida": "la función se cae", "db_llena": "la base rechaza conexiones",
             "db_caida": "no llega a la base", "db_bloqueos": "bloqueos en la base", "redis": "Redis falla", "sqs": "SQS falla",
             "throttling": "AWS frena llamadas", "php_fatal": "PHP Fatal", "rds_error": "[ERROR] en la base", "rds_reinicio": "la base se reinició"}
CRONICO_H = 12
REPO_EN_LOGS = {"super-agents": ("ai-agent",), "nova": ("nova", "personal-assistant")}   # cómo aparece cada repo en los grupos
# qué tipo de error de Sentry puede explicar cada fuente
_BASE = r"SQLSTATE|MySQL|PDO|database|Deadlock|Lock wait|Too many connections|server has gone away"
TEMAS = {   # por señal (lo que va después de «|» en la clave) o por fuente
    "mensajeria": r"z-?api|uazapi|whats|wapi|gateway|meta|graph\.facebook|instance|device|cURL error|timed? ?out|Connection refused",
    "db_llena": _BASE, "db_caida": _BASE, "db_bloqueos": _BASE, "rds_error": _BASE, "rds_reinicio": _BASE, "acu": _BASE, "cpu": _BASE,
    "redis": r"Redis|read error on connection|OOM command", "sqs": r"SQS|Queue",
    "throttling": r"throttl|Rate exceeded|TooManyRequests",
    "timeout": r"timed? ?out|timeout|Maximum execution time", "caida": r"memory|Runtime|timed? ?out", "silencio": r".",
    "php_fatal": r"Fatal",
}


def _iso(s):
    return datetime.fromisoformat(s).timestamp() if isinstance(s, str) else float(s or 0)


def _leer(f):
    try:
        return json.loads(f.read_text())
    except Exception:
        return {}


def _corto(g):
    g = re.sub(r"^/aws/lambda/(vapor-)?", "", g)
    g = re.sub(r"^/aws/rds/cluster/(.+)/error$", r"base \1", g)
    return re.sub(r"^/ec2/(.+)/laravel-log$", r"\1 (Forge)", g)


def _activos():
    """{clave: (fuente, nivel, desde, texto)} de lo que está activo ahora."""
    out = {}
    for k, s in (_leer(ST / "salud-mensajeria.json").get("senales") or {}).items():
        texto = re.sub(r"\*\*|^- | \(\d\d-\d\d \d\d:\d\d UTC\)$", "", s.get("linea") or k)
        # "inicio" es la hora medida (los rollups llegan con hasta 1,5 h de atraso); "desde", cuándo se avisó
        out[f"msj:{k}"] = ("mensajeria", s.get("nivel", "amarillo"), _iso(s.get("inicio") or s.get("desde")), texto)
    aws = _leer(ST / "centinela-aws.json")
    for k, e in (aws.get("senales") or {}).items():
        a = e.get("activo")
        if a:
            g, _, s = k.rpartition("|")
            out[f"aws:{k}"] = ("aws", a.get("nivel", "amarillo"), float(a["desde"]), f"{_corto(g)}: {SENAL_AWS.get(s, s)}")
    for g, e in (aws.get("inv") or {}).items():
        if e.get("desde"):
            out[f"aws:{g}|silencio"] = ("aws", "rojo", float(e["desde"]), f"{_corto(g)} dejó de recibir invocaciones")
    for inst, e in (aws.get("rds") or {}).items():
        for c, que in (("acu", "capacidad al máximo"), ("cpu", "CPU al máximo")):
            if isinstance(e.get(c), dict):
                out[f"aws:{inst}|{c}"] = ("aws", "amarillo", float(e[c]["desde"]), f"base {inst}: {que}")
    try:
        with urllib.request.urlopen(urllib.request.Request(AWS_HEALTH, headers={"User-Agent": "fischer-centinela"}), timeout=15) as r:
            crudo = r.read()
        eventos = json.loads(crudo.decode("utf-16") if crudo[:2] in (b"\xfe\xff", b"\xff\xfe") else crudo.decode())
        for ev in eventos or []:
            region = str(ev.get("service") or "") + " " + str(ev.get("arn") or "")
            if "us-east-1" not in region and "health:global" not in region:   # producción vive en us-east-1
                continue
            out[f"aws-estado:{ev.get('arn')}"] = ("aws-estado", "rojo", float(ev.get("date") or 0),
                                                  f"AWS informa: {ev.get('service_name')} — {ev.get('summary')}")
    except Exception as e:
        print("externos: no pude leer el estado público de AWS:", str(e)[:150])
    return out


def foto():
    """Suma lo activo ahora al historial (state/externos.json). Nunca falla hacia afuera."""
    try:
        ahora = time.time()
        hist = _leer(EXT_F)
        for k, (fuente, nivel, desde, texto) in _activos().items():
            h = hist.get(k)
            if h and ahora - h["visto"] <= 2 * MARGEN_S and abs(h["desde"] - desde) < 3600:
                h.update(visto=ahora, texto=texto, nivel="rojo" if "rojo" in (nivel, h["nivel"]) else nivel)
            else:   # nuevo, o volvió después de cerrarse: el anterior queda con otra clave
                if h:
                    hist[f"{k}@{int(h['desde'])}"] = h
                hist[k] = {"fuente": fuente, "nivel": nivel, "desde": desde or ahora, "visto": ahora, "texto": texto}
        for k in [k for k, h in hist.items() if ahora - h["visto"] > GUARDAR_DIAS * 86400]:
            hist.pop(k)
        t = EXT_F.with_suffix(".tmp")
        t.write_text(json.dumps(hist, ensure_ascii=False, indent=1))
        t.replace(EXT_F)
    except Exception as e:
        print("externos: no pude guardar la foto:", str(e)[:200])


def en(t, fin_deploy, texto_error="", repo=""):
    """Problemas de afuera activos en t que empezaron antes de que terminara el deploy y pueden explicar ese error.
    Devuelve [(nivel, texto, desde)] ordenados por gravedad.
    - Tiene que coincidir el tema (TEMAS): un problema de Z-API no explica un error de una vista.
    - Las señales de AWS de nuestros logs solo cuentan si son del mismo repo o de una base compartida: el SQS roto del Forge de
      communities (19-oct) no excusa un error de conversations.
    - Lo crónico (activo hace más de CRONICO_H) no excusa: es ruido de fondo y un error nuevo tras un deploy es del deploy.
    - Solo un evento del estado público de AWS explica cualquier error."""
    out = []
    claves = REPO_EN_LOGS.get(repo, (repo,)) if repo else ()
    for k, h in _leer(EXT_F).items():
        if not (h["desde"] - MARGEN_S <= t <= h["visto"] + MARGEN_S) or h["desde"] > fin_deploy or t - h["desde"] > CRONICO_H * 3600:
            continue
        if h["fuente"] != "aws-estado":
            tema = TEMAS.get(h["fuente"]) or TEMAS.get(k.split("@")[0].rpartition("|")[2], ".")
            if not re.search(tema, texto_error or "", re.I):
                continue
            if h["fuente"] == "aws" and not ("/aws/rds/" in k or "|acu" in k or "|cpu" in k or any(c in k for c in claves)):
                continue
        out.append((h["nivel"], h["texto"], h["desde"]))
    return sorted(out, key=lambda x: (x[0] != "rojo", x[2]))
