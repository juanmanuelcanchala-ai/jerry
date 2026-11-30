#!/usr/bin/env python3
"""Importador de las entregas de la flota de Instabox que Juan aprobó en Torre (18-nov).

La flota (sesión «instabox-funnel», instabox-flota/) deja cada entrega en ~/entrada/instabox/<carpeta>/ (ENTREGA.json,
cambios.patch, informe.md, medios/…). Juan las ve en Torre (/propuestas, vista de aprobación): lo que aprueba sube a
producción, lo que descarta queda archivado. El puente de Torre escribe la decisión en <carpeta>/DECISION.json:
  {"decision": "aprobado|descartado", "por": "<correo>", "fecha": "<ISO>", "sha256_patch": "<sha256 de cambios.patch>",
   "motivo": "<opcional>"}

Este script (timer cada 5 min, unidad jerry-importar-flota) toma SOLO lo aprobado por alguien de la lista de aprobadores
(state/flota-aprobadores.json; por defecto Juan) cuyo sha256 coincide con el cambios.patch de hoy, y:
  - pr-*  (rebase, ci, completar): comprueba que el PR sigue abierto, en la misma rama y en el head que tomó la máquina
    (ENTREGA.head_original); aplica el patch sobre su base, lo rebasa sobre origin/main y actualiza la rama del PR con
    force-with-lease contra ese head; si era borrador lo pasa a listo y deja un comentario;
  - req-*, tv-*: rama nueva agent/… desde main y PR nuevo (label app:<app>, «Closes #<issue>» si hay issue).
Después el PR entra solo en la pasada de merge de Jerry (pasada-prs.py): AWS y Sentry, revisor, video, merge, deploy.

Nunca: lo que requiere a Juan a mano (wapi-go, wapi-gateway, platform-gate), lo que toca fuera de la carpeta de su app o
sus workflows (.github/), lo que es solo diagnóstico o no trae patch. Lo que trae migración se importa (el PR queda
abierto) pero la pasada no lo mergea: la migración la corre Juan. Las líneas Co-Authored-By / «Generated with Claude Code»
se quitan de los mensajes de commit (regla de Juan).

El push pasa por la guardia del monorepo (pre-push-mono.sh) con un permiso puntual: JERRY_FLOTA=<carpeta> y
«empujando» en state/flota-importados.json (rama, head remoto esperado, vence a los 10 min), solo desde esta unidad.

Estado por carpeta en <carpeta>/IMPORTACION.json (lo muestra Torre):
  {"estado", "pr", "url", "fecha", "error", "sha", "rama", "sha256_patch", "aprobado_por", "aprobado_fecha"}
  estados: importando, pr_listo, mergeado, cerrado | requiere_juan, sin_patch, no_autorizado | pr_cambio, no_aplica,
           conflicto_con_main, error (se reintenta 3 veces cada 30 min).
Registro: state/flota-importados.json. Interruptores: state/importar-flota-off, state/monorepo-off. `--seco`: aplica y
rebasa en un worktree para probar, pero no empuja, no toca GitHub ni escribe estados.
"""
import argparse
import fcntl
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HOME = Path.home()
PIPE = HOME / "pipeline"
STATE = PIPE / "state"
sys.path.insert(0, str(HOME / ".hermes" / "scripts"))
import apps_mono as am  # noqa: E402

ENTRADA = HOME / "entrada" / "instabox"
REG = STATE / "flota-importados.json"          # = am.FLOTA_REG (lo lee la guardia)
APROBADORES_F = STATE / "flota-aprobadores.json"
APROBADORES_DEF = ["persona.juan@funnelchat.com"]   # Juan: «lo que Juan aprueba sube a producción»
REPO = am.MONO
CLON = am.CLON
WTS = am.WTS
ZERO = "0" * 40
ENV = {**os.environ, "HOME": str(HOME), "PATH": f"{HOME}/.local/bin:/usr/local/bin:/usr/bin:/bin",
       "XDG_RUNTIME_DIR": f"/run/user/{os.getuid()}"}
