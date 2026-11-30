#!/usr/bin/env python3
"""Producción de los PRs del monorepo que mergea una persona (17-nov, Juan: «avísale a Laura que quedó resuelto cuando se
suba a prod»). merge-auto anota en state/produccion.jsonl lo que mergea él; lo que mergea Juan a mano en el monorepo no queda
anotado y entonces la bandeja nunca manda el «✅ … ya está en producción». Este vigilante (timer fischer-prod-mono, cada 10 min)
mira las promesas pendientes de ~/whatsapp-jerry/avisar-en-prod.json que tienen `pr_monorepo`:

1. el PR tiene que estar mergeado (gh pr view);
2. la app sale de su etiqueta app:<app> (23-nov: sin etiqueta, de los archivos si todos caen en una sola apps/<app>/);
3. tiene que haber una corrida EXITOSA del workflow de deploy de esa app (<app>-deploy.yml; nova: nova-build-image.yml)
   creada después del merge, cuyo commit ya incluya el merge (compare: ahead o identical);
4. entonces agrega a produccion.jsonl un evento «produccion» con la issue de la promesa y el PR, y la bandeja (dm_bandeja,
   wa_avisos_prod) manda el aviso en su próxima pasada (espera hasta 1 h por si llega la verificación).

Solo lectura en GitHub. Idempotente: no anota dos veces el mismo PR. Apagar: state/prod-mono-off. Uso: prod-mono.py [--seco]
23-nov: lo que no puede resolver (PR sin app, workflow que no existe) se dice UNA vez (state/prod-mono.json, «notas») y no
cada 10 min; un workflow que da 404 se anota una vez como hallazgo y no se vuelve a pedir hasta el día siguiente.
"""
import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

HOME = Path.home()
STATE = HOME / "pipeline" / "state"
AVISOS = HOME / "whatsapp-jerry" / "avisar-en-prod.json"
PROD = STATE / "produccion.jsonl"
EST_F = STATE / "prod-mono.json"
MONO = "Funnelchat20/Funnelchat"
SECO = "--seco" in sys.argv
ENV = {**os.environ, "HOME": str(HOME), "PATH": f"{HOME}/.local/bin:/usr/local/bin:/usr/bin:/bin"}


def log(m):
    print(time.strftime("%Y-%m-%d %H:%M:%S ") + m, flush=True)


def gh(*a):
    r = subprocess.run(["gh", *a], capture_output=True, text=True, env=ENV, timeout=60)
    if r.returncode:
        raise RuntimeError((r.stderr or r.stdout)[-200:])
    return json.loads(r.stdout or "null")


