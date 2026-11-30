#!/usr/bin/env python3
"""Evaluador semanal de Jerry 2.0 (mapa de agentes: «reporte semanal de aciertos, costo y DORA»), 28-nov.

Mide a Jerry COMO SISTEMA, para Juan. No es el reporte del equipo por dominio (reporte-semanal.py, lunes 8:00 Bogotá al
grupo): ese no se toca. Calcula una semana y la compara con la anterior, solo con datos que ya existen, sin LLM ni cupo:

  DORA por app y total: deploys a producción (state/deploy-ledger.jsonl; solo main o tags de release: los deploys de ramas
  son staging aunque el registro diga «produccion»), lead time PR abierto → producción y pedido → producción (mediana y
  p90), tasa de cambios fallidos (revert, rollback, hotfix o corrección que cita al PR, verificación en producción con
  falla) y tiempo de recuperación. Deploys en rojo y cuánto tardó el siguiente en verde.
  Aciertos: % de PRs de Jerry que salieron sin intervención humana (merge de una persona, commits de una persona, espera-juan,
  ok-juan-prs.json, revisión de una persona o flota aprobada en Torre); rondas de corrección por PR y por qué (encargos
  «Corregir el PR #N (…)» y logs/pasada-prs.log); veredictos del revisor (state/veredictos) y cuántos «cambios» terminaron
  sin cambio real (el PR siguió con el mismo head); verificaciones en producción (encargos «En producción (…)» y los eventos
  «verificado» de state/produccion.jsonl); PRs que esperaron a Juan y cuánto.
  Costo: por encargo y por PR que llegó a producción, Claude (USD que informa Claude Code en estado.json) y Kiro (créditos
  de cada sesión en ~/.kiro/sessions/cli: «metering_usage»). Kiro no informa USD: se convierte con USD_POR_CREDITO_KIRO,
  un SUPUESTO (plan de 10.000 créditos al mes por 200 USD); el informe lo dice.
  Tiempo de los encargos: lo que guarda el cronómetro (estado.json «tiempos», cronometro.py).
  Lo que empeoró: 3-5 frases, comparando con la semana anterior.

Uso:
  evaluador-semanal.py [--semana AAAA-MM-DD] [--seco] [--json] [--salida DIR] [--sin-github] [--forzar]
  --semana   primer día (hora Bogotá) de los 7 días que se miden. Por defecto, la última semana cerrada (lunes a domingo).
             Una semana que no terminó se mide hasta ahora y sale «parcial».
  --seco     arma el HTML y el PDF e imprime el mensaje, sin mandar nada. --json: imprime las cifras (implica --seco).
  --forzar   manda aunque esa semana ya se haya mandado.
Entrega: a Juan por WhatsApp (dm_bandeja: el texto corto y el PDF como documento). Una vez por semana
(state/evaluador-semanal/enviados.json). Interruptor state/evaluador-semanal-off (no mide ni manda; --seco corre igual).
Timer jerry-evaluador-semanal: lunes 12:15 UTC (7:15 Bogotá, antes del reporte del equipo) y 15:15 UTC si no salió.
Salidas en state/evaluador-semanal/<primer día>/: evaluador.html, Evaluador_semanal_<primer día>.pdf, mensaje.txt, cifras.json.
"""
import argparse
import ast
import hashlib
import html
import json
import os
import re
import subprocess
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

HOME = Path.home()
PIPE = HOME / "pipeline"
ST = PIPE / "state"
ENCARGOS = HOME / "encargos"
LEDGER = ST / "deploy-ledger.jsonl"
PASADA_LOG = PIPE / "logs" / "pasada-prs.log"
VEREDICTOS = ST / "veredictos"
PRODUCCION = ST / "produccion.jsonl"
AVISAR = HOME / "whatsapp-jerry" / "avisar-en-prod.json"
QA_POSTDEPLOY = ST / "qa-postdeploy.jsonl"   # 28-nov: resultado por PR de la verificación de QA (qa-postdeploy.py)
OK_JUAN = ST / "ok-juan-prs.json"
KIRO_SESIONES = HOME / ".kiro" / "sessions" / "cli"
SALIDAS = ST / "evaluador-semanal"
OFF = ST / "evaluador-semanal-off"
LOG = PIPE / "logs" / "evaluador-semanal.log"
INSTALA_LOG = PIPE / "logs" / "operador-instala.log"
# los prompts y modelos que más pesan hoy: qué constantes mira la sección «cambios de prompt o modelo»
PROMPTS = {"pipeline/revisar-pr.py": ("CHECKLIST", "MODELOS"),
           "pipeline/pasada-prs.py": ("PLANTILLA", "PLANTILLA_CORRECCION", "PLANTILLA_VERIFICACION"),
           "pipeline/encargo.py": ("REGLAS", "REGLAS_OPERADOR", "REGLAS_GRUPO", "REGLAS_FACTURAS")}
VENTANA_EFECTO_S = 48 * 3600
REPO = "Funnelchat20/Funnelchat"
BOG = timezone(timedelta(hours=-5))
ENV = {**os.environ, "HOME": str(HOME), "PATH": f"{HOME}/.local/bin:/usr/local/bin:/usr/bin:/bin",
       "XDG_RUNTIME_DIR": f"/run/user/{os.getuid()}"}
JUAN_JID_RESPALDO = "573000000101@s.whatsapp.net"

JERRY = {"jerry-funnelchat", "juanmanuelcanchala-ai"}   # los AUTORES de pasada-prs.py
JERRY_MERGE = "jerry-funnelchat"   # juanmanuelcanchala-ai también mergea, pero desde las sesiones del operador
JERRY_RAMA = re.compile(r"^(agent|hermes)/")   # las ramas de Jerry (pasada-prs.py); las fix/… y feat/… de esa cuenta son del operador
# cuentas que no son personas (commits o revisiones de agentes no cuentan como intervención humana)
AGENTES = JERRY | {"ai-funnelchat", "claude", "prueba instabox", "github-actions", "github-actions[bot]", "dependabot[bot]",
                   "copilot", "copilot-pull-request-reviewer", "jerry", "jerry 2.0"}
FLOTA_RAMA = re.compile(r"^(pr-.*-pr\d+|req-|tv-)")
USD_POR_CREDITO_KIRO = float(os.environ.get("EVAL_USD_CREDITO_KIRO") or 0.02)   # SUPUESTO: 10.000 créditos/mes ≈ 200 USD
META_PEDIDO_S = 20 * 60          # Juan (27-nov): pedido → producción en 20 min como mucho
CAMINO_RAPIDO = datetime(2026, 11, 27, 18, 11, tzinfo=timezone.utc).timestamp()   # desde aquí hay rondas registradas
CORTE_MONOREPO = datetime(2026, 11, 17, tzinfo=timezone.utc).timestamp()
FALLBACK_DEPLOY_S = 24 * 3600    # un PR sin registro de producción toma el siguiente deploy de su app, si sale en 24 h
TAG_RE = re.compile(r"^([a-z0-9-]+-)?v\d+\.\d+")
PR_URL_RE = re.compile(r"github\.com/funnelchat20/funnelchat/pull/(\d+)", re.I)
RUN_RE = re.compile(r"actions/runs/(\d+)")
HASH_RE = re.compile(r"#(\d+)")


def log(m):
    print(time.strftime("%Y-%m-%d %H:%M:%S ") + m, flush=True)


# ------------------------------------------------------------------------------------------------------- utilidades ---
def ts_iso(s):
    """Epoch de «2026-11-28T16:02:33Z», «2026-11-28T14:21Z», «2026-11-28T16:40:58.5+00:00» o un número."""
    if s is None or s == "":
        return None
    if isinstance(s, (int, float)):
        return float(s)
    s = str(s).strip().replace("Z", "+00:00")
    m = re.match(r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2})(:\d{2})?(\.\d+)?(.*)$", s)
    if not m:
        return None
    try:
        return datetime.fromisoformat(m.group(1) + (m.group(2) or ":00") + (m.group(4) or "+00:00")).timestamp()
    except ValueError:
        return None


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def ventana(semana=None, ahora=None):
    """Los 7 días que se miden (hora Bogotá). Sin `semana`, la última semana cerrada de lunes a domingo."""
    ahora = ahora or time.time()
    if semana:
        d = date.fromisoformat(semana) if isinstance(semana, str) else semana
    else:
        hoy = datetime.fromtimestamp(ahora, BOG).date()
        d = hoy - timedelta(days=hoy.weekday() + 7)
    ini = datetime(d.year, d.month, d.day, tzinfo=BOG).timestamp()
    fin_semana = ini + 7 * 86400
    return {"ini": ini, "fin": min(fin_semana, ahora), "fin_semana": fin_semana, "parcial": fin_semana > ahora,
            "desde": d.isoformat(), "hasta": (d + timedelta(days=6)).isoformat(),
            "dias": max(0.04, (min(fin_semana, ahora) - ini) / 86400)}


def anterior(v):
    d = date.fromisoformat(v["desde"]) - timedelta(days=7)
    return ventana(d, ahora=v["ini"])


def dentro(t, v):
    return t is not None and v["ini"] <= t < v["fin"]


def percentil(vals, p):
    xs = sorted(x for x in vals if x is not None)
    if not xs:
        return None
    k = (len(xs) - 1) * p
    f = int(k)
    return xs[f] if f + 1 >= len(xs) else xs[f] + (xs[f + 1] - xs[f]) * (k - f)


def estad(vals):
    xs = [x for x in vals if x is not None]
    return {"n": len(xs), "mediana": percentil(xs, 0.5), "p90": percentil(xs, 0.9),
            "media": (sum(xs) / len(xs)) if xs else None, "max": max(xs) if xs else None}


def num_es(x, dec=0):
    if x is None:
        return "—"
    s = f"{x:,.{dec}f}"
    return s.replace(",", "§").replace(".", ",").replace("§", ".")


def dur(s):
    if s is None:
        return "—"
    s = max(0, float(s))
    if s < 90:
        return f"{int(round(s))} s"
    if s < 90 * 60:
        return f"{int(round(s / 60))} min"
    if s < 48 * 3600:
        return f"{num_es(s / 3600, 1)} h"
    return f"{num_es(s / 86400, 1)} días"


def pct(x, dec=0):
    return "—" if x is None else f"{num_es(100 * x, dec)} %"


def usd(x):
    return "—" if x is None else (f"{num_es(x, 2)} USD" if x < 10 else f"{num_es(x)} USD")


def fecha_corta(d):
    d = date.fromisoformat(d) if isinstance(d, str) else d
    return f"{d.day}-{['ene', 'feb', 'mar', 'abr', 'may', 'jun', 'jul', 'ago', 'sep', 'oct', 'nov', 'dic'][d.month - 1]}"


def leer_json(p, defecto=None):
    try:
        return json.loads(Path(p).read_text())
    except Exception:
        return defecto


def leer_jsonl(p):
    out = []
    try:
        with open(p) as fh:
            for l in fh:
                try:
                    out.append(json.loads(l))
                except ValueError:
                    pass
    except OSError:
        pass
    return out


def texto_de(x):
    if x is None:
        return ""
    if isinstance(x, str):
        return x
    return json.dumps(x, ensure_ascii=False)


# ---------------------------------------------------------------------------------------------------------- deploys ---
def app_de_repo(repo):
    repo = repo or ""
    if repo.startswith("Funnelchat:"):
        return repo.split(":", 1)[1] or None
    return None if repo == "Funnelchat" else repo


def es_prod(r):
    """Un deploy de producción: el registro dice producción y sale de main o de un tag de release. Los de ramas (feat/…,
    fix/…) son de staging: su job «marcar-produccion» queda saltado aunque deploy_ledger los anote como producción."""
    ref = r.get("ref") or ""
    return r.get("ambiente") == "produccion" and (ref == "main" or bool(TAG_RE.match(ref)))


def preparar_ledger(filas):
    out = []
    for r in filas:
        app = app_de_repo(r.get("repo"))
        if not app:
            continue
        r = dict(r, app=app, ini_ts=ts_iso(r.get("inicio")), fin_ts=ts_iso(r.get("fin")))
        if r["fin_ts"] is None:
            continue
        out.append(r)
    out.sort(key=lambda r: r["fin_ts"])
    return out


