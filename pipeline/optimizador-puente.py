#!/usr/bin/env python3
"""optimizador-puente.py — hermes ↔ el optimizador de jerry 5 (timer jerry-optimizador-puente, cada 10 min).

28-nov (Juan: «en jerry 5 quiero montar un agente que esté viendo todo el rato los repos y AWS y busque optimizar latencia
o costos»). El agente vive en jerry 5 (usuario optimizador) solo con la llave de AWS de solo lectura y claude-reservas; no
tiene token de GitHub, de Sentry ni de Oracle. Este puente hace lo que necesita llaves, siempre con código fijo (sin modelo):

1. Le empuja los repos: espejo de main de ~/repos/Funnelchat y ~/repos/fun-api (se lee del clon local, sin tocarlo) por
   `git push` a la «puerta» de jerry 5 (~/.ssh/config: Host optimizador-j5, llave optimizador_ed25519 con command=puerta.sh).
2. Le deja datos en entrada/: deploys.jsonl (cada vez), prs.json (cada hora), sentry.json (rendimiento, cada 6 h), oci.json
   (costos de Oracle, cada 24 h) y estado-hallazgos.json (cada vez).
3. Se trae ~/salida (hallazgos, investigaciones, informes) y actúa con cada hallazgo nuevo:
   - código en una app del monorepo (no wapi-go/wapi-gateway/platform-gate), confianza media o alta, con ahorro ≥ 30 USD/mes
     o de latencia → issue (labels optimizacion + app:<app>) y encargo que lo implementa; sale por el camino rápido de siempre.
     Tope ENCARGOS_DIA por día; con state/optimizador-encargos-off no se lanza nada (va como aviso o al informe).
   - infra, «investigar_mas» o código que no se puede lanzar: si es urgente o ahorra ≥ 200 USD/mes, aviso a Juan (tope
     AVISOS_DIA); si no, queda para el informe del lunes.
   - el PDF del informe semanal → a Juan por WhatsApp.
4. Cada hora mira las issues abiertas por hallazgos: cerrada → «hecho».
Registro: state/optimizador/hallazgos.json; log: logs/optimizador-puente.log. Interruptor: state/optimizador-puente-off.
Uso: optimizador-puente.py [--seco]
"""
import io
import json
import re
import subprocess
import sys
import tarfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

HOME = Path.home()
PIPE = HOME / "pipeline"
ST = PIPE / "state"
D = ST / "optimizador"
LOG = PIPE / "logs" / "optimizador-puente.log"
HOST = "optimizador-j5"
REPO = "Funnelchat20/Funnelchat"
REPOS = {"Funnelchat": HOME / "repos" / "Funnelchat", "fun-api": HOME / "repos" / "fun-api"}
APPS_MONO = {"accounts", "conversations", "communities", "stats", "super-agents", "nova", "whalinks", "webhook-service",
             "pay", "ads", "backoffice"}
SOLO_JUAN = ("wapi-go", "wapi-gateway", "platform-gate")
ENCARGOS_DIA, AVISOS_DIA = 3, 4
AHORRO_ENCARGO, AHORRO_AVISO = 30, 200
JUAN_JID_RESPALDO = "573000000101@s.whatsapp.net"
SECO = "--seco" in sys.argv


def log(m):
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a") as f:
        f.write(time.strftime("%Y-%m-%d %H:%M:%S ", time.gmtime()) + ("[seco] " if SECO else "") + str(m) + "\n")


def leer(p, defecto=None):
    try:
        return json.loads(Path(p).read_text())
    except Exception:
        return defecto


def escribir(p, obj):
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    t = p.with_name(p.name + ".tmp")
    t.write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=str))
    t.replace(p)


def ssh(args, entrada=None, timeout=300):
    r = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", HOST, *args], input=entrada,
                       capture_output=True, timeout=timeout)
    if r.returncode:
        raise RuntimeError(f"ssh {args[0]}: {r.stderr.decode(errors='replace').strip()[-300:]}")
    return r.stdout


def poner(nombre, datos):
    if SECO:
        log(f"pondría {nombre} ({len(datos)} bytes)")
        return
    ssh(["poner", nombre], entrada=datos if isinstance(datos, bytes) else datos.encode())


def toca(clave, cada_s):
    cur = leer(D / "cursores.json", {}) or {}
    return time.time() - float(cur.get(clave) or 0) >= cada_s


