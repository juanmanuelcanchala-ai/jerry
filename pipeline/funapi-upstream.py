#!/usr/bin/env python3
"""Novedades de whatsmeow para fun-api. fun-api es un fork de whatsmeow (tulir/whatsmeow) que Guilherme pone al día a mano,
portando commit por commit (no hay merge: `git rev-list main..upstream` no sirve). Una vez por día este revisor mira qué subió
el proyecto abierto después del último punto portado y ensaya cada commit sobre el main de fun-api, sin tocar ningún repo:

  ya          el cambio ya está en fun-api (el ensayo no cambia nada)
  mencionado  un commit de fun-api que habla de upstream/whatsmeow nombra su PR o su sha (portado a mano por Guilherme)
  descartado  igual, pero en una línea que dice que se deja afuera (leave out, skip…)
  limpio      entra sin conflictos sobre lo anterior
  choca       hay que portarlo a mano; lista los archivos en conflicto

Avisa en #infra cuando aparecen commits pendientes nuevos y recuerda una vez por semana mientras queden. La base (último commit
de whatsmeow ya resuelto) avanza sola sobre los ya/mencionado/descartado del principio de la lista, y cuando un commit de
fun-api dice «whatsmeow main through <sha>».

Estado: ~/pipeline/state/funapi-upstream.json (lista ordenada de pendientes, para armar el port).
Copia de trabajo: ~/pipeline/cache/funapi-upstream.git (bare; fun-api sale de ~/repos/ro/fun-api, whatsmeow de GitHub público).
Uso: funapi-upstream.py [--seco] [--base <sha>] [--funapi <ruta-o-url>] [--ref <ref>] [--dir <bare>] [--estado <json>]
  --seco    no avisa ni guarda estado, solo imprime.
  --base    fija a mano el último commit de whatsmeow ya resuelto (p. ej. después de mergear un port).
Solo lee: nunca hace push ni escribe en fun-api. 12-nov (pedido de Juan).
"""
import json, os, re, subprocess, sys, time
from pathlib import Path

HOME = Path.home()
UPSTREAM_URL = "https://github.com/tulir/whatsmeow.git"
UPSTREAM_WEB = "https://github.com/tulir/whatsmeow"
# Último commit de whatsmeow resuelto por Guilherme al 12-nov: fun-api#235 portó #1306/#1308/#1310/#1311 y dejó afuera #1312.
BASE_INICIAL = "56e5ad0581cee858000f856b1a98dbd03cc5b14f"
RECORDAR_CADA = 7 * 86400
DESCARTE_RE = re.compile(r"leave out|leaves out|left out|leaving out|skip|omit|not port|do not bring|without upstream", re.I)
sys.path.insert(0, str(HOME / ".hermes" / "scripts"))


def arg(nombre, defecto=None):
    return sys.argv[sys.argv.index(nombre) + 1] if nombre in sys.argv else defecto


SECO = "--seco" in sys.argv
DIR = Path(arg("--dir", str(HOME / "pipeline" / "cache" / "funapi-upstream.git")))
ST_F = Path(arg("--estado", str(HOME / "pipeline" / "state" / "funapi-upstream.json")))
FUNAPI = arg("--funapi", str(HOME / "repos" / "ro" / "fun-api"))
FUNAPI_REF = arg("--ref", "refs/remotes/origin/main")


def git(*a, ok=(0,), entrada=None):
    r = subprocess.run(["git", "-C", str(DIR), *a], capture_output=True, text=True, input=entrada, timeout=900)
    if r.returncode not in ok:
        raise RuntimeError(f"git {' '.join(a)[:120]} → {r.returncode}: {r.stderr.strip()[:300]}")
    return r


def preparar():
    if not (DIR / "HEAD").exists():
        DIR.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", "-q", "--bare", str(DIR)], check=True, timeout=60)
    git("fetch", "-q", "--no-tags", FUNAPI, f"+{FUNAPI_REF}:refs/funapi/main")
    git("fetch", "-q", "--no-tags", UPSTREAM_URL, "+refs/heads/main:refs/upstream/main")