def deploys_ok(ledger):
    """{(app, sha): deploy}: un deploy es un sha de una app en producción. Nova corre dos workflows por sha (imagen y MCP):
    cuenta una vez, cuando terminó el último en verde."""
    out = {}
    for r in ledger:
        if not es_prod(r) or r.get("conclusion") != "success":
            continue
        k = (r["app"], r["sha"])
        d = out.get(k)
        if d is None:
            out[k] = {"app": r["app"], "sha": r["sha"], "fin": r["fin_ts"], "ini": r["ini_ts"], "runs": [r["run_id"]],
                      "ref": r.get("ref"), "prev_sha": r.get("prev_sha")}
        else:
            d["fin"] = max(d["fin"], r["fin_ts"])
            d["runs"].append(r["run_id"])
    return out


def deploys_rojos(ledger, v):
    """Deploys de producción en rojo dentro de la semana y cuánto tardó el siguiente verde de esa app."""
    out = []
    for r in ledger:
        if not es_prod(r) or r.get("conclusion") != "failure" or not dentro(r["fin_ts"], v):
            continue
        sig = next((x for x in ledger if x["app"] == r["app"] and es_prod(x) and x.get("conclusion") == "success"
                    and x["fin_ts"] > r["fin_ts"]), None)
        out.append({"app": r["app"], "run": r["run_id"], "fin": r["fin_ts"], "workflow": r.get("workflow"),
                    "recuperacion_s": (sig["fin_ts"] - r["fin_ts"]) if sig else None})
    return out


def rollbacks(ledger, fecha_commit, comparar=None):
    """Deploys de un tag que llevan producción a un commit MÁS VIEJO que el que había (rollback). Usa las fechas de los
    commits de main; si no las tiene, `comparar(base, head)` (la API de GitHub: «behind» = más viejo)."""
    out = []
    for r in ledger:
        if not es_prod(r) or r.get("conclusion") != "success" or (r.get("ref") or "main") == "main":
            continue
        prev, sha = r.get("prev_sha"), r.get("sha")
        if not prev or not sha or prev == sha:
            continue
        a, b = fecha_commit.get(prev), fecha_commit.get(sha)
        if a is not None and b is not None:
            atras = b < a
        elif comparar:
            try:
                atras = comparar(prev, sha) == "behind"
            except Exception:
                continue
        else:
            continue
        if atras:
            out.append({"app": r["app"], "run": r["run_id"], "fin": r["fin_ts"], "sha": sha, "prev_sha": prev,
                        "ref": r.get("ref")})
    return out


# --------------------------------------------------------------------------------------------------- pasada-prs.log ---
LOG_RE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) (?:\[seco\] )?(.*)$")


def eventos_pasada(lineas):
    """Lo que dice logs/pasada-prs.log, en eventos: vuelve (corrección), para_juan, mergeado, en_prod."""
    out = []
    for l in lineas:
        m = LOG_RE.match(l.rstrip("\n"))
        if not m or "[seco]" in l:
            continue
        t = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).timestamp()
        s = m.group(2)
        if (x := re.match(r"^#(\d+): vuelve a Jerry \((.*)\) → (\S+)$", s)):
            out.append({"ts": t, "tipo": "vuelve", "pr": int(x.group(1)), "motivo": x.group(2), "encargo": x.group(3)})
        elif (x := re.match(r"^#(\d+): queda para Juan \((.*?)\)?$", s)):
            out.append({"ts": t, "tipo": "para_juan", "pr": int(x.group(1)), "motivo": x.group(2)})
        elif (x := re.match(r"^#(\d+) \(([\w.-]+)\): mergeado", s)):
            out.append({"ts": t, "tipo": "mergeado", "pr": int(x.group(1)), "app": x.group(2)})
        elif (x := re.match(r"^([\w.-]+): ((?:#\d+(?:, )?)+) en producción \((\S+?)[,)]", s)):
            run = RUN_RE.search(x.group(3))
            for n in HASH_RE.findall(x.group(2)):
                out.append({"ts": t, "tipo": "en_prod", "pr": int(n), "app": x.group(1), "run": int(run.group(1)) if run else None})
    return out


def motivo_ronda(texto):
    t = (texto or "").lower()
    if "revisor" in t:
        return "revisor"
    if "ci " in t or "el ci" in t or "ci)" in t or t.startswith("ci"):
        return "CI"
    if "conflicto" in t:
        return "conflicto con main"
    return "otro"


def motivo_juan(texto):
    t = (texto or "").lower()
    if "crítico" in t or "critico" in t:
        return "nivel crítico de la política"
    if "migracion" in t:
        return "migraciones"
    if "aprobación" in t or "aprobacion" in t:
        return "piden aprobación"
    if "correcci" in t:
        return "correcciones agotadas"
    if "prompt" in t:
        return "prompt de Nova"
    return "otro"


# --------------------------------------------------------------------------------------------------------- encargos ---
def tipo_encargo(e):
    t, c = e.get("titulo") or "", e.get("clave") or ""
    if c.startswith("verificacion-prod-") or t.startswith("En producción"):
        return "verificación en producción"
    if t.startswith("Corregir el PR"):
        return "corrección de PR"
    if c.startswith("fix-prod-"):
        return "corrección en producción"
    if t.startswith("Pasada de PRs"):
        return "pasada de PRs"
    if re.match(r"^(Issue|Sentry|Soporte|Requerimiento|REQ)\b", t, re.I):
        return "issue / Sentry / soporte"
    if t.startswith(("Correo", "Novedad")):
        return "correo / novedades"
    return "pedidos sueltos y otros"


def prs_de_encargo(e, entrega):
    """PRs del monorepo de un encargo: los que abrió (ENTREGA «prs», «prs_anotados») y, en correcciones, verificaciones y
    pasadas, los que nombra el título."""
    prs = set()
    for p in (entrega or {}).get("prs") or []:
        m = PR_URL_RE.search(texto_de(p.get("pr") if isinstance(p, dict) else p))
        if m:
            prs.add(int(m.group(1)))
    for a in e.get("prs_anotados") or []:
        m = PR_URL_RE.search(str(a))
        if m:
            prs.add(int(m.group(1)))
    if tipo_encargo(e) in ("verificación en producción", "corrección de PR", "pasada de PRs"):
        prs |= {int(n) for n in HASH_RE.findall(e.get("titulo") or "")}
    return sorted(prs)


def leer_encargos(base):
    out = []
    try:
        dirs = sorted(Path(base).iterdir())
    except OSError:
        return out
    for d in dirs:
        e = leer_json(d / "estado.json")
        if not isinstance(e, dict) or not e.get("id"):
            continue
        ent = leer_json(d / "ENTREGA.json", {}) or {}
        its = e.get("intentos") or []
        cl_usd = sum(float(i.get("usd") or 0) for i in its if isinstance(i, dict))
        seg = (e.get("tiempos") or {}).get("agente_s")
        if seg is None:
            seg = sum(int(i.get("seg") or 0) for i in its if isinstance(i, dict))
        out.append({"id": e["id"], "dir": str(d), "titulo": e.get("titulo") or "", "clave": e.get("clave") or "",
                    "creado": e.get("creado_at"), "terminado": e.get("terminado_at"), "estado": e.get("estado"),
                    "quien": e.get("quien"), "tipo": tipo_encargo(e), "claude_usd": cl_usd,
                    "con_claude": any(not str(i.get("cuenta") or "").startswith("kiro") for i in its if isinstance(i, dict)),
                    "agente_s": seg, "tiempos": e.get("tiempos"), "prs": prs_de_encargo(e, ent), "entrega": ent,
                    "kiro_cred": 0.0})
    return out


NV_RE = re.compile(r"no (?:pude|se pudo|puedo|logr[ée]|alcanc[ée]) (?:a )?(?:verificar|probar|comprobar|reproducir|grabar|"
                   r"confirmar|entrar)|no (?:es|era|fue) verificable|no se puede (?:verificar|probar|grabar)|"
                   r"sin (?:forma|manera) de (?:verificar|probar)", re.I)
FALLA_RE = re.compile(r"no qued[óo] bien|qued[óo] mal|(?:sigue|est[áa]) roto|(?:falla|fall[óo]) en producci[óo]n|"
                      r"rompi[óo] (?!nada)|hay que revertir|propongo (?:el |un )?revert|no funciona(?! mal)|"
                      r"no se ve el cambio|errores? nuevos? (?:que vienen|de este PR|por este PR|causados?)", re.I)
OK_RE = re.compile(r"qued[óo] (?:bien|en producci[óo]n)|sin problemas|sin errores|verificad[oa]|no rompi[óo] nada|"
                   r"funciona bien|todo bien|est[áa] en producci[óo]n", re.I)


def verificaciones(d):
    """Cada verificación en producción, por PR: «qa_prod» de la entrega (plantilla de QA del 28-nov) o, en las de antes, el
    texto; y encima lo que anota qa-postdeploy.py en state/qa-postdeploy.jsonl. Sin las de prueba (qa-prueba-*)."""
    out = {}
    for e in d["encargos"]:
        if e["tipo"] != "verificación en producción" or e["clave"].startswith("qa-prueba-"):
            continue
        ent = e["entrega"] or {}
        items = {}
        for x in ent.get("qa_prod") if isinstance(ent.get("qa_prod"), list) else []:
            m = PR_URL_RE.search(texto_de(x.get("pr"))) or re.match(r"^#?(\d+)$", str(x.get("pr") or "")) if isinstance(x, dict) else None
            if m:
                items[int(m.group(1))] = (str(x.get("resultado") or "").strip().lower(), x.get("rompe_prod") is True)
        if e["estado"] != "terminado":
            general = "en curso" if e["estado"] in ("corriendo", "en_cola", "entregando") else "sin_dato"
        else:
            general = clasificar_verificacion(ent)
        for n in e["prs"] or [None]:
            r, rompe = items.get(n, (general, False))
            out[(e["id"], n)] = {"pr": n, "encargo": e["id"], "ts": e.get("creado"), "resultado": r or "sin_clasificar",
                                 "rompe_prod": rompe, "con_video": bool(ent.get("evidencia_prod")), "fuente": "entrega"}
    for x in d.get("qa_postdeploy") or []:
        if x.get("evento") != "resultado" or x.get("prueba") or not x.get("pr"):
            continue
        k = (x.get("verificacion"), int(x["pr"]))
        antes = out.get(k, {})
        out[k] = {"pr": int(x["pr"]), "encargo": x.get("verificacion"), "ts": antes.get("ts") or ts_iso(x.get("ts")),
                  "resultado": str(x.get("resultado") or "sin_clasificar"), "rompe_prod": x.get("rompe_prod") is True,
                  "con_video": antes.get("con_video") or any(str(f).endswith(".mp4") for f in x.get("evidencia") or []),
                  "fuente": "qa-postdeploy"}
    return list(out.values())


def clasificar_verificacion(entrega):
    """ok | falla | no_verificable | sin_clasificar | sin_dato, de la ENTREGA de un encargo «En producción (…)». Si la
    entrega trae un campo estructurado (resultado_prod), manda ese; si no, el texto."""
    if not entrega:
        return "sin_dato"
    for k in ("resultado_prod", "verificacion_prod", "resultado"):
        v = entrega.get(k)
        if isinstance(v, str) and v in ("ok", "falla", "no_verificable"):
            return v
    texto = texto_de(entrega.get("texto"))
    pj = texto_de(entrega.get("para_juan")) if entrega.get("para_juan") else ""
    todo = texto + "\n" + pj
    if FALLA_RE.search(todo):
        return "falla"
    if NV_RE.search(todo):
        return "no_verificable"
    if OK_RE.search(texto[:600]):
        return "ok"
    if pj:
        return "falla"   # PLANTILLA_VERIFICACION: «para_juan» es para lo que el cambio rompió
    return "sin_clasificar"


# ------------------------------------------------------------------------------------------------------------- Kiro ---
CWD_RE = re.compile(r'"cwd"\s*:\s*"([^"]*)"')


