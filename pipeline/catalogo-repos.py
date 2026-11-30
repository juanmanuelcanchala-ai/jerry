#!/usr/bin/env python3
"""Catálogo de todos los repos de Funnelchat20, FunnelchatMarketing y funnelchat-backups, y copias de solo lectura (26-nov).

Juan: «revisa la organización de FunnelChat Marketing y que Jerry también tenga en mente los repositorios que están ahí»,
«también revisa que tenga los repos útiles de la organización funnelchat» y «jerry tiene que tener acceso a todos los repos
que le pidan para poder desbloquear al equipo».

  catalogo-repos.py                     trae o actualiza todas las copias y rehace ~/repos/CATALOGO.md (timer jerry-catalogo-repos)
  catalogo-repos.py actualizar <repo>   solo esa copia (la corre un encargo antes de leer, para tener lo último)
  catalogo-repos.py traer <org>/<repo>  copia de solo lectura de cualquier otro repo de esas organizaciones; queda en la lista
                                        (state/catalogo-repos-extra.json) y el timer la mantiene al día
  catalogo-repos.py trabajo <repo>      clon de trabajo de un repo de Funnelchat20 en ~/repos/<repo>, con un guardia de push
                                        (solo ramas hermes/*, agent/* o jerry/*; sin force ni borrar ramas)
  catalogo-repos.py --seco              dice qué haría, sin tocar nada

Qué hay en cada grupo:
  - COPIAS (lectura): `--depth 1` en la rama por defecto, con el push deshabilitado. Las de FunnelchatMarketing van en
    ~/repos/marketing/<repo> y las de Funnelchat20 en ~/repos/lectura/<repo>. Cada actualización las deja igual a GitHub:
    se pierde lo que alguien haya cambiado a mano, y lo ignorado por .gitignore (node_modules) se queda.
    En FunnelchatMarketing, Jerry (jerry-funnelchat) es colaborador de solo lectura de esos repos. No es miembro de la
    organización, porque los miembros leen todos los repos, también el respaldo con credenciales. En funnelchat-backups
    (respaldos de los repos viejos, de antes del monorepo) es colaborador de solo lectura de todos (26-nov).
  - TODOS: el catálogo lista cada repo que Jerry puede ver en las tres organizaciones (gh repo list), con o sin copia, para
    que nunca diga que no conoce uno. Los que no tienen copia se traen con `traer`.
  - CLONES: los clones de trabajo que ya existen (el monorepo, fun-api, funnelchat-mobile, ads…). Este script no los toca;
    solo los describe.
  - VIEJOS y EXCLUIDOS: solo figuran en el catálogo, sin copia.
Apagar: state/catalogo-repos-off.
"""
import argparse
import fcntl
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HOME = Path.home()
REPOS_D = HOME / "repos"
STATE = HOME / "pipeline" / "state"
URL = os.environ.get("JERRY_CATALOGO_URL") or "https://github.com/{org}/{repo}.git"   # las pruebas usan repos locales
NO_PUSH = "SOLO-LECTURA-copia-del-catalogo-no-se-empuja"
ENV = {**os.environ, "HOME": str(HOME), "PATH": f"{HOME}/.local/bin:/usr/local/bin:/usr/bin:/bin", "GIT_TERMINAL_PROMPT": "0"}
MKT, FC, BK = "FunnelchatMarketing", "Funnelchat20", "funnelchat-backups"
ORGS = (FC, MKT, BK)
CARPETA = {MKT: "marketing", FC: "lectura", BK: "respaldos"}
EXTRA = STATE / "catalogo-repos-extra.json"   # {"<org>/<repo>": "fecha"}: lo que se trajo con `traer`
RAMAS_PUSH = ("hermes/", "agent/", "jerry/")
GUARDIA = """#!/bin/sh
# Guardia de push de catalogo-repos.py trabajo (26-nov): solo ramas hermes/*, agent/* o jerry/*, sin force ni borrar ramas.
ZERO=0000000000000000000000000000000000000000
while read -r lr ls rr rs; do
  [ -n "$rr" ] || continue
  case "$rr" in
    refs/heads/hermes/*|refs/heads/agent/*|refs/heads/jerry/*) ;;
    *) echo "[guardia] BLOQUEADO: solo se empuja a ramas hermes/*, agent/* o jerry/* (intentaste $rr)" >&2; exit 1 ;;
  esac
  [ "$ls" = "$ZERO" ] && { echo "[guardia] BLOQUEADO: no se borran ramas" >&2; exit 1; }
  if [ "$rs" != "$ZERO" ] && ! git merge-base --is-ancestor "$rs" "$ls" 2>/dev/null; then
    echo "[guardia] BLOQUEADO: nada de force push" >&2; exit 1
  fi
done
exit 0
"""