def es_ancestro(a, b):
    return git("merge-base", "--is-ancestor", a, b, ok=(0, 1, 128)).returncode == 0


def menciones(desde_ts):
    """PRs y shas de whatsmeow nombrados en commits de fun-api que hablan de upstream, con su veredicto."""
    log = git("log", "refs/funapi/main", f"--since={desde_ts - 2 * 86400}", "--format=%H%x1f%s%x1f%b%x1e").stdout
    por_pr, por_sha, hasta = {}, {}, []
    for bloque in log.split("\x1e"):
        partes = bloque.strip().split("\x1f")
        if len(partes) < 3:
            continue
        sha, asunto, cuerpo = partes
        if asunto.startswith("chore(release)") or not re.search(r"upstream|whatsmeow", asunto + cuerpo, re.I):
            continue
        # el cuerpo viene con saltos de línea duros: se junta cada viñeta/párrafo para leer «Leave out upstream #1312 (…)» entero
        parrafos = re.split(r"\n\s*\n|\n(?=\s*[-*] )", asunto + "\n\n" + cuerpo)
        for p in parrafos:
            p1 = " ".join(p.split())
            veredicto = "descartado" if DESCARTE_RE.search(p1) else "mencionado"
            for n in re.findall(r"#(\d{4,5})\b", p1):
                if veredicto == "descartado" or n not in por_pr:
                    por_pr[n] = (veredicto, sha[:8])
            for s in re.findall(r"\b[0-9a-f]{8,40}\b", p1):
                por_sha.setdefault(s[:8], (veredicto, sha[:8]))
            m = re.search(r"through ([0-9a-f]{7,40})\b", p1)
            if m:
                hasta.append(m.group(1))
    return por_pr, por_sha, hasta


def clasificar(base):
    """Ensaya cada commit de whatsmeow posterior a la base sobre el main de fun-api, acumulando los que entran."""
    por_pr, por_sha, hasta = menciones(int(git("log", "-1", "--format=%ct", base).stdout))
    for h in hasta:  # «whatsmeow main through <sha>»: todo hasta ahí está resuelto
        r = git("rev-parse", "-q", "--verify", h + "^{commit}", ok=(0, 1, 128))
        full = r.stdout.strip()
        if r.returncode == 0 and es_ancestro(base, full) and es_ancestro(full, "refs/upstream/main") and full != base:
            base = full
    acc = git("rev-parse", "refs/funapi/main").stdout.strip()
    env_autor = ["-c", "user.name=funapi-upstream", "-c", "user.email=funapi-upstream@local"]
    filas = []
    for linea in git("log", "--reverse", "--first-parent", "--format=%H%x1f%cs%x1f%s", f"{base}..refs/upstream/main").stdout.splitlines():
        sha, fecha, asunto = linea.split("\x1f", 2)
        fila = {"sha": sha, "fecha": fecha, "asunto": asunto, "archivos": []}
        pr = re.search(r"\(#(\d+)\)\s*$", asunto)
        fila["pr"] = pr.group(1) if pr else None
        stat = git("show", "--shortstat", "--format=", sha).stdout.strip()
        fila["tamano"] = stat
        r = git("merge-tree", "--write-tree", "--name-only", "--no-messages", f"--merge-base={sha}^", acc, sha, ok=(0, 1))
        lineas = r.stdout.strip().splitlines()
        arbol = lineas[0] if lineas else ""
        m = (por_pr.get(fila["pr"]) if fila["pr"] else None) or por_sha.get(sha[:8])
        if r.returncode == 0 and arbol == git("rev-parse", acc + "^{tree}").stdout.strip():
            fila["estado"] = "ya"
        elif m:  # Guilherme ya lo resolvió a su manera (o lo dejó afuera): no se suma al ensayo
            fila["estado"], fila["en_funapi"] = m
        elif r.returncode == 0:
            fila["estado"] = "limpio"
            acc = git(*env_autor, "commit-tree", arbol, "-p", acc, "-m", "ensayo " + sha[:8]).stdout.strip()
        else:
            fila["estado"] = "choca"
            fila["archivos"] = [x for x in lineas[1:] if x.strip()][:12]
        filas.append(fila)
    # la base avanza sobre lo ya resuelto del principio
    while filas and filas[0]["estado"] in ("ya", "mencionado", "descartado"):
        base = filas.pop(0)["sha"]
    return base, filas


