#!/usr/bin/env python3
"""Lanza al PO issues elegidos a mano aunque el vigilante no los tome por sus topes (decisión de Juan, 16-oct).
Hace lo mismo que github-watch tick_issues: spec [spec repo#N] para el PO; la tarjeta para programar sale con el ✅ de Juan.
Uso: lanzar_issues.py repo#N [repo#N ...]
     lanzar_issues.py Funnelchat#N         issue del monorepo (la app sale de la etiqueta app:<app> o de [<app>] en el título)
     lanzar_issues.py --rehacer <clave>    spec aprobada con su tarjeta vieja, o en pausada_mono: tarjeta en el monorepo
17-nov (plan v3 §4.7): una regla cortada al monorepo exige apps_mono.trabajable(regla, lanzar=True) (en el piloto, tope de 1
tarjeta abierta por app; NUNCA, pausa o monorepo-off: no se lanza) y sale por gw.crear_issue_mono (workspace del monorepo).
--rehacer pasa por gw.rehacer_spec (no vuelve al PO; archiva la tarjeta vieja). Las reglas no cortadas, como siempre."""
import importlib.util, os, sys, time
# 17-nov: LANZAR_ISSUES_GW solo para las pruebas locales (otro github-watch.py); en hermes, el de siempre
sp = importlib.util.spec_from_file_location("gw", os.environ.get("LANZAR_ISSUES_GW") or "/home/hermes/.hermes/scripts/github-watch.py")
gw = importlib.util.module_from_spec(sp); sp.loader.exec_module(gw)
st = gw.load_state()


def lanzable(regla):
    """17-nov (plan v3 §4.7): (ok, motivo) para lanzar a mano una regla cortada: trabajable con lanzar=True y el tope."""
    if gw.am is None:
        return False, "sin apps_mono las apps cortadas quedan en pausa"
    try:
        return gw.am.trabajable(regla, lanzar=True)
    except Exception as e:
        return False, f"error de apps_mono: {e}"


def rehacer(clave):
    s = (gw.fd.leer("specs").get("specs") or {}).get(clave)
    if not s:
        print("no hay spec:", clave)
        return 1
    reglas = {gw._regla_spec(t) for t in s.get("tareas") or []} if s.get("tipo") == "feature" else {gw._regla_spec(s)}
    for r in sorted(x for x in reglas if gw._cortada(x)):
        ok, motivo = lanzable(r)
        if not ok:
            print(f"no se rehace {clave}: {r} {motivo}")
            return 1
    try:
        print(gw.rehacer_spec(clave, forzada_por="juan", st=st))
    except (gw.Pausada, ValueError) as e:
        print(f"no se rehace {clave}: {e}")
        return 1
    return 0


def lanzar(arg):
    repo, n = arg.split("#"); n = int(n)
    key = f"{repo}#{n}"
    if key in (gw.fd.leer("specs").get("specs") or {}):
        print("ya tiene spec:", key); return 0
    if repo == "Funnelchat" or gw._cortada(repo):
        # 17-nov (plan v3 §4.7): apps cortadas, al monorepo por crear_issue_mono (la misma entrada que tick_issues)
        i = gw.gh_json("issue", "view", str(n), "-R", f"Funnelchat20/{repo}", "--json",
                       "number,title,body,labels,assignees,url,createdAt,updatedAt,author")
        regla = gw._regla_de_issue(i) if repo == "Funnelchat" else repo
        if not regla:
            print(f"no se lanza {key}: no sé de qué app es (etiqueta app:<app> o [<app>] al principio del título)"); return 1
        ok, motivo = lanzable(regla)
        if not ok:
            print(f"no se lanza {key}: {regla} {motivo}"); return 1
        out = []
        try:
            cid = gw.crear_issue_mono(st, repo, i, out, forzada_por="juan")
        except gw.Pausada as e:
            print(f"no se lanza {key}: {e}"); return 1
        print("al PO (monorepo):", key, cid, i["title"][:70])
        return 0
    rc = gw.ISSUE_REPOS[repo]
    i = gw.gh_json("issue", "view", str(n), "-R", f"Funnelchat20/{repo}", "--json", "number,title,body,labels,assignees,url,createdAt,updatedAt")
    branch = f"agent/{repo}-{n}"
    # 14-nov (alcance completo, revisión): un repo de ALCANCE_COMPLETO (hoy fun-api) sale por el mismo camino que tick_issues:
    # aviso del repo (con «NO PR»), criterios y topes propios. Antes un fun-api#N lanzado a mano salía sin el aviso (sin «NO PR» el
    # runner intenta el push) y con el issue cortado a 12.000. Los demás repos, como siempre.
    completo = repo in getattr(gw, "ALCANCE_COMPLETO", ())
    if completo:
        i = gw.issue_con_contexto(repo, i)
    else:
        i = {**i, "body": (i.get("body") or "(sin descripción)")[:12000] + gw.issue_context(repo, n, rc.get("clone") or rc.get("dir"))}
    if completo and rc["kind"] == "worktree":
        base = rc.get("base", "origin/main")
        wt = gw.ensure_worktree(f"{rc['prefix']}{n}", base, branch, clone=rc["clone"], wts=rc["wts"])
        body = gw.encargo_worktree(repo, i, wt, base, branch)
        ws = wt
    elif rc["kind"] == "worktree":
        wt = gw.ensure_worktree(f"{rc['prefix']}{n}", "origin/main", branch, clone=rc["clone"], wts=rc["wts"])
        body = gw.issue_body(repo, i, wt, "origin/main", f"Deja el commit en la rama actual {branch}; no hagas push ni abras PRs: "
                             "el pipeline sube la rama y abre el PR en borrador cuando pasa la revisión.")
        ws = wt
    else:
        ws = rc["dir"]
        body = (f"PREPARAR: shared {repo} {branch}\n"
                + gw.issue_body(repo, i, ws, "__BASE__", f"Deja el commit en la rama actual {branch} (no crees otra rama, no cambies de rama, no hagas push ni abras PRs: "
                                "el pipeline sube la rama y abre el PR en borrador cuando pasa la revisión)."))
    gw.fd.actualizar_spec(key, status="po", title=f"[{repo}#{n}] {i['title'][:90]}", body=body, workspace=str(ws),
                          key=f"issue-{repo}-{n}", url=i["url"], repo=repo, n=n, at=int(time.time()), notas=[], forzada_por="juan")
    cid = gw.create_card(f"[spec {repo}#{n}] {i['title'][:85]}", f"MODO SPEC\nSPEC: {key}\n", "kiro-coder",
                         str(gw.HOME / "repos" / "ro"), f"spec-{repo}-{n}")
    gw.fd.actualizar_spec(key, card=cid)
    st["issues"][key] = {"status": "spec", "card": cid, "at": int(time.time()), "forzada_por": "juan"}
    print("al PO:", key, cid, i["title"][:70])
    return 0


rc_salida = 0
args = sys.argv[1:]
if args[:1] == ["--rehacer"]:
    for clave in args[1:]:
        rc_salida |= rehacer(clave)
        gw.save_state(st)   # 17-nov: cada una se guarda apenas se rehace
else:
    for arg in args:
        rc_salida |= lanzar(arg)
        gw.save_state(st)   # 17-nov: el tope del piloto cuenta lo recién lanzado (specs.json); el estado se guarda en cada una
sys.exit(rc_salida)