def creditos_kiro(directorio, desde_ts, base_encargos=None):
    """Créditos de Kiro de las sesiones de hermes (metering_usage de cada pedido al modelo): por encargo (cwd en
    ~/encargos/<id>), por PR revisado (cwd /tmp/revisor-pr<N>-…) y el resto. Solo se abren del todo las sesiones con un cwd
    que puede tener créditos de Jerry (las de /tmp a secas son subagentes vacíos)."""
    base = str(base_encargos or ENCARGOS).rstrip("/") + "/"
    out = {"encargos": {}, "revisor": [], "otros": [], "sesiones": 0}
    try:
        it = list(os.scandir(directorio))
    except OSError:
        return out
    for f in it:
        if not f.name.endswith(".json"):
            continue
        try:
            if f.stat().st_mtime < desde_ts:
                continue
            with open(f.path, "rb") as fh:
                cab = fh.read(1000).decode("utf-8", "replace")
        except OSError:
            continue
        m = CWD_RE.search(cab)
        cwd = m.group(1) if m else ""
        if cwd in ("", "/tmp"):
            continue
        try:
            j = json.load(open(f.path))
        except (OSError, ValueError):
            continue
        cred, modelos = 0.0, set()
        for u in ((j.get("session_state") or {}).get("conversation_metadata") or {}).get("user_turn_metadatas") or []:
            for x in u.get("metering_usage") or []:
                if isinstance(x, dict) and x.get("unit") == "credit":
                    cred += float(x.get("value") or 0)
            if u.get("model"):
                modelos.add(u["model"])
        out["sesiones"] += 1
        creada = ts_iso(j.get("created_at"))
        if cwd.startswith(base):
            eid = cwd[len(base):].split("/")[0]
            out["encargos"][eid] = out["encargos"].get(eid, 0.0) + cred
        elif (r := re.match(r"^/tmp/revisor-pr(\d+)-", cwd)):
            out["revisor"].append({"pr": int(r.group(1)), "ts": creada, "cred": cred, "modelos": sorted(modelos)})
        else:
            out["otros"].append({"cwd": cwd, "ts": creada, "cred": cred})
    return out


# ----------------------------------------------------------------------------------------------------------- GitHub ---
def gh(*a, timeout=120):
    r = subprocess.run(["gh", *a], capture_output=True, text=True, env=ENV, timeout=timeout)
    if r.returncode:
        raise RuntimeError(f"gh {' '.join(a[:2])}: {(r.stderr or r.stdout).strip()[-300:]}")
    return r.stdout


def gql(query, **variables):
    args = ["api", "graphql", "-f", f"query={query}"]
    for k, v in variables.items():
        if v is not None:
            args += ["-f", f"{k}={v}"]
    d = json.loads(gh(*args))
    if d.get("errors"):
        raise RuntimeError("graphql: " + texto_de(d["errors"])[:300])
    return d["data"]


CAMPOS_PR = """number title body createdAt mergedAt closedAt state headRefName headRefOid
      author { login } mergedBy { login } mergeCommit { oid }
      labels(first:20) { nodes { name } }
      closingIssuesReferences(first:5) { nodes { number createdAt author { login } } }
      commits(last:30) { totalCount nodes { commit { oid committedDate authors(first:3) { nodes { user { login } name } } } } }
      reviews(first:20) { nodes { author { login } state submittedAt } }
      timelineItems(first:60, itemTypes:[LABELED_EVENT, UNLABELED_EVENT]) { nodes { __typename
        ... on LabeledEvent { createdAt actor { login } label { name } }
        ... on UnlabeledEvent { createdAt actor { login } label { name } } } }"""
Q_BUSCAR = """query($q:String!, $cursor:String) { search(query:$q, type:ISSUE, first:50, after:$cursor) {
  issueCount pageInfo { hasNextPage endCursor } nodes { ... on PullRequest { %s } } } }""" % CAMPOS_PR


def normalizar_pr(n):
    labels = [x["name"] for x in (n.get("labels") or {}).get("nodes") or []]
    apps = [l.split(":", 1)[1] for l in labels if l.startswith("app:")]
    autores_commit = set()
    for c in (n.get("commits") or {}).get("nodes") or []:
        for a in ((c.get("commit") or {}).get("authors") or {}).get("nodes") or []:
            autores_commit.add(((a.get("user") or {}).get("login") or a.get("name") or "?"))
    etiquetas = [{"tipo": t.get("__typename"), "ts": ts_iso(t.get("createdAt")), "label": (t.get("label") or {}).get("name"),
                  "actor": (t.get("actor") or {}).get("login")} for t in (n.get("timelineItems") or {}).get("nodes") or []]
    return {"n": n["number"], "titulo": n.get("title") or "", "body": n.get("body") or "", "creado": ts_iso(n.get("createdAt")),
            "mergeado": ts_iso(n.get("mergedAt")), "cerrado": ts_iso(n.get("closedAt")), "estado": n.get("state"),
            "rama": n.get("headRefName") or "", "head": n.get("headRefOid"), "autor": (n.get("author") or {}).get("login"),
            "mergeo": (n.get("mergedBy") or {}).get("login"), "merge_commit": (n.get("mergeCommit") or {}).get("oid"),
            "apps": apps, "app": apps[0] if apps else None, "labels": labels,
            "issues": [{"n": i["number"], "creado": ts_iso(i.get("createdAt")), "autor": (i.get("author") or {}).get("login")}
                       for i in (n.get("closingIssuesReferences") or {}).get("nodes") or []],
            "autores_commit": sorted(autores_commit),
            "revisiones": [{"autor": (r.get("author") or {}).get("login"), "estado": r.get("state")}
                           for r in (n.get("reviews") or {}).get("nodes") or []],
            "etiquetas": etiquetas}


def buscar_prs(q):
    out, cursor = [], None
    while True:
        d = gql(Q_BUSCAR, q=q, cursor=cursor)["search"]
        out += [normalizar_pr(n) for n in d["nodes"] if n and n.get("number")]
        if not d["pageInfo"]["hasNextPage"]:
            return out, d["issueCount"]
        cursor = d["pageInfo"]["endCursor"]


def prs_mergeados(desde, hasta):
    """PRs del monorepo mergeados entre dos instantes (la búsqueda de GitHub devuelve 1000 como mucho: se parte el rango)."""
    q = f"repo:{REPO} is:pr merged:{iso(desde)}..{iso(hasta)}"
    cuenta = gql("query($q:String!){search(query:$q,type:ISSUE,first:1){issueCount}}", q=q)["search"]["issueCount"]
    if cuenta > 950 and hasta - desde > 3600:
        medio = desde + (hasta - desde) / 2
        return prs_mergeados(desde, medio) + prs_mergeados(medio + 1, hasta)
    return buscar_prs(q)[0]


def contar(q):
    return gql("query($q:String!){search(query:$q,type:ISSUE,first:1){issueCount}}", q=q)["search"]["issueCount"]


def heads_de(numeros):
    """{n: {estado, head, mergeado}} de PRs sueltos (los que el revisor vio y no están entre los mergeados)."""
    out, nums = {}, sorted(set(numeros))
    for i in range(0, len(nums), 40):
        partes = " ".join(f"p{n}: pullRequest(number:{n}) {{ number state headRefOid mergedAt closedAt }}" for n in nums[i:i + 40])
        d = gql(f'query {{ repository(owner:"Funnelchat20", name:"Funnelchat") {{ {partes} }} }}')["repository"]
        for v in d.values():
            if v:
                out[v["number"]] = {"estado": v["state"], "head": v["headRefOid"], "mergeado": ts_iso(v.get("mergedAt"))}
    return out


def commits_main(desde):
    out = gh("api", f"repos/{REPO}/commits?sha=main&since={iso(desde)}&per_page=100", "--paginate", "--jq",
             '.[] | {s:.sha, d:.commit.committer.date, m:(.commit.message[0:500]), a:(.author.login // "")} | tojson',
             timeout=300)
    return [json.loads(l) for l in out.splitlines() if l.strip()]


def comparar_github(base, head):
    return json.loads(gh("api", f"repos/{REPO}/compare/{base}...{head}", "--jq", "{status}"))["status"]


# ---------------------------------------------------------------------------------------- cambios de prompt o modelo ---
def indice_versiones(dirs):
    """{sha1: texto} del vivo y los respaldos (.bak-*) de los archivos con prompts: operador-instala.sh deja el anterior
    al lado (los 3 más nuevos) y el resto en ~/pipeline/archivo-bak/pipeline/."""
    out = {}
    for d in dirs:
        for rel in PROMPTS:
            nombre = Path(rel).name
            for f in sorted(Path(d).glob(nombre + "*")) if Path(d).is_dir() else []:
                if f.name != nombre and not f.name.startswith(nombre + ".bak"):
                    continue
                try:
                    b = f.read_bytes()
                except OSError:
                    continue
                out[hashlib.sha1(b).hexdigest()] = b.decode("utf-8", "replace")
    return out


def constantes(texto, nombres):
    """{nombre: código del valor} de las constantes de prompt o modelo de un archivo; None si no compila."""
    try:
        arbol = ast.parse(texto)
    except SyntaxError:
        return None
    out = {}
    for n in arbol.body:
        if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name) and n.targets[0].id in nombres:
            out[n.targets[0].id] = ast.get_source_segment(texto, n.value) or ""
    return out


def cambios_prompt(lineas, indice, v):
    """Las instalaciones de la semana que cambiaron un prompt o un modelo (logs/operador-instala.log: cada línea trae el
    sha1 instalado; la versión anterior es la instalación previa del mismo archivo)."""
    previo, out = {}, []
    for l in lineas:
        m = re.match(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) (\S+) (\S+) ([0-9a-f]{40})\s*$", l)
        if not m or m.group(3) not in PROMPTS:
            continue
        rel, sha = m.group(3), m.group(4)
        t = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).timestamp()
        antes, previo[rel] = previo.get(rel), sha
        if not dentro(t, v) or not antes or antes == sha:
            continue
        a, b = indice.get(antes), indice.get(sha)
        ca = constantes(a, PROMPTS[rel]) if a else None
        cb = constantes(b, PROMPTS[rel]) if b else None
        if ca is None or cb is None:
            out.append({"archivo": rel, "ts": t, "sha": sha[:8], "cambiaron": None, "quien": m.group(2)})
            continue
        cambiaron = sorted(k for k in set(ca) | set(cb) if ca.get(k) != cb.get(k))
        if cambiaron:
            dif = sum(abs(len((cb.get(k) or "").splitlines()) - len((ca.get(k) or "").splitlines())) for k in cambiaron)
            out.append({"archivo": rel, "ts": t, "sha": sha[:8], "cambiaron": cambiaron, "lineas_delta": dif, "quien": m.group(2)})
    return out


def efecto(d, c):
    """Antes y después (VENTANA_EFECTO_S a cada lado) de la cifra que más mueve ese prompt. Orientativo: en 48 h puede
    haber otros cambios."""
    t, w = c["ts"], VENTANA_EFECTO_S
    lados = ((t - w, t), (t, min(t + w, d["ahora"])))
    if c["archivo"].endswith("revisar-pr.py"):
        def cifra(a, b):
            vs = [x for x in d["veredictos"] if x.get("ts") and a <= x["ts"] < b]
            frena = sum(1 for x in vs if x.get("veredicto") in ("cambios", "bloqueo"))
            return f"{pct(frena / len(vs)) if vs else '—'} con «cambios» o «bloqueo» ({len(vs)} veredictos)"
    elif c["archivo"].endswith("encargo.py"):
        def cifra(a, b):
            es = [e for e in d["encargos"] if e["tipo"] == "issue / Sentry / soporte" and e.get("creado") and a <= e["creado"] < b]
            k = [e["kiro_cred"] for e in es if e["kiro_cred"]]
            return (f"agente {dur(percentil([e['agente_s'] for e in es], 0.5))} de mediana, "
                    f"{num_es(sum(k) / len(k)) if k else '—'} créditos por encargo ({len(es)} encargos de issues)")
    else:
        def cifra(a, b):
            ver = [x["resultado"] for x in verificaciones(d) if x.get("ts") and a <= x["ts"] < b]
            corr = [e for e in d["encargos"] if e["tipo"] == "corrección de PR" and e.get("creado") and a <= e["creado"] < b]
            return (f"{len(corr)} correcciones; verificaciones ok {ver.count('ok')} de {len(ver)}")
    return {"antes": cifra(*lados[0]), "despues": cifra(*lados[1])}


