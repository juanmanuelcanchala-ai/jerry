"""Release y deploy a producción de los pedidos aprobados (decisión de Juan, 13-oct: todo automático con su ✅).

- Pedido en una app (conversations, accounts, communities, super-agents): release vX.Y.Z+1 sobre main y workflow Deploy en
  producción solo para las partes tocadas (back y/o cada front).
- Pedido en frontend-library: PR de versión (patch) a production + release en GitHub (publica en npm) y, en cada app que
  usa la librería, PR que sube la dependencia (validado con pnpm build), release y deploy de esos fronts.
Toda escritura hacia GitHub pasa por `pub` (el publish() de kiro-runner: respeta el freno y el modo de prueba).
Barreras: si el build de una app falla con la versión nueva, esa app no se toca; antes de cada deploy se espera a que no haya
otro deploy corriendo en ese repo (cola de merges).
"""
import json, os, pwd, re, shutil, subprocess, time
from pathlib import Path

HOME = Path(pwd.getpwuid(os.getuid()).pw_dir)
FC = HOME / "Funnelchat"
ENV = {**os.environ, "HOME": str(HOME), "PATH": f"{HOME}/.local/bin:/usr/local/bin:/usr/bin:/bin"}
LIB_REPO, LIB_PKG, LIB_CLON = "Funnelchat20/frontend-library", "@funnelchat-dev/frontend-library", HOME / "repos" / "frontend-library"
WTS = HOME / "repos" / "release-wt"
APPS = {   # repo -> clon y qué input del workflow Deploy despliega cada carpeta
    # 17-nov (paso 0): accounts y conversations también se cortaron al monorepo el 16-nov (repos viejos congelados).
    # "conversations": {"clon": FC / "conversations",
    #                   "deploy": {"back/": "backend", "front/conversations/": "conversations", "front/chat/": "chat"}},
    # "accounts": {"clon": FC / "accounts",
    #              "deploy": {"back/": "deploy_backend", "front/auth/": "deploy_auth", "front/account/": "deploy_account",
    #                         "front/backoffice/": "deploy_backoffice", "front/dashboard/": "deploy_dashboard"}},
    # 17-nov (paso 0 del monorepo): communities y super-agents se cortaron al monorepo (repos viejos congelados): un tag o
    # un push ahí falla. Vuelven cuando merge-auto despliegue desde el monorepo.
    # "communities": {"clon": FC / "communities", "deploy": {"back/": "backend", "front/": "frontend"}},
    # # super-agents despliega desde una RAMA (su script hace checkout de origin/<ref>), no desde un tag
    # "super-agents": {"clon": FC / "super-agents", "deploy_ref": "main",
    #                  "deploy": {"back/": "backend", "front/panel/": "panel", "front/manage/": "manage"}},
}
# 17-nov (plan v3 §2.3 d y §4.2, objeción S5): las apps que reciben solas el merge de la versión nueva de frontend-library.
# nova y stats nunca: en nova mergear es desplegar; stats, siempre Juan. Además, mientras una app esté cortada al monorepo,
# actualizar_libreria_en_app no la toca (el PR de versión en el monorepo lo hace la etapa 4).
LIB_APPS = {"accounts", "conversations", "communities", "super-agents"}
try:   # 17-nov (plan v3 §2.1): la lista común de apps cortadas; sin ella (o si falla) toda app se trata como cortada
    import apps_mono as _am
except Exception:
    _am = None


def _cortada(regla):
    """True si la regla (el repo viejo) está cortada al monorepo; sin apps_mono o si falla, True (falla hacia el lado de Juan)."""
    if _am is None:
        return True
    try:
        return bool(_am.cortada(regla))
    except Exception:
        return True


def sh(*a, cwd=None, timeout=1800, inp=None):
    # 22-oct: un `npm view` colgado (>120 s) levantaba TimeoutExpired y tumbaba la pasada entera de merge-auto (8 veces en 12 h,
    # sin mergear nada). Un comando que se pasa del tiempo es un fallo de ese comando (rc 124), no de todo el proceso.
    try:
        r = subprocess.run(a, cwd=cwd, env=ENV, capture_output=True, text=True, timeout=timeout, input=inp)
    except subprocess.TimeoutExpired as e:
        return 124, f"timeout tras {timeout}s: {' '.join(map(str, a))[:200]} {(e.stdout or '')[-300:] if isinstance(e.stdout, str) else ''}"
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def _semver(tag):
    m = re.match(r"^v?(\d+)\.(\d+)\.(\d+)", tag or "")
    return tuple(int(x) for x in m.groups()) if m else None