def marcar(clave):
    cur = leer(D / "cursores.json", {}) or {}
    cur[clave] = int(time.time())
    escribir(D / "cursores.json", cur)


# ------------------------------------------------------------------------------------------------------------ repos ---
def empujar_repos():
    hechos = []
    for nombre, clon in REPOS.items():
        if not (clon / ".git").exists() and not (clon / "HEAD").exists():
            continue
        esp = D / "espejos" / f"{nombre}.git"
        if not esp.exists():
            esp.parent.mkdir(parents=True, exist_ok=True)
            subprocess.run(["git", "init", "-q", "--bare", str(esp)], check=True)
        cab = subprocess.run(["git", "-C", str(clon), "symbolic-ref", "-q", "refs/remotes/origin/HEAD"], capture_output=True,
                             text=True).stdout.strip() or "refs/remotes/origin/main"
        subprocess.run(["git", "--git-dir", str(esp), "fetch", "-q", "--no-tags", str(clon), f"+{cab}:refs/heads/main"],
                       check=True, timeout=600, capture_output=True)
        if SECO:
            hechos.append(f"{nombre} (seco)")
            continue
        r = subprocess.run(["git", "--git-dir", str(esp), "push", "-q", "--force", f"{HOST}:datos/git/{nombre}.git",
                            "refs/heads/main:refs/heads/main"], capture_output=True, text=True, timeout=900)
        if r.returncode:
            raise RuntimeError(f"push {nombre}: {r.stderr.strip()[-300:]}")
        hechos.append(nombre)
    return hechos


# ------------------------------------------------------------------------------------------------------------ datos ---
def exportar():
    hechos = []
    try:
        lineas = (ST / "deploy-ledger.jsonl").read_text().splitlines()[-2000:]
        poner("deploys.jsonl", "\n".join(lineas) + "\n")
        hechos.append("deploys")
    except FileNotFoundError:
        pass
    if toca("prs", 3600):
        desde = (datetime.now(timezone.utc) - timedelta(days=14)).strftime("%Y-%m-%d")
        r = subprocess.run(["gh", "pr", "list", "-R", REPO, "--state", "merged", "--search", f"merged:>={desde}", "--limit",
                            "300", "--json", "number,title,mergedAt,author,additions,deletions,labels,headRefName"],
                           capture_output=True, text=True, timeout=180)
        if r.returncode == 0:
            poner("prs.json", r.stdout)
            marcar("prs")
            hechos.append("prs")
    if toca("sentry", 6 * 3600):
        try:
            poner("sentry.json", json.dumps(sentry_rendimiento(), ensure_ascii=False))
            marcar("sentry")
            hechos.append("sentry")
        except Exception as e:
            log(f"sentry: {str(e)[:200]}")
    if toca("oci", 24 * 3600):
        try:
            poner("oci.json", json.dumps(oci_costos(), ensure_ascii=False))
            marcar("oci")
            hechos.append("oci")
        except Exception as e:
            log(f"oci: {str(e)[:200]}")
    return hechos


def sentry_rendimiento():
    """Rendimiento de 7 días desde el dataset de spans de Sentry (las transacciones viejas ya no llegan): las transacciones con
    más volumen (p50/p95), las consultas a la base y las llamadas HTTP que más tiempo suman, y los problemas de rendimiento
    abiertos (N+1, consultas lentas…). Cada parte por separado: si una falla, van las otras."""
    sys.path.insert(0, str(HOME / ".hermes" / "scripts"))
    import sentry_ro
    ev = f"/organizations/{sentry_ro.ORG}/events/"
    out, errores = {"at": int(time.time()), "fuente": "Sentry, dataset spans, 7 días"}, []
    partes = {
        "transacciones": dict(field=["transaction", "project", "p50(span.duration)", "p95(span.duration)", "count()"],
                              query="is_transaction:true", sort="-count()", per_page=100),
        "consultas_db": dict(field=["span.description", "project", "p95(span.duration)", "count()", "sum(span.duration)"],
                             query="span.op:db", sort="-sum(span.duration)", per_page=40),
        "http_salientes": dict(field=["span.description", "project", "p95(span.duration)", "count()", "sum(span.duration)"],
                               query="span.op:http.client", sort="-sum(span.duration)", per_page=40),
    }
    for nombre, q in partes.items():
        try:
            r = sentry_ro.get(ev, statsPeriod="7d", dataset="spans", **q)
            out[nombre] = [{k: (str(v)[:300] if isinstance(v, str) else v) for k, v in x.items()}
                           for x in (r or {}).get("data") or []]
        except Exception as e:
            errores.append(f"{nombre}: {str(e)[:150]}")
    try:
        perf = sentry_ro.get(f"/organizations/{sentry_ro.ORG}/issues/", query="is:unresolved issue.category:performance",
                             statsPeriod="14d", sort="freq", limit=50)
        out["problemas_rendimiento"] = [{k: i.get(k) for k in ("shortId", "title", "culprit", "count", "userCount", "lastSeen")}
                                        | {"proyecto": (i.get("project") or {}).get("slug")} for i in (perf or [])]
    except Exception as e:
        errores.append(f"problemas: {str(e)[:150]}")
    out["errores"] = errores
    return out