# ------------------------------------------------------------------------------------------------- juntar las fuentes ---
def juntar(desde, ahora=None, github=True, rutas=None):
    """Lee todas las fuentes una vez, desde `desde` (inicio de la semana anterior) hasta ahora."""
    r = {"ledger": LEDGER, "produccion": PRODUCCION, "pasada_log": PASADA_LOG, "veredictos": VEREDICTOS,
         "encargos": ENCARGOS, "avisar": AVISAR, "ok_juan": OK_JUAN, "kiro": KIRO_SESIONES, **(rutas or {})}
    ahora = ahora or time.time()
    errores = []
    d = {"ahora": ahora, "errores": errores, "desde": desde}
    d["ledger"] = preparar_ledger(leer_jsonl(r["ledger"]))
    d["produccion"] = leer_jsonl(r["produccion"])
    d["qa_postdeploy"] = leer_jsonl(r.get("qa_postdeploy", QA_POSTDEPLOY))
    try:
        d["pasada"] = eventos_pasada(Path(r["pasada_log"]).read_text(errors="replace").splitlines())
    except OSError as x:
        d["pasada"] = []
        errores.append(f"logs/pasada-prs.log: {x}")
    d["veredictos"] = []
    for f in sorted(Path(r["veredictos"]).glob("pr-*.json")) if Path(r["veredictos"]).exists() else []:
        v = leer_json(f)
        if isinstance(v, dict) and v.get("pr"):
            v["ts"] = ts_iso(v.get("at"))
            d["veredictos"].append(v)
    d["encargos"] = leer_encargos(r["encargos"])
    av = leer_json(r["avisar"], {}) or {}
    d["avisar"] = {k: x for k, x in av.items() if isinstance(x, dict)}
    ok = leer_json(r["ok_juan"], {}) or {}
    d["ok_juan"] = {k.lower() for k in (ok.get("prs") or {})} if isinstance(ok, dict) else set()
    try:
        d["instalaciones"] = Path(r.get("instala_log", INSTALA_LOG)).read_text(errors="replace").splitlines()
    except OSError:
        d["instalaciones"] = []
    d["versiones"] = indice_versiones(r.get("versiones", (PIPE, PIPE / "archivo-bak" / "pipeline")))
    d["kiro"] = creditos_kiro(r["kiro"], desde - 7 * 86400, r["encargos"])   # 7 días antes: los encargos que abrieron PRs de la semana anterior
    for e in d["encargos"]:
        e["kiro_cred"] = d["kiro"]["encargos"].get(e["id"], 0.0)
    d["prs"], d["commits_main"], d["heads"], d["esperando"] = {}, [], {}, []
    d["github"] = False
    if github:
        try:
            for p in prs_mergeados(desde, ahora):
                d["prs"][p["n"]] = p
            d["github"] = True
        except Exception as x:
            errores.append(f"GitHub (PRs mergeados): {str(x)[:200]}")
        try:
            d["commits_main"] = commits_main(desde - 7 * 86400)
        except Exception as x:
            errores.append(f"GitHub (commits de main): {str(x)[:200]}")
        try:
            abiertos, _ = buscar_prs(f"repo:{REPO} is:pr is:open label:espera-juan")
            d["esperando"] = abiertos
        except Exception as x:
            errores.append(f"GitHub (PRs con espera-juan): {str(x)[:200]}")
        faltan = {v["pr"] for v in d["veredictos"] if v.get("ts") and v["ts"] >= desde and v["pr"] not in d["prs"]}
        if faltan:
            try:
                d["heads"] = heads_de(faltan)
            except Exception as x:
                errores.append(f"GitHub (heads de PRs revisados): {str(x)[:200]}")
    cache = {}

    def comparar(base, head):   # una sola llamada por par (las dos semanas miran los mismos deploys)
        if (base, head) not in cache:
            cache[(base, head)] = comparar_github(base, head)
        return cache[(base, head)]
    d["comparar"] = comparar if github else None
    return d


def es_de_jerry(p):
    """Un PR de Jerry: de sus cuentas y en sus ramas (agent/*, hermes/*) o una entrega de la flota."""
    return p.get("autor") in JERRY and bool(JERRY_RAMA.match(p.get("rama") or "") or FLOTA_RAMA.match(p.get("rama") or ""))


# ------------------------------------------------------------------------------------------------------- los cálculos ---
def mapa_prod(d):
    """{n: {ts, run, fuente}}: cuándo llegó cada PR del monorepo a producción."""
    por_run = {}
    for r in d["ledger"]:
        if es_prod(r) and r.get("conclusion") == "success":
            por_run[int(r["run_id"])] = r
    out = {}

    def poner(n, t, run, fuente):
        if t is None:
            return
        if n not in out or t < out[n]["ts"]:
            out[n] = {"ts": t, "run": run, "fuente": fuente}

    for r in d["produccion"]:
        if r.get("evento") != "produccion":
            continue
        m = PR_URL_RE.search(texto_de(r.get("pr")))
        if not m:
            continue
        run = RUN_RE.search(texto_de(r.get("deploy")))
        run = int(run.group(1)) if run else None
        t = por_run[run]["fin_ts"] if run in por_run else r.get("ts")
        poner(int(m.group(1)), t, run, "produccion.jsonl")
    for e in d["pasada"]:
        if e["tipo"] == "en_prod":
            t = por_run[e["run"]]["fin_ts"] if e.get("run") in por_run else e["ts"]
            poner(e["pr"], t, e.get("run"), "pasada-prs.log")
    # lo que no quedó anotado: el siguiente deploy de main de su app que arrancó después del merge (24 h como mucho)
    oks = sorted((x for x in deploys_ok(d["ledger"]).values() if x["ref"] == "main"), key=lambda x: x["ini"] or x["fin"])
    for p in d["prs"].values():
        if p["n"] in out or not p.get("mergeado") or not p.get("app"):
            continue
        sig = next((x for x in oks if x["app"] == p["app"] and (x["ini"] or x["fin"]) >= p["mergeado"] - 30
                    and x["fin"] - p["mergeado"] <= FALLBACK_DEPLOY_S), None)
        if sig:
            poner(p["n"], sig["fin"], sig["runs"][0], "siguiente deploy de la app")
    return out


def deploy_de_pr(n, prod, d):
    """(app, sha) del deploy que llevó el PR a producción, si se sabe."""
    run = (prod.get(n) or {}).get("run")
    for r in d["ledger"]:
        if run and int(r["run_id"]) == int(run):
            return (r["app"], r["sha"])
    return None


# un PR que dice que OTRO PR rompió algo: el verbo y el «#N» cerca, en cualquier orden (rollback/revert sueltos en el cuerpo
# no cuentan: aparecen en los planes de rollback de cualquier PR; «Regression:» de una batería de tests tampoco)
_CULPA = r"(?:regresi[oó]n (?:de|del|en|introducida)|regression (?:from|in|introduced)|rompi[oó]|broke|introdu(?:jo|cid[oa]|ced)|caus(?:[oó]|ad[oa]|ed))"
CULPA_RE = re.compile(_CULPA + r"[^#\n]{0,60}?#(\d+)|#(\d+)[^#\n]{0,60}?" + _CULPA, re.I)
SHA_RE = re.compile(r"(?<![0-9a-f])([0-9a-f]{10,40})(?![0-9a-f])")


def cambios_fallidos(d, prod):
    """Cambios que fallaron en producción: los revirtieron, hubo rollback, un hotfix o un PR que dice que el PR anterior
    rompió algo, o la verificación en producción dio falla. Cada uno con su arreglo y su tiempo de recuperación."""
    prs = d["prs"]
    por_sha = {}
    for c in d["commits_main"]:
        m = re.search(r"\(#(\d+)\)\s*$", (c.get("m") or "").splitlines()[0] if c.get("m") else "")
        if m:
            por_sha[c["s"]] = int(m.group(1))
    for p in prs.values():
        if p.get("merge_commit"):
            por_sha[p["merge_commit"]] = p["n"]
    out = []

    def agregar(n, por, arreglo=None, t_arreglo=None, app=None, detalle=""):
        t_falla = (prod.get(n) or {}).get("ts") if n else t_arreglo   # sin PR identificado: cuenta en la semana del arreglo
        if n and t_falla is None and n in prs:
            t_falla = prs[n].get("mergeado")
        if any(x["pr"] == n and x["por"] == por and n for x in out):
            return
        out.append({"pr": n, "por": por, "arreglo": arreglo, "app": app or (prs.get(n) or {}).get("app"), "t_falla": t_falla,
                    "t_arreglo": t_arreglo, "detalle": detalle,
                    "recuperacion_s": (t_arreglo - t_falla) if (n and t_arreglo and t_falla and t_arreglo >= t_falla) else None})

    for p in sorted(prs.values(), key=lambda x: x.get("mergeado") or 0):
        t_arr = (prod.get(p["n"]) or {}).get("ts") or p.get("mergeado")
        titulo, body = p["titulo"], p.get("body") or ""
        if re.match(r"^\s*revert\b", titulo, re.I):
            objetivos = {int(x) for x in HASH_RE.findall(titulo)} | {int(x) for x in re.findall(r"[Rr]everts \S*#(\d+)", body)}
            for sha in re.findall(r"reverts commit ([0-9a-f]{7,40})", body + " " + titulo, re.I):
                objetivos |= {v for k, v in por_sha.items() if k.startswith(sha)}
            objetivos.discard(p["n"])
            for n in objetivos or {None}:
                agregar(n, "revert", p["n"], t_arr, app=p.get("app"), detalle=titulo[:120])
            continue
        for n in {int(x) for x in re.findall(r"(?i)corrige hacia adelante\s+#(\d+)", body)} - {p["n"]}:
            agregar(n, "corrección hacia adelante", p["n"], t_arr, detalle=titulo[:120])
        es_hotfix = bool(re.search(r"hotfix", p["rama"] + " " + titulo, re.I))
        citados = set()
        for m in CULPA_RE.finditer(titulo + "\n" + body):
            citados.add(int(m.group(1) or m.group(2)))
        if es_hotfix:   # un hotfix suele nombrar el commit que rompió: se busca su PR
            for sha in SHA_RE.findall(body):
                citados |= {v for k, v in por_sha.items() if k.startswith(sha)}
            citados |= {int(x) for x in HASH_RE.findall(titulo)}
        citados = {n for n in citados if n != p["n"] and n in prs and prs[n].get("mergeado")
                   and 0 < (p.get("mergeado") or 0) - prs[n]["mergeado"] <= 14 * 86400}
        for n in citados:
            agregar(n, "hotfix" if es_hotfix else "corrección que cita al PR", p["n"], t_arr, detalle=titulo[:120])
        if es_hotfix and not citados:
            agregar(None, "hotfix sin PR identificado", p["n"], t_arr, app=p.get("app"), detalle=titulo[:120])
    fechas = {c["s"]: ts_iso(c.get("d")) for c in d["commits_main"]}
    oks = deploys_ok(d["ledger"])
    recientes = [r for r in d["ledger"] if r["fin_ts"] >= (d.get("desde") or 0)]
    for rb in rollbacks(recientes, fechas, d.get("comparar")):
        malo = oks.get((rb["app"], rb["prev_sha"]))
        out.append({"pr": por_sha.get(rb["prev_sha"]), "por": "rollback", "arreglo": None, "app": rb["app"],
                    "t_falla": malo["fin"] if malo else None, "t_arreglo": rb["fin"], "detalle": f"deploy {rb['ref']}",
                    "recuperacion_s": (rb["fin"] - malo["fin"]) if malo else None, "deploy": (rb["app"], rb["prev_sha"])})
    for x in verificaciones(d):
        if x["pr"] and (x["resultado"] == "falla" or x["rompe_prod"]):
            sig = next((y for y in out if y["pr"] == x["pr"] and y.get("t_arreglo")), None)
            agregar(x["pr"], "verificación: rompe producción" if x["rompe_prod"] else "verificación: no funciona en producción",
                    sig["arreglo"] if sig else None, sig["t_arreglo"] if sig else None, detalle=x["encargo"] or "")
    return out