# Copias de solo lectura (revisado el 26-nov). Lo vivo (último cambio, PRs, issues) se agrega al armar el catálogo.
COPIAS = {
    # ---- FunnelchatMarketing: Jerry solo lee; los cambios van a Alexa
    "marketing-landings": (MKT, "Sitio funnelchat.com y las landings de marketing. Astro + Tailwind, en Cloudflare (deploy "
                                "desde main). Leer CLAUDE.md, CONTEXT.md, PLAN-SITIO-COMPLETO.md y paginas-funnelchat.csv."),
    "marketing-landings-brasil": (MKT, "Sitio de Funnelchat Brasil (funnelchat.com.br), en portugués. Astro + Tailwind, en "
                                       "Vercel (proyecto funnelchat-brasil). Leer CLAUDE.md y CONTEXT.md."),
    "torre-control": (MKT, "«Torre de Control» del equipo de Marketing: tablero tipo Trello de personas y agentes de IA, "
                           "con API para agentes. NO es la Torre de los VPS de Jerry (torre-vps). Next.js 16 + Supabase, en "
                           "Vercel (torre-marketing.example.com). Leer AGENTS.md, SPEC.md y docs/API.md. Funnelchat20 "
                           "tiene una copia con el mismo nombre."),
    "funnelchat-bot": (MKT, "Funnelchat Bot: chat del equipo con los agentes de Hermes de marketing (hub multiusuario sobre "
                            "hermes-webui), en el Mac mini de marketing y en bot.funnelchat.dev (Google de Funnelchat). "
                            "Leer README.md y docs/ARQUITECTURA.md."),
    "funnelchat-partners": (MKT, "«Funnelchat Connect»: directorio de Gestores Certificados y panel de oportunidades "
                                 "(hasta 10 leads al mes por gestor). Lovable + Supabase, en Vercel "
                                 "(partners.example.com); lo lleva Alejandro Sanz."),
    "guia-claude-mcp": (MKT, "Página pública (un index.html) con una guía de Claude y MCP."),
    # ---- Funnelchat20: servicios y productos vivos fuera del monorepo sin clon de trabajo en hermes
    # pay: desde el 27-nov vive en el monorepo (apps/pay, #1446); el repo viejo es funnelchat-backups/pay (archivado)
    "import-export-api": (FC, "Laravel: exportación de contactos, participantes de campañas y grupos (rama production). "
                              "Horacio, dev-horacio, dev-marce."),
    "file-manager": (FC, "Laravel: archivos en la nube con S3, procesamiento y colas (rama production)."),
    "user-api": (FC, "Laravel: usuarios, dispositivos y suscripciones con Hotmart (rama production)."),
    "notification-api": (FC, "Laravel 11: notificaciones en tiempo real (Pusher), persistidas y por correo, con tokens "
                             "Sanctum de otros servicios."),
    "hotmart-microservice": (FC, "Cambio de plan, link de actualización de tarjeta y reintento de cobro sobre la cuenta de "
                                 "Hotmart. Cambia planes y puede cobrar: solo lectura para Jerry."),
    "developers-portal": (FC, "Portal para developers de la API pública de Funnelchat (piloto v0)."),
    "funnelchat-node": (FC, "SDK oficial de Node/TypeScript de la API pública."),
    "funnelchat-python": (FC, "SDK de Python de la API pública."),
    "funnelchat-php": (FC, "SDK oficial de PHP de la API pública."),
    "funnelchat-cli": (FC, "CLI de la API pública: exportar conversaciones y contactos, verificar números."),
    "funnelchat-api-mcp": (FC, "Servidor MCP de la API pública (@funnelchat-hq/mcp)."),
    "funnelchat-sandbox": (FC, "Servidor local que imita la API pública y manda webhooks firmados."),
    "n8n-nodes-funnelchat": (FC, "Nodo de n8n para la API pública (acciones y disparador por webhook)."),
    "claude-plugins": (FC, "Plugins de Claude Code compartidos por los repos de Funnelchat (funnelchat-design y otros)."),
    "unified-chat": (FC, "MVP local del chat unificado (1:1 de conversations + grupos de communities, estilo WhatsApp Web). "
                         "Leer CLAUDE.md y PROGRESS.md."),
}