def oci_costos():
    """Costo diario por servicio de los últimos 30 días (usage API de Oracle, solo lectura)."""
    ten = ""
    for linea in (HOME / ".oci" / "config").read_text().splitlines():
        if linea.strip().startswith("tenancy"):
            ten = linea.split("=", 1)[1].strip()
            break
    hoy = datetime.now(timezone.utc).date()
    oci = HOME / ".local" / "bin" / "oci"   # en el timer, ~/.local/bin no está en el PATH
    r = subprocess.run([str(oci) if oci.exists() else "oci", "usage-api", "usage-summary", "request-summarized-usages", "--tenant-id", ten,
                        "--time-usage-started", f"{hoy - timedelta(days=30)}T00:00:00Z",
                        "--time-usage-ended", f"{hoy}T00:00:00Z", "--granularity", "DAILY", "--query-type", "COST",
                        "--group-by", '["service"]'], capture_output=True, text=True, timeout=180)
    if r.returncode:
        raise RuntimeError(r.stderr.strip()[-200:])
    items = json.loads(r.stdout).get("data", {}).get("items", [])
    return {"at": int(time.time()), "moneda": (items[0].get("currency") if items else None),
            "por_dia_servicio": [{"dia": str(i.get("time-usage-started", ""))[:10], "servicio": i.get("service"),
                                  "costo": i.get("computed-amount")} for i in items]}


# -------------------------------------------------------------------------------------------------------- hallazgos ---
def traer():
    datos = ssh(["sacar"], timeout=300)
    dest = D / "j5"
    dest.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(datos)) as t:
        for m in t.getmembers():
            if not m.isfile() or ".." in m.name or m.name.startswith("/"):
                continue
            if not re.match(r"^(hallazgos/[\w.-]+\.json|investigaciones/[\w.-]+\.md|informes/[\w.-]+\.(pdf|html))$", m.name):
                continue
            p = dest / m.name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(t.extractfile(m).read())
    return dest


def de_hoy(reg, campo):
    hoy = time.strftime("%Y-%m-%d", time.gmtime())
    return sum(1 for h in reg.values() if str(h.get(campo) or "").startswith(hoy))


def lanzable(h):
    app = str(h.get("app") or "")
    archivos = " ".join(h.get("archivos") or [])
    return (h.get("accion") == "codigo" and app in APPS_MONO and h.get("confianza") in ("alta", "media")
            and not any(x in archivos or x == app for x in SOLO_JUAN)
            and ((h.get("ahorro_usd_mes") or 0) >= AHORRO_ENCARGO or h.get("tipo") in ("latencia", "ambos")))


def cuerpo_issue(h):
    ev = "\n".join(f"- {x}" for x in h.get("evidencia") or [])
    ah = f"~{h['ahorro_usd_mes']:.0f} USD/mes" if h.get("ahorro_usd_mes") else "—"
    return (f"## Qué encontró el optimizador\n{h.get('titulo')}\n\n## Evidencia\n{ev}\n\n## Cambio propuesto\n{h.get('cambio')}\n\n"
            f"Archivos: {', '.join(h.get('archivos') or []) or '—'}\n\n## Valor\n- Ahorro: {ah}\n- Latencia: "
            f"{h.get('mejora_latencia') or '—'}\n- Confianza: {h.get('confianza')}\n\n## Riesgo\n{h.get('riesgo') or '—'}\n\n"
            f"## Cómo verificar\n{h.get('como_verificar') or '—'}\n\n<!-- optimizador:{h.get('_id')} clave:{h.get('clave')} -->")