for _k in ("JERRY_FLOTA", "JERRY_ENCARGO"):
    ENV.pop(_k, None)

MAX_POR_VUELTA = 4
PERMISO_S = 600
REINTENTO_S = 1800
MAX_INTENTOS = 3
CARPETA_RE = re.compile(r"^(pr|req|tv|resc)-[a-z0-9][a-z0-9-]{1,80}$")   # 20-nov: resc-* = trabajo rescatado de ramas locales (lotes resc-* desde hermes)
RAMA_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,150}$")
FINALES = {"pr_listo", "mergeado", "cerrado", "requiere_juan", "sin_patch", "pr_cambio", "no_aplica", "conflicto_con_main"}
COAUTOR_RE = re.compile(r"^(co-authored-by:|🤖 generated with|generated with \[?claude code)", re.I)

SECO = False


def log(m):
    print(time.strftime("%Y-%m-%d %H:%M:%S ") + ("[seco] " if SECO else "") + m, flush=True)


def ahora_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def run(cmd, cwd=None, timeout=600, env=None, entrada=None):
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, env=env or ENV, timeout=timeout, input=entrada)
    return r.returncode, r.stdout, r.stderr


def git(d, *a, timeout=600, env=None):
    return run(["git", "-C", str(d), *a], timeout=timeout, env=env)


def gh(*a, timeout=120):
    rc, out, err = run(["gh", *a], timeout=timeout)
    if rc:
        raise RuntimeError(f"gh {' '.join(a[:3])}: {(err or out).strip()[-300:]}")
    return out


def leer(p, defecto=None):
    try:
        p = Path(p)
        if p.is_symlink():
            return defecto
        return json.loads(p.read_text())
    except Exception:
        return defecto


def escribir_json(p, datos):
    p = Path(p)
    fd, tmp = tempfile.mkstemp(dir=str(p.parent), prefix="." + p.name + ".")
    with os.fdopen(fd, "w") as f:
        json.dump(datos, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)


