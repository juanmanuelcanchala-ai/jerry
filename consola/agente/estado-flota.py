#!/usr/bin/env python3
"""Agente de estado de la consola de Jerry 2.0 (4-nov).

Corre cada minuto en cada VPS (timer de usuario `jerry-estado.timer`) y junta una foto de la máquina:
runner, carga, procesos de agentes, cuentas de Claude y Kiro (solo porcentajes y fechas, nunca tokens),
frenos activos, timers caídos y errores del runner en la última hora.

- En el principal (jerry-2) la escribe en ~/pipeline/state/flota/jerry-2.json.
- En un satélite la manda al principal por la llave restringida del kanban (`kanban-remoto <quien> estado`),
  que la guarda en ~/pipeline/state/flota/<quien>.json. El nombre lo pone la llave, no este script.

Solo lee. No toca la cola ni el runner.
"""
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

HOME = Path.home()
ST = HOME / "pipeline" / "state"
LOG = HOME / "pipeline" / "kiro-runner.log"
FRENOS = ("stop-all", "solo-pedidos", "no-push", "drenar", "freno-qa")
ERR = re.compile(r"error|traceback|ninguna cuenta|falló|fallo|exception", re.I)
SECRETO = re.compile(r"(token|secret|password|passwd|api[_-]?key|authorization)\S*\s*[:=]\s*\S+", re.I)


def leer_json(p, defecto=None):
    try:
        return json.loads(Path(p).read_text())
    except Exception:
        return defecto


def leer_texto(p, n=160):
    try:
        return Path(p).read_text(errors="replace").strip()[:n]
    except Exception:
        return ""


def sh(*a, timeout=15):
    try:
        return subprocess.run(a, capture_output=True, text=True, timeout=timeout, errors="replace").stdout
    except Exception:
        return ""


def quien_soy():
    rep = leer_json(ST / "reparto.json", {}) or {}
    principal = rep.get("principal", "jerry-2")
    if (ST / "principal-ip").exists():  # solo los satélites tienen la IP del principal
        nombre = (ST / "nombre-vps").read_text().strip() if (ST / "nombre-vps").exists() else ""
        return nombre or os.uname().nodename, False
    return principal, True


def maquina():
    l1, l5, l15 = (float(x) for x in Path("/proc/loadavg").read_text().split()[:3])
    mem = {}
    for linea in Path("/proc/meminfo").read_text().splitlines():
        k, v = linea.split(":", 1)
        mem[k] = int(v.split()[0]) // 1024
    du = shutil.disk_usage("/")
    up = float(Path("/proc/uptime").read_text().split()[0])
    return {
        "carga": [l1, l5, l15],
        "nproc": os.cpu_count(),
        "mem_mb": {"total": mem.get("MemTotal"), "disponible": mem.get("MemAvailable")},
        "disco_gb": {"total": round(du.total / 2**30, 1), "usado": round(du.used / 2**30, 1)},
        "uptime_h": round(up / 3600, 1),
    }


def procesos():
    runner, agentes = None, []
    for linea in sh("ps", "-eo", "pid=,etimes=,args=").splitlines():
        partes = linea.split(None, 2)
        if len(partes) < 3:
            continue
        pid, seg, args = partes
        if "kiro-runner.py" in args and "python" in args:
            runner = {"pid": int(pid), "seg": int(seg)}
        elif "kiro-cli chat" in args or re.search(r"(^|/)claude -p", args):
            tipo = "kiro" if "kiro-cli" in args else "claude"
            cwd = ""
            try:
                cwd = os.readlink(f"/proc/{pid}/cwd")
            except OSError:
                pass
            m = re.search(r"--model[ =](\S+)", args)
            agentes.append({"pid": int(pid), "seg": int(seg), "tipo": tipo, "modelo": m.group(1) if m else "",
                            "dir": cwd.replace(str(HOME), "~")})
    return runner, agentes


def usa_reserva():
    """Igual que usa_reserva() de kiro-runner: claude-tarea instalado y state/claude-reserva sin «off»."""
    if leer_texto(ST / "claude-reserva", 20).lower().startswith("off"):
        return False
    return (HOME / ".local" / "bin" / "claude-tarea").exists()


def en_pausa(p):
    """Como cuenta_en_pausa() de kiro-runner: el archivo claude-off-<alias> dice hasta cuándo (epoch) y no se borra al
    vencer. 23-nov: antes toda pausa contaba para siempre, y la de la reserva (15 min sin cupo) la habría apagado."""
    try:
        return time.time() < float(p.read_text().split()[0])
    except Exception:
        return False


