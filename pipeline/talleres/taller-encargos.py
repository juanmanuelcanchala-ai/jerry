#!/usr/bin/env python3
"""Taller de encargos en un VPS satélite (30-nov, Juan: «tenemos 5 servidores kvm8 distribuye todo para que los 5 estén
cargados trabajando… quiero todos los servidores con agentes trabajando»).

hermes ofrece los encargos de código (encargo.py + talleres.py); este script, con la llave restringida de siempre
(kanban_principal → kanban-remoto <taller>), los toma, los corre y los devuelve. Igual que novedades-satelite.py.
  tomar          (timer taller-encargos, cada minuto) pide encargos a hermes («encargo tomar») mientras haya lugar
                 (el tope lo pone hermes en state/talleres.json; acá también se mira la carga y la memoria) y lanza cada
                 uno en su unidad taller-<id>. Devuelve los que quedaron cortados y borra carpetas viejas.
  correr <id>    (dentro de la unidad) git fetch del monorepo y el agente con claude-tarea (Claude, o Kiro si hermes lo
                 pidió y hay cupo), con JERRY_ENCARGO, JERRY_COMPOSE_PROYECTO y el cronómetro. Late cada LATIDO_S
                 («encargo latido»: manda AVANCE.md, trae AGREGADO.md; si hermes dice que no siga, corta). Al terminar
                 baja lo que levantó en Docker y devuelve ENTREGA.json, AVANCE.md y la evidencia («encargo entregar»).
  estado         lo que hay en ~/encargos de este taller.
  prueba <id>    (a mano) toma de hermes la oferta <id> hecha «para» este taller y la corre EN SECO: sin agente, solo
                 trae el monorepo, late una vez y devuelve un ENTREGA.json de prueba. Para probar un taller nuevo.
30-nov (2.ª tanda): también encargos SIN app (análisis, soporte, estimaciones) con sus adjuntos (adjuntos/), y el modo
LIVIANO (~/pipeline/state/taller-liviano; Jerry 1.0, usuario taller): sin Docker ni token de GitHub, el monorepo llega
de hermes («encargo monorepo <sha>», bundle incremental) antes de cada encargo, el agente usa ~/.claude (niega git push) y
hermes solo le da encargos de lectura. ~/pipeline/state/taller-nombre fija el nombre si el hostname no es el de la llave.
DEVOLVER.md (el agente necesita algo que solo está en hermes) → se devuelve y hermes lo sigue desde AVANCE.md.
Frenos: ~/pipeline/state/taller-off o stop-all (acá o en hermes): no toma nada nuevo. En hermes: talleres-off o el
taller fuera de state/talleres.json.
Log: ~/pipeline/logs/taller-encargos.log (y el de cada encargo, taller.log en su carpeta).
"""
import base64
import fcntl
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

HOME = Path.home()
BASE = HOME / "encargos"
STATE = HOME / "pipeline" / "state"
LOG_F = HOME / "pipeline" / "logs" / "taller-encargos.log"
REPO = HOME / "repos" / "Funnelchat"
CLAUDE_TAREA = HOME / ".local" / "bin" / "claude-tarea"
RESERVAS_ENV = HOME / ".config" / "claude-reservas" / "env"
CONFIG_RESERVA = HOME / ".claude-reserva"
CRONO_SH = HOME / "pipeline" / "cronometro.sh"
CONOCIMIENTO = HOME / "pipeline" / "conocimiento"
NOTA_LIVIANA = """=== ESTE TALLER ES LIVIANO (Jerry 1.0) ===
Lo de arriba sobre gh, Docker, fcdev, las bases de prueba y ~/.hermes/secretos NO vale acá: este taller no tiene Docker,
ni gh ni token de GitHub (no puedes empujar, abrir PRs ni issues, ni ver PRs, issues, Actions o despliegues), ni otros
repos, ffmpeg o navegador. Sí tienes el monorepo en ~/repos/Funnelchat, al día con hermes (léelo; no lo cambies) y
`python3 ~/pipeline/bd-ro.py …`. Este encargo es de LECTURA: contesta con lo que hay. Si para contestar bien necesitas algo
de lo que falta, DEVOLVER.md como dice arriba (hermes lo sigue)."""
MAX_LOCAL = 6            # tope propio, por si hermes pide más de lo que aguanta esta máquina
CARGA_MAX = 1.25         # no toma con la carga de 1 min por encima de nproc × esto
MEM_MIN_GB = 4           # …ni con menos memoria disponible
PLAZO_S = 4 * 3600 + 1800   # todo el encargo; hermes lo da por perdido a las 5 h de tomarlo
INTENTOS = 3
LATIDO_S = 120
RESERVA_ESPERA_S = 600
LIMPIAR_D = 10
ID_RE = re.compile(r"[0-9]{4}-[0-9]{6}-[a-z0-9-]{0,40}")
SIN_CUPO_RE = re.compile(r"\[reserva\] sin cupo|no hay ninguna cuenta con margen|ninguna cuenta tiene|"
                         r"no queda ninguna cuenta con cupo|ninguna cuenta funcionó|falta CLAUDE_RESERVAS_URL", re.I)