def sha256(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def aprobadores():
    v = leer(APROBADORES_F, None)
    lst = v if isinstance(v, list) else APROBADORES_DEF
    return {str(x).strip().lower() for x in lst if str(x).strip()}


# ---------------------------------------------------------------- registro

def reg_leer():
    return leer(REG, {}) or {}


def reg_guardar(reg):
    if not SECO:
        escribir_json(REG, reg)


def estado_carpeta(d, reg, car, **campos):
    """Guarda el estado en el registro y en <carpeta>/IMPORTACION.json (lo que muestra Torre)."""
    e = reg.setdefault("carpetas", {}).setdefault(car, {})
    e.update(campos)
    e["fecha"] = ahora_iso()
    if SECO:
        log(f"{car}: {campos.get('estado')}{(' — ' + str(campos.get('error'))) if campos.get('error') else ''}")
        return
    reg_guardar(reg)
    visible = {k: e.get(k) for k in ("estado", "pr", "url", "fecha", "error", "sha", "rama", "sha256_patch", "aprobado_por",
                                      "aprobado_fecha")}
    try:
        escribir_json(d / "IMPORTACION.json", visible)
    except Exception as ex:
        log(f"{car}: no pude escribir IMPORTACION.json ({ex})")


# ---------------------------------------------------------------- patch

def rutas_patch(texto):
    out = set()
    for l in texto.splitlines():
        m = re.match(r"^diff --git a/(.+?) b/(.+)$", l)
        if m:
            out.update([m.group(1), m.group(2)])
            continue
        m = re.match(r"^(?:rename|copy) (?:from|to) (.+)$", l)
        if m:
            out.add(m.group(1))
    return sorted(out)


FLOTA_AUTOR_RE = re.compile(r"instabox|flota|\bibx-|agente", re.I)
JERRY_AUTOR = "From: jerry-funnelchat <261646712+jerry-funnelchat@users.noreply.github.com>\n"
SEPARADOR_RE = re.compile(r"^From [0-9a-f]{40} Mon Sep 17 00:00:00 2001$")


def patch_sin_coautor(texto):
    """Quita del patch (solo de los mensajes: líneas sin prefijo de diff) Co-Authored-By y «Generated with Claude Code», y
    pone a Jerry como autor de los commits que hizo una máquina de la flota («Prueba Instabox», «flota-…», «ibx-…»): los
    commits originales de las personas (en los rebases) conservan su autor. -> (texto, quitadas, autores_cambiados)."""
    lineas, quitadas, cambiados, previa = [], 0, 0, ""
    for l in texto.splitlines(keepends=True):
        if COAUTOR_RE.match(l):
            quitadas += 1
            continue
        if l.startswith("From: ") and SEPARADOR_RE.match(previa.rstrip("\n")) and FLOTA_AUTOR_RE.search(l):
            l = JERRY_AUTOR
            cambiados += 1
        lineas.append(l)
        previa = l
    return "".join(lineas), quitadas, cambiados


# ---------------------------------------------------------------- worktree

def wt_quitar(wt):
    if (wt / ".git").exists():
        git(CLON, "worktree", "remove", "--force", str(wt), timeout=300)
    if wt.exists():
        shutil.rmtree(wt, ignore_errors=True)
    git(CLON, "worktree", "prune", timeout=120)


def preparar(car, regla, base, texto_patch):
    """Worktree WTS/<regla>/flota-<car> en `base`, patch aplicado y rebasado sobre origin/main. -> (wt, head, motivo)
    motivo None si todo bien; si no, (estado, error)."""
    wt = WTS / regla / f"flota-{car}"
    wt_quitar(wt)
    rc, _, err = git(CLON, "fetch", "-q", "origin", timeout=900)
    if rc:
        return wt, None, ("error", f"fetch del monorepo falló: {err.strip()[-200:]}")
    if git(CLON, "cat-file", "-e", f"{base}^{{commit}}")[0]:
        git(CLON, "fetch", "-q", "origin", base, timeout=600)
        if git(CLON, "cat-file", "-e", f"{base}^{{commit}}")[0]:
            return wt, None, ("no_aplica", f"no encuentro la base {base[:10]} en el monorepo")
    wt.parent.mkdir(parents=True, exist_ok=True)
    rc, _, err = git(CLON, "worktree", "add", "-q", "--detach", str(wt), base, timeout=900)
    if rc:
        return wt, None, ("error", f"no pude crear el worktree: {err.strip()[-200:]}")
    with tempfile.NamedTemporaryFile("w", suffix=".patch", delete=False) as f:
        f.write(texto_patch)
        pf = f.name
    try:
        rc, out, err = git(wt, "am", "--3way", "--keep-non-patch", pf, timeout=900)
    finally:
        os.unlink(pf)
    if rc:
        git(wt, "am", "--abort")
        return wt, None, ("no_aplica", f"el patch no aplica sobre su base: {(err or out).strip()[-250:]}")
    rc, out, err = git(wt, "rebase", "-q", "origin/main", timeout=900)
    if rc:
        git(wt, "rebase", "--abort")
        return wt, None, ("conflicto_con_main", "choca con el main de hoy: la flota tiene que rehacerla sobre el main nuevo "
                          f"({(err or out).strip().splitlines()[-1][:200] if (err or out).strip() else 'conflicto'})")
    rc, head, _ = git(wt, "rev-parse", "HEAD")
    head = head.strip()
    rc2, n, _ = git(wt, "rev-list", "--count", "origin/main..HEAD")
    if rc or not head or rc2 or n.strip() == "0":
        return wt, None, ("no_aplica", "después del rebase no queda ningún commit (¿main ya lo tiene?)")
    rc, msgs, _ = git(wt, "log", "--format=%B", "origin/main..HEAD")
    if re.search(r"co-authored-by|generated with \[?claude", msgs or "", re.I):
        return wt, None, ("error", "los commits siguen con Co-Authored-By o «Generated with Claude Code»")
    return wt, head, None


# ---------------------------------------------------------------- una carpeta

def decision_valida(d, car, sha_actual, entrega):
    """(ok, estado_si_no, motivo, dec)."""
    dec = leer(d / "DECISION.json", None)
    if not isinstance(dec, dict):
        return False, None, "sin decisión", None
    if str(dec.get("decision") or "") != "aprobado":
        return False, None, "no está aprobada", dec
    if str(dec.get("sha256_patch") or "") != sha_actual:
        return False, None, "la decisión es de otra versión del patch", dec
    if entrega.get("sha256_patch") and str(entrega.get("sha256_patch")) != sha_actual:
        return False, None, "ENTREGA.json no coincide con el cambios.patch de hoy", dec
    if str(dec.get("por") or "").strip().lower() not in aprobadores():
        return False, "no_autorizado", "la aprobó alguien que no está en la lista de aprobadores para producción", dec
    return True, None, "", dec


def procesar(d, car, entrega, sha_actual, dec, reg):
    app = str(entrega.get("app") or "")
    regla = am.regla_de_app(app)
    base_campos = {"sha256_patch": sha_actual, "aprobado_por": dec.get("por"), "aprobado_fecha": dec.get("fecha")}
    if entrega.get("requiere_juan_a_mano") or regla in am.NUNCA or app in am.NUNCA:
        return estado_carpeta(d, reg, car, estado="requiere_juan", error="wapi-go, wapi-gateway o platform-gate: lo sube Juan a mano",
                              **base_campos)
    if entrega.get("solo_diagnostico") or entrega.get("tiene_patch") is False:
        return estado_carpeta(d, reg, car, estado="sin_patch", error="solo diagnóstico: no hay cambios que subir", **base_campos)
    if not regla or not am.cortada(regla):
        return estado_carpeta(d, reg, car, estado="error", error=f"no sé qué app del monorepo es «{app}»", **base_campos)
    dest = am.destino(regla)
    texto = (d / "cambios.patch").read_text(errors="replace")
    rutas = rutas_patch(texto)
    if not rutas:
        return estado_carpeta(d, reg, car, estado="sin_patch", error="el patch no trae archivos", **base_campos)
    malas = [r for r in rutas if not r.startswith(dest + "/") or r.startswith(dest + "/.github/")]
    if malas:
        return estado_carpeta(d, reg, car, estado="requiere_juan",
                              error=f"toca fuera de {dest}/ o sus workflows ({', '.join(malas[:3])}): lo sube Juan", **base_campos)
    texto, quitadas, cambiados = patch_sin_coautor(texto)
    if quitadas or cambiados:
        log(f"{car}: quité {quitadas} línea(s) de coautor; {cambiados} commit(s) de la flota quedan con Jerry de autor")
    base = str(entrega.get("base") or "")
    if not re.fullmatch(r"[0-9a-f]{40}", base):
        return estado_carpeta(d, reg, car, estado="error", error="ENTREGA.json sin base válida", **base_campos)

    pr_n = entrega.get("pr")
    rama = str(entrega.get("rama") or "")
    remote_esperado = ZERO
    pr_info = None
    if pr_n:
        pr_n = int(pr_n)
        head_orig = str(entrega.get("head_original") or "")
        if not re.fullmatch(r"[0-9a-f]{40}", head_orig):
            return estado_carpeta(d, reg, car, estado="error", error="ENTREGA.json sin head_original (espero al recolector)",
                                  **base_campos)
        pr_info = json.loads(gh("pr", "view", str(pr_n), "-R", REPO, "--json",
                                "state,headRefName,headRefOid,isDraft,isCrossRepository,baseRefName,url"))
        if pr_info.get("state") != "OPEN":
            return estado_carpeta(d, reg, car, estado="pr_cambio", pr=pr_n, url=pr_info.get("url"),
                                  error=f"el PR #{pr_n} ya no está abierto ({pr_info.get('state')})", **base_campos)
        if (pr_info.get("headRefName") != rama or pr_info.get("isCrossRepository") or pr_info.get("baseRefName") != "main"
                or not RAMA_RE.fullmatch(rama)):
            return estado_carpeta(d, reg, car, estado="pr_cambio", pr=pr_n, url=pr_info.get("url"),
                                  error=f"el PR #{pr_n} no está en la rama {rama} contra main", **base_campos)
        previa = reg.get("carpetas", {}).get(car) or {}
        ya = previa.get("sha_empujado")
        # 21-nov: solo cuenta como «ya empujado» si ese push fue de ESTE parche. Una corrección re-aprobada (sha256 nuevo)
        # para un PR que ya se importó antes tiene el head del push anterior y hay que subirla (8 PRs quedaron así el 20-nov).
        if ya and pr_info.get("headRefOid") == ya and previa.get("sha256_empujado") == sha_actual:   # falta lo de GitHub
            return despues_del_push(d, reg, car, entrega, dec, base_campos, regla, app, rama, ya, pr_n, pr_info)
        if pr_info.get("headRefOid") != head_orig:
            return estado_carpeta(d, reg, car, estado="pr_cambio", pr=pr_n, url=pr_info.get("url"),
                                  error=f"el PR #{pr_n} tiene commits nuevos desde que lo tomó la máquina: la flota tiene que "
                                        "rehacerlo para no pisarlos", **base_campos)
        remote_esperado = head_orig
    else:
        if not rama.startswith("agent/") or not RAMA_RE.fullmatch(rama):
            return estado_carpeta(d, reg, car, estado="error", error=f"rama nueva inválida «{rama}»", **base_campos)

    estado_carpeta(d, reg, car, estado="importando", error=None, rama=rama, pr=pr_n or None, **base_campos)
    wt, head, motivo = preparar(car, regla, base, texto)
    try:
        if motivo:
            return estado_carpeta(d, reg, car, estado=motivo[0], error=motivo[1], **base_campos)
        if not pr_n:   # rama nueva: si ya existe y no es nuestra, otra con sufijo
            previa = (reg.get("carpetas", {}).get(car) or {}).get("sha_empujado")
            for intento in (rama, rama + "-flota"):
                rc, out, _ = git(CLON, "ls-remote", "origin", f"refs/heads/{intento}", timeout=120)
                sha_rem = out.split()[0] if out.strip() else ""
                if previa and sha_rem == previa and not SECO:   # ya se empujó en una vuelta anterior
                    return despues_del_push(d, reg, car, entrega, dec, base_campos, regla, app, intento, previa, None, None)
                if not sha_rem:
                    rama, remote_esperado = intento, ZERO
                    break
            else:
                return estado_carpeta(d, reg, car, estado="error", error=f"ya existen las ramas {rama} y {rama}-flota en GitHub",
                                      **base_campos)
        if SECO:
            log(f"{car}: empujaría {head[:10]} a {rama} (remoto esperado {remote_esperado[:10]})"
                + (f" y actualizaría el PR #{pr_n}" if pr_n else " y abriría un PR nuevo"))
            return None
        # permiso puntual para la guardia
        reg["empujando"] = {"carpeta": car, "rama": rama, "remote_sha": remote_esperado, "hasta": time.time() + PERMISO_S}
        reg_guardar(reg)
        env = {**ENV, "JERRY_FLOTA": car}
        args = ["push", "origin", f"HEAD:refs/heads/{rama}"]
        if remote_esperado != ZERO:
            args.append(f"--force-with-lease=refs/heads/{rama}:{remote_esperado}")
        try:
            rc, out, err = git(wt, *args, timeout=900, env=env)
        finally:
            reg.pop("empujando", None)
            reg_guardar(reg)
        if rc:
            return estado_carpeta(d, reg, car, estado="error", error=f"push rechazado: {(err or out).strip()[-300:]}", **base_campos)
        estado_carpeta(d, reg, car, estado="importando", sha_empujado=head, sha256_empujado=sha_actual, sha=head, rama=rama, **base_campos)
        return despues_del_push(d, reg, car, entrega, dec, base_campos, regla, app, rama, head, pr_n, pr_info)
    finally:
        if not SECO:
            wt_quitar(wt)


def despues_del_push(d, reg, car, entrega, dec, base_campos, regla, app, rama, head, pr_n, pr_info):
    """Lo de GitHub después del push: PR existente (listo + comentario) o PR nuevo. Idempotente por vuelta."""
    cuerpo_extra = (f"Viene de la flota de Instabox (entrega {car}, verificador: {entrega.get('veredicto') or '?'}) y "
                    f"{'Juan' if dec.get('por', '').lower() in APROBADORES_DEF else dec.get('por')} lo aprobó en Torre "
                    f"({dec.get('fecha')}). El informe y la evidencia están en Torre → Propuestas. Ahora entra en la pasada "
                    "de merge de Jerry (AWS y Sentry, revisor, video, merge y deploy).")
    if entrega.get("requiere_migracion"):
        cuerpo_extra += "\n\nTrae migración: no se mergea solo, la migración la corre Juan."
    if pr_n:
        if pr_info.get("isDraft"):
            gh("pr", "ready", str(pr_n), "-R", REPO)
        if (reg.get("carpetas", {}).get(car) or {}).get("comentado") != head:
            gh("pr", "comment", str(pr_n), "-R", REPO, "--body",
               f"Rama actualizada con la entrega de la flota ({head[:10]}, rebasada sobre main).\n\n"
               f"{entrega.get('resumen') or ''}\n\n{cuerpo_extra}")
            estado_carpeta(d, reg, car, estado="importando", comentado=head, **base_campos)
        url = pr_info.get("url")
    else:
        app_lbl = (am.mapa().get(regla) or {}).get("app") or app
        issue = entrega.get("issue")
        titulo = re.sub(r"\s+", " ", str(entrega.get("titulo") or "").strip()) or f"{app_lbl}: {str(entrega.get('resumen') or car)[:90]}"
        # 26-nov: una entrega «parcial» no cierra su issue al mergear (queda abierto para lo que falta)
        enlace = "Refs" if entrega.get("estado") == "parcial" else "Closes"
        cuerpo = f"{entrega.get('resumen') or ''}\n\n{cuerpo_extra}" + (f"\n\n{enlace} #{int(issue)}" if issue else "")
        abiertos = json.loads(gh("pr", "list", "-R", REPO, "--head", rama, "--state", "open", "--json", "number,url"))
        if abiertos:
            pr_n, url = abiertos[0]["number"], abiertos[0]["url"]
        else:
            out = gh("pr", "create", "-R", REPO, "--base", "main", "--head", rama, "--title", titulo[:200], "--body",
                     cuerpo, "--label", f"app:{app_lbl}")
            url = (out.strip().splitlines() or [""])[-1].strip()
            m = re.search(r"/pull/(\d+)", url)
            pr_n = int(m.group(1)) if m else None
    estado_carpeta(d, reg, car, estado="pr_listo", pr=pr_n, url=url, error=None, sha=head, rama=rama, intentos=0,
                   **base_campos)
    log(f"{car}: listo, PR #{pr_n} en {head[:10]}")
    return None


def refrescar(reg):
    """PRs importados: mergeado o cerrado según GitHub."""
    vistos = 0
    for car, e in sorted((reg.get("carpetas") or {}).items(), key=lambda x: float(x[1].get("refrescado") or 0)):
        if e.get("estado") != "pr_listo" or not e.get("pr"):
            continue
        if time.time() - float(e.get("refrescado") or 0) < 900 or vistos >= 20:
            continue
        vistos += 1
        e["refrescado"] = time.time()
        d = ENTRADA / car
        try:
            info = json.loads(gh("pr", "view", str(e["pr"]), "-R", REPO, "--json", "state,mergedAt"))
        except Exception:
            continue
        if info.get("state") == "MERGED":
            estado_carpeta(d, reg, car, estado="mergeado", mergeado_at=info.get("mergedAt"))
        elif info.get("state") == "CLOSED":
            estado_carpeta(d, reg, car, estado="cerrado")


def main():
    global SECO
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--seco", action="store_true", help="aplica y rebasa para probar; no empuja ni escribe estados")
    ap.add_argument("--solo", action="append", default=[], help="solo esta carpeta (se puede repetir)")
    ap.add_argument("--sin-decision", action="store_true", help="(solo con --seco) prueba aunque no haya aprobación")
    a = ap.parse_args()
    SECO = a.seco
    if a.sin_decision and not SECO:
        sys.exit("--sin-decision va solo con --seco")
    for sw in ("importar-flota-off", "monorepo-off"):
        if (STATE / sw).exists():
            log(f"state/{sw}: no hago nada")
            return 0
    if not SECO and "importar-flota" not in (Path("/proc/self/cgroup").read_text() if Path("/proc/self/cgroup").exists() else ""):
        sys.exit("corre solo en su unidad (jerry-importar-flota): systemctl --user start jerry-importar-flota")
    lf = (STATE / ".importar-flota.lock").open("a")
    try:
        fcntl.flock(lf, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        log("otro importar-flota.py está corriendo")
        return 0
    if not ENTRADA.is_dir():
        return 0
    reg = reg_leer()
    reg.pop("empujando", None)
    hechos = 0
    for d in sorted(ENTRADA.iterdir()):
        car = d.name
        if a.solo and car not in a.solo:
            continue
        if d.is_symlink() or not d.is_dir() or not CARPETA_RE.fullmatch(car):
            continue
        entrega = leer(d / "ENTREGA.json", None)
        if not isinstance(entrega, dict) or entrega.get("origen") != "instabox-flota":
            continue
        pf = d / "cambios.patch"
        if pf.is_symlink():
            continue
        sha_actual = sha256(pf) if pf.is_file() else ""
        if a.sin_decision:
            ok, est, motivo, dec = True, None, "", {"por": "(prueba)", "fecha": ahora_iso()}
        else:
            ok, est, motivo, dec = decision_valida(d, car, sha_actual, entrega)
        if not ok:
            prev = (reg.get("carpetas") or {}).get(car) or {}
            if est and (prev.get("estado") != est or prev.get("sha256_patch") != sha_actual):
                estado_carpeta(d, reg, car, estado=est, error=motivo, sha256_patch=sha_actual,
                               aprobado_por=(dec or {}).get("por"), aprobado_fecha=(dec or {}).get("fecha"))
            continue
        prev = (reg.get("carpetas") or {}).get(car) or {}
        if prev.get("sha256_patch") == sha_actual and not a.sin_decision:
            if prev.get("estado") in FINALES or prev.get("estado") == "mergeado":
                continue
            if prev.get("estado") == "error" and (int(prev.get("intentos") or 0) >= MAX_INTENTOS
                                                  or time.time() - float(prev.get("t") or 0) < REINTENTO_S):
                continue
        if hechos >= MAX_POR_VUELTA:
            log(f"tope de {MAX_POR_VUELTA} por vuelta: {car} va en la próxima")
            break
        hechos += 1
        if not SECO:
            e = reg.setdefault("carpetas", {}).setdefault(car, {})
            if e.get("sha256_patch") != sha_actual:
                e["intentos"] = 0
            e["intentos"] = int(e.get("intentos") or 0) + 1
            e["t"] = time.time()
        try:
            procesar(d, car, entrega, sha_actual, dec, reg)
        except Exception as ex:
            estado_carpeta(d, reg, car, estado="error", error=f"{type(ex).__name__}: {str(ex)[-300:]}", sha256_patch=sha_actual)
    if not SECO:
        refrescar(reg)
        reg_guardar(reg)
    return 0


if __name__ == "__main__":
    sys.exit(main())