def version_lib(texto):
    """Versión de la librería fijada en el texto de un package.json (sin ^, ~ ni =), o None si no la usa o no es una versión."""
    m = re.search(rf'"{re.escape(LIB_PKG)}"\s*:\s*"[\^~=v]*([^"]+)"', texto or "")
    return m.group(1) if m and _semver(m.group(1)) else None


def no_sube(actual, nueva):
    """True si fijar `nueva` donde hoy está `actual` no sube la librería (igual o más vieja). 21-oct (auditoría de Horacio):
    conversations#2276 cambió 1.214.2 por 1.214.1 y se mergeó con --admin sin pasar por el auditor. Se compara como semver sin
    el sufijo de prerelease; con la misma X.Y.Z, solo sube de una prerelease (1.215.0-rc.1) a la final (1.215.0)."""
    a, n = _semver(actual), _semver(nueva)
    if not a or not n:
        return False   # algo que no es una versión (workspace:, una URL): se deja como antes
    if n != a:
        return n < a
    return not ("-" in actual and "-" not in nueva)


def siguiente_tag(repo):
    rc, o = sh("gh", "release", "list", "-R", f"Funnelchat20/{repo}", "--limit", "30", "--json", "tagName,isDraft,isPrerelease")
    vs = {_semver(r["tagName"]) for r in json.loads(o or "[]") if not r["isDraft"] and _semver(r["tagName"])}
    # 31-oct (B76): en accounts hay tags sin release (v1.5.72 a v1.5.77, de los deploys de Alejandro). Contando solo las releases,
    # el siguiente era un tag que ya existía en un commit viejo, `gh release create` lo publicaba sobre ese commit y el deploy
    # de las 04:26 sacó #1528 del back de prod durante 38 min. El siguiente sale del máximo entre releases y tags.
    rc, t = sh("gh", "api", "--paginate", f"repos/Funnelchat20/{repo}/tags", "--jq", ".[].name")
    if rc != 0:
        raise RuntimeError(f"no pude listar los tags de {repo}: {t.strip()[-200:]}")
    vs = sorted(vs | {_semver(x) for x in t.split() if _semver(x)})
    if not vs:
        raise RuntimeError(f"no encontré releases con versión en {repo}")
    a, b, c = vs[-1]
    return f"v{a}.{b}.{c + 1}"


def inputs_deploy(repo, archivos):
    return sorted({inp for f in archivos for pref, inp in APPS[repo]["deploy"].items() if f.startswith(pref)})


def esperar_cola(repo, max_min=40):
    import deploy_ledger
    fin = time.time() + max_min * 60
    while time.time() < fin:
        if not deploy_ledger.en_curso(repo):
            return True
        time.sleep(60)
    return False


def esperar_run(repo_full, workflow, ref, desde, max_min=60):
    """Espera la corrida del workflow para ese ref lanzada después de `desde`. Devuelve (conclusión, url)."""
    fin, run = time.time() + max_min * 60, None
    while time.time() < fin:
        rc, o = sh("gh", "run", "list", "-R", repo_full, "--workflow", workflow, "--limit", "10", "--json",
                   "databaseId,headBranch,status,conclusion,createdAt,url")
        for r in json.loads(o or "[]"):
            t = time.mktime(time.strptime(r["createdAt"][:19], "%Y-%m-%dT%H:%M:%S")) - time.timezone
            if (ref is None or r["headBranch"] == ref) and t >= desde - 60:
                run = r
                break
        if run and run["status"] == "completed":
            # 29-oct (B54): v1.18.87 de conversations quedó «cancelled» aunque deploy-backend y deploy-frontend-app (chat)
            # terminaron en success: merge-auto lo marcó deploy_fallo y no pudo reintentarlo. Si todos los jobs terminaron bien
            # (success o skipped, y al menos uno success), el deploy salió.
            if run["conclusion"] == "cancelled":
                rc, oj = sh("gh", "run", "view", str(run["databaseId"]), "-R", repo_full, "--json", "jobs")
                try:
                    jobs = json.loads(oj or "{}").get("jobs") or []
                except Exception:
                    jobs = []
                concl = [j.get("conclusion") for j in jobs]
                if jobs and all(c in ("success", "skipped") for c in concl) and "success" in concl:
                    return "success", run["url"] + " (el run quedó «cancelled», pero todos sus jobs terminaron bien)"
            return run["conclusion"], run["url"]
        time.sleep(30)
    return "timeout", (run or {}).get("url", "")