def crear_issue(h):
    if SECO:
        return 0
    subprocess.run(["gh", "label", "create", "optimizacion", "-R", REPO, "--color", "0E8A16", "--description",
                    "Hallazgo del optimizador de costos y latencia (jerry 5)", "--force"], capture_output=True, timeout=60)
    r = subprocess.run(["gh", "issue", "create", "-R", REPO, "--title", f"[{h['app']}] Optimización: {h['titulo']}"[:200],
                        "--body", cuerpo_issue(h), "--label", "optimizacion", "--label", f"app:{h['app']}"],
                       capture_output=True, text=True, timeout=120)
    m = re.search(r"/issues/(\d+)", r.stdout or "")
    if not m:
        raise RuntimeError(f"gh issue create: {(r.stderr or r.stdout).strip()[-300:]}")
    return int(m.group(1))


def lanzar_encargo(h, n):
    texto = (f"Optimización de costos/latencia que encontró el optimizador de jerry 5 (issue #{n} del monorepo "
             f"{REPO}). Implementa el cambio en un PR chico contra main con «Closes #{n}» y pruebas si aplica.\n\n"
             f"{cuerpo_issue(h)}\n\nReglas: primero confirma en el código que el hallazgo es cierto; si no lo es o el cambio es "
             "riesgoso, no abras PR y explícalo en la entrega. Nada de migraciones destructivas ni cambios de comportamiento "
             "para el usuario. En el cuerpo del PR deja la evidencia y cómo se verifica después del deploy.")
    if SECO:
        return "seco"
    f = ST / "staging" / "optimizador" / f"{h['_id']}.md"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(texto)
    r = subprocess.run(["python3", str(PIPE / "encargo.py"), "nuevo", "--titulo", f"Optimización: {h['titulo']}"[:120],
                        "--archivo", str(f), "--clave", f"opt-{h['clave']}"[:80]], capture_output=True, text=True, timeout=120)
    lineas = (r.stdout or "").strip().splitlines()
    if r.returncode or not lineas:
        raise RuntimeError(f"encargo.py: {(r.stderr or r.stdout).strip()[-300:]}")
    return lineas[-1].strip()


def avisar_juan(texto):
    if SECO:
        log(f"le avisaría a Juan: {texto[:400]}")
        return
    py = "import sys; sys.path.insert(0, sys.argv[1]); import encargo; encargo.avisar_juan(sys.argv[2])"
    subprocess.run(["python3", "-c", py, str(PIPE), texto[:3500]], capture_output=True, text=True, cwd=str(HOME), timeout=400)


def texto_aviso(h):
    ah = f" · ahorro ~{h['ahorro_usd_mes']:.0f} USD/mes" if h.get("ahorro_usd_mes") else ""
    lat = f" · {h['mejora_latencia']}" if h.get("mejora_latencia") else ""
    quien = {"infra": "Es de infra: lo hace una persona con acceso a AWS/Oracle (yo solo leo).",
             "investigar_mas": "Falta un dato que no puedo leer."}.get(h.get("accion"), "")
    ev = "\n".join(f"• {x}" for x in (h.get("evidencia") or [])[:4])
    return (f"{'🚨' if h.get('urgente') else '💸'} Optimizador: {h.get('titulo')}{ah}{lat} (confianza {h.get('confianza')}).\n\n"
            f"{ev}\n\nCambio: {h.get('cambio')}\nRiesgo: {h.get('riesgo') or '—'}\n{quien}").strip()


