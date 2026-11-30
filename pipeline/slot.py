#!/usr/bin/env python3
"""Slots de los repos con checkout fcdev (conversations, accounts): varias tareas a la vez, cada una en su checkout,
con su contenedor y su MySQL/Redis de test propios. El slot 0 es el checkout de siempre (~/Funnelchat/<dom>).
Config: ~/pipeline/slots.json. Uso:
  slot.py env [dir] [dom]   imprime `export FC_DOM=... FC_SLOT=... FC_ROOT=... FC_CONTAINER=... FC_MYSQL=... FC_REDIS=...
                            FC_TESTMYSQL=...` para el slot que contiene `dir` (por defecto $PWD). Si `dir` no está en ningún
                            slot y se pasa `dom`, devuelve el slot 0 de ese dominio. Los scripts hacen eval "$(slot.py env)".
                            23-nov: con `dom` y `dir` en el monorepo sin un slot de ese dominio que lo cubra, no imprime nada
                            y sale 3 con el aviso en stderr (el slot 0 es el clon viejo: la suite probaría otro código). Lo
                            mismo dentro de un encargo (JERRY_ENCARGO) si `dir` no es un slot de `dom` ni el clon viejo.
  slot.py init <dom> <k>    crea el slot k: worktree fcdev, contenedor, vendor, MySQL y Redis de test y las bases _testing.
  slot.py ls                lista los slots."""
import importlib.util, json, os, re, shlex, subprocess, sys, time
from pathlib import Path

HOME = Path.home()
CFG = HOME / "pipeline" / "slots.json"
FC = HOME / "Funnelchat"
PATH_ENV = {**os.environ, "PATH": f"{HOME}/.local/bin:/usr/local/bin:/usr/bin:/bin"}
APPS_MONO = HOME / ".hermes" / "scripts" / "apps_mono.py"
MONO_URL_RE = re.compile(r"[/:]Funnelchat(\.git)?/?$")   # el mismo patrón que apps_mono._es_mono_git
# Suite de cada app Laravel del monorepo (.github/workflows de la raíz). accounts y conversations: la suite completa solo corre
# a mano (workflow_dispatch); en el PR corre un subconjunto (Instagram, redes) y su verde no es la suite. communities: en el PR.
CI_A_MANO = {"accounts": ("accounts-backend-tests.yml", "accounts-instagram-ci.yml"),
             "conversations": ("conversations-backend-tests.yml", "conversations-social-ci.yml")}
CI_PR = {"communities": "communities-ci.yml"}


class EnMonorepo(Exception):
    """El directorio es del monorepo y ningún slot de ese dominio lo cubre: el slot 0 (~/Funnelchat/<dom>) es el clon viejo."""


def cargar():
    return json.loads(CFG.read_text()) if CFG.exists() else {}


def slot0(dom):
    return {"dom": dom, "k": 0, "path": str(FC / dom), "container": f"fc-{dom}", "mysql": "fc-mysql", "redis": "fc-redis",
            "testmysql": "fc-mysql-acctest" if dom == "accounts" else "fc-mysql"}


def todos():
    out = []
    for dom, lst in cargar().items():
        if dom.startswith("_"):   # _desactivados: slots apagados (se reactivan moviéndolos de vuelta)
            continue
        for s in lst:
            out.append({**slot0(dom), **s, "dom": dom})
    return out