# 27-nov: pasaron al monorepo; sus repos viejos están archivados. Se trabajan como cualquier app del monorepo.
EN_MONOREPO = {
    "pay": "Funnelchat Pay, el checkout con Stripe (pay.funnelchat.app). Pasó al monorepo el 27-nov (apps/pay, #1446); el repo "
           "viejo es funnelchat-backups/pay (archivado).",
    "ads": "Funnelchat Ads: campañas Click to WhatsApp en Meta (ads.funnelchat.app, EC2). Pasó al monorepo el 27-nov (apps/ads, "
           "#1473); Funnelchat20/ads quedó archivado y ~/repos/ads es de antes del corte.",
}

# Clones de trabajo que ya existen en hermes (no los toca este script).
CLONES = {
    "Funnelchat": (FC, "~/repos/Funnelchat (clon; trabajar en worktrees) y ~/repos/ro/Funnelchat (siempre en origin/main)",
                   "El monorepo: accounts, conversations, communities, stats, super-agents, nova, whalinks, webhook-service, "
                   "wapi-go, backoffice, pay (checkout con Stripe en pay.funnelchat.app), ads (Funnelchat Ads en "
                   "ads.funnelchat.app), frontend-library, platform-gate y wapi-gateway."),
    "fun-api": (FC, "~/repos/fun-api", "Fork de whatsmeow; solo local (nunca se publica desde hermes). github-watch toma sus issues."),
    "funnelchat-mobile": (FC, "~/repos/funnelchat-mobile", "App móvil (Expo / React Native) + relay de push. github-watch toma sus issues."),
    "insights": (FC, "~/repos/insights", "Observabilidad de la flota de devices (salió del módulo metrics del backoffice de "
                                         "accounts). No confundir con stats."),
    "api-edge": (FC, "~/repos/api-edge", "Entrada única de la API pública (Cloudflare Worker)."),
    "funnelchat-dev-platform": (FC, "~/Funnelchat/funnelchat-dev-platform", "CLI de la plataforma de developers: onboarding, "
                                                                             "infra compartida, dailys."),
}

VIEJOS = {   # sin cambios desde antes de noviembre: solo figuran
    "automatichat": "ChatIMG, ChatConnect, ChatMetric, ChatAgent: integraciones con ManyChat, GHL, Make… (último cambio jul-2026).",
    "meta-business-agent": "Panel Next.js para la Meta Business Agent Platform API (oct-2026).",
    "demo-integracion": "Mini app de demo de la API v0 (oct-2026).",
    "sysadmin-copilot": "MCP de solo lectura para Aurora/EC2 (sep-2026).",
    "ia-agentes-and-flows-template": "Plantilla de agentes y flujos (ago-2026).",
    "mockups": "Maquetas HTML (jul-2026).",
    "pages": "Páginas de error (404, 500) en React + Vite (feb-2026).",
    ".github-private": "Perfil y guías de la organización (2025).",
}
EXCLUIDOS = {
    f"{MKT}/backup-agentes-openclaw": "respaldo del 15-sep de los agentes OpenClaw de marketing. No se copia.",
    f"{MKT}/mind-structure": "repo de un tercero con licencia restrictiva: no se clona.",
    f"{FC}/torre-control": "copia de FunnelchatMarketing/torre-control: se lee la de marketing.",
}
NO_TRAER = {f"{MKT}/backup-agentes-openclaw", f"{MKT}/mind-structure"}

SECO = False


def log(m):
    print(time.strftime("%Y-%m-%d %H:%M:%S ") + ("[seco] " if SECO else "") + m, flush=True)