KIRO_IDS = {"opus": "claude-opus-5.5", "sonnet": "claude-sonnet-5.5", "haiku": "claude-haiku-5.5"}
# lo que NO vuelve (hermes ya lo tiene o es de este taller); hermes vuelve a filtrar por su cuenta
NO_VUELVE = {"estado.json", "encargo.log", "ENCARGO.md", "AGREGADO.md", "AGENTS.md", "PROMPT-taller.md",
             "PROMPT-kiro.md", "conversacion.txt", "taller-estado.json"}
VUELVE_MAX, VUELVE_TOTAL, VUELVE_N = 20 * 1024 * 1024, 100 * 1024 * 1024, 60
NOMBRE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._ -]{0,99}")
ENV = {**os.environ, "HOME": str(HOME), "PATH": f"{HOME}/.local/bin:/usr/local/bin:/usr/bin:/bin",
       "XDG_RUNTIME_DIR": os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"}
_agente = {"p": None, "cortado": False}


def log(m, d=None):
    linea = time.strftime("%Y-%m-%d %H:%M:%S ", time.gmtime()) + m
    for f in [LOG_F] + ([d / "taller.log"] if d else []):
        try:
            f.parent.mkdir(parents=True, exist_ok=True)
            with f.open("a") as fh:
                fh.write(linea + "\n")
        except Exception:
            pass
    print(linea, flush=True)


def leer(d):
    try:
        return json.loads((d / "taller-estado.json").read_text())
    except Exception:
        return {}


def guardar(d, st):
    tmp = d / ".taller-estado.json.tmp"
    tmp.write_text(json.dumps(st, ensure_ascii=False))
    os.replace(tmp, d / "taller-estado.json")


def nombre_taller():
    """jerry-3 / jerry-4: el hostname, que es el nombre que le pone la llave en hermes; si no, state/taller-nombre."""
    try:
        n = (STATE / "taller-nombre").read_text().strip()
        if re.fullmatch(r"jerry-[0-9]{1,2}", n):
            return n
    except OSError:
        pass
    return os.uname().nodename


def liviano():
    return (STATE / "taller-liviano").exists()


def principal(cmd, entrada=b"", timeout=300):
    ip = (STATE / "principal-ip").read_text().strip()
    args = ["ssh", "-q", "-i", str(HOME / ".ssh" / "kanban_principal"), "-o", "BatchMode=yes", "-o", "LogLevel=ERROR",
            "-o", "ConnectTimeout=40", "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=4",
            "-o", "StrictHostKeyChecking=accept-new", f"hermes@{ip}", cmd]
    return subprocess.run(args, input=entrada, capture_output=True, timeout=timeout)


def frenado():
    if (STATE / "taller-off").exists() or (STATE / "stop-all").exists():
        return "freno local"
    try:
        r = principal("freno", timeout=90)
    except Exception as x:
        return f"sin conexión con hermes ({str(x)[:80]})"
    if r.returncode:
        return f"sin conexión con hermes (rc={r.returncode})"
    return "stop-all en hermes" if "stop-all" in r.stdout.decode().split() else None


def unidad(eid):
    return "taller-" + eid


def activas():
    r = subprocess.run(["systemctl", "--user", "list-units", "--type=service", "--all", "--no-legend", "--plain",
                        "taller-*"], capture_output=True, text=True, env=ENV, timeout=60)
    out = set()
    for linea in r.stdout.splitlines():
        p = linea.split()
        if len(p) >= 3 and p[0].endswith(".service") and p[2] in ("active", "activating", "reloading") \
                and p[0] != "taller-encargos.service":
            out.add(p[0][: -len(".service")])
    return out


def hay_aire():
    """(True, "") si la máquina aguanta otro encargo: carga y memoria disponible."""
    try:
        carga = os.getloadavg()[0]
        n = os.cpu_count() or 1
        if carga > n * CARGA_MAX:
            return False, f"carga {carga:.1f}"
        disp = next(int(x.split()[1]) for x in open("/proc/meminfo") if x.startswith("MemAvailable:")) / 1048576
        if disp < MEM_MIN_GB:
            return False, f"{disp:.1f} GB de memoria disponible"
    except Exception:
        pass
    return True, ""


# ---------------------------------------------------------------- devolver

def archivos_que_vuelven(d):
    out, total = {}, 0
    cand = []
    for f in sorted(d.iterdir()) if d.is_dir() else []:
        if f.is_symlink():
            continue
        if f.is_file() and (NOMBRE_RE.fullmatch(f.name) or f.name == ".trazas.tsv") and f.name not in NO_VUELVE:
            cand.append((f.name, f))
        elif f.is_dir() and NOMBRE_RE.fullmatch(f.name) and len(f.name) <= 40 and not f.name.startswith("."):
            for g in sorted(f.iterdir())[:40]:
                if g.is_file() and not g.is_symlink() and NOMBRE_RE.fullmatch(g.name):
                    cand.append((f"{f.name}/{g.name}", g))
    prio = {"ENTREGA.json": 0, "AVANCE.md": 1}   # lo esencial primero, por si se pasa del tope
    for nombre, f in sorted(cand, key=lambda x: (prio.get(x[0], 2), x[0]))[:VUELVE_N]:
        n = f.stat().st_size
        if n > VUELVE_MAX or total + n > VUELVE_TOTAL:
            continue
        total += n
        out[nombre] = base64.b64encode(f.read_bytes()).decode()
    return out


def entregar(d, estado, motivo="", intentos=()):
    """Le devuelve el resultado a hermes («encargo entregar»). True si lo recibió (o si ya no lo espera)."""
    datos = {"estado": estado, "motivo": motivo[:300], "intentos": list(intentos)[-12:], "archivos": archivos_que_vuelven(d)}
    cuerpo = json.dumps(datos).encode()
    for n in range(4):
        try:
            r = principal(f"encargo entregar {d.name}", entrada=cuerpo, timeout=600)
            if r.returncode == 0:
                log(f"{d.name}: entregado a hermes ({estado}): {r.stdout.decode().strip()[:200]}", d)
                return True
            err = (r.stderr or r.stdout).decode().strip()[:200]
            if "ya no lo espera" in err:
                log(f"{d.name}: hermes ya no lo espera ({err})", d)
                return True
            log(f"{d.name}: no pude entregar (rc={r.returncode}): {err}", d)
        except Exception as x:
            log(f"{d.name}: no pude entregar: {str(x)[:200]}", d)
        time.sleep(30 * (n + 1))
    return False


# ---------------------------------------------------------------- correr

def _latir(d, eid, fin):
    """Hilo: cada LATIDO_S le avisa a hermes que sigue (con AVANCE.md) y trae AGREGADO.md. Si hermes dice que no siga
    (lo cortaron o lo corre él), mata al agente."""
    while not fin.wait(LATIDO_S):
        try:
            av = d / "AVANCE.md"
            cuerpo = av.read_bytes()[:300_000] if av.is_file() and not av.is_symlink() else b""
            r = principal(f"encargo latido {eid}", entrada=cuerpo, timeout=120)
            if r.returncode:
                continue
            j = json.loads(r.stdout.decode() or "{}")
        except Exception:
            continue
        if j.get("agregado"):
            try:
                b = base64.b64decode(j["agregado"])
                ag = d / "AGREGADO.md"
                if not ag.is_file() or ag.read_bytes() != b:
                    ag.write_bytes(b)
                    log(f"{eid}: llegó AGREGADO.md de hermes", d)
            except Exception:
                pass
        if j.get("seguir") is False:
            log(f"{eid}: hermes dice que no siga (lo cortaron o lo corre él): corto el agente", d)
            _agente["cortado"] = True
            p = _agente["p"]
            if p and p.poll() is None:
                for sig in (signal.SIGTERM, signal.SIGKILL):
                    try:
                        os.killpg(p.pid, sig)
                    except ProcessLookupError:
                        break
                    time.sleep(20)
            return


def correr_agente(cmd, prompt, d, env, timeout):
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=d, env=env,
                         text=True, start_new_session=True)
    _agente["p"] = p
    try:
        out, err = p.communicate(prompt, timeout=timeout)
    except subprocess.TimeoutExpired:
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(p.pid, sig)
            except ProcessLookupError:
                break
            try:
                p.communicate(timeout=20)
                break
            except subprocess.TimeoutExpired:
                pass
        return False, f"timeout de {int(timeout) // 60} min", {"_rc": None}
    finally:
        _agente["p"] = None
    try:
        j = json.loads(out.strip().splitlines()[-1]) if out.strip() else {}
    except Exception:
        j = {}
    if not isinstance(j, dict):
        j = {}
    ok = p.returncode == 0 and not j.get("is_error")
    return ok, (j.get("result") or err or out or "")[-400:], {**j, "_rc": p.returncode}