def avisar(texto, mencion):
    if SECO:
        print("[seco] aviso:\n" + texto)
        return
    try:
        import fischer_discord as fd
        ch = json.loads((HOME / "pipeline" / "state" / "discord-channels.json").read_text())["infra"]
        fd.post(ch, texto[:1900], mention=fd.leer("specs").get("approver") if mencion else None)
    except Exception as e:
        print("no pude avisar:", e)


def renglon(f):
    extra = f" — choca en {', '.join('`' + a + '`' for a in f['archivos'][:3])}" if f["estado"] == "choca" and f["archivos"] else ""
    if f.get("en_funapi"):
        extra = f" — fun-api {f['en_funapi']}"
    return f"- `{f['sha'][:8]}` {f['fecha']} **{f['estado']}** · {f['asunto'][:90]}{extra}"


def main():
    st = json.loads(ST_F.read_text()) if ST_F.exists() else {}
    base = arg("--base") or st.get("base") or BASE_INICIAL
    preparar()
    base = git("rev-parse", base + "^{commit}").stdout.strip()
    base, filas = clasificar(base)
    pend = [f for f in filas if f["estado"] in ("limpio", "choca")]
    avisados = set(st.get("avisados") or [])
    nuevos = [f for f in pend if f["sha"] not in avisados]
    ahora = int(time.time())
    punta = git("rev-parse", "refs/upstream/main").stdout.strip()
    cab = (f"whatsmeow → fun-api: {len(pend)} commit(s) sin portar "
           f"({sum(f['estado'] == 'limpio' for f in pend)} entran limpios, {sum(f['estado'] == 'choca' for f in pend)} chocan)")
    print(time.strftime("%Y-%m-%d %H:%M", time.gmtime(ahora)), cab, f"| base {base[:8]} punta {punta[:8]} | nuevos {len(nuevos)}")
    for f in filas:
        print(" ", renglon(f))
    pie = f"\nComparar: <{UPSTREAM_WEB}/compare/{base[:10]}...{punta[:10]}> · detalle en `state/funapi-upstream.json`."
    if nuevos:
        lista = "\n".join(renglon(f) for f in pend[:14]) + (f"\n… y {len(pend) - 14} más" if len(pend) > 14 else "")
        avisar(f"🔵 **{cab}** — {len(nuevos)} nuevo(s) desde el último aviso:\n{lista}{pie}", mencion=True)
        st["recordado"] = ahora
    elif pend and ahora - int(st.get("recordado") or 0) >= RECORDAR_CADA:
        avisar(f"Recordatorio: {cab}; el más viejo es del {pend[0]['fecha']}.{pie}", mencion=False)
        st["recordado"] = ahora
    elif not pend and st.get("pendientes"):
        avisar("🟢 fun-api quedó al día con whatsmeow: no hay commits sin portar.", mencion=False)
    if SECO:
        return
    st.update({"base": base, "punta": punta, "ultima": ahora, "pendientes": pend,
               "resueltos_recientes": [f for f in filas if f["estado"] not in ("limpio", "choca")],
               "avisados": sorted(avisados | {f["sha"] for f in pend})[-500:],
               "funapi_main": git("rev-parse", "refs/funapi/main").stdout.strip()})
    ST_F.parent.mkdir(parents=True, exist_ok=True)
    t = ST_F.with_suffix(".tmp")
    t.write_text(json.dumps(st, indent=1, ensure_ascii=False))
    t.replace(ST_F)


if __name__ == "__main__":
    main()