def run(*a, cwd=None, timeout=900):
    r = subprocess.run(a, cwd=cwd, env=ENV, capture_output=True, text=True, timeout=timeout)
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def gh_json(*a):
    rc, out = run("gh", *a, timeout=120)
    if rc:
        raise RuntimeError(out.strip()[-200:])
    return json.loads(out or "null")


def destino(repo, org=None):
    org = org or COPIAS[repo][0]
    return REPOS_D / CARPETA[org] / repo


def leer_extra():
    try:
        d = json.loads(EXTRA.read_text())
        return {k: v for k, v in d.items() if isinstance(k, str) and k.count("/") == 1} if isinstance(d, dict) else {}
    except Exception:
        return {}


def nombre_ok(org_repo):
    """(org, repo) si es «<org>/<repo>» de una de las tres organizaciones y se puede traer; si no, (None, motivo)."""
    partes = str(org_repo or "").strip().split("/")
    if len(partes) != 2 or not all(partes):
        return None, "escribe <org>/<repo> (por ejemplo funnelchat-backups/chat-api)"
    org = next((o for o in ORGS if o.lower() == partes[0].lower()), None)
    repo = partes[1].removesuffix(".git")
    if not org:
        return None, f"solo se traen repos de {', '.join(ORGS)}"
    if not all(c.isalnum() or c in "._-" for c in repo) or repo.startswith("."):
        return None, f"nombre de repo raro: {repo!r}"
    if f"{org}/{repo}" in NO_TRAER or f"{org}/{repo}" in EXCLUIDOS:
        return None, f"{org}/{repo} está fuera de alcance: {EXCLUIDOS.get(f'{org}/{repo}', 'no se copia')}"
    return (org, repo), ""


def datos_vivos(org, repo):
    """{rama, homepage, commits:[(fecha, autor, asunto)], prs, issues} o {"error": …}. Nunca lanza."""
    try:
        meta = gh_json("api", f"repos/{org}/{repo}")
        commits = gh_json("api", f"repos/{org}/{repo}/commits?per_page=3")
        prs = gh_json("pr", "list", "-R", f"{org}/{repo}", "--state", "open", "--json", "number")
    except Exception as e:
        return {"error": str(e)[:160]}
    npr = len(prs or [])
    return {
        "rama": meta.get("default_branch") or "main",
        "homepage": meta.get("homepage") or "",
        "commits": [((c.get("commit") or {}).get("author", {}).get("date", "")[:10],
                     (c.get("author") or {}).get("login") or (c.get("commit") or {}).get("author", {}).get("name") or "?",
                     ((c.get("commit") or {}).get("message") or "").split("\n")[0][:80]) for c in commits or []],
        "prs": npr,
        "issues": max(0, int(meta.get("open_issues_count") or 0) - npr),   # GitHub cuenta los PRs como issues
    }


def actualizar(repo, rama, org=None):
    """Deja la copia de `repo` igual a origin/<rama> (depth 1, sin push). (ok, detalle)."""
    if repo not in COPIAS and not org:
        return False, "no es una copia del catálogo"
    org = org or COPIAS[repo][0]
    d = destino(repo, org)
    if SECO:
        return True, ("actualizaría" if (d / ".git").is_dir() else "clonaría") + f" {org}/{repo} ({rama})"
    d.parent.mkdir(parents=True, exist_ok=True)
    if not (d / ".git").is_dir():
        rc, out = run("git", "clone", "--depth", "1", "--single-branch", "--branch", rama, URL.format(org=org, repo=repo), str(d))
        if rc:
            return False, f"clone: {out.strip()[-200:]}"
    else:
        rc, out = run("git", "-C", str(d), "fetch", "--depth", "1", "origin", rama)
        if rc:
            return False, f"fetch: {out.strip()[-200:]}"
        for paso in (("reset", "--hard", "FETCH_HEAD"), ("clean", "-fd")):
            rc, out = run("git", "-C", str(d), *paso)
            if rc:
                return False, f"{paso[0]}: {out.strip()[-200:]}"
    run("git", "-C", str(d), "config", "remote.origin.pushurl", NO_PUSH)
    _, sha = run("git", "-C", str(d), "rev-parse", "--short", "HEAD")
    return True, sha.strip()