def release_y_deploy_app(repo, archivos, titulo, pub):
    """Release patch sobre main y Deploy a producción de las partes tocadas. Devuelve un texto con el resultado."""
    inputs = inputs_deploy(repo, archivos)
    if not inputs:
        return f"{repo}: nada desplegable en los archivos tocados"
    tag = siguiente_tag(repo)
    rc, o = pub(["gh", "release", "create", tag, "-R", f"Funnelchat20/{repo}", "--target", "main",
                 "--title", f"{tag} — {titulo[:80]}", "--notes", f"Publicado por Fischer (pedido aprobado por Juan): {titulo}"])
    if rc != 0:
        return f"{repo}: no pude crear la release {tag}: {o.strip()[-200:]}"
    # B76: si el tag ya existía, la release queda en ese commit y no en main; desplegarlo sería un rollback silencioso
    rc, st = sh("gh", "api", f"repos/Funnelchat20/{repo}/compare/main...{tag}", "--jq", ".status")
    if rc != 0 or st.strip() != "identical":
        return f"{repo}: la release {tag} no apunta a main (compare: {st.strip()[-80:]}): no desplegué"
    if not esperar_cola(repo):
        return f"{repo}: release {tag} creada, pero había un deploy corriendo hace más de 40 min: no desplegué"
    desde = time.time()
    ref = APPS[repo].get("deploy_ref") or tag
    args = ["gh", "workflow", "run", "deploy.yml", "-R", f"Funnelchat20/{repo}", "--ref", ref, "-f", "environment=production"]
    for i in inputs:
        args += ["-f", f"{i}=true"]
    rc, o = pub(args)
    if rc != 0:
        return f"{repo}: release {tag}, pero no pude lanzar el deploy: {o.strip()[-200:]}"
    concl, url = esperar_run(f"Funnelchat20/{repo}", "deploy.yml", ref, desde)
    return f"{repo}: {tag} desplegado a producción ({', '.join(inputs)}) → {concl} {url}"


