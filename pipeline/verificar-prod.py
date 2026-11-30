#!/usr/bin/env python3
"""Verificación después del deploy: comprueba en lo que sirve producción que el cambio de cada PR está, sin agentes ni LLM.

Lee las salidas nuevas de state/produccion.jsonl (evento "produccion") y, para cada PR:
- Front: baja el index.html de la app de producción que corresponde a la carpeta tocada y los JS que cuelgan de él, y busca
  textos que el PR agregó (literales, textos de plantillas, valores de traducciones) y que NO existían antes en el repo.
  Si están, el usuario recibe el código nuevo; si no, puede ser la caché del CDN o un deploy que no publicó (14-oct: Ana veía
  el texto viejo y hubo que verificarlo a mano).
- Back de Laravel: las rutas nuevas del PR tienen que existir en la API de producción. Se pide con GET y sin sesión: 401, 403,
  405 o 422 prueban que la ruta existe; 404 que no (con un control: una ruta inventada tiene que dar 404). Nunca escribe nada.
- Lo que no tiene superficie que se pueda mirar desde afuera (lógica interna, Python, jobs) queda como «sin superficie».
Reintenta cada 5 min durante 40 min (CDN). Avisa en #listos: 🔎 verificado con la prueba, o ⚠️ si no aparece; cada resultado
queda en produccion.jsonl (evento "verificado") para el informe. Estado en state/verificar-prod.json. Timer
fischer-verificar-prod. `--probar <url-del-PR> [repo]`: verifica ese PR e imprime, sin avisar ni guardar.
21-oct (auditoría de Horacio): en los repos de apps (release_prod.APPS) compara también la versión de la librería de front en
cada package.json que tocó el PR, en el commit del merge contra el anterior de main: si BAJÓ (conversations#2276 pasó de 1.214.2
a 1.214.1 y nadie lo vio) queda en el evento «verificado» como `bajada_lib` (lo cuenta informe.py) y se imprime. El aviso a
#listos es nuevo hacia afuera: solo sale con state/verificar-prod-avisar-bajada (apagado por defecto).
23-nov (vigilantes ciegos): el monorepo. La URL del PR llega como «funnelchat» y la copia es ~/repos/ro/Funnelchat (se busca
sin distinguir mayúsculas), y sus rutas llevan apps/<app>/: cada apps/<app>/ del PR se mira con las tablas FRONTS y APIS de esa
app (la app del monorepo se llama como su repo viejo). Un PR mergeado hace más de ANTIGUO_H horas no se verifica: queda
«antiguo» (no avisa), para que un atraso no salga como ráfaga de avisos viejos (--probar lo verifica igual).
"""
import calendar, fcntl, json, re, subprocess, sys, time, urllib.error, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HOME = Path.home()
ST = HOME / "pipeline" / "state"
EST_F = ST / "verificar-prod.json"
REG_F = ST / "produccion.jsonl"
RO = HOME / "repos" / "ro"
sys.path.insert(0, str(HOME / ".hermes" / "scripts"))
sys.path.insert(1, str(HOME / "pipeline"))
ENV = {"PATH": f"{HOME}/.local/bin:/usr/local/bin:/usr/bin:/bin", "HOME": str(HOME)}