def ts_iso(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def ya_anotados():
    prs = set()
    try:
        with PROD.open() as f:
            for l in f:
                try:
                    d = json.loads(l)
                except Exception:
                    continue
                if d.get("evento") == "produccion" and d.get("pr"):
                    prs.add(str(d["pr"]).lower().rstrip("/"))
    except FileNotFoundError:
        pass
    return prs


JOB_PROD = {"nova": "deploy-ecs",   # 18-nov (revisión de novedades): el resto marca producción con el job marcar-produccion
            "backoffice": "marcar",   # 23-nov: en backoffice-deploy.yml el job que llama a marcar-produccion.yml es «marcar»
            "pay": "Vercel (production)", "ads": "EC2 (production)"}   # 27-nov: pay (#1446) y ads (#1473) al monorepo
WORKFLOW = {"nova": "nova-build-image.yml"}   # 23-nov: nova-deploy.yml no existe; nova despliega en deploy-ecs de este
REVISAR_SIN_WF_S = 86400   # un workflow que dio 404 se vuelve a pedir una vez por día (por si lo crean), sin repetir el log


def workflow_de(app):
    return WORKFLOW.get(app, f"{app}-deploy.yml")


def leer_estado():
    try:
        est = json.loads(EST_F.read_text())
    except Exception:
        est = {}
    est = est if isinstance(est, dict) else {}
    est.setdefault("notas", {})
    est.setdefault("sin_workflow", {})
    return est


def guardar_estado(est):
    if SECO:
        return
    tmp = EST_F.with_suffix(".tmp")
    tmp.write_text(json.dumps(est, ensure_ascii=False, indent=1))
    tmp.replace(EST_F)


def nota_una_vez(est, clave, motivo):
    """23-nov: lo que no se resuelve solo se dice una vez por clave (y otra vez solo si el motivo cambia), no cada 10 min."""
    if est["notas"].get(clave) == motivo:
        return
    est["notas"][clave] = motivo
    log(f"{clave}: {motivo}")


def app_de_archivos(pr):
    """23-nov: la app de un PR sin etiqueta app:, si todos sus archivos de apps/ son de una sola (si no, None)."""
    apps = {f["path"].split("/")[1] for f in pr.get("files") or [] if str(f.get("path") or "").startswith("apps/")
            and str(f["path"]).count("/") >= 2}
    return apps.pop() if len(apps) == 1 else None


def es_produccion(app, run_id):
    """18-nov: ¿la corrida de deploy fue a PRODUCCIÓN? Su job marcar-produccion (nova: deploy-ecs) tiene que terminar en
    verde; en un deploy a staging o test ese job queda «skipped». Falla cerrado: si no se puede leer, no cuenta."""
    try:
        jobs = (gh("run", "view", str(run_id), "-R", MONO, "--json", "jobs") or {}).get("jobs") or []
    except Exception:
        return False
    pref = JOB_PROD.get(app, "marcar-produccion")
    return any(str(j.get("name") or "").startswith(pref) and j.get("conclusion") == "success" for j in jobs)


def main():
    if (STATE / "prod-mono-off").exists():
        return
    try:
        avisos = json.loads(AVISOS.read_text())
    except Exception as e:
        log(f"no pude leer avisar-en-prod.json: {e}")
        return
    hechos = ya_anotados()
    est = leer_estado()
    for clave, v in avisos.items():
        if clave.startswith("_") or not isinstance(v, dict) or v.get("estado") not in (None, "pendiente"):
            continue
        url = str(v.get("pr_monorepo") or "")
        if f"github.com/{MONO.lower()}/pull/" not in url.lower() or url.lower().rstrip("/") in hechos:
            continue
        num = url.rstrip("/").rsplit("/", 1)[1]
        try:
            pr = gh("pr", "view", num, "-R", MONO, "--json", "state,mergedAt,mergeCommit,labels,title,files")
        except Exception as e:
            log(f"{clave}: no pude leer el PR #{num}: {e}")
            continue
        if pr.get("state") != "MERGED" or not pr.get("mergedAt"):
            continue
        apps = [l["name"].split(":", 1)[1] for l in pr.get("labels") or [] if l["name"].startswith("app:")]
        if not apps and app_de_archivos(pr):   # 23-nov (#711): sin etiqueta no se traba si los archivos dicen la app
            apps = [app_de_archivos(pr)]
            nota_una_vez(est, clave, f"el PR #{num} no tiene etiqueta app:; por sus archivos es de apps/{apps[0]}/ "
                                     f"(le falta app:{apps[0]})")
        if len(apps) != 1:
            nota_una_vez(est, clave, f"el PR #{num} tiene {len(apps)} etiquetas app:; no sé qué deploy mirar")
            continue
        app, merged, sha = apps[0], ts_iso(pr["mergedAt"]), (pr.get("mergeCommit") or {}).get("oid")
        wf = workflow_de(app)
        sin = est["sin_workflow"].get(wf)
        if sin and time.time() - float(sin.get("revisado") or 0) < REVISAR_SIN_WF_S:
            continue   # ya se anotó que no existe: no se pide cada 10 min
        try:
            runs = gh("run", "list", "-R", MONO, "--workflow", wf, "--limit", "30",
                      "--json", "databaseId,conclusion,status,createdAt,headSha,url,event")
        except Exception as e:
            if "404" in str(e) and "not found" in str(e).lower():   # 23-nov: el workflow no existe; se anota una vez
                if not sin:
                    log(f"{clave}: el workflow {wf} de {app} no existe (HTTP 404); lo anoto una vez y no lo pido hasta "
                        "mañana")
                    anotar_hallazgo(f"prod-mono: el workflow {wf} de {app} no existe",
                                    f"{clave} (PR #{num}) espera el deploy de {app} y {wf} da 404 en {MONO}: el aviso "
                                    "«ya está en producción» no sale hasta que prod-mono sepa qué workflow despliega esa app.")
                est["sin_workflow"][wf] = {"desde": (sin or {}).get("desde") or int(time.time()), "revisado": int(time.time()),
                                           "app": app}
                continue
            log(f"{clave}: no pude leer los deploys de {app}: {e}")
            continue
        est["sin_workflow"].pop(wf, None)
        listo = None
        for r in sorted(runs or [], key=lambda r: r["createdAt"]):
            if r.get("conclusion") != "success" or ts_iso(r["createdAt"]) < merged:
                continue
            if not es_produccion(app, r.get("databaseId")):   # 18-nov: un deploy a staging no es producción
                continue
            try:
                cmp = gh("api", f"repos/{MONO}/compare/{sha}...{r['headSha']}", "--jq", "{status: .status}")
            except Exception:
                continue
            if (cmp or {}).get("status") in ("ahead", "identical"):
                listo = r
                break
        if not listo:
            continue
        ev = {"ts": int(ts_iso(listo["createdAt"])), "fecha": time.strftime("%Y-%m-%d %H:%M"), "evento": "produccion",
              "tarjeta": None, "titulo": f"[{clave}] {pr.get('title', '')[:90]}", "repo": "Funnelchat", "app": app,
              "pr": url, "tipo": "mejora", "spec": None, "issues": [clave], "nivel": None,
              "deploy": f"{app}: {wf} → success {listo['url']}", "origen": "prod-mono (merge de una persona)"}
        if SECO:
            log(f"[seco] anotaría producción de {clave}: PR #{num}, deploy {listo['url']}")
            continue
        with PROD.open("a") as f:
            f.write(json.dumps(ev, ensure_ascii=False) + "\n")
        hechos.add(url.lower().rstrip("/"))
        log(f"{clave}: PR #{num} mergeado y desplegado ({listo['url']}); anotado en produccion.jsonl")
    vivas = {k for k, v in avisos.items() if isinstance(v, dict) and v.get("estado") in (None, "pendiente")}
    est["notas"] = {k: m for k, m in est["notas"].items() if k in vivas}   # las promesas cumplidas no dejan notas
    guardar_estado(est)


def anotar_hallazgo(titulo, detalle):
    if SECO:
        log(f"[seco] anotaría el hallazgo «{titulo}»")
        return
    try:
        sys.path.insert(1, str(HOME / "pipeline"))
        import hallazgo
        hallazgo.anotar("prod-mono", titulo, detalle, "", "Aviso de producción que no sale")
    except Exception as e:
        log(f"no pude anotar el hallazgo: {e}")


if __name__ == "__main__":
    main()
