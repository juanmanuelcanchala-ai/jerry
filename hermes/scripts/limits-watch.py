#!/usr/bin/env python3
"""Vigilante de cupos (cron sin LLM): avisa por Discord cuando se acercan o se agotan los creditos de Kiro de la
organizacion. Avisa una vez por umbral y por ventana, y otra vez cuando el cupo se restablece.
23-nov (Juan, decisión 8): ya no mide cuentas locales de Claude (claude-cuentas.json, ~/.claude-cuentaN ni ~/.claude):
todo Claude va por claude-reservas (claude-tarea), que mide y reparte las cuentas. Sin salida = tick silencioso."""
import json, os, re, subprocess, time
from pathlib import Path

HOME = Path.home()
STATE_F = HOME / "pipeline" / "state" / "limits.json"
KIRO_STEPS = (80, 90, 100)
ENV = {**os.environ, "PATH": f"{HOME}/.local/bin:/usr/local/bin:/usr/bin:/bin"}


def load():
    try:
        return json.loads(STATE_F.read_text())
    except Exception:
        return {}


def save(st):
    # 27-oct: atómico (kiro-runner lo lee en cualquier momento y un archivo a medias lo mandaba a la cuenta por defecto)
    STATE_F.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_F.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, indent=2))
    tmp.replace(STATE_F)


# 23-nov (decisión 8): claves de Claude que este vigilante escribía en limits.json cuando medía las cuentas locales. Se
# quitan para que nadie lea un cupo viejo (la consola, daily-report); kiro-runner sin ellas queda en modo kiro.
CLAUDE_CLAVES_VIEJAS = ("claude_cuentas", "claude_activa", "claude_five_hour", "claude_seven_day", "claude_error")


KIRO_CUENTAS_DIR = HOME / ".kiro-cuentas"
KIRO_TOPE_PCT = 98.5   # mismo tope que kiro-runner: por encima, la cuenta deja de usarse
KIRO_DATO_VIGENTE_S = 3600   # una lectura fallida conserva el último dato de la cuenta durante 1 h
KIRO_LOGIN = "kiro-cli login --license pro --identity-provider https://d-0000000000.awsapps.com/start --region us-east-2 --use-device-flow"


def cuentas_kiro():
    """Cuentas de Kiro: la sesión por defecto (principal) y una por carpeta ~/.kiro-cuentas/<alias> con su propio login
    en <carpeta>/kiro-cli (27-oct, mismo criterio que kiro-delegate.mjs). [(alias, XDG_DATA_HOME o "")]."""
    out = [("principal", "")]
    try:
        carpetas = sorted(KIRO_CUENTAS_DIR.iterdir()) if KIRO_CUENTAS_DIR.is_dir() else []
    except OSError:
        carpetas = []
    for d in carpetas:
        try:
            if (d / "kiro-cli" / "data.sqlite3").exists():
                out.append((d.name, str(d)))
        except OSError:   # p. ej. una carpeta creada con sudo: se saltea en vez de cortar la corrida antes de save()
            pass
    return out


def kiro_usage(xdg=""):
    r = subprocess.run(["kiro-cli", "chat", "--no-interactive", "--wrap", "never", "/usage"], cwd="/tmp",
                       env={**ENV, "XDG_DATA_HOME": xdg} if xdg else ENV, capture_output=True, text=True, timeout=90)
    txt = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", r.stdout + r.stderr)
    m = re.search(r"Credits \(([\d.,]+) of ([\d.,]+)[^)]*\),\s*([\d.]+)%", txt)
    reset = re.search(r"resets on (\d{4}-\d{2}-\d{2})", txt)
    if not m:
        raise RuntimeError("no pude leer /usage de Kiro (¿sesión caducada?)")
    used, total = (float(x.replace(",", "")) for x in m.group(1, 2))
    return used, total, float(m.group(3)), reset.group(1) if reset else "?"


def step_crossed(pct, steps):
    hit = [s for s in steps if pct >= s]
    return max(hit) if hit else 0