PROBAR = "--probar" in sys.argv
AVISAR_BAJADA_F = ST / "verificar-prod-avisar-bajada"   # interruptor del aviso de bajada de la librería (apagado si no existe)
UA = "FunnelchatCentinela/1.0 (+verificar-prod)"
REINTENTAR_MIN, PLAZO_MIN, MIRAR_H = 5, 40, 24
ANTIGUO_H = 48   # 23-nov: lo mergeado antes no se verifica ni se avisa (queda «antiguo, no verificado»)
MONOREPO = "Funnelchat"   # 23-nov: sus PRs tocan apps/<app>/...; FRONTS y APIS se buscan por <app>
MAX_JS, MAX_BYTES = 900, 120_000_000
FRONTS = {   # (repo, carpeta) -> apps de producción que sirven esa carpeta
    ("conversations", "front/chat/"): ["https://chat-v2.funnelchat.app/", "https://agent-chat-v2.funnelchat.app/"],
    ("conversations", "front/conversations/"): ["https://conversations.funnelchat.app/"],
    ("accounts", "front/account/"): ["https://accounts.funnelchat.app/"],
    ("accounts", "front/auth/"): ["https://login.funnelchat.app/"],
    ("accounts", "front/backoffice/"): ["https://backoffice.funnelchat.io/"],
    ("accounts", "front/dashboard/"): ["https://dashboard.funnelchat.app/"],
    ("communities", "front/"): ["https://communities.funnelchat.app/"],
    ("nova", "nova/frontend/"): ["https://assistant.funnelchat.app/"],
    ("super-agents", "front/manage/"): ["https://aiagents.funnelchat.app/"],
}
APIS = {"conversations": "https://conversations-api.funnelchat.app", "accounts": "https://accounts-api.funnelchat.app",
        "communities": "https://communities-api.funnelchat.app"}
PREFIJOS = ("", "api/", "api/v1/")
TEST_RE = re.compile(r"(^|/)(tests?|__tests__|e2e)/|Test\.php$|\.(test|spec)\.[jt]sx?$|\.stories\.")
FRONT_EXT = (".vue", ".ts", ".tsx", ".js", ".jsx", ".json")
COMENTARIO = ("//", "/*", "*", "{/*", "<!--")   # 23-nov (monorepo#946): líneas de comentario, que el bundle no trae
# 23-nov (monorepo#774): {0,120} y no {6,120}: con un mínimo, las comillas vacías '' no se consumían y en
# «k === '' ? [] : k.split(',')» se emparejaban comillas de dos literales distintos (aguja «? [] : k.split(»); el len >= 8
# de agujas() ya descarta los textos cortos
LITERAL_RE = re.compile(r"""(?<![\w$])(['"`])((?:(?!\1)[^\\\n]|\\.){0,120})\1""")
TEXTO_VUE_RE = re.compile(r">\s*([^<>{}\n]{8,120}?)\s*<")
VALOR_JSON_RE = re.compile(r'^\s*"[^"]+"\s*:\s*"((?:[^"\\]|\\.){6,200})"')
RUIDO_RE = re.compile(r"^(\.{0,2}/|@/|https?:|#|data:|[\w-]+\.(vue|ts|js|css|svg|png|json)$)|^[\w.:/-]*$|\$\{")


def sh(*a, timeout=120):
    return subprocess.run(a, capture_output=True, text=True, timeout=timeout, env=ENV).stdout