def cuentas():
    lim = leer_json(ST / "limits.json", {}) or {}
    lista = leer_json(ST / "claude-cuentas.json", [])   # 23-nov (decisión 8): se retira; sin él, ninguna cuenta local
    activas = [c.get("alias") for c in lista if isinstance(c, dict)] if isinstance(lista, list) else []
    apagadas = sorted(p.name[len("claude-off-"):] for p in ST.glob("claude-off-*") if en_pausa(p))
    claude = []
    if usa_reserva():
        # 23-nov (decisión 8): todo Claude va por claude-reservas y el runner usa una sola cuenta, «reserva». Entra sin
        # porcentajes (no se miden aquí: los reparte la API) y, en pausa por falta de cupo, sale por claude_apagadas.
        # autoreparar.margen_claude la lee así; sin ella, con claude-cuentas.json retirado, nunca vería margen.
        claude.append({"alias": "reserva", "activa": True, "reserva": True})
    for alias, m in (lim.get("claude_cuentas") or {}).items():
        if alias not in activas:
            continue
        fh, sd = m.get("five_hour") or {}, m.get("seven_day") or {}
        claude.append({"alias": alias, "activa": alias == lim.get("claude_activa"),
                       "pct_5h": fh.get("pct"), "reset_5h": fh.get("reset"),
                       "pct_7d": sd.get("pct"), "reset_7d": sd.get("reset"),
                       "error": (m.get("error") or "")[:80]})
    for alias in activas:
        if alias not in {c["alias"] for c in claude}:
            claude.append({"alias": alias, "activa": alias == lim.get("claude_activa"), "sin_datos": True})
    kiro = []
    act = (lim.get("kiro_activa") or {}).get("alias")
    for alias, m in (lim.get("kiro_cuentas") or {}).items():
        kiro.append({"alias": alias, "activa": alias == act, "usados": m.get("used"), "total": m.get("total"),
                     "pct": m.get("pct"), "reset": m.get("reset"), "error": (m.get("error") or "")[:80]})
    return {"modo": lim.get("mode"), "claude": claude, "kiro": kiro, "claude_apagadas": apagadas}


def errores_runner():
    if not LOG.exists():
        return {"ultima_linea_ts": None, "errores_hora": 0, "errores": [], "cola_log": []}
    with open(LOG, "rb") as f:
        f.seek(max(0, LOG.stat().st_size - 600_000))
        lineas = f.read().decode("utf-8", "replace").splitlines()[1:]
    desde = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=1)).strftime("%Y-%m-%d %H:%M")
    ts, errores = None, []
    for ln in lineas:
        if re.match(r"20\d\d-\d\d-\d\d \d\d:\d\d", ln):
            ts = ln[:16]
        if ts and ts >= desde and ERR.search(ln) and "usd equiv" not in ln:
            errores.append(SECRETO.sub(r"\1=***", ln)[:220])
    return {
        "ultima_linea_ts": dt.datetime.fromtimestamp(LOG.stat().st_mtime, dt.timezone.utc).isoformat(),
        "errores_hora": len(errores),
        "errores": errores[-15:],
        "cola_log": [SECRETO.sub(r"\1=***", x)[:220] for x in lineas[-8:]],
    }


def timers_caidos():
    env = {**os.environ, "XDG_RUNTIME_DIR": f"/run/user/{os.getuid()}"}
    try:
        out = subprocess.run(["systemctl", "--user", "--failed", "--no-legend", "--plain"], capture_output=True,
                             text=True, timeout=10, env=env).stdout
    except Exception:
        return []
    return [ln.split()[0] for ln in out.splitlines() if ln.strip()][:20]


def foto():
    nombre, es_principal = quien_soy()
    runner, agentes = procesos()
    return {
        "vps": nombre,
        "principal": es_principal,
        "host": os.uname().nodename,
        "ts": int(time.time()),
        "maquina": maquina(),
        "runner": runner,
        "agentes": agentes,
        "frenos": [{"nombre": f, "nota": leer_texto(ST / f)} for f in FRENOS if (ST / f).is_file()],
        "modo_forzado": leer_texto(ST / "force-mode"),
        "turbo": (ST / "cpu-turbo").is_file(),
        "cpu_creditos": {k: v for k, v in (leer_json(ST / "cpu-creditos.json", {}) or {}).items()
                         if k in ("saldo", "max", "pct", "uso", "base_vcpu", "steal_pct", "ts")},
        "cuentas": cuentas(),
        "runner_log": errores_runner(),
        "timers_caidos": timers_caidos(),
    }


def main():
    datos = foto()
    cuerpo = json.dumps(datos, ensure_ascii=False)
    if "--imprimir" in sys.argv:
        print(json.dumps(datos, ensure_ascii=False, indent=1))
        return
    if datos["principal"]:
        d = ST / "flota"
        d.mkdir(exist_ok=True)
        tmp = d / f".{datos['vps']}.json.tmp"
        tmp.write_text(cuerpo)
        tmp.replace(d / f"{datos['vps']}.json")
        return
    ip = (ST / "principal-ip").read_text().strip()
    llave = HOME / ".ssh" / "kanban_principal"
    r = subprocess.run(
        ["ssh", "-q", "-i", str(llave), "-o", "BatchMode=yes", "-o", "LogLevel=ERROR", "-o", "ConnectTimeout=30",
         "-o", "ControlMaster=auto", "-o", f"ControlPath={HOME}/.ssh/cm-kanban-%C", "-o", "ControlPersist=600",
         "-o", "StrictHostKeyChecking=accept-new", f"hermes@{ip}", "estado"],
        input=cuerpo, capture_output=True, text=True, timeout=60)
    if r.returncode:
        sys.exit(f"no pude mandar el estado al principal: {(r.stderr or r.stdout).strip()[:200]}")


if __name__ == "__main__":
    main()