def limpiar_docker(d, proyecto):
    """Lo que el agente levantó con `docker compose -p "$JERRY_COMPOSE_PROYECTO"` (o con ese prefijo); nada más."""
    if not proyecto or not re.fullmatch(r"[a-z0-9]{6,40}", proyecto) or liviano():
        return
    def dk(args, t=300):
        return subprocess.run(["docker", *args], capture_output=True, text=True, timeout=t, env=ENV, cwd="/")
    try:
        dk(["compose", "-p", proyecto, "down", "-v", "--remove-orphans"], 600)
        r = dk(["ps", "-a", "--format", '{{.Names}}\t{{.Label "com.docker.compose.project"}}'], 60)
        quedan = [n.split("\t")[0] for n in r.stdout.splitlines()
                  if n.split("\t")[0] and (n.split("\t")[-1] == proyecto or n.split("\t")[0].startswith((proyecto + "-", proyecto + "_")))]
        if quedan:
            dk(["rm", "-fv", *quedan])
        r = dk(["volume", "ls", "-q", "--filter", f"label=com.docker.compose.project={proyecto}"], 60)
        vols = [v for v in r.stdout.split() if v.startswith(proyecto + "_")]
        if vols:
            dk(["volume", "rm", "-f", *vols])
    except Exception as x:
        log(f"docker: no pude limpiar {proyecto}: {str(x)[:160]}", d)