def trabajo(repo):
    """Clon de trabajo de Funnelchat20/<repo> en ~/repos/<repo> con el guardia de push. (rc, detalle)."""
    if repo in EN_MONOREPO:   # 27-nov: se trabaja en el monorepo, no en un clon del repo viejo
        return 2, (f"{repo} vive en el monorepo (apps/{repo}): worktree ~/repos/Funnelchat-wt/{repo}/<nombre> con la rama "
                   f"hermes/{repo}-<n> desde origin/main")
    if repo in CLONES:   # los de siempre no se tocan (su pipeline empuja con sus ramas); si falta, se clona como otro
        donde = CLONES[repo][1]
        if repo == "Funnelchat" or not donde.startswith(f"~/repos/{repo}") or (REPOS_D / repo / ".git").is_dir():
            return 0, f"ya tiene clon de trabajo: {donde}"
    (par, motivo) = nombre_ok(f"{FC}/{repo}")
    if not par:
        return 2, motivo
    d = REPOS_D / repo
    if SECO:
        return 0, ("pondría el guardia en" if (d / ".git").is_dir() else "clonaría") + f" {FC}/{repo} en {d}"
    if not (d / ".git").is_dir():
        if d.exists():
            return 1, f"{d} existe y no es un repo git: no lo toco"
        d.parent.mkdir(parents=True, exist_ok=True)
        rc, out = run("git", "clone", URL.format(org=FC, repo=repo), str(d))
        if rc:
            return 1, f"clone: {out.strip()[-200:]}"
    if run("git", "-C", str(d), "config", "--get", "remote.origin.pushurl")[1].strip() == NO_PUSH:
        return 1, f"{d} es una copia de solo lectura, no un clon de trabajo"
    hp = run("git", "-C", str(d), "config", "--get", "core.hooksPath")[1].strip()
    hooks = Path(hp) if hp else d / ".git" / "hooks"
    if not hooks.is_absolute():
        hooks = d / hooks
    hooks.mkdir(parents=True, exist_ok=True)
    pp = hooks / "pre-push"
    if pp.exists() and "catalogo-repos.py trabajo" not in pp.read_text(errors="replace"):
        return 0, f"listo en {d} (ya tenía su propio pre-push: lo dejé)"
    pp.write_text(GUARDIA)
    pp.chmod(0o755)
    return 0, f"listo en {d} (rama propia hermes/…, PR; nunca main)"


def listar(org):
    """[{name, description, isArchived, pushedAt}] de lo que Jerry ve en `org`, o {"error": …}. Nunca lanza."""
    try:
        r = gh_json("repo", "list", org, "--limit", "400", "--json", "name,description,isArchived,pushedAt")
        return sorted(r or [], key=lambda x: x.get("name", "").lower())
    except Exception as e:
        return {"error": str(e)[:160]}


def _vivo(v):
    if not v:
        return []
    if v.get("error"):
        return [f"  - GitHub: no pude leer los datos vivos ({v['error']})"]
    out = []
    if v.get("commits"):
        out.append("  - Últimos cambios: " + "; ".join(f"{f} {a}: {s}" for f, a, s in v["commits"]))
    out.append(f"  - Abiertos: {v.get('prs', 0)} PRs y {v.get('issues', 0)} issues" + (f" · web {v['homepage']}" if v.get("homepage") else ""))
    return out