def calcular(d, v):
    """Las cifras de una semana."""
    ahora = d["ahora"]
    prod = mapa_prod(d)
    prs = d["prs"]
    sem = [p for p in prs.values() if dentro(p.get("mergeado"), v)]
    jerry = [p for p in sem if es_de_jerry(p)]
    notas = []
    if v["ini"] < CORTE_MONOREPO:
        notas.append("Antes del 17-nov los PRs vivían en los repos viejos: aquí solo cuentan los del monorepo.")
    if v["ini"] < CAMINO_RAPIDO < v["fin"]:
        notas.append("Las rondas de corrección se registran desde el camino rápido (27-nov 18:11 UTC): esta semana solo cuenta "
                     "las de después.")
    if not d.get("github"):
        notas.append("Sin GitHub: no hay PRs, lead time, aciertos ni cambios fallidos por revert o hotfix.")

    # --- DORA ---
    oks = [x for x in deploys_ok(d["ledger"]).values() if dentro(x["fin"], v)]
    rojos = deploys_rojos(d["ledger"], v)
    ramas = sum(1 for r in d["ledger"] if r.get("ambiente") == "produccion" and not es_prod(r) and dentro(r["fin_ts"], v))
    lead = {p["n"]: prod[p["n"]]["ts"] - p["creado"] for p in sem if p["n"] in prod and p.get("creado")
            and prod[p["n"]]["ts"] >= p["creado"]}
    merge_prod = {p["n"]: prod[p["n"]]["ts"] - p["mergeado"] for p in sem if p["n"] in prod and prod[p["n"]]["ts"] >= p["mergeado"]}
    fallidos_todos = cambios_fallidos(d, prod)
    fallidos = [f for f in fallidos_todos if dentro(f.get("t_falla"), v)]
    clave_f = lambda f: ("pr", f["pr"]) if f.get("pr") else ("deploy", f.get("app"), f.get("t_falla"))
    unicos = {clave_f(f): f for f in fallidos}   # un PR revertido y con verificación en falla es UN cambio fallido
    apps = sorted({x["app"] for x in oks} | {p["app"] for p in sem if p.get("app") and p["n"] in prod})
    por_app = []
    for a in apps:
        ds = [x for x in oks if x["app"] == a]
        ls = [lead[p["n"]] for p in sem if p.get("app") == a and p["n"] in lead]
        fs = [f for f in unicos.values() if f.get("app") == a]
        rs = [r for r in rojos if r["app"] == a]
        por_app.append({"app": a, "deploys": len(ds), "por_dia": len(ds) / v["dias"], "rojos": len(rs),
                        "lead": estad(ls), "fallidos": len(fs), "cfr": (len(fs) / len(ds)) if ds else None,
                        "recuperacion": estad([f["recuperacion_s"] for f in fs])})
    # pedido → producción: lo que alguien del equipo reportó y espera el ✅ (avisar-en-prod.json)
    pedidos = []
    for k, x in d["avisar"].items():
        m = PR_URL_RE.search(texto_de(x.get("pr_monorepo")))
        if not m:
            continue
        n = int(m.group(1))
        t_ped = ts_iso(x.get("reportado_at")) or ts_iso(x.get("prometido_at"))
        t_prod = (prod.get(n) or {}).get("ts")
        t_aviso = ts_iso(x.get("avisado_at"))
        if not dentro(t_prod if t_prod else t_aviso, v) or not t_ped:
            continue
        pedidos.append({"clave": k, "pr": n, "quien": x.get("quien"), "pedido": t_ped,
                        "a_prod_s": (t_prod - t_ped) if t_prod and t_prod >= t_ped else None,
                        "a_aviso_s": (t_aviso - t_ped) if t_aviso and t_aviso >= t_ped else None,
                        "ya_estaba": bool(x.get("ya_en_produccion"))})
    ped_ok = [x["a_prod_s"] for x in pedidos if x["a_prod_s"] is not None and not x["ya_estaba"]]
    # issue nueva → producción (issues creadas hasta 7 días antes del PR: lo de la semana, no el backlog)
    iss = []
    for p in sem:
        if p["n"] not in prod:
            continue
        frescas = [i["creado"] for i in p["issues"] if i.get("creado") and p["creado"] - i["creado"] <= 7 * 86400]
        if frescas:
            iss.append(prod[p["n"]]["ts"] - min(frescas))
    dora = {"deploys": len(oks), "por_dia": len(oks) / v["dias"], "rojos": len(rojos), "ramas_excluidas": ramas,
            "recuperacion_rojos": estad([r["recuperacion_s"] for r in rojos]),
            "rojos_sin_recuperar": sum(1 for r in rojos if r["recuperacion_s"] is None),
            "lead_pr": estad(list(lead.values())), "lead_pr_jerry": estad([lead[p["n"]] for p in jerry if p["n"] in lead]),
            "merge_a_prod": estad(list(merge_prod.values())),
            "pedido_prod": estad(ped_ok), "pedido_aviso": estad([x["a_aviso_s"] for x in pedidos if not x["ya_estaba"]]),
            "pedidos_meta": (sum(1 for s in ped_ok if s <= META_PEDIDO_S) / len(ped_ok)) if ped_ok else None,
            "pedidos": sorted(pedidos, key=lambda x: -(x["a_prod_s"] or 0)),
            "issue_prod": estad(iss),
            "fallidos": fallidos, "n_fallidos": len(unicos), "cfr": (len(unicos) / len(oks)) if oks else None,
            "recuperacion": estad([f["recuperacion_s"] for f in unicos.values()]),
            "sin_prod": sum(1 for p in sem if p["n"] not in prod), "por_app": por_app}

    # --- aciertos ---
    para_juan_log = {}
    for e in d["pasada"]:
        if e["tipo"] == "para_juan":
            para_juan_log.setdefault(e["pr"], e)
    filas_j = []
    for p in jerry:
        motivos = []
        if p.get("mergeo") and p["mergeo"] != JERRY_MERGE:
            motivos.append("lo mergeó el operador" if p["mergeo"] in JERRY else f"lo mergeó {p['mergeo']}")
        humanos = [a for a in p["autores_commit"] if a.lower() not in AGENTES]
        if humanos:
            motivos.append("commits de " + ", ".join(humanos))
        if any(x["label"] == "espera-juan" and x["tipo"] == "LabeledEvent" for x in p["etiquetas"]) or p["n"] in para_juan_log:
            motivos.append("esperó a Juan")
        if f"https://github.com/{REPO}/pull/{p['n']}".lower() in d["ok_juan"]:
            motivos.append("aprobado a mano (ok-juan-prs)")
        rev = sorted({r["autor"] for r in p["revisiones"] if r["autor"] and r["autor"].lower() not in AGENTES
                      and r["estado"] in ("APPROVED", "CHANGES_REQUESTED", "COMMENTED")})
        if rev:
            motivos.append("revisión de " + ", ".join(rev))
        if FLOTA_RAMA.match(p["rama"]):
            motivos.append("flota (aprobada en Torre)")
        filas_j.append({"n": p["n"], "app": p.get("app"), "motivos": motivos})
    solos = [x for x in filas_j if not x["motivos"]]
    # rondas de corrección: encargos «Corregir el PR #N (…)» y el log de la pasada
    rondas = {}
    for e in d["encargos"]:
        m = re.match(r"^Corregir el PR #(\d+) \((.*)$", e["titulo"])
        if m and dentro(e["creado"], v):
            rondas[e["id"]] = {"pr": int(m.group(1)), "motivo": motivo_ronda(m.group(2)), "ts": e["creado"]}
    for e in d["pasada"]:
        if e["tipo"] == "vuelve" and dentro(e["ts"], v) and e["encargo"] not in rondas:
            rondas[e["encargo"]] = {"pr": e["pr"], "motivo": motivo_ronda(e["motivo"]), "ts": e["ts"]}
    por_pr, por_motivo = {}, {}
    for r in rondas.values():
        por_pr[r["pr"]] = por_pr.get(r["pr"], 0) + 1
        por_motivo[r["motivo"]] = por_motivo.get(r["motivo"], 0) + 1
    sin_cambio_corr = [e for e in d["pasada"] if e["tipo"] == "para_juan" and dentro(e["ts"], v) and "sin cambiar el PR" in e["motivo"]]
    rondas_jerry = [por_pr.get(p["n"], 0) for p in jerry]
    # veredictos del revisor
    vs = [x for x in d["veredictos"] if dentro(x.get("ts"), v)]
    cuenta_v = {k: sum(1 for x in vs if x.get("veredicto") == k) for k in ("aprobado", "cambios", "bloqueo")}
    grav = {}
    for x in vs:
        for h in x.get("hallazgos") or []:
            if isinstance(h, dict):
                grav[h.get("gravedad") or "?"] = grav.get(h.get("gravedad") or "?", 0) + 1
    sin_cambio, cambio_real = [], 0
    for x in vs:
        if x.get("veredicto") not in ("cambios", "bloqueo"):
            continue
        p = prs.get(x["pr"]) or d["heads"].get(x["pr"])
        if not p:
            continue
        mas_nuevo = any(y["pr"] == x["pr"] and (y.get("ts") or 0) > (x.get("ts") or 0) and y.get("sha") != x.get("sha")
                        for y in d["veredictos"])
        if p.get("head") == x.get("sha") and not mas_nuevo:
            if p.get("mergeado") or ahora - (x.get("ts") or ahora) > 3600:   # una corrección en curso todavía no cuenta
                sin_cambio.append({"pr": x["pr"], "veredicto": x["veredicto"], "mergeado": bool(p.get("mergeado")),
                                   "estado": p.get("estado")})
        else:
            cambio_real += 1
    # verificaciones en producción
    ver = [x for x in verificaciones(d) if dentro(x["ts"], v)]
    cuenta_ver = _contar(x["resultado"] for x in ver)
    auto = {}
    for r in d["produccion"]:
        if r.get("evento") == "verificado" and dentro(r.get("ts"), v):
            auto[r.get("resultado") or "?"] = auto.get(r.get("resultado") or "?", 0) + 1
    # PRs que esperaron a Juan
    esperas = {}
    for p in list(prs.values()) + d["esperando"]:
        ev = sorted((x for x in p["etiquetas"] if x["label"] == "espera-juan"), key=lambda x: x["ts"] or 0)
        ini_e = None
        for x in ev:
            if x["tipo"] == "LabeledEvent" and ini_e is None:
                ini_e = x["ts"]
            elif x["tipo"] == "UnlabeledEvent" and ini_e is not None:
                esperas.setdefault(p["n"], []).append((ini_e, x["ts"], "le quitaron la etiqueta"))
                ini_e = None
        if ini_e is not None:
            fin_e = p.get("mergeado") or p.get("cerrado")
            esperas.setdefault(p["n"], []).append((ini_e, fin_e, "salió" if p.get("mergeado") else "cerrado" if fin_e else "esperando"))
    for n, e in para_juan_log.items():
        if n not in esperas:
            fin_e = (prs.get(n) or {}).get("mergeado")
            esperas[n] = [(e["ts"], fin_e, "salió" if fin_e else "sin dato")]
    filas_espera = []
    for n, tramos in esperas.items():
        for a, b, como in tramos:
            if a is None or a >= v["fin"] or (b is not None and b < v["ini"]):
                continue
            filas_espera.append({"pr": n, "desde": a, "hasta": b, "como": como,
                                 "espera_s": None if como == "sin dato" else ((b or ahora) - a),
                                 "motivo": motivo_juan((para_juan_log.get(n) or {}).get("motivo"))})
    resueltas = [x["espera_s"] for x in filas_espera if x["hasta"]]
    aciertos = {"jerry_mergeados": len(jerry), "sin_intervencion": len(solos),
                "pct_sin_intervencion": (len(solos) / len(jerry)) if jerry else None,
                "intervenciones": sorted([x for x in filas_j if x["motivos"]], key=lambda x: x["n"]),
                "motivos_intervencion": _contar(m.split(" de ")[0].split(" (")[0] for x in filas_j for m in x["motivos"]),
                "rondas": len(rondas),
                "rondas_por_pr": (sum(rondas_jerry) / len(rondas_jerry)) if rondas_jerry and v["fin"] > CAMINO_RAPIDO else None,
                "prs_con_rondas": sum(1 for r in rondas_jerry if r), "rondas_motivos": por_motivo,
                "rondas_dist": _contar(min(r, 3) for r in rondas_jerry),
                "rondas_registradas": v["fin"] > CAMINO_RAPIDO,
                "correcciones_sin_cambio": [e["pr"] for e in sin_cambio_corr],
                "veredictos": cuenta_v, "veredictos_total": len(vs), "hallazgos": grav,
                "requiere_aprobacion": sum(1 for x in vs if x.get("requiere_aprobacion")),
                "cambios_sin_cambio": sin_cambio, "cambios_con_cambio": cambio_real,
                "verificaciones": cuenta_ver, "verificaciones_auto": auto,
                "verificaciones_con_video": sum(1 for x in ver if x["con_video"]),
                "verificaciones_rompen": [x["pr"] for x in ver if x["rompe_prod"]],
                "esperas": sorted(filas_espera, key=lambda x: -(x["espera_s"] or 0)), "espera": estad(resueltas),
                "esperando_ahora": [x for x in filas_espera if not x["hasta"] and x["como"] == "esperando"]}

    # --- costo ---
    encs = [e for e in d["encargos"] if dentro(e["creado"], v)]
    def usd_de(e):
        return e["claude_usd"] + e["kiro_cred"] * USD_POR_CREDITO_KIRO
    rev = [x for x in d["kiro"]["revisor"] if dentro(x["ts"], v)]
    otros = [x for x in d["kiro"]["otros"] if dentro(x["ts"], v)]
    por_tipo = {}
    for e in encs:
        t = por_tipo.setdefault(e["tipo"], {"n": 0, "claude_usd": 0.0, "kiro_cred": 0.0, "agente_s": 0})
        t["n"] += 1
        t["claude_usd"] += e["claude_usd"]
        t["kiro_cred"] += e["kiro_cred"]
        t["agente_s"] += e["agente_s"] or 0
    # costo por PR que llegó a producción: sus encargos (repartidos si nombran varios PRs) + el revisor
    costo_pr = {}
    for e in d["encargos"]:
        if not e["prs"]:
            continue
        k = len(e["prs"])
        for n in e["prs"]:
            c = costo_pr.setdefault(n, {"claude_usd": 0.0, "kiro_cred": 0.0, "encargos": []})
            c["claude_usd"] += e["claude_usd"] / k
            c["kiro_cred"] += e["kiro_cred"] / k
            c["encargos"].append(e["id"])
    for x in d["kiro"]["revisor"]:
        c = costo_pr.setdefault(x["pr"], {"claude_usd": 0.0, "kiro_cred": 0.0, "encargos": []})
        c["kiro_cred"] += x["cred"]
        c["revisor"] = c.get("revisor", 0.0) + x["cred"]
    en_prod = [p for p in jerry if p["n"] in prod and p["n"] in costo_pr]
    filas_pr = sorted(({"pr": p["n"], "app": p.get("app"), "titulo": p["titulo"][:90], **costo_pr[p["n"]],
                        "usd": costo_pr[p["n"]]["claude_usd"] + costo_pr[p["n"]]["kiro_cred"] * USD_POR_CREDITO_KIRO}
                       for p in en_prod), key=lambda x: -x["usd"])
    costo = {"encargos": len(encs), "claude_usd": sum(e["claude_usd"] for e in encs),
             "kiro_cred_encargos": sum(e["kiro_cred"] for e in encs), "kiro_cred_revisor": sum(x["cred"] for x in rev),
             "kiro_cred_otros": sum(x["cred"] for x in otros), "revisiones": len(rev),
             "agente_s": sum(e["agente_s"] or 0 for e in encs), "por_tipo": por_tipo,
             "con_claude": sum(1 for e in encs if e["con_claude"]),
             "top_encargos": [{"id": e["id"], "titulo": e["titulo"][:90], "tipo": e["tipo"], "claude_usd": e["claude_usd"],
                               "kiro_cred": e["kiro_cred"], "usd": usd_de(e), "agente_s": e["agente_s"]}
                              for e in sorted(encs, key=usd_de, reverse=True)[:8]],
             "por_pr": estad([x["usd"] for x in filas_pr]), "prs_con_costo": len(filas_pr), "top_prs": filas_pr[:8],
             "por_pr_kiro_cred": estad([x["kiro_cred"] for x in filas_pr]),
             "por_pr_claude_usd": sum(x["claude_usd"] for x in filas_pr)}
    costo["kiro_cred"] = costo["kiro_cred_encargos"] + costo["kiro_cred_revisor"] + costo["kiro_cred_otros"]
    costo["usd_total"] = costo["claude_usd"] + costo["kiro_cred"] * USD_POR_CREDITO_KIRO

    # --- tiempo de los encargos (cronómetro) ---
    cats, espera_turno, total, con_trazas = {}, [], [], 0
    for e in d["encargos"]:
        if not dentro(e["terminado"], v) or not isinstance(e["tiempos"], dict):
            continue
        t = e["tiempos"]
        if t.get("con_trazas"):
            con_trazas += 1
        for k, s in (t.get("por_categoria_s") or {}).items():
            cats[k] = cats.get(k, 0) + (s or 0)
        espera_turno.append(t.get("espera_turno_s"))
        total.append(t.get("total_s"))
    tiempo = {"encargos": len(total), "con_trazas": con_trazas, "categorias": dict(sorted(cats.items(), key=lambda x: -x[1])),
              "espera_turno": estad(espera_turno), "total": estad(total), "agente": estad([e["agente_s"] for e in encs])}
    prompts = cambios_prompt(d.get("instalaciones") or [], d.get("versiones") or {}, v)
    for c in prompts:
        c.update(efecto(d, c))
    return {"semana": v, "dora": dora, "aciertos": aciertos, "costo": costo, "tiempo": tiempo, "notas": notas,
            "prs_mergeados": len(sem), "prs_jerry": len(jerry), "prompts": prompts}