def release_libreria(titulo, pub):
    """PR de versión patch a production + release en GitHub (el workflow publica en npm). Devuelve la versión."""
    # 17-nov (plan v3 §4.2): con frontend-library cortada, su repo viejo está congelado: no se publica desde acá. Se levanta
    # (no `return False, …`) porque los dos llamadores esperan una versión y ya atajan las excepciones como un fallo.
    if _cortada("frontend-library"):
        raise RuntimeError("monorepo: la librería se publica desde el monorepo (etapa 4)")
    sh("git", "-C", str(LIB_CLON), "fetch", "-q", "origin")
    rc, pkg = sh("git", "-C", str(LIB_CLON), "show", "origin/production:package.json")
    actual = json.loads(pkg)["version"]
    a, b, c = _semver(actual)
    ver = f"{a}.{b}.{c + 1}" if not re.search(r"-", actual) else f"{a}.{b}.{c}"
    wt = WTS / f"frontend-library-{ver}"
    rama = f"agent/release-{ver}"
    if wt.exists():
        sh("git", "-C", str(LIB_CLON), "worktree", "remove", "--force", str(wt))
    rc, o = sh("git", "-C", str(LIB_CLON), "worktree", "add", "-q", "-B", rama, str(wt), "origin/production")
    if rc != 0:
        raise RuntimeError(f"worktree de release: {o[-200:]}")
    pj = wt / "package.json"
    pj.write_text(re.sub(r'("version"\s*:\s*")[^"]+(")', rf"\g<1>{ver}\g<2>", pj.read_text(), count=1))
    sh("git", "-C", str(wt), "-c", "user.name=Fischer", "-c", "user.email=fischer@funnelchat.com", "commit", "-qam",
       f"chore: release {ver} — {titulo[:60]}")
    for args in (["git", "-C", str(wt), "push", "-u", "origin", rama],
                 ["gh", "pr", "create", "-R", LIB_REPO, "--base", "production", "--head", rama,
                  "--title", f"chore: release {ver} — {titulo[:60]}", "--body", f"Versión patch publicada por Fischer: {titulo}"]):
        rc, o = pub(args)
        if rc != 0:
            raise RuntimeError(f"{' '.join(args[:3])}: {o.strip()[-200:]}")
    pr = re.search(r"/pull/(\d+)", o).group(1)
    rc, o = pub(["gh", "pr", "merge", pr, "-R", LIB_REPO, "--merge", "--admin"])
    if rc != 0:
        raise RuntimeError(f"no pude mergear el PR de versión #{pr}: {o.strip()[-200:]}")
    rc, o = sh("gh", "release", "view", f"v{ver}", "-R", LIB_REPO)
    tag = f"v{ver}" if rc != 0 else f"v{ver}-stable"   # mismo criterio del equipo cuando un tag ya se usó
    desde = time.time()
    rc, o = pub(["gh", "release", "create", tag, "-R", LIB_REPO, "--target", "production", "--title", f"{ver} — {titulo[:80]}",
                 "--notes", f"Release patch publicada por Fischer (pedido aprobado por Juan): {titulo}"])
    if rc != 0:
        raise RuntimeError(f"no pude crear la release {tag}: {o.strip()[-200:]}")
    concl, url = esperar_run(LIB_REPO, "release.yml", None, desde, max_min=30)
    if concl != "success":
        raise RuntimeError(f"la publicación en npm de {ver} terminó {concl}: {url}")
    sh("git", "-C", str(LIB_CLON), "worktree", "remove", "--force", str(wt))
    if not esperar_npm(ver):
        raise RuntimeError(f"npm no sirve {ver} después de 40 min")
    return ver


def _cache_nueva():
    """Caché de pnpm vacía: la de siempre guarda los metadatos del paquete y no ve la versión recién publicada (16-oct:
    el pedido 2 necesitó 5 intentos de release por eso)."""
    import tempfile
    return tempfile.mkdtemp(prefix="pnpm-meta-")


def esperar_npm(ver, max_min=40):
    """Hasta que el registro sirva la versión recién publicada (los metadatos de npm tardan en propagarse)."""
    fin = time.time() + max_min * 60
    while time.time() < fin:
        rc, o = sh("npm", "view", f"{LIB_PKG}@{ver}", "version", "--prefer-online", cwd="/tmp", timeout=120)
        if rc == 0 and o.strip().endswith(ver):
            return True
        time.sleep(30)
    return False