def get(url, limite=8_000_000, cuerpo=True):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Cache-Control": "no-cache", "Accept": "application/json, */*"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, (r.read(limite).decode("utf-8", "replace") if cuerpo else ""), r.geturl()
    except urllib.error.HTTPError as e:
        return e.code, "", url


def avisar(texto):
    if PROBAR:
        print("[aviso]", texto)
        return
    try:
        import fischer_discord as fd
        fd.post(json.loads((ST / "discord-channels.json").read_text())["listos"], texto)
    except Exception as e:
        print("no pude avisar:", e)


def registrar(ev, resultado, detalle):
    if PROBAR:
        return
    with REG_F.open("a") as fh:
        fh.write(json.dumps({"ts": int(time.time()), "fecha": time.strftime("%Y-%m-%d %H:%M"), "evento": "verificado",
                             "tarjeta": ev.get("tarjeta"), "pr": ev.get("pr"), "repo": ev.get("repo"), "resultado": resultado,
                             "detalle": detalle[:800], **({"bajada_lib": ev["bajada_lib"]} if ev.get("bajada_lib") else {})},
                            ensure_ascii=False) + "\n")


def bajadas_libreria(repo, base, head, archivos):
    """['front/chat/package.json: 1.214.2 → 1.214.1', ...]: los package.json del PR donde la librería de front quedó en una
    versión MÁS VIEJA que en el commit anterior de main. Usa version_lib y no_sube de release_prod (misma comparación semver
    que impide bajarla al publicar). Solo git local sobre el clon de solo lectura: no escribe nada."""
    try:
        import release_prod as rp
        if repo not in rp.APPS:
            return []
        out = []
        for f in sorted(a for a in archivos if a.endswith("package.json") and "node_modules" not in a):
            antes = rp.version_lib(sh("git", "-C", str(RO / repo), "show", f"{base}:{f}"))
            despues = rp.version_lib(sh("git", "-C", str(RO / repo), "show", f"{head}:{f}"))
            if antes and despues and antes != despues and rp.no_sube(antes, despues):
                out.append(f"{f}: {rp.LIB_PKG} {antes} → {despues}")
        return out
    except Exception as e:   # release_prod sin version_lib (instalado a medias) o git que falla: no frena la verificación
        print("bajadas_libreria:", type(e).__name__, str(e)[:150])
        return []


def desescapar(js):
    """esbuild escribe lo que no es ASCII como \\uXXXX o \\xXX: se vuelve a texto para comparar con el código fuente."""
    js = re.sub(r"\\u\{([0-9a-fA-F]{1,6})\}", lambda m: chr(int(m[1], 16)), js)
    js = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m[1], 16)), js)
    return re.sub(r"\\x([0-9a-fA-F]{2})", lambda m: chr(int(m[1], 16)), js)


def bundle(app_url):
    """index.html + todos los JS que cuelgan de él (los chunks lazy se encuentran por nombre dentro de los otros)."""
    st, html, final = get(app_url)
    if st != 200:
        raise RuntimeError(f"{app_url} respondió {st}")
    base = final if final.endswith("/") else final.rsplit("/", 1)[0] + "/"
    vistos, cola, partes, total = set(), [], [desescapar(html)], 0

    def nuevos(texto, desde):
        for m in re.finditer(r"""["'(]((?:\.{0,2}/)?(?:[\w.-]+/)*[\w.-]+\.m?js)(?:\?[^"')]*)?["')]""", texto):
            u = urllib.parse.urljoin(desde, m[1])
            if urllib.parse.urlsplit(u).netloc == urllib.parse.urlsplit(base).netloc and u not in vistos:
                vistos.add(u)
                cola.append(u)
    nuevos(html, base)
    with ThreadPoolExecutor(8) as ex:
        while cola and len(vistos) <= MAX_JS and total <= MAX_BYTES:
            lote, cola[:] = cola[:32], cola[32:]
            for u, (st, js, _) in zip(lote, ex.map(get, lote)):
                if st == 200 and js:
                    total += len(js)
                    partes.append(desescapar(js))
                    nuevos(js, u)
    return "\n".join(partes), len(vistos)


def agregadas(diff):
    """{archivo: (líneas agregadas, líneas quitadas)} del diff unificado del PR."""
    out, f = {}, None
    for l in diff.splitlines():
        if l.startswith("+++ "):
            f = l[6:] if l.startswith("+++ b/") else None
            if f:
                out.setdefault(f, ([], []))
        elif f and l.startswith("+") and not l.startswith("+++"):
            out[f][0].append(l[1:])
        elif f and l.startswith("-") and not l.startswith("---"):
            out[f][1].append(l[1:])
    return out


def agujas(archivos, repo, base):
    """Textos que el PR agregó y que no estaban en el repo antes del merge: si aparecen en producción, el cambio llegó."""
    cand = []
    for f, (mas, menos) in archivos.items():
        if TEST_RE.search(f) or not f.endswith(FRONT_EXT) or f.endswith(("package.json", "lock.json", "tsconfig.json")):
            continue
        quitado = "\n".join(menos)
        for l in mas:
            if l.lstrip().startswith(COMENTARIO):   # 23-nov: un JSDoc daba 3 agujas falsas y un ⚠️ falso (monorepo#946)
                continue
            textos = [m[2] for m in LITERAL_RE.finditer(l)]
            if f.endswith(".vue"):
                textos += TEXTO_VUE_RE.findall(l)
            if f.endswith(".json"):
                textos = [v for v in VALOR_JSON_RE.findall(l)]
                textos = [p.strip() for v in textos for p in re.split(r"\{[^}]*\}|@:\S+|\|", v)]
            for t in textos:
                t = t.strip(" {}|:,;")
                if len(t) >= 8 and not RUIDO_RE.search(t) and t not in quitado and re.search(r"[A-Za-zÁ-ú]{3}", t) \
                        and "\\" not in t:
                    cand.append(t)
    cand = sorted(set(cand), key=lambda t: (-(" " in t), -len(t)))
    nuevas = []
    for t in cand:
        if len(nuevas) >= 8:
            break
        r = subprocess.run(["git", "-C", str(RO / repo), "grep", "-F", "-q", "-e", t, base], capture_output=True, env=ENV)
        if r.returncode == 1:   # 0 = ya existía antes del PR, 1 = es nuevo
            nuevas.append(t)
    return nuevas


def rutas_nuevas(archivos):
    """(archivo, línea) de cada Route:: que agrega el PR en routes/*.php. 23-nov: no las que el PR solo cambió (el mismo verbo
    y la misma ruta en una línea quitada del archivo, p. ej. un middleware más: monorepo#611 daba un 404 falso)."""
    def firma(l):
        m = re.search(r"Route::(get|post|put|patch|delete|any|match)\(\s*(['\"])(.*?)\2", l)
        return m and (m[1], m[3])
    out = set()
    for f, (mas, menos) in archivos.items():
        if "/routes/" not in f or not f.endswith(".php"):
            continue
        antes = {firma(l) for l in menos} - {None}
        out |= {(f, l) for l in mas if re.search(r"Route::(get|post|put|patch|delete|any|match)\(", l)
                and (not firma(l) or firma(l) not in antes)}
    return out


def ruta_completa(repo, head, f, linea):
    import gatekeeper as gk
    ls = sh("git", "-C", str(RO / repo), "show", f"{head}:{f}").splitlines()
    for i, l in enumerate(ls):
        if l.rstrip() == linea.rstrip():
            return gk._ruta_completa(ls, i)
    return None


def copia(repo):
    """23-nov: el nombre de la carpeta de ~/repos/ro del repo, sin distinguir mayúsculas (la URL del PR del monorepo llega
    como «funnelchat» y la copia es «Funnelchat»); el mismo nombre si no hay ninguna."""
    if (RO / repo).exists() or not RO.is_dir():
        return repo
    return next((d.name for d in RO.iterdir() if d.is_dir() and d.name.lower() == repo.lower()), repo)


def apps_del_pr(repo, archivos):
    """23-nov: {app: prefijo de sus rutas}. En el monorepo, cada apps/<app>/ que toca el PR (FRONTS y APIS están por el
    nombre del repo viejo, que es el de la app); en un repo viejo, el repo entero con prefijo vacío."""
    if repo.lower() != MONOREPO.lower():
        return {repo: ""}
    return {f.split("/")[1]: "apps/" + f.split("/")[1] + "/" for f in archivos if f.startswith("apps/") and f.count("/") >= 2}


def horas_desde(iso):
    try:
        return (time.time() - calendar.timegm(time.strptime(iso, "%Y-%m-%dT%H:%M:%SZ"))) / 3600
    except (TypeError, ValueError):
        return None


def verificar(ev):
    """Devuelve (resultado, detalle): resultado en verificado | no_aparece | sin_superficie | antiguo | error."""
    m = re.search(r"github\.com/([^/]+/([^/]+))/pull/(\d+)", ev.get("pr") or "")
    if not m:
        return "sin_superficie", "sin PR"
    repo_full, repo, num = m[1], copia(m[2]), m[3]
    if not (RO / repo).exists():
        return "sin_superficie", f"no hay copia de {repo}"
    j = json.loads(sh("gh", "pr", "view", num, "-R", repo_full, "--json", "mergeCommit,mergedAt,files") or "{}")
    head = (j.get("mergeCommit") or {}).get("oid")
    if not head:
        return "error", "el PR no tiene commit de merge"
    h = horas_desde(j.get("mergedAt"))
    if not PROBAR and h is not None and h > ANTIGUO_H:   # 23-nov: un atraso no sale como ráfaga de avisos viejos
        return "antiguo", f"antiguo, no verificado: se mergeó hace {int(h)} h (más de {ANTIGUO_H} h)"
    sh("git", "-C", str(RO / repo), "fetch", "-q", "origin", timeout=300)
    base = sh("git", "-C", str(RO / repo), "rev-parse", f"{head}^1").strip()
    bajadas = bajadas_libreria(repo, base, head, [x.get("path") or "" for x in j.get("files") or []])
    if bajadas:
        ev["bajada_lib"] = bajadas   # main() lo registra con el resultado y, con el interruptor, avisa
    diff = sh("gh", "pr", "diff", num, "-R", repo_full, timeout=180)
    archivos = agregadas(diff)
    apps = apps_del_pr(repo, archivos)   # 23-nov: {app: «apps/<app>/»} en el monorepo, {repo: ""} en un repo viejo
    if ev.get("app") and repo.lower() == MONOREPO.lower():   # solo la app cuyo deploy confirmó el evento (otra puede
        apps = {a: p for a, p in apps.items() if a == ev["app"]}   # desplegarse más tarde y dar un no_aparece falso)
    pruebas, faltas, mirado = [], [], False
    # front
    for (r, carpeta), urls in FRONTS.items():
        if r not in apps:
            continue
        de_aca = {f: v for f, v in archivos.items() if f.startswith(apps[r] + carpeta)}
        if not de_aca:
            continue
        ag = agujas(de_aca, repo, base)
        if not ag:
            continue
        for u in urls:
            try:
                js, n = bundle(u)
            except Exception as e:
                mirado = True
                faltas.append(f"{u}: {str(e)[:100]}")
                continue
            app = urllib.parse.urlsplit(u).netloc
            if not n:   # 23-nov (monorepo#562): 0 JS (detrás de Cloudflare Access o de un login): no se miró nada
                faltas.append(f"{app}: no sirve JS sin sesión (0 revisados), no se puede mirar desde afuera")
                continue
            mirado = True
            hay = [t for t in ag if t in js]
            if hay:
                pruebas.append(f"{app} ya sirve {len(hay)} de {len(ag)} textos nuevos del PR (p. ej. «{hay[0][:60]}»)")
            else:
                faltas.append(f"{app}: ninguno de {len(ag)} textos nuevos del PR está en lo que sirve ({n} JS revisados; "
                              f"p. ej. «{ag[0][:60]}»)")
    # back de Laravel
    for app, pref in apps.items():
        api = APIS.get(app)
        if not api:
            continue
        rutas = set()
        for f, linea in rutas_nuevas({f: v for f, v in archivos.items() if f.startswith(pref)}):
            p = ruta_completa(repo, head, f, linea)
            # 23-nov: una ruta sin ningún tramo fijo (vacía o solo «{id}»: un prefijo que vive en otro archivo, monorepo#970)
            # pediría la raíz de la API, que responde 200 siempre: no prueba nada
            if p is not None and re.sub(r"\{[^}]*\}", "", p).strip("/"):
                rutas.add(p)
        if rutas:
            control = {pre: get(f"{api}/{pre}zz-fischer-no-existe-{int(time.time())}", cuerpo=False)[0] for pre in PREFIJOS}
            prefijos = [pre for pre, st in control.items() if st == 404]
            for ruta in sorted(rutas)[:6]:
                # parámetros opcionales fuera, los demás -> 1
                prueba = re.sub(r"\{[^}]+\}", "1", re.sub(r"/?\{[^}]+\?\}", "", ruta)).strip("/")
                vistos = {pre: get(f"{api}/{pre}{prueba}", cuerpo=False)[0] for pre in prefijos}
                ok = {pre: st for pre, st in vistos.items() if st != 404}
                if ok:
                    mirado = True
                    pre, st = next(iter(ok.items()))
                    pruebas.append(f"la ruta nueva /{pre}{ruta} existe en {urllib.parse.urlsplit(api).netloc} (GET sin sesión: {st})")
                elif "{" not in ruta:   # con parámetros, un 404 puede ser «no existe ese registro»: no prueba nada
                    mirado = True
                    faltas.append(f"la ruta nueva /{ruta} da 404 en {urllib.parse.urlsplit(api).netloc} con los prefijos {prefijos}")
    if pruebas and not [f for f in faltas if "ninguno" in f or "404" in f]:
        return "verificado", "; ".join(pruebas)
    if faltas and mirado:
        return "no_aparece", "; ".join(faltas + pruebas)
    if pruebas:
        return "verificado", "; ".join(pruebas)
    return "sin_superficie", "; ".join(faltas) or "el PR no agrega textos de front ni rutas que se puedan comprobar desde afuera"


def main():
    if PROBAR:
        i = sys.argv.index("--probar") + 1
        ev = {"pr": sys.argv[i], "titulo": "(prueba)"}
        print(verificar(ev))
        if ev.get("bajada_lib"):
            print("[bajada de la librería]", "; ".join(ev["bajada_lib"]))
        return
    lock = open(ST / "verificar-prod.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return
    est = json.loads(EST_F.read_text()) if EST_F.exists() else {"hechos": {}, "pendientes": {}, "desde": int(time.time())}
    ahora = time.time()
    for l in REG_F.read_text().splitlines()[-3000:]:
        try:
            ev = json.loads(l)
        except ValueError:
            continue
        k = ev.get("pr")
        if ev.get("evento") != "produccion" or not k or ev["ts"] < est["desde"] - 3600 or ahora - ev["ts"] > MIRAR_H * 3600:
            continue
        if k in est["hechos"] or k in est["pendientes"]:
            continue
        est["pendientes"][k] = {"ev": ev, "intentos": 0, "proximo": ev["ts"] + 120}
    for k, p in list(est["pendientes"].items())[:6]:
        if ahora < p["proximo"]:
            continue
        ev = p["ev"]
        try:
            res, det = verificar(ev)
        except Exception as e:
            res, det = "error", f"{type(e).__name__}: {str(e)[:200]}"
        p["intentos"] += 1
        vencido = ahora - ev["ts"] > PLAZO_MIN * 60
        if res in ("no_aparece", "error") and not vencido:
            p["proximo"] = ahora + REINTENTAR_MIN * 60
            p["ultimo"] = det
            continue
        est["pendientes"].pop(k)
        est["hechos"][k] = {"ts": int(ahora), "resultado": res}
        registrar(ev, res, det)
        ti = re.sub(r"^\[[^\]]+\]\s*", "", ev.get("titulo") or "")[:100]
        if res == "verificado":
            avisar(f"🔎 **Verificado en producción**: {ti}\n{ev['pr']}\n{det[:600]}")
        elif res == "no_aparece":
            avisar(f"⚠️ **No encuentro el cambio en producción** {PLAZO_MIN} min después del deploy: {ti}\n{ev['pr']}\n{det[:600]}\n"
                   "Puede ser la caché del CDN o un deploy que no publicó la versión nueva.")
            try:
                import hallazgo
                hallazgo.anotar("verificar-prod", f"Cambio no visible en producción: {ti}"[:120], det, "", "Deploy sin efecto visible")
            except Exception as e:
                print("no pude anotar:", e)
        if ev.get("bajada_lib"):
            print(time.strftime("%Y-%m-%dT%H:%M:%S"), "bajada de la librería", k, "; ".join(ev["bajada_lib"]))
            if AVISAR_BAJADA_F.exists():
                avisar(f"⚠️ **La librería de front BAJÓ de versión con este merge**: {ti}\n{ev['pr']}\n"
                       + "\n".join(ev["bajada_lib"][:6]) + "\nRevisar si fue a propósito (release_prod ya no baja versiones).")
        print(time.strftime("%Y-%m-%dT%H:%M:%S"), res, k, det[:200])
    for k in [k for k, h in est["hechos"].items() if ahora - h["ts"] > 14 * 86400]:
        est["hechos"].pop(k)
    t = EST_F.with_suffix(".tmp")
    t.write_text(json.dumps(est, ensure_ascii=False, indent=1))
    t.replace(EST_F)


if __name__ == "__main__":
    main()