def traer_monorepo(d):
    """Taller liviano: el monorepo llega de hermes («encargo monorepo <sha de origin/main que tengo>»: bundle incremental,
    completo si hermes no conoce la base, nada si ya está al día) y el checkout de main se pone en origin/main."""
    def git(*args, t=600):
        return subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, text=True, timeout=t, env=ENV)
    try:
        with open(REPO / ".git" / "taller-fetch.lock", "a") as lk:
            fcntl.flock(lk, fcntl.LOCK_EX)
            base = git("rev-parse", "--verify", "-q", "refs/remotes/origin/main").stdout.strip()
            r = principal("encargo monorepo" + (f" {base}" if re.fullmatch(r"[0-9a-f]{40}", base) else ""), timeout=1800)
            if r.returncode:
                log(f"monorepo: hermes no lo mandó (rc={r.returncode}): {r.stderr.decode(errors='replace')[-200:]}", d)
                return False
            if r.stdout:
                b = REPO / ".git" / "taller-monorepo.bundle"
                b.write_bytes(r.stdout)
                f = git("fetch", "-q", str(b), "+refs/remotes/origin/main:refs/remotes/origin/main", t=1200)
                b.unlink(missing_ok=True)
                if f.returncode:
                    log(f"monorepo: el bundle no entró: {(f.stderr or '')[-200:]}", d)
                    return False
            if not git("status", "--porcelain", "--untracked-files=no").stdout.strip():
                git("checkout", "-q", "-B", "main", "refs/remotes/origin/main")
            head = git("rev-parse", "--short", "refs/remotes/origin/main").stdout.strip()
            log(f"monorepo al día con hermes ({head}{', bundle de ' + str(len(r.stdout) // 1024) + ' KB' if r.stdout else ''})", d)
            return True
    except Exception as x:
        log(f"monorepo: no pude traerlo de hermes: {str(x)[:160]}", d)
        return False