def _contar(it):
    out = {}
    for x in it:
        out[x] = out.get(x, 0) + 1
    return out


# --------------------------------------------------------------------------------------------- lo que empeoró (frases) ---
def _g(c, ruta):
    for k in ruta.split("."):
        if c is None:
            return None
        c = c.get(k) if isinstance(c, dict) else None
    return c


# (ruta, n mínimo (ruta o número), mejor: «menos» | «mas», tipo, frase)
METRICAS = [
    ("dora.pedido_prod.mediana", "dora.pedido_prod.n", "menos", "dur", "De pedido a producción (mediana) pasó de {a} a {b}"),
    ("dora.lead_pr.mediana", "dora.lead_pr.n", "menos", "dur", "El lead time de PR abierto a producción (mediana) subió de {a} a {b}"),
    ("dora.lead_pr.p90", "dora.lead_pr.n", "menos", "dur", "El p90 de PR abierto a producción subió de {a} a {b}"),
    ("dora.cfr", "dora.deploys", "menos", "pct", "La tasa de cambios fallidos subió de {a} a {b}"),
    ("dora.recuperacion.mediana", "dora.recuperacion.n", "menos", "dur", "El tiempo de recuperación (mediana) subió de {a} a {b}"),
    ("dora.rojos", 1, "menos", "num", "Los deploys en rojo subieron de {a} a {b}"),
    ("dora.deploys", 1, "mas", "num", "Los deploys a producción bajaron de {a} a {b}"),
    ("aciertos.pct_sin_intervencion", "aciertos.jerry_mergeados", "mas", "pct",
     "Los PRs de Jerry que salieron sin intervención humana bajaron de {a} a {b}"),
    ("aciertos.rondas_por_pr", "aciertos.jerry_mergeados", "menos", "dec", "Las rondas de corrección por PR subieron de {a} a {b}"),
    ("aciertos.espera.mediana", "aciertos.espera.n", "menos", "dur", "La espera de los PRs que quedaron para Juan subió de {a} a {b}"),
    ("costo.por_pr.mediana", "costo.prs_con_costo", "menos", "usd", "El costo por PR en producción (mediana) subió de {a} a {b}"),
    ("tiempo.agente.mediana", "tiempo.agente.n", "menos", "dur", "El tiempo de agente por encargo (mediana) subió de {a} a {b}"),
    ("tiempo.espera_turno.mediana", "tiempo.espera_turno.n", "menos", "dur", "La espera de turno de los encargos subió de {a} a {b}"),
]
FMT = {"dur": dur, "pct": pct, "num": lambda x: num_es(x), "dec": lambda x: num_es(x, 2), "usd": usd}


def empeoro(act, ant):
    """3-5 frases para Juan: lo que empeoró contra la semana anterior y, si es poco, lo que sigue lejos de la meta."""
    cands = []
    for ruta, nmin, mejor, tipo, frase in METRICAS:
        a, b = _g(ant, ruta), _g(act, ruta)
        if a is None or b is None:
            continue
        na = nmin if isinstance(nmin, int) else _g(ant, nmin)
        nb = nmin if isinstance(nmin, int) else _g(act, nmin)
        if isinstance(nmin, str) and ((na or 0) < 3 or (nb or 0) < 3):
            continue
        peor = (b - a) if mejor == "menos" else (a - b)
        if peor <= 0:
            continue
        rel = peor / abs(a) if a else 1.0
        if tipo == "dur" and peor < 120 or tipo == "pct" and peor < 0.03 or tipo == "num" and peor < 2 or rel < 0.15:
            continue
        cands.append((rel, frase.format(a=FMT[tipo](a), b=FMT[tipo](b)) + "."))
    frases = [f for _, f in sorted(cands, key=lambda x: -x[0])][:5]
    if len(frases) < 3:
        m = _g(act, "dora.pedido_prod.mediana")
        if m is not None and m > META_PEDIDO_S:
            n = _g(act, "dora.pedido_prod.n")
            frases.append(f"Sigue lejos de la meta de 20 min de pedido a producción: mediana {dur(m)} en "
                          f"{n} pedido{'s' if n != 1 else ''}.")
    if len(frases) < 3:
        esp = _g(act, "aciertos.esperando_ahora") or []
        if esp:
            viejo = max(esp, key=lambda x: x["espera_s"])
            frases.append((f"{len(esp)} PRs siguen" if len(esp) != 1 else "1 PR sigue") + f" esperando a Juan; el más viejo "
                          f"(#{viejo['pr']}) lleva {dur(viejo['espera_s'])}.")
    if len(frases) < 3:
        falla = (_g(act, "aciertos.verificaciones") or {}).get("falla")
        if falla:
            frases.append(f"{falla} verificaciones en producción dieron falla." if falla > 1 else
                          "1 verificación en producción dio falla.")
    if len(frases) < 3:
        frases.append("Nada más empeoró de forma clara: el resto se mantuvo o mejoró." if frases else
                      "Nada empeoró de forma clara respecto de la semana anterior.")
    return frases[:5]


# ---------------------------------------------------------------------------------------------------- mensaje y HTML ---
def _rango(v):
    return f"{fecha_corta(v['desde'])} al {fecha_corta(v['hasta'])}" + (" (parcial)" if v["parcial"] else "")


def _comp(a, b, f):
    return f"{f(b)} (antes {f(a)})" if a is not None else f(b)


def mensaje(act, ant, frases):
    D, A, C = act["dora"], act["aciertos"], act["costo"]
    lp, pp = D["lead_pr"], D["pedido_prod"]
    ln = [f"Evaluador semanal de Jerry ({_rango(act['semana'])})",
          f"• Deploys a producción: {D['deploys']} (antes {ant['dora']['deploys']}); en rojo {D['rojos']}.",
          f"• PR abierto → producción: mediana {dur(lp['mediana'])}, p90 {dur(lp['p90'])} ({lp['n']} PRs).",
          f"• Pedido → producción: mediana {dur(pp['mediana'])} ({pp['n']} pedidos; "
          f"{pct(D['pedidos_meta'])} en 20 min o menos)." if pp["n"] else "• Pedido → producción: sin pedidos con ✅ esta semana.",
          f"• Cambios fallidos: {pct(D['cfr'], 1)} ({D['n_fallidos']} de {D['deploys']}); "
          f"recuperación mediana {dur(D['recuperacion']['mediana'])}.",
          f"• PRs de Jerry sin intervención humana: {pct(A['pct_sin_intervencion'])} "
          f"({A['sin_intervencion']} de {A['jerry_mergeados']})" +
          (f"; {num_es(A['rondas_por_pr'], 2)} rondas de corrección por PR." if A["rondas_registradas"] and A["rondas_por_pr"] is not None else "."),
          f"• Costo: {num_es(C['kiro_cred'])} créditos de Kiro (≈{usd(C['kiro_cred'] * USD_POR_CREDITO_KIRO)}) + "
          f"{usd(C['claude_usd'])} de Claude; mediana por PR en producción {usd(C['por_pr']['mediana'])}.",
          ]
    P = act.get("prompts") or []
    if P:
        cuenta = _contar(Path(c["archivo"]).name for c in P)
        ln.append(f"• Cambios de prompt o modelo: {len(P)} (" + ", ".join(f"{k} {n}" for k, n in cuenta.items()) +
                  "); antes y después, en el PDF.")
    ln += ["", "Lo que empeoró: " + " ".join(frases), "", "El detalle va en el PDF."]
    return "\n".join(ln)