def catalogo(vivos, copias, extras=None, todos=None):
    """El texto de CATALOGO.md. vivos: {repo: datos_vivos}; copias: {repo: (ok, detalle)}; extras: {"org/repo": (ok,
    detalle)} de lo traído con `traer`; todos: {org: listar(org)}."""
    l = ["# Repos de Funnelchat: qué es cada uno y dónde está", "",
         f"Lo arma ~/pipeline/catalogo-repos.py; actualizado {time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime())}.", "",
         "- Antes de decir que no conoces un repo, un sitio o un servicio de Funnelchat, búscalo aquí.",
         "- Las COPIAS son de solo lectura y cada actualización las deja igual a GitHub: no edites, instales ni construyas "
         "dentro. Para lo último: `~/pipeline/catalogo-repos.py actualizar <repo>`. Para trabajar en un repo de Funnelchat20 "
         "sin clon, clónalo en la carpeta de tu encargo (`gh repo clone Funnelchat20/<repo>`).",
         "- FunnelchatMarketing: Jerry solo puede leer (no hay push, ni ramas, ni PRs). Lo que pida CAMBIAR algo de "
         "marketing, diseño, landings o esos sitios se le pide a Alexa (regla «Alexa»). Lo que pregunte qué dice, qué hay o "
         "cuándo cambió algo se contesta leyendo aquí.",
         "- Jerry tiene acceso a todos los repos de abajo (Juan, 26-nov: «Jerry tiene que tener acceso a todos los repos que "
         "le pidan para poder desbloquear al equipo»). Uno sin copia: `~/pipeline/catalogo-repos.py traer <org>/<repo>` "
         "(copia de lectura, queda al día sola). Para CAMBIAR código de un repo de Funnelchat20 fuera del monorepo: "
         "`~/pipeline/catalogo-repos.py trabajo <repo>` (clon en ~/repos/<repo> con guardia de push), rama propia y PR. "
         "funnelchat-backups son respaldos de los repos viejos de antes del monorepo: solo lectura, sirven para ver cómo "
         "era algo; lo vivo está en el monorepo.", ""]
    l += ["## Clones de trabajo (Funnelchat20)", ""]
    for repo, (org, donde, que) in CLONES.items():
        l += [f"- **{repo}**: {que}", f"  - Dónde: {donde}"] + _vivo(vivos.get(repo))
    l += ["", "## Pasaron al monorepo (27-nov)", ""] + [f"- **{r}**: {m} Código: apps/{r} del monorepo." for r, m in EN_MONOREPO.items()]
    for org, titulo in ((FC, "Copias de solo lectura de Funnelchat20 (~/repos/lectura/)"),
                        (MKT, "FunnelchatMarketing: copias de solo lectura (~/repos/marketing/)")):
        l += ["", f"## {titulo}", ""]
        for repo, (o, que) in COPIAS.items():
            if o != org:
                continue
            ok, det = copias.get(repo, (False, "sin actualizar"))
            rama = (vivos.get(repo) or {}).get("rama", "?")
            l += [f"- **{repo}**: {que}",
                  f"  - Copia: {'~/repos/' + CARPETA[org] + '/' + repo} " + (f"({rama} @ {det})" if ok else f"(NO disponible: {det})")]
            l += _vivo(vivos.get(repo))
    extra = extras or {}
    if extra:
        l += ["", "## Traídos con `traer` (copias de solo lectura)", ""]
        for k, (ok, det) in sorted(extra.items()):
            org, repo = k.split("/")
            l.append(f"- **{k}**: {'~/repos/' + CARPETA[org] + '/' + repo} " + (f"(@ {det})" if ok else f"(NO disponible: {det})"))
    l += ["", "## Viejos de Funnelchat20 (sin copia)", ""] + [f"- {r}: {m}" for r, m in VIEJOS.items()]
    l += ["", "## Fuera de alcance", ""] + [f"- {r}: {m}" for r, m in EXCLUIDOS.items()]
    ya = set(COPIAS) | set(CLONES) | set(VIEJOS) | set(EN_MONOREPO)
    for org in ORGS:
        lst = (todos or {}).get(org)
        if lst is None:
            continue
        l += ["", f"## Todos los repos de {org}", ""]
        if isinstance(lst, dict):
            l.append(f"- No pude listarlos ({lst.get('error')}): `gh repo list {org}`.")
            continue
        for x in lst:
            n = x.get("name") or "?"
            k = f"{org}/{n}"
            if org == FC and n in ya and k not in EXCLUIDOS:
                continue   # ya descritos arriba
            marca = ("archivado; " if x.get("isArchived") else "") + f"último push {(x.get('pushedAt') or '?')[:10]}"
            donde = (f"copia en ~/repos/{CARPETA[org]}/{n}" if (org != FC or n not in ya) and (k in extra or n in COPIAS and COPIAS[n][0] == org)
                     else "fuera de alcance" if k in EXCLUIDOS or k in NO_TRAER else "sin copia: `traer`")
            desc = " ".join(str(x.get("description") or "").split())[:140]
            l.append(f"- {n}: {desc + ' · ' if desc else ''}{marca} · {donde}")
    return "\n".join(l) + "\n"