def git_fetch(d):
    if liviano():
        traer_monorepo(d)
        return
    try:
        with open(REPO / ".git" / "taller-fetch.lock", "a") as lk:
            fcntl.flock(lk, fcntl.LOCK_EX)
            r = subprocess.run(["git", "-C", str(REPO), "fetch", "-q", "--prune", "origin"], capture_output=True,
                               text=True, timeout=900, env=ENV)
            if r.returncode:
                log(f"git fetch falló: {(r.stderr or '')[-200:]}", d)
    except Exception as x:
        log(f"git fetch falló: {str(x)[:160]}", d)


def correr(eid):
    if not ID_RE.fullmatch(eid):
        sys.exit("id inválido")
    d = BASE / eid
    st = leer(d)
    fin_t = float(st.get("tomado_at") or time.time()) + PLAZO_S
    st.update(estado="corriendo", arranco_at=int(time.time()))
    guardar(d, st)
    taller = nombre_taller()
    if (d / "DEVOLVER.md").is_file():   # de una vuelta anterior (otro taller): no cuenta para esta
        os.replace(d / "DEVOLVER.md", d / "DEVOLVER-antes.md")
    git_fetch(d)
    def poner(txt):
        return txt.replace("<<TALLER>>", taller).replace("<<CARPETA>>", str(d)) \
            .replace("<<TALLER_NOTA>>", NOTA_LIVIANA if liviano() else "")
    base = poner((d / "PROMPT-taller.md").read_text())
    kiro_txt = poner((d / "PROMPT-kiro.md").read_text()) if (d / "PROMPT-kiro.md").is_file() else ""
    if kiro_txt:
        (d / "PROMPT-kiro.md").write_text(kiro_txt)
    proyecto = str(st.get("proyecto") or "")
    modo = st.get("modo") or {}
    kiro = modo.get("kiro") if isinstance(modo.get("kiro"), list) and kiro_txt else None
    config_dir = HOME / ".claude" if liviano() else CONFIG_RESERVA   # liviano: ~/.claude niega git push
    env = {**ENV, "CLAUDE_CONFIG_DIR": str(config_dir), "JERRY_ENCARGO": eid, "JERRY_TALLER": taller}
    if re.fullmatch(r"[a-z0-9]{6,40}", proyecto):
        env["JERRY_COMPOSE_PROYECTO"] = proyecto
    if CRONO_SH.is_file():
        env.update(BASH_ENV=str(CRONO_SH), JERRY_CRONO=str(d / ".trazas.tsv"))
    fin = threading.Event()
    hilo = threading.Thread(target=_latir, args=(d, eid, fin), daemon=True)
    hilo.start()
    prompt, motivo, hecho, intentos, n = base, "", False, [], 0
    while n < INTENTOS and not _agente["cortado"]:
        if st.get("seco"):   # prueba en seco: sin agente
            ok, ultimo, j = _agente_seco(d, eid)
            intentos.append({"cuenta": "seco", "seg": 0, "ok": ok, "rc": 0, "usd": 0, "fin": ultimo[-200:],
                             "ini": round(time.time())})
            hecho = ok and (d / "ENTREGA.json").exists()
            motivo = "" if hecho else f"la prueba en seco falló: {ultimo[-160:]}"
            break
        if fin_t - time.time() < 900:
            motivo = motivo or "sin tiempo dentro del plazo del taller"
            break
        if not (CLAUDE_TAREA.exists() and RESERVAS_ENV.exists()):
            motivo = f"sin cuentas: {taller} no tiene claude-tarea configurado"
            break
        config_dir.mkdir(mode=0o700, exist_ok=True)
        if kiro:
            cmd = [str(CLAUDE_TAREA), "--proveedor", "kiro", "--modelo", KIRO_IDS.get(kiro[0], kiro[0]), "--kiro-unlock",
                   "all", "--tipo", "jerry-encargo", "-p",
                   "Tu encargo completo (reglas, contexto y lo que se pide) está en el archivo PROMPT-kiro.md de esta "
                   "carpeta. Léelo entero primero y cúmplelo; escribe AVANCE.md mientras trabajas y ENTREGA.json al final, "
                   "como dice ahí."]
            entrada, cuenta = None, f"kiro-{kiro[0]}"
            env["CLAUDE_RESERVAS_KIRO_TIMEOUT_MIN"] = str(4 * 60)
        else:
            cmd = [str(CLAUDE_TAREA), f"Jerry: encargo {eid[:11]}", "--tipo", "jerry-encargo", "--estimado", "5",
                   "--estimado-semanal", "1", "--no-esperar", "--",
                   "-p", "--model", "opus", "--effort", "high", "--output-format", "json",
                   "--permission-mode", "bypassPermissions", "--strict-mcp-config"]
            entrada, cuenta = prompt, "reserva"
        t0 = time.time()
        ok, ultimo, j = correr_agente(cmd, entrada, d, env, max(600, fin_t - time.time()))
        intentos.append({"cuenta": cuenta, "seg": round(time.time() - t0), "ok": ok, "rc": j.get("_rc"),
                         "usd": j.get("total_cost_usd"), "fin": str(ultimo)[-200:], "ini": round(t0)})
        st["intentos"] = intentos
        guardar(d, st)
        log(f"{eid}: intento {n + 1} ({cuenta}): {'ok' if ok else 'falló'} rc={j.get('_rc')} ({str(ultimo)[-160:]!r})", d)
        if _agente["cortado"]:
            break
        if ok and (d / "ENTREGA.json").exists():
            hecho = True
            break
        if (d / "DEVOLVER.md").is_file():   # necesita algo que solo está en hermes: que siga allá
            motivo = "devuelto por el agente: " + " ".join((d / "DEVOLVER.md").read_text(errors="replace").split())[:250]
            break
        if not ok and (j.get("_rc") in (75, 76, 77, 78) or SIN_CUPO_RE.search(str(ultimo) or "")):
            if kiro:   # Kiro sin cupo: el resto va a Claude
                log(f"{eid}: Kiro sin cupo: sigo con Claude", d)
                kiro = None
                continue
            motivo = f"sin cuentas con cupo en la reserva ({str(ultimo)[-120:]})"
            if fin_t - time.time() < RESERVA_ESPERA_S + 1800:
                break
            time.sleep(RESERVA_ESPERA_S)   # sin margen ahora: no cuenta como intento
            continue
        n += 1
        if ok:   # terminó sin ENTREGA.json: una vuelta más para que la escriba
            prompt = base + ("\n\nTerminaste tu sesión anterior sin escribir ENTREGA.json. Revisa AVANCE.md, termina lo "
                             "que falte y escribe ENTREGA.json.")
            if kiro and kiro_txt:
                (d / "PROMPT-kiro.md").write_text(kiro_txt + "\n\nTerminaste tu sesión anterior sin escribir ENTREGA.json. "
                                                  "Revisa AVANCE.md, termina lo que falte y escribe ENTREGA.json.")
            motivo = "terminó sin ENTREGA.json"
            continue
        motivo = f"el agente falló: {str(ultimo)[-160:]}"
    fin.set()
    limpiar_docker(d, proyecto)
    if _agente["cortado"]:
        st.update(estado="cortado", fin_at=int(time.time()))
        guardar(d, st)
        log(f"{eid}: cortado (hermes no lo espera)", d)
        return
    estado = "terminado" if hecho else ("devuelto" if motivo.startswith(("sin cuentas", "sin tiempo", "devuelto por"))
                                        else "error")
    st.update(estado="entregando", fin_claude_at=int(time.time()), motivo=motivo)
    guardar(d, st)
    if entregar(d, estado, motivo, intentos):
        st.update(estado="entregado", resultado=estado, entregado_at=int(time.time()))
    else:
        st.update(estado="sin_entregar", resultado=estado)
    guardar(d, st)


