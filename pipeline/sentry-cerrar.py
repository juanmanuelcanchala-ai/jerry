#!/usr/bin/env python3
"""Centinela: cierra en Sentry los errores ya arreglados (28-nov; mapa de agentes: «cierra el error tras 72 h»).

Un issue de Sentry se marca resuelto cuando:
  1. un arreglo que lo nombra llegó a producción:
     - un PR mergeado del monorepo que lo nombra (shortId como CONVERSATIONS-D8 o el link sentry.io/issues/<id>) en su
       título, su cuerpo o el de la issue que cierra; llegó a producción con el primer deploy en verde de la app de ese
       proyecto que ya trae el merge (state/deploy-ledger.jsonl);
     - o un encargo de verificación «En producción …» (clave verificacion-prod-<app>-<sha>) que dice en la misma frase que
       ese shortId «se puede marcar como resuelto» (o «resuelto», «resolved»); llegó con ese deploy;
  2. sigue sin resolver en Sentry y su último evento (lastSeen) es ANTERIOR a ese deploy (si apareció después, el arreglo no
     alcanzó: no se toca);
  3. pasaron 72 h desde el deploy (y desde el último evento) sin eventos nuevos.
Se marca «resuelto en la release» del deploy si Sentry tiene esa release en el proyecto (los front usan el sha como
release); si no, «resuelto» a secas (cualquier evento nuevo lo reabre como regresión). Deja una nota en el issue.

Escribe con ~/.hermes/secretos/SENTRY_WRITE_TOKEN (se lee al escribir; nunca se imprime). Sin ese archivo, o con --seco,
solo lista lo que cerraría. Lee con sentry_ro (token de lectura). Estado: state/sentry-cerrar.json. Interruptor:
state/sentry-cerrar-off. Timer: jerry-sentry-cerrar (cada 3 h; la unidad solo arranca si existe el token).
Scopes del token de escritura: event:write (cambiar el estado del issue y dejar la nota) — la lectura sigue con sentry_ro.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

HOME = Path.home()
PIPE = HOME / "pipeline"
STATE = PIPE / "state"
SCRIPTS = HOME / ".hermes" / "scripts"
TOKEN_F = HOME / ".hermes" / "secretos" / "SENTRY_WRITE_TOKEN"
EST_F = STATE / "sentry-cerrar.json"
OFF = STATE / "sentry-cerrar-off"
LEDGER = STATE / "deploy-ledger.jsonl"
ENCARGOS = HOME / "encargos"
POLITICA_F = PIPE / "rollback-policy.yml"
REPO = "Funnelchat20/Funnelchat"
ENV = {**os.environ, "HOME": str(HOME), "PATH": f"{HOME}/.local/bin:/usr/local/bin:/usr/bin:/bin"}
ESPERA_H = 72
DIAS_PRS = 21
MAX_CIERRES = 25          # por corrida: si un día aparecen 200 de golpe, algo está mal en la detección
# los prefijos de shortId de los proyectos de Sentry (los más largos primero: CLI-COMMUNITIES-API antes que COMMUNITIES-API)
PREFIJOS = sorted(["CONVERSATIONS-API", "CONVERSATIONS", "CHAT", "ACCOUNTS-API", "ACCOUNTS", "DASHBOARD", "LOGIN",
                   "BACKOFFICE", "COMMUNITIES-API", "CLI-COMMUNITIES-API", "COMMUNITIES", "AI-AGENT-API",
                   "AI-AGENT-FRONTEND", "WHA-LINK"], key=len, reverse=True)
SHORT_RE = re.compile(r"(?<![A-Za-z0-9-])(" + "|".join(re.escape(p) for p in PREFIJOS) + r")-([0-9A-Z]{1,6})(?![A-Za-z0-9])")
URL_RE = re.compile(r"sentry\.io/(?:organizations/[\w-]+/)?issues/(\d{5,})")
RESUELTO_RE = re.compile(r"resuelt[oa]|resolved|marcar(lo)? como resuelt", re.I)

SECO = False


def log(m):
    print(time.strftime("%Y-%m-%d %H:%M:%S ") + ("[seco] " if SECO else "") + m, flush=True)


def ts(v):
    if not v:
        return 0.0
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def hhmm(t):
    return time.strftime("%d/%m %H:%M UTC", time.gmtime(t))


def leer(p, defecto=None):
    try:
        return json.loads(Path(p).read_text())
    except Exception:
        return defecto


def gh_json(*a, timeout=120):
    r = subprocess.run(["gh", *a], capture_output=True, text=True, env=ENV, timeout=timeout)
    if r.returncode:
        raise RuntimeError(f"gh {' '.join(a[:3])}: {(r.stderr or r.stdout).strip()[-200:]}")
    return json.loads(r.stdout or "null")


def _sentry():
    if str(SCRIPTS) not in sys.path:
        sys.path.insert(0, str(SCRIPTS))
    import sentry_ro
    return sentry_ro


def proyecto_de_short(short):
    m = SHORT_RE.fullmatch(short)
    return m.group(1).lower() if m else None


APP_DEFECTO = {"conversations-api": "conversations", "conversations": "conversations", "chat": "conversations",
               "accounts-api": "accounts", "accounts": "accounts", "dashboard": "accounts", "login": "accounts",
               "communities-api": "communities", "cli-communities-api": "communities", "communities": "communities",
               "ai-agent-api": "super-agents", "ai-agent-frontend": "super-agents", "backoffice": "backoffice",
               "wha-link": "whalinks"}


def app_de_proyecto():
    """{proyecto de Sentry: app del monorepo}, de la política de rollback (misma fuente de verdad) sobre APP_DEFECTO."""
    try:
        import yaml
        pol = yaml.safe_load(POLITICA_F.read_text()) or {}
    except Exception:
        pol = {}
    out = dict(APP_DEFECTO)
    for app, c in (pol.get("apps") or {}).items():
        for slug in (c or {}).get("sentry") or {}:
            out[slug] = app
    return out


def referencias(texto):
    """[("short", "CONVERSATIONS-D8") | ("id", "7863641212")] que aparecen en un texto."""
    out = [("short", f"{m.group(1)}-{m.group(2)}") for m in SHORT_RE.finditer(texto or "")]
    out += [("id", m.group(1)) for m in URL_RE.finditer(texto or "")]
    vistos, uniq = set(), []
    for r in out:
        if r not in vistos:
            vistos.add(r)
            uniq.append(r)
    return uniq


def refs_resueltas(texto):
    """Referencias que una verificación da por resueltas: en la misma frase que «resuelto/resolved»."""
    out = []
    for frase in re.split(r"(?<=[.!?])\s+|\n+", texto or ""):
        if RESUELTO_RE.search(frase):
            out += [r for r in referencias(frase) if r not in out]
    return out


# ---------------------------------------------------------------- de dónde salen los candidatos

def deploys_de(app, ledger):
    return sorted((e for e in ledger if e.get("repo") == f"Funnelchat:{app}" and e.get("conclusion") == "success"
                   and e.get("ambiente") == "produccion"), key=lambda e: ts(e.get("inicio")))


def incluye(sha, run_sha):
    if not sha or not run_sha:
        return False
    if sha == run_sha:
        return True
    try:
        c = gh_json("api", f"repos/{REPO}/compare/{sha}...{run_sha}", "--jq", "{status: .status}") or {}
    except Exception:
        return False
    return c.get("status") in ("ahead", "identical")


def deploy_con(app, merge_sha, merged_at, ledger, cache):
    """El primer deploy en verde a producción de la app que ya trae el merge: (inicio, sha), o None."""
    k = f"{app}:{merge_sha}"
    if k in cache:
        return tuple(cache[k]) if cache[k] else None
    res = None
    for e in deploys_de(app, ledger):
        if ts(e.get("inicio")) < merged_at - 60:
            continue
        if e.get("ref") == "main" or incluye(merge_sha, e.get("sha")):   # main es lineal: lo que salió después lo trae
            res = (ts(e.get("fin") or e.get("inicio")), e.get("sha"))
            break
    cache[k] = list(res) if res else None
    return res


def proyecto_de_ref(r, cache):
    """Proyecto de Sentry de una referencia: del prefijo del shortId, o preguntándole a Sentry por el id (con caché)."""
    if r[0] == "short":
        return proyecto_de_short(r[1])
    c = cache.setdefault("proyecto_id", {})
    if r[1] not in c:
        try:
            c[r[1]] = ((issue_de(r) or {}).get("project") or {}).get("slug")
        except Exception:
            return None
    return c[r[1]]


def candidatos_prs(ledger, cache, ahora, app_de, stats=None):
    """{ref: {"desde": t de producción, "sha", "fuente"}} de los PRs mergeados que nombran issues de Sentry."""
    stats = stats if stats is not None else {}
    stats.setdefault("con_refs", 0)
    prs = gh_json("pr", "list", "-R", REPO, "--state", "merged", "--limit", "1000", "--search",
                  f"merged:>={time.strftime('%Y-%m-%d', time.gmtime(ahora - DIAS_PRS * 86400))}", "--json",
                  "number,title,body,mergedAt,mergeCommit,closingIssuesReferences") or []
    issues_txt = cache.setdefault("issues_gh", {})
    out = {}
    for p in prs:
        textos = [p.get("title") or "", p.get("body") or ""]
        for i in (p.get("closingIssuesReferences") or [])[:5]:
            n = str(i.get("number"))
            if n not in issues_txt:
                try:
                    v = gh_json("issue", "view", n, "-R", REPO, "--json", "title,body") or {}
                    issues_txt[n] = f"{v.get('title') or ''}\n{v.get('body') or ''}"[:20000]
                except Exception:
                    issues_txt[n] = ""
            textos.append(issues_txt[n])
        refs = referencias("\n".join(textos))
        if not refs:
            continue
        stats["con_refs"] += 1
        sha = (p.get("mergeCommit") or {}).get("oid")
        for r in refs:
            app = app_de.get(proyecto_de_ref(r, cache))
            if not app:
                continue
            d = deploy_con(app, sha, ts(p.get("mergedAt")), ledger, cache.setdefault("deploys", {}))
            if d and (r not in out or d[0] < out[r]["desde"]):
                out[r] = {"desde": d[0], "sha": d[1], "fuente": f"PR #{p['number']}", "app": app}
    stats["prs"] = len(prs)
    return out


def candidatos_encargos(ahora):
    """Verificaciones «En producción …» que dicen que un issue ya se puede marcar resuelto."""
    out = {}
    for f in ENCARGOS.glob("*/estado.json"):
        e = leer(f, {}) or {}
        clave = str(e.get("clave") or "")
        m = re.match(r"^verificacion-prod-([a-z-]+?)-([0-9a-f]{7,40})$", clave)
        if not m or ahora - float(e.get("creado_at") or 0) > DIAS_PRS * 86400:
            continue
        d = f.parent
        texto = str((leer(d / "ENTREGA.json", {}) or {}).get("texto") or "")
        try:
            texto += "\n" + (d / "AVANCE.md").read_text(errors="replace")[:30000]
        except FileNotFoundError:
            pass
        for r in refs_resueltas(texto):
            t = float(e.get("creado_at") or 0)
            if r not in out or t < out[r]["desde"]:
                out[r] = {"desde": t, "sha": m.group(2), "fuente": f"verificación {e.get('id')}", "app": m.group(1)}
    return out


# ---------------------------------------------------------------- Sentry

def issue_de(ref):
    s = _sentry()
    if ref[0] == "short":
        d = s.get(f"/organizations/{s.ORG}/shortids/{ref[1]}/")
        return d.get("group") or {}
    return s.get(f"/organizations/{s.ORG}/issues/{ref[1]}/")


def release_de(i, sha):
    """La versión de la release del deploy si Sentry la tiene en ese proyecto (los front usan el sha completo)."""
    if not sha or len(sha) < 40:
        return None
    s = _sentry()
    try:
        r = s.get(f"/organizations/{s.ORG}/releases/{sha}/")
    except Exception:
        return None
    proy = (i.get("project") or {}).get("slug")
    return sha if any(p.get("slug") == proy for p in r.get("projects") or []) else None


def evaluar(ref, c, i, ahora):
    """(accion, motivo): cerrar | esperar | nada."""
    if not i:
        return "nada", "no existe en Sentry"
    if i.get("status") != "unresolved":
        return "nada", f"ya está {i.get('status')}"
    ultimo = ts(i.get("lastSeen"))
    if ultimo > c["desde"]:
        return "nada", f"tuvo eventos después del arreglo (último {hhmm(ultimo)}, arreglo en producción {hhmm(c['desde'])})"
    falta = c["desde"] + ESPERA_H * 3600 - ahora
    if falta > 0:
        return "esperar", f"faltan {falta / 3600:.0f} h para las {ESPERA_H} h sin eventos"
    return "cerrar", f"sin eventos desde {hhmm(ultimo)}; el arreglo ({c['fuente']}) está en producción desde {hhmm(c['desde'])}"


def escribir_sentry(metodo, path, cuerpo):
    """PUT/POST con el token de escritura. El token se lee acá y no sale de esta función."""
    token = TOKEN_F.read_text().strip()
    s = _sentry()
    req = urllib.request.Request(s.API + path, data=json.dumps(cuerpo).encode(), method=metodo,
                                 headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            return json.loads(r.read().decode() or "null")
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"sentry {metodo} {path}: {e.code} {e.read().decode()[:200]}")


def cerrar(i, c, release):
    s = _sentry()
    det = {"inRelease": release} if release else {}
    escribir_sentry("PUT", f"/organizations/{s.ORG}/issues/?id={i['id']}", {"status": "resolved", "statusDetails": det})
    nota = (f"Resuelto por Jerry (Centinela): el arreglo ({c['fuente']}) está en producción desde {hhmm(c['desde'])} y este "
            f"issue no tuvo eventos en {ESPERA_H} h." + (f" Resuelto en la release {release[:12]}." if release else ""))
    try:
        escribir_sentry("POST", f"/issues/{i['id']}/comments/", {"text": nota})
    except Exception as e:
        log(f"{i.get('shortId')}: cerrado, pero no pude dejar la nota ({str(e)[:120]})")


def corrida(seco):
    ahora = time.time()
    st = leer(EST_F, {}) or {}
    cache = st.setdefault("cache", {})
    ledger = [json.loads(l) for l in LEDGER.read_text().splitlines() if l.strip()] if LEDGER.exists() else []
    app_de = app_de_proyecto()
    stats = {}
    cands = candidatos_prs(ledger, cache, ahora, app_de, stats)
    for r, c in candidatos_encargos(ahora).items():
        if r not in cands or c["desde"] < cands[r]["desde"]:
            cands[r] = c
    cerrados = st.setdefault("cerrados", {})
    filas, n_cierres, vistos = [], 0, set()
    for r, c in sorted(cands.items(), key=lambda x: x[1]["desde"]):   # el arreglo más viejo primero
        k = f"{r[0]}:{r[1]}"
        if k in cerrados:
            continue
        try:
            i = issue_de(r)
        except Exception as e:
            filas.append((k, "nada", f"no pude leerlo ({str(e)[:80]})"))
            continue
        if not i or str(i.get("id")) in vistos or f"id:{i.get('id')}" in cerrados:
            continue   # el mismo issue por shortId y por link: una vez
        vistos.add(str(i.get("id")))
        accion, motivo = evaluar(r, c, i, ahora)
        if accion == "cerrar" and n_cierres >= MAX_CIERRES:
            accion, motivo = "esperar", f"tope de {MAX_CIERRES} cierres por corrida"
        if accion == "cerrar":
            rel = release_de(i, c.get("sha"))
            if seco:
                log(f"cerraría {i.get('shortId')} ({i.get('title', '')[:80]}): {motivo}"
                    + (f" · en la release {rel[:12]}" if rel else ""))
            else:
                try:
                    cerrar(i, c, rel)
                    cerrados[f"id:{i.get('id')}"] = {"short": i.get("shortId"), "id": i.get("id"), "at": int(ahora), "fuente": c["fuente"],
                                   "release": rel}
                    log(f"cerrado {i.get('shortId')}: {motivo}")
                    try:
                        sys.path.insert(0, str(PIPE))
                        import hallazgo
                        hallazgo.anotar("centinela", f"Sentry: {i.get('shortId')} resuelto",
                                        f"{i.get('title', '')[:200]} — {motivo}. {i.get('permalink', '')}")
                    except Exception:
                        pass
                except Exception as e:
                    log(f"no pude cerrar {i.get('shortId')}: {str(e)[:200]}")
                    continue
            n_cierres += 1
        filas.append((f"{i.get('shortId') or k}", accion, motivo))
    for k, a, m in filas:
        if a != "cerrar":
            log(f"{k}: {a} — {m}")
    log(f"{stats.get('prs', 0)} PRs mergeados en {DIAS_PRS} días, {stats.get('con_refs', 0)} nombran issues de Sentry; "
        f"{len(cands)} issues con el arreglo en producción; {n_cierres} {'cerraría' if seco else 'cerrados'}, "
        f"{sum(1 for _, a, _ in filas if a == 'esperar')} esperando las {ESPERA_H} h")
    if not seco:
        st["cerrados"] = dict(sorted(cerrados.items(), key=lambda x: x[1]["at"])[-500:])
        st["_ultima"] = int(ahora)
        t = EST_F.with_suffix(".tmp")
        t.write_text(json.dumps(st, ensure_ascii=False, indent=1))
        t.replace(EST_F)
    return 0


def main():
    global SECO
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("--seco", action="store_true", help="lista lo que cerraría, sin escribir en Sentry ni en el estado")
    a = ap.parse_args()
    if OFF.exists() and not a.seco:
        log("state/sentry-cerrar-off: no hago nada")
        return 0
    SECO = a.seco or not TOKEN_F.exists()
    if not a.seco and not TOKEN_F.exists():
        log(f"sin {TOKEN_F.name} (token de Sentry con event:write): solo listo lo que cerraría")
    return corrida(SECO)


if __name__ == "__main__":
    sys.exit(main())