CSS = """
:root { --tinta:#1d232b; --suave:#5b6573; --linea:#d9dee5; --fondo:#ffffff; --zona:#f4f6f9; --malo:#b3261e; --bueno:#1b7f3b; }
@page { size: A4; margin: 14mm 12mm; }
body { font-family: "DejaVu Sans", "Liberation Sans", Arial, sans-serif; color: var(--tinta); background: var(--fondo);
       font-size: 10.5pt; line-height: 1.38; margin: 0; }
h1 { font-size: 18pt; margin: 0 0 2px; } h2 { font-size: 13pt; margin: 18px 0 6px; border-bottom: 2px solid var(--linea);
     padding-bottom: 3px; } h3 { font-size: 11pt; margin: 12px 0 4px; }
.sub { color: var(--suave); margin-bottom: 10px; }
.caja { background: var(--zona); border-left: 4px solid var(--malo); padding: 8px 12px; margin: 10px 0; }
.caja li { margin: 2px 0; }
.kpis { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; margin: 10px 0; }
.kpi { border: 1px solid var(--linea); border-radius: 6px; padding: 7px 9px; }
.kpi .v { font-size: 15pt; font-weight: 700; } .kpi .l { color: var(--suave); font-size: 9pt; } .kpi .a { font-size: 8.5pt; color: var(--suave); }
table { border-collapse: collapse; width: 100%; margin: 4px 0 8px; font-size: 9.3pt; page-break-inside: auto; }
th, td { border-bottom: 1px solid var(--linea); padding: 3px 5px; text-align: left; vertical-align: top; }
th { background: var(--zona); font-weight: 600; } td.n, th.n { text-align: right; white-space: nowrap; }
.nota { color: var(--suave); font-size: 8.8pt; } .malo { color: var(--malo); } .bueno { color: var(--bueno); }
"""


def _tabla(cab, filas, num=()):
    h = "<table><tr>" + "".join(f"<th class='{'n' if i in num else ''}'>{html.escape(c)}</th>" for i, c in enumerate(cab)) + "</tr>"
    for f in filas:
        h += "<tr>" + "".join(f"<td class='{'n' if i in num else ''}'>{html.escape(str(c))}</td>" for i, c in enumerate(f)) + "</tr>"
    return h + "</table>"


def _kpi(lbl, val, antes=None):
    return (f"<div class='kpi'><div class='l'>{html.escape(lbl)}</div><div class='v'>{html.escape(val)}</div>"
            + (f"<div class='a'>semana anterior: {html.escape(antes)}</div>" if antes is not None else "") + "</div>")


def armar_html(act, ant, frases, errores=()):
    D, A, C, T = act["dora"], act["aciertos"], act["costo"], act["tiempo"]
    Da, Aa, Ca = ant["dora"], ant["aciertos"], ant["costo"]
    v = act["semana"]
    h = [f"<!doctype html><html lang='es'><head><meta charset='utf-8'><title>Evaluador semanal {v['desde']}</title>"
         f"<style>{CSS}</style></head><body>",
         f"<h1>Evaluador semanal de Jerry 2.0</h1><div class='sub'>Semana del {_rango(v)} (hora Bogotá), comparada con la del "
         f"{_rango(ant['semana'])}. Mide a Jerry como sistema: velocidad y estabilidad (DORA), aciertos y costo. "
         f"Generado el {datetime.now(BOG).strftime('%d-%m-%Y %H:%M')} (Bogotá).</div>",
         "<div class='caja'><b>Lo que empeoró</b><ul>" + "".join(f"<li>{html.escape(f)}</li>" for f in frases) + "</ul></div>",
         "<div class='kpis'>",
         _kpi("Deploys a producción", f"{D['deploys']} ({num_es(D['por_dia'], 1)}/día)", f"{Da['deploys']}"),
         _kpi("PR abierto → producción (mediana · p90)", f"{dur(D['lead_pr']['mediana'])} · {dur(D['lead_pr']['p90'])}",
              f"{dur(Da['lead_pr']['mediana'])} · {dur(Da['lead_pr']['p90'])}"),
         _kpi("Pedido → producción (mediana · p90)", f"{dur(D['pedido_prod']['mediana'])} · {dur(D['pedido_prod']['p90'])}",
              f"{dur(Da['pedido_prod']['mediana'])} · {dur(Da['pedido_prod']['p90'])}"),
         _kpi("Cambios fallidos · recuperación", f"{pct(D['cfr'], 1)} · {dur(D['recuperacion']['mediana'])}",
              f"{pct(Da['cfr'], 1)} · {dur(Da['recuperacion']['mediana'])}"),
         _kpi("PRs de Jerry sin intervención humana", f"{pct(A['pct_sin_intervencion'])} ({A['sin_intervencion']}/{A['jerry_mergeados']})",
              f"{pct(Aa['pct_sin_intervencion'])} ({Aa['sin_intervencion']}/{Aa['jerry_mergeados']})"),
         _kpi("Costo de la semana (≈USD)", f"{usd(C['usd_total'])}", f"{usd(Ca['usd_total'])}"),
         "</div>"]
    # DORA
    h.append("<h2>DORA</h2>")
    h.append(_tabla(["App", "Deploys", "Por día", "En rojo", "PR→prod mediana", "p90", "PRs", "Fallidos", "Tasa", "Recuperación"],
                    [[a["app"], a["deploys"], num_es(a["por_dia"], 1), a["rojos"], dur(a["lead"]["mediana"]), dur(a["lead"]["p90"]),
                      a["lead"]["n"], a["fallidos"], pct(a["cfr"], 1), dur(a["recuperacion"]["mediana"])] for a in D["por_app"]]
                    + [["Total", D["deploys"], num_es(D["por_dia"], 1), D["rojos"], dur(D["lead_pr"]["mediana"]),
                        dur(D["lead_pr"]["p90"]), D["lead_pr"]["n"], D["n_fallidos"], pct(D["cfr"], 1),
                        dur(D["recuperacion"]["mediana"])]], num=(1, 2, 3, 4, 5, 6, 7, 8, 9)))
    h.append(_tabla(["Tramo", "n", "Mediana", "p90", "Máximo", "Semana anterior (mediana · p90)"], [
        ["PR abierto → producción (todos)", D["lead_pr"]["n"], dur(D["lead_pr"]["mediana"]), dur(D["lead_pr"]["p90"]),
         dur(D["lead_pr"]["max"]), f"{dur(Da['lead_pr']['mediana'])} · {dur(Da['lead_pr']['p90'])}"],
        ["PR abierto → producción (Jerry)", D["lead_pr_jerry"]["n"], dur(D["lead_pr_jerry"]["mediana"]),
         dur(D["lead_pr_jerry"]["p90"]), dur(D["lead_pr_jerry"]["max"]),
         f"{dur(Da['lead_pr_jerry']['mediana'])} · {dur(Da['lead_pr_jerry']['p90'])}"],
        ["Merge → producción", D["merge_a_prod"]["n"], dur(D["merge_a_prod"]["mediana"]), dur(D["merge_a_prod"]["p90"]),
         dur(D["merge_a_prod"]["max"]), f"{dur(Da['merge_a_prod']['mediana'])} · {dur(Da['merge_a_prod']['p90'])}"],
        ["Pedido del equipo → producción", D["pedido_prod"]["n"], dur(D["pedido_prod"]["mediana"]), dur(D["pedido_prod"]["p90"]),
         dur(D["pedido_prod"]["max"]), f"{dur(Da['pedido_prod']['mediana'])} · {dur(Da['pedido_prod']['p90'])}"],
        ["Pedido del equipo → ✅ avisado", D["pedido_aviso"]["n"], dur(D["pedido_aviso"]["mediana"]), dur(D["pedido_aviso"]["p90"]),
         dur(D["pedido_aviso"]["max"]), f"{dur(Da['pedido_aviso']['mediana'])} · {dur(Da['pedido_aviso']['p90'])}"],
        ["Issue nueva → producción", D["issue_prod"]["n"], dur(D["issue_prod"]["mediana"]), dur(D["issue_prod"]["p90"]),
         dur(D["issue_prod"]["max"]), f"{dur(Da['issue_prod']['mediana'])} · {dur(Da['issue_prod']['p90'])}"],
    ], num=(1, 2, 3, 4)))
    h.append(f"<p class='nota'>Pedidos en 20 min o menos (meta de Juan): {pct(D['pedidos_meta'])}. Deploys en rojo: {D['rojos']}"
             f" (el siguiente verde llegó en {dur(D['recuperacion_rojos']['mediana'])} de mediana; {D['rojos_sin_recuperar']} sin verde "
             f"todavía). PRs mergeados sin registro de producción (docs, herramientas o apps sin deploy): {D['sin_prod']}. "
             f"Deploys de ramas que el registro marca como producción y aquí no cuentan (staging): {D['ramas_excluidas']}.</p>")
    if D["pedidos"]:
        h.append("<h3>Pedidos más lentos</h3>" + _tabla(["Pedido", "Quién", "PR", "A producción", "Al ✅"], [
            [p["clave"], p.get("quien") or "", f"#{p['pr']}", dur(p["a_prod_s"]), dur(p["a_aviso_s"])] for p in D["pedidos"][:8]],
            num=(3, 4)))
    if D["fallidos"]:
        h.append("<h3>Cambios fallidos</h3>" + _tabla(["PR", "App", "Por", "Arreglo", "Recuperación", "Detalle"], [
            [f"#{f['pr']}" if f["pr"] else "?", f.get("app") or "", f["por"], f"#{f['arreglo']}" if f.get("arreglo") else "—",
             dur(f["recuperacion_s"]), f.get("detalle") or ""] for f in D["fallidos"]], num=(4,)))
    # aciertos
    h.append("<h2>Aciertos</h2>")
    mi = ", ".join(f"{k}: {n}" for k, n in sorted(A["motivos_intervencion"].items(), key=lambda x: -x[1])) or "ninguna"
    h.append(f"<p>PRs de Jerry mergeados (ramas agent/ y hermes/, y la flota): <b>{A['jerry_mergeados']}</b> (de "
             f"{act['prs_mergeados']} PRs mergeados en el monorepo). "
             f"Salieron sin intervención humana: <b>{A['sin_intervencion']}</b> ({pct(A['pct_sin_intervencion'])}; antes "
             f"{pct(Aa['pct_sin_intervencion'])}). Intervenciones: {html.escape(mi)}.</p>")
    if A["rondas_registradas"]:
        rm = ", ".join(f"{k}: {n}" for k, n in sorted(A["rondas_motivos"].items(), key=lambda x: -x[1])) or "ninguna"
        h.append(f"<p>Rondas de corrección automática: <b>{A['rondas']}</b> ({num_es(A['rondas_por_pr'], 2)} por PR de Jerry; "
                 f"{A['prs_con_rondas']} PRs con al menos una). Por qué: {html.escape(rm)}. Correcciones que terminaron sin "
                 f"cambiar el PR: {len(A['correcciones_sin_cambio'])}"
                 + (f" ({', '.join('#' + str(n) for n in A['correcciones_sin_cambio'])})" if A["correcciones_sin_cambio"] else "")
                 + ".</p>")
    else:
        h.append("<p class='nota'>Rondas de corrección: se registran desde el camino rápido (27-nov 18:11 UTC); antes las "
                 "correcciones iban dentro de la pasada con agente y no quedaban separadas.</p>")
    V = A["veredictos"]
    hz = ", ".join(f"{k}: {n}" for k, n in sorted(A["hallazgos"].items())) or "ninguno"
    h.append(f"<p>Revisor independiente: <b>{A['veredictos_total']}</b> veredictos — aprobado {V['aprobado']}, cambios "
             f"{V['cambios']}, bloqueo {V['bloqueo']}; hallazgos por gravedad: {html.escape(hz)}; pidió aprobación de una "
             f"persona en {A['requiere_aprobacion']}. De los «cambios» y «bloqueos», {A['cambios_con_cambio']} terminaron con "
             f"un cambio real en el PR y <b>{len(A['cambios_sin_cambio'])}</b> sin cambio"
             + (f" ({', '.join('#' + str(x['pr']) + (' mergeado' if x['mergeado'] else '') for x in A['cambios_sin_cambio'][:12])})"
                if A["cambios_sin_cambio"] else "") + ".</p>")
    vv = A["verificaciones"]
    va = A["verificaciones_auto"]
    h.append(f"<p>Verificación en producción con agente (cuenta de QA, AWS, Sentry y video; por PR): ok {vv.get('ok', 0)}, "
             f"falla {vv.get('falla', 0)}"
             + (f" (rompen producción: {', '.join('#' + str(n) for n in A['verificaciones_rompen'])})" if A["verificaciones_rompen"] else "")
             + ", "
             f"no verificable {vv.get('no_verificable', 0)}, sin clasificar {vv.get('sin_clasificar', 0) + vv.get('sin_dato', 0)}"
             f"{', en curso ' + str(vv.get('en curso')) if vv.get('en curso') else ''}; con video {A['verificaciones_con_video']}. "
             f"Verificación automática (verificar-prod.py): verificado {va.get('verificado', 0)}, no aparece "
             f"{va.get('no_aparece', 0)}, sin superficie {va.get('sin_superficie', 0)}.</p>")
    h.append(f"<p>PRs que esperaron a Juan: <b>{len(A['esperas'])}</b>; los que se resolvieron esperaron "
             f"{dur(A['espera']['mediana'])} de mediana (máximo {dur(A['espera']['max'])}); siguen esperando "
             f"<b>{len(A['esperando_ahora'])}</b>.</p>")
    if A["esperas"]:
        h.append(_tabla(["PR", "Motivo", "Desde", "Espera", "Cómo terminó"], [
            [f"#{x['pr']}", x["motivo"], datetime.fromtimestamp(x["desde"], BOG).strftime("%d-%m %H:%M"), dur(x["espera_s"]),
             x["como"]] for x in A["esperas"][:12]], num=(3,)))
    if A["intervenciones"]:
        h.append("<h3>PRs de Jerry con intervención</h3>" + _tabla(["PR", "App", "Qué hubo"], [
            [f"#{x['n']}", x.get("app") or "", "; ".join(x["motivos"])] for x in A["intervenciones"][:20]]))
    # costo
    h.append("<h2>Costo</h2>")
    h.append(f"<p>Encargos de la semana: <b>{C['encargos']}</b> ({dur(C['agente_s'])} de agente). Kiro: <b>{num_es(C['kiro_cred'])}"
             f"</b> créditos (encargos {num_es(C['kiro_cred_encargos'])}, revisor {num_es(C['kiro_cred_revisor'])} en "
             f"{C['revisiones']} revisiones, otros {num_es(C['kiro_cred_otros'])}) ≈ {usd(C['kiro_cred'] * USD_POR_CREDITO_KIRO)}. "
             f"Claude: <b>{usd(C['claude_usd'])}</b> ({C['con_claude']} encargos con Claude). Total ≈ <b>{usd(C['usd_total'])}</b> "
             f"(antes {usd(Ca['usd_total'])}).</p>")
    h.append(f"<p>Por PR de Jerry que llegó a producción ({C['prs_con_costo']} PRs; sus encargos, repartidos si nombran varios PRs, "
             f"más el revisor): mediana {usd(C['por_pr']['mediana'])}, media {usd(C['por_pr']['media'])}, p90 "
             f"{usd(C['por_pr']['p90'])}; en créditos de Kiro, mediana {num_es(C['por_pr_kiro_cred']['mediana'])}. "
             f"Claude en esos PRs: {usd(C['por_pr_claude_usd'])}.</p>")
    h.append(_tabla(["Tipo de encargo", "Encargos", "Créditos Kiro", "USD Claude", "≈USD total", "Horas de agente"], [
        [k, x["n"], num_es(x["kiro_cred"]), usd(x["claude_usd"]), usd(x["claude_usd"] + x["kiro_cred"] * USD_POR_CREDITO_KIRO),
         num_es(x["agente_s"] / 3600, 1)] for k, x in sorted(C["por_tipo"].items(), key=lambda x: -x[1]["kiro_cred"])],
        num=(1, 2, 3, 4, 5)))
    if C["top_encargos"]:
        h.append("<h3>Encargos más caros</h3>" + _tabla(["Encargo", "Tipo", "Créditos Kiro", "USD Claude", "≈USD", "Agente"], [
            [f"{e['id']} — {e['titulo']}", e["tipo"], num_es(e["kiro_cred"]), usd(e["claude_usd"]), usd(e["usd"]),
             dur(e["agente_s"])] for e in C["top_encargos"]], num=(2, 3, 4, 5)))
    if C["top_prs"]:
        h.append("<h3>PRs más caros</h3>" + _tabla(["PR", "App", "Título", "Créditos Kiro", "Revisor", "≈USD", "Encargos"], [
            [f"#{x['pr']}", x.get("app") or "", x["titulo"], num_es(x["kiro_cred"]), num_es(x.get("revisor", 0)), usd(x["usd"]),
             len(x["encargos"])] for x in C["top_prs"]], num=(3, 4, 5, 6)))
    # tiempo
    tot = sum(T["categorias"].values()) or 1
    h.append("<h2>En qué se va el tiempo de los encargos</h2>")
    h.append(f"<p>{T['encargos']} encargos terminados con cronómetro ({T['con_trazas']} con trazas por comando). Duración "
             f"total mediana {dur(T['total']['mediana'])} (p90 {dur(T['total']['p90'])}); espera de turno mediana "
             f"{dur(T['espera_turno']['mediana'])} (p90 {dur(T['espera_turno']['p90'])}).</p>")
    if T["categorias"]:
        h.append(_tabla(["Categoría (cronometro.py)", "Horas", "Parte"], [
            [k, num_es(s / 3600, 1), pct(s / tot)] for k, s in T["categorias"].items()], num=(1, 2)))
    # prompts y modelos
    P = act.get("prompts") or []
    h.append("<h2>Cambios de prompt o modelo</h2>")
    if P:
        h.append(f"<p>{len(P)} instalaciones cambiaron un prompt o un modelo de los que más pesan (revisor, plantillas de la "
                 "pasada, reglas de los encargos). Antes y después: 48 h a cada lado, orientativo (puede haber otros cambios "
                 "en esas horas).</p>")
        h.append(_tabla(["Cuándo (UTC)", "Archivo", "Qué cambió", "48 h antes", "48 h después"], [
            [datetime.fromtimestamp(c["ts"], timezone.utc).strftime("%d-%m %H:%M"), f"{Path(c['archivo']).name} {c['sha']}",
             ", ".join(c["cambiaron"]) if c["cambiaron"] else "no se pudo comparar (falta una versión)",
             c.get("antes", ""), c.get("despues", "")] for c in P]))
    else:
        h.append("<p>Ninguna instalación de la semana cambió el revisor, las plantillas de la pasada ni las reglas de los "
                 "encargos.</p>")
    # método
    h.append("<h2>Cómo se mide</h2><ul class='nota'>"
             "<li>Deploys: state/deploy-ledger.jsonl, solo producción desde main o un tag de release; un deploy es un sha de una "
             "app (los dos workflows de Nova cuentan una vez).</li>"
             "<li>PR → producción: state/produccion.jsonl y logs/pasada-prs.log (el run del deploy); si falta, el siguiente deploy "
             "de main de su app dentro de 24 h. Pedido → producción: ~/whatsapp-jerry/avisar-en-prod.json (hora del reporte y del "
             "✅), sin los «ya estaba en producción».</li>"
             "<li>Cambios fallidos: PRs «Revert…», rollbacks (un tag que vuelve a un commit más viejo), hotfix y PRs que dicen que "
             "un PR de las 2 semanas anteriores rompió algo (regresión, rompió, causó…), y verificaciones en producción con "
             "falla. Recuperación: del deploy que falló al deploy del arreglo.</li>"
             "<li>Sin intervención humana: lo mergeó Jerry, sin commits ni revisiones de personas, nunca tuvo espera-juan, no "
             "está en ok-juan-prs.json y no es de la flota (que aprueba Juan en Torre).</li>"
             f"<li>Costo: Claude en USD equivalentes de API (lo informa Claude Code; con suscripción no es lo que se paga). "
             f"Kiro en créditos de cada sesión (~/.kiro/sessions/cli); el USD es un SUPUESTO de {num_es(USD_POR_CREDITO_KIRO, 2)} "
             "USD por crédito (plan de 10.000 créditos al mes por 200 USD). Solo lo que corre en hermes.</li>"
             "<li>Verificación con agente: se clasifica por el texto de la entrega (no hay campo estructurado todavía).</li>"
             + "".join(f"<li>{html.escape(n)}</li>" for n in act["notas"])
             + (("<li class='malo'>Fuentes que no se pudieron leer: " + html.escape("; ".join(errores)) + "</li>") if errores else "")
             + "</ul></body></html>")
    return "".join(h)


