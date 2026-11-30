#!/usr/bin/env python3
"""Créditos de CPU de Hostinger (16-oct: el VPS quedó limitado al 30% tras uso alto sostenido).
KVM 8: base 60% = 4,8 vCPU. Por debajo se ganan créditos, por encima se gastan (core-segundos, máximo 34.560 ≈ 3 h al 100%).
Sin créditos, Hostinger baja la CPU al 30% hasta que el saldo vuelve al 20%. Lo corre el guardián cada 2 min:
mide el uso real (/proc/stat), estima el saldo y prende state/cpu-ahorro cuando hay que frenar (saldo < 25% o steal > 15%):
con cpu-ahorro el runner no arranca tareas nuevas y las suites esperan. Estado: state/cpu-creditos.json"""
import json, os, time
from pathlib import Path
ST = Path.home() / "pipeline" / "state"
F, AHORRO = ST / "cpu-creditos.json", ST / "cpu-ahorro"
N = os.cpu_count() or 8
BASE = 0.6 * N
MAXC = 10800 * (N - BASE)
v = [int(x) for x in Path("/proc/stat").read_text().splitlines()[0].split()[1:]]
user, nice, system, idle, iowait, irq, softirq, steal = (v + [0] * 8)[:8]
ocupado, total = user + nice + system + irq + softirq, sum(v[:8])
ahora = time.time()
try:
    s = json.loads(F.read_text())
except Exception:
    s = {"saldo": 0.0}   # sin dato: se asume vacío (estaba limitado)
if "prev" in s:
    p = s["prev"]
    dt_tot = max(total - p["total"], 1)
    uso = (ocupado - p["ocupado"]) / dt_tot * N            # vCPU en uso (sin contar lo que se lleva el hipervisor)
    steal_pct = (steal - p["steal"]) / dt_tot * 100
    dt = max(ahora - p["t"], 1)
    s["saldo"] = min(MAXC, max(0.0, s["saldo"] + (BASE - uso) * dt))
    s.update(uso=round(uso, 2), steal_pct=round(steal_pct, 1))
s["prev"] = {"t": ahora, "ocupado": ocupado, "total": total, "steal": steal}
s["pct"] = round(s["saldo"] / MAXC * 100, 1)
s["base_vcpu"], s["max"], s["ts"] = BASE, MAXC, int(ahora)
# 23-oct (Juan: «vamos con toda a cerrar los issues»): el steal es CPU que se llevan otros clientes del host físico, no
# nuestros créditos. Con 15 % el runner quedaba sin arrancar tareas casi todo el día (steal de 30-40 %) y con 68 en cola.
# Ahora solo frena por steal si pasa el 45 %; el saldo de créditos sigue frenando igual (< 25 %).
frenar = s["pct"] < 25 or s.get("steal_pct", 0) > 45
if frenar and not AHORRO.exists():
    AHORRO.write_text(f"{time.strftime('%F %T')} saldo {s['pct']}% steal {s.get('steal_pct')}%")
elif not frenar and AHORRO.exists() and s["pct"] >= 35:   # histéresis: se suelta recién con 35%
    AHORRO.unlink()
# turbo (17-oct, Juan: "si tenemos los créditos libres úsalos y antes que terminen volvemos a como estábamos"):
# con >= 70% de saldo y poco steal se sube el paralelismo; con < 50% (o steal alto, o ahorro) vuelve a lo normal
TURBO = ST / "cpu-turbo"
cambio = None
if not TURBO.exists() and s["pct"] >= 70 and s.get("steal_pct", 0) < 8 and not AHORRO.exists():
    TURBO.write_text(f"{time.strftime('%F %T')} saldo {s['pct']}%"); cambio = "on"
elif TURBO.exists() and (s["pct"] < 50 or s.get("steal_pct", 0) > 12 or AHORRO.exists()):
    TURBO.unlink(); cambio = "off"
# 21-oct (Juan: «subamos los slots para usar esa cpu»): user-1000.slice tiene 650% (root) y el techo real de Fischer lo pone
# app.slice: con turbo 600% (6 vCPU, gasta créditos), sin turbo 350% (debajo de la base de 4,8 vCPU, recarga créditos)
_cuota = "600%" if TURBO.exists() else "350%"
try:
    import subprocess
    _actual = subprocess.run(["systemctl", "--user", "show", "app.slice", "-p", "CPUQuotaPerSecUSec", "--value"],
                             capture_output=True, text=True, timeout=10).stdout.strip()
    if _actual != {"600%": "6s", "350%": "3.500000s"}[_cuota]:
        subprocess.run(["systemctl", "--user", "set-property", "--runtime", "app.slice", f"CPUQuota={_cuota}"], timeout=10)
except Exception as e:
    print("no pude ajustar la cuota de CPU de app.slice:", str(e)[:120])
if cambio:
    try:
        import sys
        sys.path.insert(0, str(Path.home() / ".hermes" / "scripts"))
        import fischer_discord as fd
        ch = json.loads((ST / "discord-channels.json").read_text())["infra"]
        fd.post(ch, f"⚡ Turbo de CPU **prendido** (créditos {s['pct']}%): hasta 10 tareas, 3 suites a la vez y 6 vCPU para Fischer." if cambio == "on" else
                f"Turbo de CPU **apagado** (créditos {s['pct']}%, steal {s.get('steal_pct')}%): vuelvo a 5 tareas, 2 suites y 3,5 vCPU.")
    except Exception:
        pass
F.write_text(json.dumps(s))
print(f"uso {s.get('uso')} vCPU · steal {s.get('steal_pct')}% · saldo {s['pct']}% · ahorro {'sí' if AHORRO.exists() else 'no'}"
      f" · turbo {'sí' if (ST / 'cpu-turbo').exists() else 'no'}")