def _agente_seco(d, eid):
    """La prueba en seco: lo que haría el agente sin agente. Mira el monorepo, late una vez y escribe ENTREGA.json."""
    try:
        head = subprocess.run(["git", "-C", str(REPO), "rev-parse", "refs/remotes/origin/main"], capture_output=True,
                              text=True, timeout=60, env=ENV).stdout.strip()
        (d / "AVANCE.md").write_text(f"# Avance (prueba en seco)\n- monorepo origin/main {head}\n")
        r = principal(f"encargo latido {eid}", entrada=(d / "AVANCE.md").read_bytes(), timeout=120)
        lat = json.loads(r.stdout.decode() or "{}") if r.returncode == 0 else {"rc": r.returncode}
        recibidos = sorted(str(p.relative_to(d)) for p in d.rglob("*") if p.is_file())
        (d / "ENTREGA.json").write_text(json.dumps({
            "texto": f"Prueba en seco del taller {nombre_taller()}: monorepo {head[:10]}, latido {lat.get('seguir')}, "
                     f"{len(recibidos)} archivos.", "monorepo": head, "latido": lat.get("seguir"),
            "recibidos": recibidos, "liviano": liviano()}, ensure_ascii=False))
        return bool(re.fullmatch(r"[0-9a-f]{40}", head)) and lat.get("seguir") is True, "seco ok", {"_rc": 0}
    except Exception as x:
        return False, f"seco: {str(x)[:200]}", {"_rc": 1}