def a_pdf(html_path, pdf_path):
    chrome = None
    base = HOME / ".cache" / "ms-playwright"
    for d in sorted(base.iterdir(), reverse=True) if base.is_dir() else []:
        c = d / "chrome-linux64" / "chrome"
        if d.name.startswith("chromium-") and c.exists():
            chrome = c
            break
    if not chrome:
        raise RuntimeError("no hay chromium de Playwright")
    r = subprocess.run([str(chrome), "--headless=new", "--no-sandbox", "--disable-gpu", "--no-pdf-header-footer",
                        "--run-all-compositor-stages-before-draw", "--virtual-time-budget=5000",
                        f"--print-to-pdf={pdf_path}", f"file://{html_path}"], capture_output=True, text=True, timeout=300)
    if not Path(pdf_path).exists() or Path(pdf_path).stat().st_size < 5000:
        raise RuntimeError("no se generó el PDF: " + (r.stderr or "")[-300:])
    return pdf_path


# ---------------------------------------------------------------------------------------------------------- entrega ---
def juan_jid():
    p = leer_json(ST / "personas.json", {}) or {}
    for x in p.values():
        if isinstance(x, dict) and x.get("rol") == "approver":
            for w in x.get("whatsapp") or []:
                n = re.sub(r"[^0-9]", "", str(w))
                if n:
                    return f"{n}@s.whatsapp.net"
    return JUAN_JID_RESPALDO


def bandeja():
    sys.path.insert(0, str(HOME / ".hermes" / "scripts"))
    import dm_bandeja
    return dm_bandeja


def enviar(texto, doc, caption, b=None, espera=100):
    """El texto y el documento a Juan, por el WhatsApp de Jerry (mismo camino que el reporte semanal del equipo)."""
    b = b or bandeja()
    jid = juan_jid()
    r1 = b.wa_enviar(jid, texto)
    time.sleep(espera)   # el espaciado de WhatsApp entre envíos
    r2 = b.wa_enviar_archivo(jid, str(doc), "document", caption=caption)
    return [x.get("id") if isinstance(x, dict) else None for x in (r1, r2)]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--semana", help="primer día de los 7 días (AAAA-MM-DD, hora Bogotá)")
    ap.add_argument("--seco", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--salida")
    ap.add_argument("--sin-github", action="store_true")
    ap.add_argument("--forzar", action="store_true")
    a = ap.parse_args(argv)
    seco = a.seco or a.json
    if OFF.exists() and not seco:
        log("state/evaluador-semanal-off: no mido ni mando")
        return 0
    v = ventana(a.semana)
    va = anterior(v)
    enviados = leer_json(SALIDAS / "enviados.json", {}) or {}
    if not seco and not a.forzar and v["desde"] in enviados:
        log(f"la semana del {v['desde']} ya se mandó ({enviados[v['desde']].get('at')}): no repito")
        return 0
    t0 = time.time()
    d = juntar(va["ini"], github=not a.sin_github)
    act, ant = calcular(d, v), calcular(d, va)
    frases = empeoro(act, ant)
    salida = Path(a.salida) if a.salida else SALIDAS / v["desde"]
    salida.mkdir(parents=True, exist_ok=True)
    texto = mensaje(act, ant, frases)
    hp = salida / "evaluador.html"
    hp.write_text(armar_html(act, ant, frases, d["errores"]))
    (salida / "mensaje.txt").write_text(texto)
    (salida / "cifras.json").write_text(json.dumps({"actual": act, "anterior": ant, "empeoro": frases, "errores": d["errores"]},
                                                   ensure_ascii=False, indent=1, default=str))
    try:
        doc = a_pdf(hp, salida / f"Evaluador_semanal_{v['desde']}.pdf")
    except Exception as x:
        log(f"sin PDF ({str(x)[:200]}): va el HTML")
        doc = hp
    log(f"semana {v['desde']}: armado en {int(time.time() - t0)} s → {doc}" + (f" (fuentes con error: {'; '.join(d['errores'])})"
                                                                               if d["errores"] else ""))
    if a.json:
        print(json.dumps({"actual": act, "anterior": ant, "empeoro": frases, "errores": d["errores"]}, ensure_ascii=False,
                         indent=1, default=str))
    else:
        print(texto)
    if seco:
        log(f"[seco] no mando nada (a Juan irían el texto y {Path(doc).name})")
        return 0
    try:
        ids = enviar(texto, doc, f"Evaluador semanal de Jerry ({_rango(v)}): el detalle")
    except Exception as x:
        log(f"no pude mandarlo a Juan: {type(x).__name__}: {str(x)[:200]}")
        return 1
    enviados[v["desde"]] = {"at": iso(time.time()), "doc": str(doc), "ids": ids}
    SALIDAS.mkdir(parents=True, exist_ok=True)
    tmp = SALIDAS / "enviados.json.tmp"
    tmp.write_text(json.dumps(enviados, ensure_ascii=False, indent=1))
    os.replace(tmp, SALIDAS / "enviados.json")
    log(f"mandado a Juan: texto + {Path(doc).name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