def main():
    global SECO
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("accion", nargs="?", default="todo", choices=["todo", "actualizar", "traer", "trabajo"])
    ap.add_argument("repo", nargs="?")
    ap.add_argument("--seco", action="store_true")
    a = ap.parse_args()
    SECO = a.seco
    if (STATE / "catalogo-repos-off").exists():
        log("state/catalogo-repos-off: no hago nada")
        return 0
    extra = leer_extra()
    if a.accion == "actualizar" and a.repo not in COPIAS:
        k = next((k for k in extra if a.repo in (k, k.split("/")[1])), None)
        if not k:
            log(f"no hay copia de solo lectura de «{a.repo}» (son: {', '.join(list(COPIAS) + list(extra))}); otro repo: "
                "`traer <org>/<repo>`")
            return 2
        a.accion, a.repo = "traer", k
    if a.accion == "trabajo":
        r = str(a.repo or "").strip()
        if r.lower().startswith(FC.lower() + "/"):
            r = r.split("/", 1)[1]
        rc, det = trabajo(r)
        log(det)
        return rc
    par = None
    if a.accion == "traer":
        par, motivo = nombre_ok(a.repo)
        if not par:
            log(motivo)
            return 2
        if par[0] == FC and par[1] in EN_MONOREPO:
            log(f"{FC}/{par[1]}: {EN_MONOREPO[par[1]]} Se lee en ~/repos/ro/Funnelchat/apps/{par[1]}.")
            return 0
        if par[0] == FC and par[1] in CLONES:
            log(f"{FC}/{par[1]} ya tiene clon de trabajo: {CLONES[par[1]][1]}")
            return 0
        if par[1] in COPIAS and COPIAS[par[1]][0] == par[0]:
            a.accion, a.repo = "actualizar", par[1]
    STATE.mkdir(parents=True, exist_ok=True)
    with (STATE / "catalogo-repos.lock").open("a") as lf:
        fcntl.flock(lf, fcntl.LOCK_EX)   # el timer y un encargo no actualizan a la vez
        if a.accion == "traer":
            org, repo = par
            v = datos_vivos(org, repo)
            ok, det = actualizar(repo, v.get("rama") or "main", org=org)
            log(f"{org}/{repo}: " + (f"copia en {destino(repo, org)} ({det})" if ok else det))
            if ok and not SECO:
                extra = leer_extra()
                extra[f"{org}/{repo}"] = time.strftime("%Y-%m-%d")
                tmp = EXTRA.with_suffix(".tmp")
                tmp.write_text(json.dumps(extra, indent=1, sort_keys=True))
                os.replace(tmp, EXTRA)
            return 0 if ok else 1
        repos = [a.repo] if a.accion == "actualizar" else list(COPIAS)
        vivos, copias, mal = {}, {}, 0
        for r in repos:
            vivos[r] = datos_vivos(COPIAS[r][0], r)
            copias[r] = actualizar(r, vivos[r].get("rama") or "main")
            if not copias[r][0]:
                mal += 1
                log(f"{r}: {copias[r][1]}")
        extras = {}
        if a.accion == "todo":
            for k in extra:
                org, repo = k.split("/")
                if not nombre_ok(k)[0]:
                    continue
                v = datos_vivos(org, repo)
                extras[k] = actualizar(repo, v.get("rama") or "main", org=org)
                if not extras[k][0]:
                    mal += 1
                    log(f"{k}: {extras[k][1]}")
            for r, (org, _d, _q) in CLONES.items():
                vivos[r] = datos_vivos(org, r)
            todos = {org: listar(org) for org in ORGS}
            if not SECO:
                REPOS_D.mkdir(parents=True, exist_ok=True)
                tmp = REPOS_D / ".CATALOGO.md.tmp"
                tmp.write_text(catalogo(vivos, copias, extras, todos))
                os.replace(tmp, REPOS_D / "CATALOGO.md")
        n = len(repos) + len(extras)
        log(f"{n - mal} de {n} copias al día" + (f", {mal} con error" if mal else ""))
    return 1 if mal else 0


if __name__ == "__main__":
    sys.exit(main())