# ---------------------------------------------------------------- tomar

def _escribir_conocimiento(datos):
    if not isinstance(datos, dict) or not datos:
        return
    CONOCIMIENTO.mkdir(parents=True, exist_ok=True)
    for nombre, b64 in datos.items():
        if isinstance(nombre, str) and NOMBRE_RE.fullmatch(nombre) and nombre.endswith(".md") and isinstance(b64, str):
            try:
                b = base64.b64decode(b64)
                p = CONOCIMIENTO / nombre
                if not p.is_file() or p.read_bytes() != b:
                    p.write_bytes(b)
            except Exception:
                pass


def _escribir_archivos(d, archivos):
    """Los archivos del encargo: sueltos o en una subcarpeta de un nivel (adjuntos/), con nombres simples."""
    for nombre, b64 in archivos.items():
        if not isinstance(nombre, str) or not isinstance(b64, str):
            continue
        partes = nombre.split("/")
        if len(partes) > 2 or not all(NOMBRE_RE.fullmatch(x) and x not in (".", "..") for x in partes) \
                or (len(partes) == 2 and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,39}", partes[0])):
            continue
        try:
            p = d.joinpath(*partes)
            p.parent.mkdir(exist_ok=True)
            p.write_bytes(base64.b64decode(b64))
        except Exception:
            pass