def main():
    st = load()
    out = []
    # --- Claude: ya no se mide aquí (23-nov, decisión 8). Se borran las lecturas viejas de las cuentas locales. ---
    for clave in CLAUDE_CLAVES_VIEJAS:
        st.pop(clave, None)
    # --- Kiro: cada cuenta por separado; "kiro" suma todas (lo leen kiro-runner, daily-report y noche.sh) y la activa
    # es la que usan las lecturas de kiro-runner (27-oct: la principal se agotó y Juan sumó cuenta3 y cuenta5 en ~/.kiro-cuentas).
    # Una lectura fallida conserva el último dato por KIRO_DATO_VIGENTE_S, para que un timeout no mueva el total ni
    # apague Kiro en todo el pipeline.
    kc = st.setdefault("kiro_cuentas", {})
    cuentas_k = cuentas_kiro()
    for alias in [a for a in kc if a not in {a for a, _ in cuentas_k}]:
        kc.pop(alias)
    ahora = int(time.time())
    for alias, xdg in cuentas_k:
        rec_k = kc.setdefault(alias, {})
        try:
            used, total, pct, reset = kiro_usage(xdg)
        except Exception as e:
            msg = str(e)[:200]
            if rec_k.get("error") != msg:
                rec_k["error"] = msg
                login = f"'XDG_DATA_HOME={xdg} {KIRO_LOGIN}'" if xdg else KIRO_LOGIN
                out.append(f"- **Kiro ({alias})**: {msg}. Si es la sesión: `ssh -t hermes {login}`.")
            continue
        if "pct" not in rec_k and xdg:   # primera lectura buena de una cuenta de ~/.kiro-cuentas
            out.append(f"- **Kiro**: cuenta nueva **{alias}** ({total - used:.0f} de {total:.0f} créditos libres).")
        rec_k.pop("error", None)
        rec_k.update(used=used, total=total, pct=pct, reset=reset, xdg=xdg, at=ahora)
    vigentes = {a: m for a, m in kc.items() if "pct" in m and ahora - m.get("at", 0) < KIRO_DATO_VIGENTE_S}
    if vigentes:
        con_cupo = {a: m for a, m in vigentes.items() if m["pct"] < KIRO_TOPE_PCT}
        previa = (st.get("kiro_activa") or {}).get("alias")
        # La activa se mantiene mientras le queden créditos (el delegado ya reparte por saldo; cambiarla en cada tick solo
        # llenaba #infra de avisos); al llegar al tope pasa a la de más saldo.
        nombre = previa if previa in con_cupo else min(con_cupo, key=lambda a: con_cupo[a]["used"] - con_cupo[a]["total"], default=None)
        activa = {"alias": nombre, "xdg": con_cupo[nombre]["xdg"]} if nombre else None
        if previa != nombre:
            out.append(f"- **Kiro**: ahora trabaja con la cuenta **{nombre}**." if nombre else "- **Kiro**: ninguna cuenta con créditos.")
        st["kiro_activa"] = activa
        used, total = sum(m["used"] for m in vigentes.values()), sum(m["total"] for m in vigentes.values())
        pct, reset = (100.0 * used / total if total else 100.0), min(m["reset"] for m in vigentes.values())
        rec = st.setdefault("kiro", {})
        if rec.get("reset") != reset:
            if rec.get("level", 0) >= 100:
                out.append(f"- **Kiro**: créditos renovados ({used:.0f} de {total:.0f}).")
            rec.update(reset=reset, level=0)
        if rec.get("cuentas") != sorted(vigentes):   # cambió qué se suma: los avisos cuentan desde el nivel actual
            rec["cuentas"] = sorted(vigentes)
            rec["level"] = step_crossed(pct, KIRO_STEPS)
        lvl = step_crossed(pct, KIRO_STEPS)
        if lvl > rec.get("level", 0):
            rec["level"] = lvl
            estado = "**AGOTADOS**: el pipeline no puede programar" if lvl >= 100 else f"al **{pct:.0f}%**"
            out.append(f"- **Kiro · créditos ({len(vigentes)} cuentas)** {estado} ({used:.0f} de {total:.0f}). Se renuevan el {reset}.")
        rec["last"] = {"used": used, "total": total, "pct": pct, "at": ahora}
        st.pop("kiro_error", None)
    elif st.get("kiro_error") != "sin_lectura":
        # Ninguna cuenta se pudo leer hace rato: se deja la activa como estaba (el delegado igual mide su saldo).
        st["kiro_error"] = "sin_lectura"
        out.append("- **Kiro**: no pude leer el saldo de ninguna cuenta; sigo con la última cuenta activa.")
    # Modo del pipeline (lo decide kiro-runner; aquí queda para la consola). 23-nov: sin cuentas de Claude que medir, el
    # modo es el de state/force-mode y, sin el archivo o con «auto», kiro (igual que mode() en kiro-runner).
    forced = HOME / "pipeline" / "state" / "force-mode"
    forced = forced.read_text().strip() if forced.exists() else "kiro"
    st["mode"] = forced if forced in ("kiro", "claude") else "kiro"
    save(st)
    if out:
        print("**Fischer · cupos**\n" + "\n".join(out))


if __name__ == "__main__":
    try:   # 26-nov (paso 2, Jerry sin Discord): lo que el cron mandaba a #infra, también al diario de la Torre
        import sys as _sys
        _sys.path.insert(0, str(Path(__file__).resolve().parent))
        import fischer_discord as _fd
        _fd.salida_al_diario("infra")
    except Exception:
        pass
    main()