def en_mono(d):
    """`d` es del monorepo Funnelchat20/Funnelchat: bajo sus raíces conocidas (apps_mono.en_mono: clon, ro, Funnelchat-wt,
    mono-wt) o en un checkout cuyo origin es el monorepo (worktrees sueltos, p. ej. en /tmp). Ante un error, False (lo de
    siempre)."""
    try:
        spec = importlib.util.spec_from_file_location("apps_mono", APPS_MONO)
        am = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(am)
        if am.en_mono(d):
            return True
    except Exception:
        pass
    try:
        e = {k: v for k, v in PATH_ENV.items() if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR")}
        url = subprocess.run(["git", "-C", d, "config", "--get", "remote.origin.url"], capture_output=True, text=True,
                             timeout=20, env=e).stdout.strip()
        return MONO_URL_RE.search(url) is not None
    except Exception:
        return False


def aviso_mono(d, dom, encargo=False):
    R = "-R Funnelchat20/Funnelchat"
    if dom in CI_A_MANO:
        wf, sub = CI_A_MANO[dom]
        usa = (f"el workflow {wf}, que NO corre en el PR (ahí {sub} prueba solo un subconjunto: su verde no es la suite). "
               f"Sube la rama, lánzalo con `gh workflow run {wf} --ref <rama> {R}` (gasta cupo de Actions) y mira el "
               f"resultado con `gh run list --workflow {wf} --branch <rama> {R}`")
    elif dom in CI_PR:
        usa = f"el CI del PR (workflow {CI_PR[dom]}, corre la suite en cada PR que toca apps/{dom}: gh pr checks <n> {R})"
    else:
        usa = (f"el workflow de tests de la app (.github/workflows/<app>-*.yml; mira si corre en el PR, gh pr checks <n> {R}, "
               f"o solo a mano, gh workflow run <workflow> --ref <rama> {R}) o, si la app tiene, ~/pipeline/repo-tests/<app>.sh")
    por = (f"{d} no es un slot de {dom} y esto corre en un encargo (JERRY_ENCARGO), cuyo código está en el monorepo desde el "
           f"17-nov" if encargo else f"{d} es del monorepo y ningún slot de {dom} lo cubre")
    return (f"[fctest] {por}: no corro la suite. El slot 0 es el clon viejo {FC / dom} (congelado desde el 17-nov) y "
            f"probaría ese código, no el tuyo. Usa {usa}. Los slots fcdev del monorepo llegan con la etapa 2."
            + (f" Si de verdad quieres el clon viejo, corre desde {FC / dom} (o con FCTEST_DIR={FC / dom})." if encargo else ""))


def de_dir(d, dom=None):
    d = os.path.realpath(d)
    mejor = None
    for s in todos():
        p = os.path.realpath(s["path"])
        if (d == p or d.startswith(p + os.sep)) and (mejor is None or len(p) > len(os.path.realpath(mejor["path"]))):
            mejor = s
    # 23-nov: desde el monorepo (worktree de un encargo o de un agente), el slot 0 de `dom` es el clon viejo ~/Funnelchat/<dom>:
    # fctest corría la suite sobre código congelado y daba verde sin avisar. Solo vale un slot de ese dominio (etapa 2).
    if dom and (mejor is None or mejor["dom"] != dom):
        if en_mono(d):
            raise EnMonorepo(aviso_mono(d, dom))
        # Un encargo trabaja en el monorepo, pero su Claude vuelve a ~/encargos/<id> después de cada comando: `fctest <dom>`
        # sin cd caía al slot 0 sin avisar. Dentro de un encargo solo vale un slot de `dom` o el clon viejo a propósito.
        viejo = os.path.realpath(slot0(dom)["path"])
        if os.environ.get("JERRY_ENCARGO") and not (d == viejo or d.startswith(viejo + os.sep)):
            raise EnMonorepo(aviso_mono(d, dom, encargo=True))
    if mejor:
        return mejor
    if dom:
        return slot0(dom)
    # fuera de un slot conocido: el dominio es el nombre del checkout (comportamiento de siempre)
    top = subprocess.run(["git", "-C", d, "rev-parse", "--show-toplevel"], capture_output=True, text=True).stdout.strip() or d
    return slot0(os.path.basename(top))


def env(s):
    m = {"FC_DOM": s["dom"], "FC_SLOT": str(s["k"]), "FC_PATH": s["path"], "FC_ROOT": s["path"] + "/back",
         "FC_CONTAINER": s["container"], "FC_MYSQL": s["mysql"], "FC_REDIS": s["redis"], "FC_TESTMYSQL": s["testmysql"]}
    return "export " + " ".join(f"{k}={shlex.quote(v)}" for k, v in m.items())


def sh(*a, check=True, inp=None, timeout=3600, cwd=None):
    r = subprocess.run(list(a), input=inp, capture_output=True, text=True, timeout=timeout, env=PATH_ENV, cwd=cwd)
    if check and r.returncode:
        raise RuntimeError(f"{' '.join(a)[:120]} -> {r.returncode}: {(r.stderr or r.stdout)[-400:]}")
    return r.stdout


def corre(nombre):
    return nombre in sh("docker", "ps", "--format", "{{.Names}}").split()


def mysql_propio(nombre, pw):
    if corre(nombre):
        return
    sh("docker", "rm", "-f", nombre, check=False)
    envf = HOME / "pipeline" / "state" / f"{nombre}.env"
    old = os.umask(0o077)
    envf.write_text(f"MYSQL_ROOT_PASSWORD={pw}\nMYSQL_ROOT_HOST=%\n")
    os.umask(old)
    sh("docker", "run", "-d", "--name", nombre, "--network", "fc-shared-net", "--restart", "unless-stopped",
       "-v", f"{nombre}-data:/var/lib/mysql", "--env-file", str(envf), "--cpus=1", "mysql:8.0", "--sort_buffer_size=4M",
       "--innodb-buffer-pool-size=128M", "--performance-schema=OFF", "--skip-log-bin")
    for _ in range(90):
        if subprocess.run(["docker", "exec", nombre, "sh", "-c", 'mysqladmin -h127.0.0.1 --protocol=tcp -uroot -p"$MYSQL_ROOT_PASSWORD" ping --silent'],
                          capture_output=True).returncode == 0:
            break
        time.sleep(2)
    time.sleep(3)


def copiar_bases(origen, destino, bases, sin_datos=False):
    for db in bases:
        sh("docker", "exec", "-i", destino, "sh", "-c", 'mysql -uroot -p"$MYSQL_ROOT_PASSWORD" 2>/dev/null',
           inp=f"DROP DATABASE IF EXISTS `{db}`; CREATE DATABASE `{db}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;")
        dump = subprocess.run(["docker", "exec", origen, "sh", "-c",
                               f'mysqldump -uroot -p"$MYSQL_ROOT_PASSWORD" --single-transaction --routines --triggers '
                               f'{"--no-data --skip-triggers " if sin_datos else ""}{db} 2>/dev/null'], capture_output=True).stdout
        subprocess.run(["docker", "exec", "-i", destino, "sh", "-c", f'mysql -uroot -p"$MYSQL_ROOT_PASSWORD" {db} 2>/dev/null'],
                       input=dump, capture_output=True)


def init(dom, k):
    k = int(k)
    rama = f"fischer-slot{k}"
    wt = FC / f"{dom}-worktrees" / rama
    if not wt.exists():
        print(sh("fcdev", "worktree", "new", dom, rama, "--base", "origin/main", "--no-copy-prod-config", "--no-launch",
                 cwd=str(FC / dom), timeout=900)[-300:])
    cont = f"fc-{dom}-{rama}"
    if not corre(cont):
        print(sh("fcdev", "up", dom, cwd=str(wt), timeout=1800)[-300:])
    sh("docker", "update", "--cpus=3", cont, check=False)   # techo de CPU (16-oct: el VPS colapsó con carga 167)
    # el worktree queda suelto (detached): las ramas de trabajo se crean al tomar una tarea
    sh("git", "-C", str(wt), "checkout", "-q", "--detach", "origin/main")
    # accounts no versiona composer.lock: se usa el del checkout principal (el que ya resolvió las dependencias)
    lock0 = FC / dom / "back" / "composer.lock"
    if lock0.exists() and not subprocess.run(["git", "-C", str(FC / dom), "ls-files", "--error-unmatch", "back/composer.lock"],
                                             capture_output=True).returncode == 0:
        subprocess.run(["docker", "exec", "-i", "-u", "0", cont, "sh", "-c", "cat > /var/www/composer.lock"],
                       input=lock0.read_bytes(), check=True)   # el archivo puede ser de root (lo escribe el contenedor)
    # 21-oct (slot 3 de accounts): el arranque del contenedor también corre composer install y, si falla, se reinicia; un
    # docker exec en ese momento muere con 137 y deja vendor a medias. Se espera a que lleve 30 s arriba sin reiniciarse.
    for _ in range(120):
        est = subprocess.run(["docker", "inspect", cont, "--format", "{{.State.Status}} {{.State.StartedAt}}"],
                             capture_output=True, text=True).stdout.split()
        if est and est[0] == "running":
            time.sleep(30)
            if subprocess.run(["docker", "inspect", cont, "--format", "{{.State.StartedAt}}"],
                              capture_output=True, text=True).stdout.strip() == est[1]:
                break
        time.sleep(10)
    print(sh("docker", "exec", cont, "composer", "install", "-q", "--no-interaction", timeout=1800)[-200:])
    pw = sh("docker", "exec", "fc-mysql", "printenv", "MYSQL_ROOT_PASSWORD").strip()
    tag = {"conversations": "conv", "accounts": "acc"}.get(dom, dom)
    redis = f"fc-redis-{tag}{k}"
    if not corre(redis):
        sh("docker", "rm", "-f", redis, check=False)
        sh("docker", "run", "-d", "--name", redis, "--network", "fc-shared-net", "--restart", "unless-stopped",
           "--cpus=1", "redis:7-alpine", "redis-server", "--save", "", "--appendonly", "no", "--maxmemory", "256mb")
    if dom == "accounts":
        testmysql = f"fc-mysql-acctest{k}"
        mysql_propio(testmysql, pw)
        copiar_bases("fc-mysql-acctest", testmysql, ["users_devices_payments_testing", "contacts_tags_messages", "groups"],
                     sin_datos=True)
        s = {"k": k, "path": str(wt), "container": cont, "mysql": "fc-mysql", "redis": redis, "testmysql": testmysql}
    else:
        testmysql = f"fc-mysql-{tag}{k}"
        mysql_propio(testmysql, pw)
        root = FC / dom / "back"
        bases = sorted({l.split('value="')[1].split('"')[0] for l in (root / "phpunit.xml").read_text().splitlines()
                        if '<env name="DB_DATABASE' in l and 'value="' in l} - {":memory:", ""})
        copiar_bases("fc-mysql", testmysql, bases)
        s = {"k": k, "path": str(wt), "container": cont, "mysql": testmysql, "redis": redis, "testmysql": testmysql}
    cfg = cargar()
    lst = [x for x in cfg.get(dom, []) if x.get("k") != k]
    if not any(x.get("k") == 0 for x in lst):
        lst.insert(0, {"k": 0})
    lst.append(s)
    cfg[dom] = sorted(lst, key=lambda x: x["k"])
    tmp = CFG.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, indent=1))
    tmp.replace(CFG)
    print(f"slot {dom}#{k} listo: {wt} · {cont} · test en {testmysql} · {redis}")


if __name__ == "__main__":
    a = sys.argv[1:]
    if not a or a[0] == "env":
        try:
            print(env(de_dir(a[1] if len(a) > 1 else os.getcwd(), a[2] if len(a) > 2 else None)))
        except EnMonorepo as ex:
            print(ex, file=sys.stderr)
            sys.exit(3)
    elif a[0] == "init":
        init(a[1], a[2])
    elif a[0] == "ls":
        for s in todos():
            print(s["dom"], s["k"], s["path"], s["container"], s["mysql"], s["redis"], s["testmysql"])