def tomar(solo=None):
    BASE.mkdir(parents=True, exist_ok=True)
    corriendo = activas()
    ahora = time.time()
    for d in sorted(p for p in BASE.iterdir() if p.is_dir() and ID_RE.fullmatch(p.name)):
        st = leer(d)
        if not st.get("taller"):
            continue   # carpetas de antes (copia de hermes del 28-oct): no son de este taller
        if st.get("estado") in ("corriendo", "en_cola", "entregando") and unidad(d.name) not in corriendo \
                and ahora - float(st.get("tomado_at") or ahora) > 300:
            log(f"{d.name}: su unidad no está; lo devuelvo a hermes", d)
            ok = entregar(d, "devuelto", "se cortó en el taller", st.get("intentos") or [])
            st.update(estado="entregado" if ok else "sin_entregar", resultado="devuelto")
            guardar(d, st)
        elif st.get("estado") == "sin_entregar":
            if entregar(d, st.get("resultado") or "devuelto", st.get("motivo") or "", st.get("intentos") or []):
                st.update(estado="entregado")
                guardar(d, st)
        elif ahora - d.stat().st_mtime > LIMPIAR_D * 86400 and st.get("estado") in ("entregado", "cortado"):
            shutil.rmtree(d, ignore_errors=True)
    hueco = 1 if solo else MAX_LOCAL - len(activas())
    if hueco <= 0:
        return
    motivo = frenado()
    if motivo:
        log(f"no tomo encargos: {motivo}")
        return
    for _ in range(hueco):
        aire, porque = hay_aire()
        if not aire:
            log(f"no tomo más encargos: {porque}")
            return
        try:
            r = principal("encargo tomar" + (f" {solo}" if solo else ""), timeout=600)
        except Exception as x:
            log(f"no pude pedir encargos: {str(x)[:150]}")
            return
        if r.returncode:
            log(f"no pude pedir encargos (rc={r.returncode}): {(r.stderr or r.stdout).decode().strip()[:150]}")
            return
        try:
            j = json.loads(r.stdout.decode() or "{}")
        except ValueError:
            log("hermes mandó algo ilegible al tomar")
            return
        eid = j.get("id")
        if not eid:
            if solo:
                log(f"{solo}: hermes no tiene esa oferta para este taller")
            return
        if not isinstance(eid, str) or not ID_RE.fullmatch(eid) or not isinstance(j.get("archivos"), dict):
            log(f"hermes mandó un encargo raro: {str(eid)[:60]}")
            return
        d = BASE / eid
        if d.exists():   # una carpeta vieja con el mismo nombre: se aparta
            d.rename(d.with_name(f"{eid}.viejo-{int(time.time())}"))
        d.mkdir(parents=True)
        _escribir_archivos(d, j["archivos"])
        _escribir_conocimiento(j.get("conocimiento"))
        guardar(d, {"id": eid, "titulo": j.get("titulo"), "app": j.get("app"), "modo": j.get("modo") or {},
                    "proyecto": j.get("proyecto"), "estado": "en_cola", "tomado_at": int(time.time()),
                    "taller": nombre_taller(), "lectura": bool(j.get("lectura")), **({"seco": True} if solo else {})})
        if not (d / "PROMPT-taller.md").is_file():
            log(f"{eid}: llegó sin PROMPT-taller.md; lo devuelvo", d)
            entregar(d, "devuelto", "llegó sin PROMPT-taller.md")
            guardar(d, {**leer(d), "estado": "entregado", "resultado": "devuelto"})
            continue
        u = subprocess.run(["systemd-run", "--user", "--collect", f"--unit={unidad(eid)}",
                            f"--property=RuntimeMaxSec={PLAZO_S + 900}", "--property=MemoryHigh=8G",
                            "--property=MemoryMax=10G", "--description=Encargo de Jerry (taller)", "/usr/bin/python3",
                            str(Path(__file__).resolve()), "correr", eid], capture_output=True, text=True, env=ENV,
                           timeout=60)
        if u.returncode:
            log(f"{eid}: no pude lanzar la unidad: {(u.stderr or u.stdout)[:200]}", d)
            entregar(d, "devuelto", "no se pudo lanzar en el taller")
            guardar(d, {**leer(d), "estado": "entregado", "resultado": "devuelto"})
            return
        log(f"{eid}: tomado y lanzado ({str(j.get('titulo'))[:80]})", d)


def estado():
    corriendo = activas()
    for d in sorted(p for p in BASE.iterdir() if p.is_dir()) if BASE.is_dir() else []:
        st = leer(d)
        if st.get("taller"):
            print(d.name, "|", st.get("estado"), "|", st.get("resultado") or "", "|",
                  "corre" if unidad(d.name) in corriendo else "", "|", str(st.get("titulo"))[:70])


def main(argv):
    if argv[:1] == ["tomar"]:
        tomar()
    elif len(argv) == 2 and argv[0] == "prueba" and ID_RE.fullmatch(argv[1]):
        tomar(solo=argv[1])
    elif len(argv) == 2 and argv[0] == "correr":
        correr(argv[1])
    elif argv[:1] == ["estado"]:
        estado()
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