def actualizar_libreria_en_app(app, ver, titulo, pub):
    """PR en la app que fija la librería en `ver` en cada front que la usa, validado con pnpm build; lo mergea.
    Devuelve (ok, archivos_tocados | error). 21-oct (auditoría de Horacio): un front que ya está en `ver` o en una más nueva no
    se toca («ya está en X»): nunca baja la versión (conversations#2276). Si ninguno cambia devuelve (False, «no se baja de
    versión: …») sin abrir PR: el cambio de la librería NO llega a esa app y eso lo tiene que ver una persona."""
    # 17-nov (plan v3 §2.3 d y §4.2, objeción S5): este camino mergea con --admin. Nunca para nova ni stats (fuera de LIB_APPS)
    # ni para una app cortada al monorepo (repo viejo congelado; en el monorepo, el PR de versión es de la etapa 4).
    if app not in LIB_APPS:
        return False, f"monorepo: {app} no recibe el merge automático de la librería (solo {', '.join(sorted(LIB_APPS))}; el PR de versión es para Juan)"
    if _cortada(app):
        return False, f"monorepo: {app} está cortada al monorepo; el PR de versión lo hace la etapa 4"
    clon = APPS[app]["clon"]
    sh("git", "-C", str(clon), "fetch", "-q", "origin")
    wt, rama = WTS / f"{app}-lib-{ver}", f"agent/lib-{ver}-{app}"
    if wt.exists():
        sh("git", "-C", str(clon), "worktree", "remove", "--force", str(wt))
    rc, o = sh("git", "-C", str(clon), "worktree", "add", "-q", "-B", rama, str(wt), "origin/main")
    if rc != 0:
        return False, f"worktree: {o[-200:]}"
    try:
        fronts, salteados = [], []
        for pj in sorted(wt.glob("front/**/package.json")):
            if "node_modules" in pj.parts or f'"{LIB_PKG}"' not in pj.read_text():
                continue
            actual = version_lib(pj.read_text())
            if actual and no_sube(actual, ver):
                salteados.append(f"{pj.parent.relative_to(wt)}/ ya está en {actual}")
                continue
            pj.write_text(re.sub(rf'("{re.escape(LIB_PKG)}"\s*:\s*")[^"]+(")', rf"\g<1>{ver}\g<2>", pj.read_text()))
            d = pj.parent
            for paso in (["pnpm", "install", "--lockfile-only", "--cache-dir", _cache_nueva()], ["pnpm", "install", "--frozen-lockfile"],
                         ["pnpm", "run", "build"]):
                rc, o = sh(*paso, cwd=d, timeout=2400)
                for _ in range(10):   # el registro todavía no sirve la versión en todos lados: se reintenta con caché nueva
                    if rc == 0 or not re.search(r"No matching version|ERR_PNPM_NO_MATCHING_VERSION|Other releases are", o):
                        break
                    time.sleep(60)
                    paso = [x for x in paso if not x.startswith("/tmp/pnpm-meta-")]
                    if "--cache-dir" in paso:
                        paso = paso[:paso.index("--cache-dir")] + ["--cache-dir", _cache_nueva()] + paso[paso.index("--cache-dir") + 1:]
                    rc, o = sh(*paso, cwd=d, timeout=2400)
                if rc != 0:
                    return False, f"{d.relative_to(wt)}: `{' '.join(paso)}` falló: {o.strip()[-300:]}"
            fronts.append(str(d.relative_to(wt)) + "/")
        if salteados:
            print(f"release_prod: {app}: no subo a {ver} en {'; '.join(salteados)}")
        if not fronts and salteados:
            # 21-oct (revisión): no (True, []). Con [] release_y_deploy_app contesta «nada desplegable», y merge-auto lo cuenta
            # como salida buena: anunciaría «🚀 En producción» y le diría al pedido «Ya está en producción» sin que ninguna app
            # tome la versión nueva. Con False los dos llamadores lo informan como «no se actualizó (no se baja de versión: …)».
            return False, "no se baja de versión: " + "; ".join(salteados)
        if not fronts:
            return False, "ningún front usa la librería"
        sh("git", "-C", str(wt), "add", "-A", "--", *[f + "package.json" for f in fronts], *[f + "pnpm-lock.yaml" for f in fronts])
        sh("git", "-C", str(wt), "-c", "user.name=Fischer", "-c", "user.email=fischer@funnelchat.com", "commit", "-qm",
           f"chore(front): frontend-library {ver} ({titulo[:60]})")
        for args in (["git", "-C", str(wt), "push", "-u", "origin", rama],
                     ["gh", "pr", "create", "-R", f"Funnelchat20/{app}", "--base", "main", "--head", rama,
                      "--title", f"chore(front): frontend-library {ver}",
                      "--body", f"Sube la librería a {ver} en {', '.join(fronts)} para que salga: {titulo}. Validado con pnpm build."
                      + (f" No se tocó (no se baja de versión): {'; '.join(salteados)}." if salteados else "")]):
            rc, o = pub(args)
            if rc != 0:
                return False, f"{' '.join(args[:3])}: {o.strip()[-200:]}"
        pr = re.search(r"/pull/(\d+)", o).group(1)
        rc, o = pub(["gh", "pr", "merge", pr, "-R", f"Funnelchat20/{app}", "--merge", "--admin"])
        if rc != 0:
            return False, f"no pude mergear #{pr}: {o.strip()[-200:]}"
        return True, fronts
    finally:
        sh("git", "-C", str(clon), "worktree", "remove", "--force", str(wt))