def procesar(h, reg):
    hid = h["_id"]
    r = {**h, "visto_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    apagado = (ST / "optimizador-encargos-off").exists()
    try:
        if lanzable(h) and not apagado and de_hoy(reg, "encargo_at") < ENCARGOS_DIA:
            n = crear_issue(h)
            r.update(issue=n, estado=f"issue #{n}")
            enc = lanzar_encargo(h, n)
            r.update(encargo=enc, encargo_at=r["visto_at"], estado=f"issue #{n} · encargo en curso")
            if h.get("urgente"):
                avisar_juan(texto_aviso(h) + f"\n\nYa está en marcha: issue #{n}.")
        elif (h.get("urgente") or (h.get("ahorro_usd_mes") or 0) >= AHORRO_AVISO) and de_hoy(reg, "aviso_at") < AVISOS_DIA:
            avisar_juan(texto_aviso(h))
            r.update(aviso_at=r["visto_at"], estado="propuesta enviada a Juan")
        else:
            r["estado"] = "para el informe"
    except Exception as e:
        r["estado"] = f"error: {str(e)[:200]}"
        log(f"{hid}: {r['estado']}")
    reg[hid] = r
    log(f"{hid}: {h.get('accion')} «{h.get('titulo')}» → {r['estado']}")


def enviar_informe(pdf):
    if SECO:
        log(f"mandaría el informe {pdf.name}")
        return
    sys.path.insert(0, str(HOME / ".hermes" / "scripts"))
    import dm_bandeja as b
    jid = juan_jid()
    b.wa_enviar(jid, "📉 Informe semanal del optimizador de costos y latencia (jerry 5): lo que encontró, lo que ya está en "
                     "marcha y lo de infra que sigue pendiente.")
    time.sleep(100)
    b.wa_enviar_archivo(jid, str(pdf), "document", caption=pdf.stem.replace("_", " "))


def juan_jid():
    p = leer(ST / "personas.json", {}) or {}
    for x in p.values():
        if isinstance(x, dict) and x.get("rol") == "approver":
            for w in x.get("whatsapp") or []:
                n = re.sub(r"[^0-9]", "", str(w))
                if n:
                    return f"{n}@s.whatsapp.net"
    return JUAN_JID_RESPALDO


def revisar_issues(reg):
    cambio = False
    for h in reg.values():
        n = h.get("issue")
        if not n or str(h.get("estado", "")).startswith("hecho"):
            continue
        r = subprocess.run(["gh", "issue", "view", str(n), "-R", REPO, "--json", "state,stateReason"], capture_output=True,
                           text=True, timeout=60)
        try:
            j = json.loads(r.stdout)
        except Exception:
            continue
        if j.get("state") == "CLOSED":
            h["estado"] = f"hecho (issue #{n} cerrada)" if j.get("stateReason") != "NOT_PLANNED" else f"descartado (#{n})"
            cambio = True
    return cambio


def estado_para_j5(reg):
    return {k: {"estado": ("hecho" if str(v.get("estado", "")).startswith("hecho") else
                           "descartado" if str(v.get("estado", "")).startswith("descartado") else v.get("estado")),
                "issue": v.get("issue")} for k, v in reg.items()}


def main():
    if (ST / "optimizador-puente-off").exists():
        return 0
    D.mkdir(parents=True, exist_ok=True)
    reg = leer(D / "hallazgos.json", {}) or {}
    vistos = leer(D / "vistos.json", {"informes": []}) or {"informes": []}
    errores = []
    for nombre, fn in (("repos", empujar_repos), ("datos", exportar)):
        try:
            hechos = fn()
            if hechos and nombre == "repos" and toca("log-repos", 3600):
                log(f"repos empujados: {', '.join(hechos)}")
                marcar("log-repos")
        except Exception as e:
            errores.append(f"{nombre}: {str(e)[:300]}")
    try:
        dest = traer()
        for f in sorted((dest / "hallazgos").glob("*.json")):
            h = leer(f)
            if isinstance(h, dict) and h.get("_id") and h["_id"] not in reg:
                procesar(h, reg)
        for pdf in sorted((dest / "informes").glob("*.pdf")):
            if pdf.name not in vistos["informes"]:
                enviar_informe(pdf)
                vistos["informes"].append(pdf.name)
    except Exception as e:
        errores.append(f"traer: {str(e)[:300]}")
    if toca("issues", 3600):
        revisar_issues(reg)
        marcar("issues")
    if not SECO:
        escribir(D / "hallazgos.json", reg)
        escribir(D / "vistos.json", vistos)
        try:
            poner("estado-hallazgos.json", json.dumps(estado_para_j5(reg), ensure_ascii=False))
        except Exception as e:
            errores.append(f"estado: {str(e)[:200]}")
    for x in errores:
        log(f"error {x}")
    return 1 if errores else 0


if __name__ == "__main__":
    sys.exit(main())
