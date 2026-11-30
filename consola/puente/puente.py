#!/usr/bin/env python3
"""El puente de hermes hacia la Torre de los VPS (operación de Jerry 2.0).

Corre en hermes (jerry-2). Nada entra al VPS desde internet: este proceso LEE lo local (fotos de la flota, kanban.db,
archivos de ~/pipeline/state) y lo EMPUJA por HTTPS a la Torre; cada 15 s PREGUNTA si hay órdenes y ejecuta solo las
de una lista cerrada. Solo biblioteca estándar (Python 3.13).

Modos:
  puente.py                    bucle (lo que corre el servicio jerry-puente)
  puente.py --una-vez          una vuelta completa (órdenes, tarjetas, fotos, estados, PRs…) y sale
  puente.py --volcar [a,b]     imprime los lotes JSON que mandaría (uno por línea), sin hablar con la Torre y sin
                               guardar cursores. Bloques: fotos,tarjetas,eventos,comentarios,condiciones,avisos,
                               estados,prs,actividad
  puente.py --completo         rehace la carga inicial (sirve con el bucle, con --una-vez y con --volcar)
  puente.py --orden-seca JSON  valida una orden y dice qué haría, sin ejecutar nada
  puente.py --medir            mide tiempo y CPU de cada vuelta (15 s, 60 s, 300 s) sin red ni escrituras
  puente.py --enviar ARCHIVO   manda a la Torre los lotes de un volcado (para probar contra un servidor)
  puente.py --volcar-sesiones  imprime los lotes de transcripciones que mandaría (uno por línea), sin red y sin guardar
                               offsets; con --completo, como si fuera la primera vez (desde 1.5.0)

Archivos:
  ~/.hermes/torre-control.env           TORRE_URL y TORRE_KEY (0600). Nunca se imprime.
  <carpeta del script>/estado.json      cursores (escritura atómica)
  <carpeta del script>/ordenes-on       si falta, las órdenes quedan apagadas (apagadas por defecto)
  ~/pipeline/state/torre-puente-off     interruptor: no empuja nada
  ~/pipeline/state/torre-ordenes-off    interruptor: rechaza las órdenes con el motivo
  ~/pipeline/logs/torre-puente.log      log (a los 5 MB pasa a .1)
  ~/pipeline/logs/torre-ordenes.log     una línea por orden: quién, qué, resultado
  ~/pipeline/state/requerimientos-tablero.json   registro de requerimientos de las reuniones: lo lee cada minuto y solo
                                        lo escribe la orden decidir_requerimiento (candado requerimientos-tablero.lock)
  ~/entrada/instabox/<carpeta>/         propuestas de la flota de agentes: las lee cada minuto (y sube sus medios); solo
                                        escribe DECISION.json, con la orden decidir_propuesta (temporal + rename)
  ~/pipeline/state/novedades.jsonl      diario de novedades de Jerry (lo que antes iba a Discord): lo lee cada 15 s desde
                                        su cursor y lo sube como actividad «novedad» (sin archivo.ruta)
  ~/pipeline/reuniones/<id>/            meta.json, fuente.json, omitida.json, card y el conteo de «pedido «» de oido.log:
                                        estado «reuniones» cada minuto (sin lo que se dijo). Desde 1.5.0 el bloque
                                        «sesiones» lee además vivo.txt y transcripcion.txt de las NO privadas, tapados
  ~/pipeline/state/agenda-jerry.json    títulos de las reuniones programadas; con los timers fischer-reunion-*.timer
                                        (systemctl --user list-timers) arma «proximas»
  ~/pipeline/state/voz-jerry-off        si existe, la voz de Jerry en las reuniones está apagada (voz_activa false)
  ~/pipeline/jerry-orden.py             ejecuta spec.decidir, spec.responder, reunion.salir y reunion.entrar
  ~/.claude-reserva/projects/, ~/.claude/projects/   JSONL de Claude Code de los encargos y del pipeline (bloque
                                        «sesiones», cada 30 s, solo lo nuevo; ver docs/SESIONES.md)
  ~/encargos/<id>/conversacion.txt      el chat de WhatsApp de cada encargo (bloque «sesiones»)
  ~/pipeline/state/torre-sesiones.json  offsets y seq de las transcripciones (escritura atómica; solo avanza con 200)
  ~/pipeline/state/torre-sesiones-off   interruptor: no sube transcripciones (lo demás sigue)
"""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import hashlib
import http.client
import json
import os
import re
import resource
import signal
import socket
import sqlite3
import stat as stat_mod
import subprocess
import sys
import time
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

VERSION = "1.5.1"
ORG = "Funnelchat20"
APODOS = {"jerry-2": "hermes", "jerry-3": "vps2", "jerry-4": "vps3", "jerry-5": "vps4", "jerry-1": "Jerry 1.0"}

CADA_ORDENES, CADA_MINUTO, CADA_LENTO = 15, 60, 300
LOTE_BYTES = 2_500_000   # el encargo pide menos de 3 MB por POST
TOPES = {"fotos": 20, "tarjetas": 400, "eventos": 3000, "comentarios": 1500, "avisos": 600, "actividad": 1500, "propuestas": 200}
TOPE_CONDICIONES, TOPE_PRS = 600, 500
PRS_VIGENTES_S = 2 * CADA_LENTO   # 26-nov: la lista de PRs abiertos sirve para cond_merge hasta 10 min (dos vueltas lentas)
TOPE_BUSQUEDA_GH = 1000          # 26-nov: la búsqueda de GitHub no devuelve más resultados: con tantos, la lista puede estar cortada
DIAS_INICIAL = 14            # carga inicial: tarjetas vivas + lo tocado en estos días
HORAS_AVISOS_INICIAL = 48    # carga inicial de avisos puntuales
CUERPO_MAX, RESULTADO_MAX, COMENTARIO_MAX, ULTIMO_MAX = 12000, 6000, 6000, 1200
BLOQUES = ("fotos", "tarjetas", "eventos", "comentarios", "condiciones", "avisos", "estados", "prs", "actividad", "propuestas")

RE_TARJETA = re.compile(r"t_[0-9a-f]{8}")
RE_VPS = re.compile(r"[a-z0-9-]{2,40}")
RE_PR = re.compile(r"https://github\.com/Funnelchat20/[A-Za-z0-9._-]{1,80}/pull/\d{1,7}")
RE_PR_CUALQUIERA = re.compile(r"https://github\.com/[A-Za-z0-9._-]+/[A-Za-z0-9._-]+/pull/\d+")
RE_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)
MESES = ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic")


# ───────────────────────────── texto, secretos y fechas ─────────────────────────────

_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
# (disparadores en minúscula, patrón, reemplazo). El patrón solo corre si el texto trae algún disparador: buscar una
# subcadena es mucho más barato que pasar nueve expresiones regulares por cada cuerpo de 12 KB (hermes va justo de CPU).
_SECRETOS = (
    # URLs con usuario:contraseña
    (("://",), re.compile(r"(?i)\b([a-z][a-z0-9+.\-]{1,15}://)[^\s/:@\"'<>]{1,100}:[^\s/@\"'<>]{1,200}@"), r"\1[redactado]@"),
    (("bearer",), re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=\-]{8,}"), "Bearer [redactado]"),
    (("ghp_", "gho_", "ghu_", "ghs_", "ghr_", "github_pat_"),
     re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{20,})"), "[redactado]"),
    (("sk-",), re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}"), "[redactado]"),
    (("tc_",), re.compile(r"\btc_[A-Za-z0-9_\-]{16,}"), "[redactado]"),
    (("eyj",), re.compile(r"\beyJ[A-Za-z0-9_\-]{17,}(?:\.[A-Za-z0-9_\-]+){0,2}"), "[redactado]"),
    (("akia", "asia"), re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"), "[redactado]"),
    (("xox",), re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}"), "[redactado]"),
    # clave=valor y "clave": "valor" (token, secret, password, api_key, authorization…)
    (("token", "secret", "password", "passwd", "contrase", "api_key", "api-key", "apikey", "authorization", "access_key",
      "access-key", "accesskey", "private_key", "private-key", "privatekey"),
     re.compile(
        r"(?i)((?:token|secret|password|passwd|contrase[nñ]a|api[_\-]?key|authorization|access[_\-]?key|private[_\-]?key"
        r"|client[_\-]?secret)[a-z0-9_\-]{0,24})([\"']?\s{0,3}[=:]\s{0,3})(?!\[redactado\]|Bearer \[redactado\])"
        r"(\"[^\"\n]{1,500}\"|'[^'\n]{1,500}'|[^\s,;&\"'<>)\]}]{1,500})"), r"\1\2[redactado]"),
)


def redactar(s: str) -> str:
    """Quita de un texto libre lo que parezca un secreto. Prefiere tachar de más que dejar pasar una credencial."""
    if len(s) < 8:
        return s
    bajo = s.lower()
    for disparadores, patron, reemplazo in _SECRETOS:
        if any(d in bajo for d in disparadores):
            s = patron.sub(reemplazo, s)
    return s


def u16(s: str) -> int:
    """Largo como lo cuenta el servidor (zod mide en unidades UTF-16: un emoji vale 2)."""
    return len(s) + sum(1 for c in s if ord(c) > 0xFFFF)


def cortar(s: str, tope: int) -> str:
    if len(s) * 2 <= tope or u16(s) <= tope:
        return s
    s = s[: tope - 1]
    while u16(s) > tope - 1:
        s = s[: len(s) - max(1, (u16(s) - tope + 2) // 2)]
    return s + "…"


def sanear(s) -> str:
    """Texto que Postgres acepta: sin bytes nulos, sin controles, sin sustitutos sueltos."""
    if not isinstance(s, str):
        s = str(s)
    return _CTRL.sub("", s).encode("utf-8", "replace").decode("utf-8")


def limpiar(s, tope: int | None = None):
    """Texto libre listo para subir: saneado, sin secretos y recortado. None se queda None."""
    if s is None:
        return None
    s = redactar(sanear(s))
    return cortar(s, tope) if tope else s


def limpiar_obj(o, tope_str: int = 2000, prof: int = 0):
    """Lo mismo, recursivo, para JSON arbitrario (payloads de eventos, fotos, líneas de actividad)."""
    if isinstance(o, str):
        return limpiar(o, tope_str)
    if isinstance(o, bool) or o is None or isinstance(o, int):
        return o
    if isinstance(o, float):
        return o if o == o and abs(o) != float("inf") else None
    if prof >= 8:
        return limpiar(json.dumps(o, ensure_ascii=False, default=str), tope_str)
    if isinstance(o, dict):
        return {cortar(sanear(k), 200): limpiar_obj(v, tope_str, prof + 1) for k, v in list(o.items())[:400]}
    if isinstance(o, (list, tuple)):
        return [limpiar_obj(v, tope_str, prof + 1) for v in list(o)[:400]]
    return limpiar(str(o), tope_str)


def recortar_obj(d: dict, tope_bytes: int = 2000) -> dict:
    """Un objeto JSON (ya limpio) que no pase de `tope_bytes`: acorta las cadenas largas y, si no alcanza, las listas."""
    def peso(x):
        return len(json.dumps(x, ensure_ascii=False).encode("utf-8"))
    d = dict(d)
    for _ in range(40):
        if peso(d) <= tope_bytes:
            return d
        k = max(d, key=lambda c: peso(d[c]))
        v = d[k]
        if isinstance(v, str) and len(v) > 40:
            d[k] = v[: max(40, len(v) // 2)] + "…"
        elif isinstance(v, list) and len(v) > 1:
            d[k] = v[: max(1, len(v) // 2)]
        elif isinstance(v, dict) and v:
            d[k] = cortar(json.dumps(v, ensure_ascii=False), 200)
        else:
            d.pop(k)
    return d if peso(d) <= tope_bytes else {"recortado": True}


def a_epoch(v) -> float | None:
    """Epoch en segundos desde un número (segundos o milisegundos) o una fecha ISO. None si no se entiende."""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        if v != v or v <= 0:
            return None
        return v / 1000.0 if v > 1e12 else float(v)
    if isinstance(v, str):
        t = v.strip()
        if not t:
            return None
        try:
            return a_epoch(float(t))
        except ValueError:
            pass
        try:
            d = datetime.fromisoformat(t.replace("Z", "+00:00"))
        except ValueError:
            try:
                d = datetime.strptime(t[:16], "%Y-%m-%d %H:%M")
            except ValueError:
                return None
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        return d.timestamp()
    return None


def iso(v) -> str | None:
    """Fecha en ISO UTC (2026-11-16T18:00:00Z). kanban.db guarda epoch en segundos."""
    e = a_epoch(v)
    if e is None:
        return None
    try:
        return datetime.fromtimestamp(int(e), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (OverflowError, OSError, ValueError):
        return None


def iso_minuto(v) -> str | None:
    e = a_epoch(v)
    return iso(int(e) - int(e) % 60) if e is not None else None


def dia_utc(v) -> str | None:
    e = a_epoch(v)
    return datetime.fromtimestamp(int(e), timezone.utc).strftime("%Y-%m-%d") if e is not None else None


def fecha_corta(e: float) -> str:
    d = datetime.fromtimestamp(int(e), timezone.utc)
    return f"{d.day}-{MESES[d.month - 1]}-{d.year} {d:%H:%M} UTC"


def huella(o) -> str:
    return hashlib.sha1(json.dumps(o, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")).hexdigest()[:16]


def clave_segura(s: str) -> str:
    """Clave de aviso estable y dentro del tope del esquema (240)."""
    s = sanear(s)
    return s if u16(s) <= 200 else cortar(s, 160).rstrip("…") + ":" + hashlib.sha1(s.encode("utf-8")).hexdigest()[:12]


# ───────────────────────────── tarjetas: tipo, repo, issue, VPS ─────────────────────────────

REPO = r"[A-Za-z][\w.\-]*"
RE_T_REVISAR = re.compile(rf"^\[revisar\s+({REPO})\s+PR\s*#(\d+)\]", re.I)
RE_T_PR = re.compile(rf"^\[({REPO})\s+PR\s*#(\d+)\]", re.I)
RE_T_IMPACTO = re.compile(rf"^\[impacto\s+({REPO})\]\s*(?:({REPO})#(\d+))?", re.I)
RE_T_SPEC = re.compile(r"^\[spec\b\s*([^\]]*)\]", re.I)
RE_T_PEDIDO = re.compile(rf"^\[pedido-(\d+)(?:\s*·\s*({REPO}))?\]", re.I)
RE_T_PUNTO = re.compile(rf"^\[({REPO})\s*·\s*([^\]]+)\]")
RE_T_SENTRY = re.compile(r"^\[sentry\]", re.I)
RE_T_ISSUE = re.compile(rf"^\[({REPO})#(\d+)\]")
RE_REPO_N = re.compile(rf"(?<![\w/])({REPO})#(\d+)")
RE_K_UPSTREAM = re.compile(r"^nova-upstream-(.+?)-(\d+)(?:-|$)")
RE_K_REPO_N = re.compile(r"^(?:issue|spec)-(.+?)-(\d+)(?:-|$)")
NO_REPO = {"pr", "issue", "issues", "sentry", "sentry-issue", "sentry-inv", "roadmap", "pedido", "feedback", "reunion",
           "mejora", "req", "spec", "ro"}
ALIAS_REPO = {"whalinks": "wha-link", "whalink": "wha-link", "sa": "super-agents", "fl": "frontend-library"}
WT_REPO = {"nova-wt": "nova", "sa-wt": "super-agents", "fl-wt": "frontend-library", "frontend-library-wt": "frontend-library",
           "wapi-wt": "wapi", "wapi-gateway-wt": "wapi-gateway", "wha-link-wt": "wha-link",
           "funnelchat-mobile-wt": "funnelchat-mobile"}   # igual que kiro-runner.py
DEL_PRINCIPAL = ("[spec", "[pedido-", "[impacto", "[revisar", "[feedback", "[reunion")   # igual que kiro-runner.py


def _repo(nombre) -> str | None:
    if not nombre:
        return None
    r = str(nombre).strip().lower()
    r = ALIAS_REPO.get(r, r)
    return None if r in NO_REPO or not re.fullmatch(r"[a-z][\w.\-]{0,79}", r) else r


def repo_de_ruta(ws, home: str = "/home/hermes") -> str | None:
    """Repo de la tarjeta según su workspace (misma regla que repo_de en kiro-runner.py). None si no es de un repo."""
    try:
        partes = Path(str(ws or "").rstrip("/")).relative_to(home).parts
    except ValueError:
        return None
    if len(partes) >= 2 and partes[0] == "Funnelchat":
        return partes[1].removesuffix("-worktrees")
    if len(partes) >= 2 and partes[0] == "repos" and partes[1] != "ro":
        return WT_REPO.get(partes[1], partes[1].removesuffix("-wt"))
    return None


def url_issue(repo: str, n: int, pr: bool = False) -> str:
    return f"https://github.com/{ORG}/{repo}/{'pull' if pr else 'issues'}/{n}"


def clasificar(titulo, clave=None, workspace=None, home: str = "/home/hermes") -> dict:
    """tipo, repo, issue e issue_url de una tarjeta, del prefijo del título, de su idempotency_key y de su workspace.

    - `[revisar nova PR#515]`: repo nova y el número es un PR, así que el enlace va a /pull/515.
    - `[impacto nova] accounts#1590`: el trabajo es en nova (repo) y el número es del repo de origen (issue_url).
    """
    t = sanear(titulo or "").strip()
    k = str(clave or "")
    de_ruta = _repo(repo_de_ruta(workspace, home))
    tipo, repo, issue, url = "otro", None, None, None

    def suelto():
        m = RE_REPO_N.search(t)
        return (_repo(m.group(1)), int(m.group(2))) if m and _repo(m.group(1)) else (None, None)

    if m := RE_T_REVISAR.match(t):
        tipo, repo, issue = "revisar", _repo(m.group(1)), int(m.group(2))
        url = url_issue(repo, issue, pr=True) if repo else None
    elif m := RE_T_IMPACTO.match(t):
        tipo, repo = "impacto", _repo(m.group(1)) or de_ruta
        origen, n = _repo(m.group(2)), m.group(3)
        if not origen and (mk := RE_K_UPSTREAM.match(k)):
            origen, n = _repo(mk.group(1)), mk.group(2)
        if origen and n:
            issue, url = int(n), url_issue(origen, int(n))
    elif m := RE_T_SPEC.match(t):
        tipo = "spec"
        if mm := re.fullmatch(rf"({REPO})#(\d+)", m.group(1).strip()):
            repo, issue = _repo(mm.group(1)), int(mm.group(2))
        elif mk := RE_K_REPO_N.match(k):
            repo, issue = _repo(mk.group(1)), int(mk.group(2))
            issue = issue if repo else None
    elif m := RE_T_PEDIDO.match(t):
        tipo, repo = "pedido", _repo(m.group(2)) or de_ruta
    elif RE_T_SENTRY.match(t):
        tipo, repo = "sentry", de_ruta
    elif m := RE_T_PR.match(t):
        repo, issue = _repo(m.group(1)), int(m.group(2))
        url = url_issue(repo, issue, pr=True) if repo else None
    elif m := RE_T_ISSUE.match(t):
        tipo, repo, issue = "issue", _repo(m.group(1)), int(m.group(2))
    elif m := RE_T_PUNTO.match(t):
        repo, resto = _repo(m.group(1)), m.group(2).strip().lower()
        tipo = "roadmap" if resto == "roadmap" else "sentry" if resto == "sentry" else "otro"
        if mm := re.fullmatch(rf"({REPO})#(\d+)", m.group(2).strip()):   # [frontend-library · accounts#1308]
            origen = _repo(mm.group(1))
            if origen:
                tipo, issue, url = "issue", int(mm.group(2)), url_issue(origen, int(mm.group(2)))
    else:
        if k.startswith("nova-upstream-"):
            tipo = "impacto"
        elif k.startswith("spec-"):
            tipo = "spec"
        elif k.startswith(("nova-review-", "rev-")):
            tipo = "revisar"
        elif k.startswith("roadmap-"):
            tipo = "roadmap"
        elif re.match(r"^pedido-\d+", k):
            tipo = "pedido"
        elif k.startswith("issue-"):
            tipo = "issue"
        repo, issue = suelto()
        if not repo and (mk := RE_K_REPO_N.match(k)):
            repo, issue = _repo(mk.group(1)), int(mk.group(2))
            issue = issue if repo else None
    if repo is None:
        repo = de_ruta
        if url is None:
            issue = None   # un número sin repo reconocible no sirve de nada
    if url is None and repo and issue is not None and tipo != "impacto":
        url = url_issue(repo, issue)
    if url is None:
        issue = None
    return {"tipo": tipo, "repo": repo, "issue": issue, "issue_url": url}


def vps_por_reparto(titulo, workspace, creado, reparto, home: str = "/home/hermes") -> str | None:
    """A qué VPS le toca la tarjeta según state/reparto.json: la misma regla que dueno() y compartida() del runner."""
    if not isinstance(reparto, dict) or not reparto.get("principal"):
        return None
    repo = repo_de_ruta(workspace, home)
    if str(titulo or "").startswith(DEL_PRINCIPAL) or repo is None:
        return reparto["principal"]
    try:
        c0 = float(creado or 0)
        periodos = sorted((c for c in reparto.get("compartir") or [] if c0 and c0 >= float(c.get("desde") or 0)),
                          key=lambda c: float(c.get("desde") or 0))
    except (TypeError, ValueError, AttributeError):
        periodos = []
    for c in reversed(periodos):
        hosts = (c.get("repos") or {}).get(repo)
        if hosts:
            hosts = hosts if isinstance(hosts, list) else [hosts]
            return hosts[int(hashlib.sha1(str(titulo or "").encode()).hexdigest(), 16) % len(hosts)]
    return (reparto.get("repos") or {}).get(repo) or reparto.get("resto") or reparto["principal"]


def vps_de(autor_runner, titulo, workspace, creado, reparto, home: str = "/home/hermes") -> str | None:
    """VPS de la tarjeta. `claim_lock` NO sirve (siempre dice jerry-2): manda el autor del último comentario del runner
    (`kiro-runner` = el principal, `kiro-runner-jerry-N` = ese satélite) y, si no hay, la regla de reparto."""
    a = str(autor_runner or "")
    if a == "kiro-runner":
        return (reparto.get("principal") if isinstance(reparto, dict) else None) or "jerry-2"
    if (m := re.fullmatch(r"kiro-runner-(jerry-\d{1,2})", a)):
        return m.group(1)
    return vps_por_reparto(titulo, workspace, creado, reparto, home)


def proyectar_merge(e, aprobado: bool = False) -> dict | None:
    """Lo que la Torre necesita de una entrada de merge-auto.json."""
    if not isinstance(e, dict):
        return None
    lista = lambda v: v if isinstance(v, list) else []
    return {
        "estado": limpiar(e.get("estado"), 30),
        "nivel": limpiar(e.get("nivel"), 20),
        "ok_juan": bool(e.get("ok_juan")) or aprobado,
        "deploy": limpiar(e.get("deploy"), 300),
        "merged_at": iso(e.get("merged_at")),
        "espera": [cortar(sanear(x), 40) for x in (lista(e.get("espera")) or lista(e.get("despues_de")))[:20]],
        "motivos": [limpiar(x, 300) for x in (lista(e.get("motivos_gate")) + lista(e.get("motivos_revisar")))[:10]],
    }


def pr_de(entrada_merge, resultado) -> str | None:
    """PR de la tarjeta: primero merge-auto.json[id].pr; si no, la primera URL /pull/ del resultado."""
    pr = entrada_merge.get("pr") if isinstance(entrada_merge, dict) else None
    if isinstance(pr, str) and RE_PR_CUALQUIERA.fullmatch(pr):
        return pr
    m = RE_PR_CUALQUIERA.search(resultado or "")
    return m.group(0) if m else None


def armar_tarjeta(fila, agregados, ultimo, autor_runner, reparto, merge, aprobados, home: str = "/home/hermes") -> dict:
    """Fila de `tasks` -> tarjeta del lote. Siempre con TODAS las claves: el servidor hace upsert por trozos y una clave
    que falte en una fila de un trozo se guardaría como NULL."""
    (tid, titulo, cuerpo, asignado, estado, prioridad, creado, iniciado, terminado, ws, resultado, clave, block_kind) = fila
    bloqueos, movido = agregados or (0, None)
    em = merge.get(tid) if isinstance(merge, dict) else None
    pr = pr_de(em, resultado)
    c = clasificar(titulo, clave, ws, home)
    return {
        "id": tid,
        "titulo": limpiar(titulo or "(sin título)", 600),
        "estado": cortar(sanear(estado or "?"), 30),
        "prioridad": prioridad if isinstance(prioridad, int) else None,
        "asignado": limpiar(asignado, 80),
        "tipo": c["tipo"],
        "repo": c["repo"],
        "issue": c["issue"],
        "issue_url": c["issue_url"],
        "pr_url": pr if pr and len(pr) <= 300 else None,
        "vps": vps_de(autor_runner, titulo, ws, creado, reparto, home),
        "block_kind": limpiar(block_kind, 60),
        "bloqueos": int(bloqueos or 0),
        "creado_at": iso(creado),
        "iniciado_at": iso(iniciado),
        "terminado_at": iso(terminado),
        "movido_at": iso(movido) or iso(terminado) or iso(iniciado) or iso(creado),
        "cuerpo": limpiar(cuerpo, CUERPO_MAX),
        "resultado": limpiar(resultado, RESULTADO_MAX),
        "ultimo_comentario": limpiar(ultimo[1], ULTIMO_MAX) if ultimo else None,
        "ultimo_comentario_at": iso(ultimo[2]) if ultimo else None,
        "merge": proyectar_merge(em, bool(pr and pr in aprobados)),
        "clave": limpiar(clave, 200),
    }


def datos_evento(payload) -> dict | None:
    if payload is None or payload == "":
        return None
    try:
        d = json.loads(payload) if isinstance(payload, str) else payload
    except ValueError:
        return {"texto": limpiar(payload, 2000)}
    if not isinstance(d, dict):
        return {"valor": limpiar_obj(d, 2000)}
    return recortar_obj(limpiar_obj(d, 2000), 6000)


# ───────────────────────────── lectores incrementales y lotes ─────────────────────────────

def leer_jsonl(ruta, pos: int, tope_bytes: int = 4_000_000):
    """Lee un .jsonl que solo crece, desde el desplazamiento `pos` (bytes).

    Devuelve (lineas, nueva_pos, reinicio): lineas = [(desplazamiento, objeto)]. La posición solo avanza hasta el último
    salto de línea (una línea a medio escribir se lee en la vuelta siguiente). Si el archivo se achicó (lo rotaron),
    empieza de cero y avisa con reinicio=True. Tolera líneas rotas y bytes nulos.
    """
    try:
        tam = os.path.getsize(ruta)
    except OSError:
        return [], pos, False
    reinicio = tam < pos
    if reinicio:
        pos = 0
    if tam == pos:
        return [], pos, reinicio
    with open(ruta, "rb") as f:
        f.seek(pos)
        datos = f.read(tope_bytes)
    fin = datos.rfind(b"\n")
    if fin < 0:
        # ni una línea completa: o se está escribiendo, o es una línea más larga que el tope (se salta)
        return [], (pos + len(datos) if len(datos) >= tope_bytes else pos), reinicio
    lineas, des = [], pos
    for cruda in datos[: fin + 1].split(b"\n")[:-1]:
        aqui, des = des, des + len(cruda) + 1
        txt = cruda.replace(b"\x00", b"").decode("utf-8", "replace").strip()
        if not txt:
            continue
        try:
            o = json.loads(txt)
        except ValueError:
            continue
        if isinstance(o, dict):
            lineas.append((aqui, o))
    return lineas, pos + fin + 1, reinicio


def _peso(o) -> int:
    return len(json.dumps(o, ensure_ascii=False).encode("utf-8")) + 2


def partir_lotes(bloques: dict, cabecera: dict | None = None, tope_bytes: int = LOTE_BYTES, topes: dict | None = None) -> list:
    """Reparte los bloques en lotes que respetan el tope de bytes y los topes por lista del esquema.

    `condiciones` y `prs` van enteros en un solo lote (el servidor cierra lo que falte en esa misma llamada). Las tarjetas
    van primero para que sus eventos y comentarios nunca lleguen antes que ellas.
    """
    topes = topes or TOPES
    base = (_peso(cabecera) if cabecera is not None else 0) + 200   # la cabecera y los nombres de los bloques también pesan
    lotes, actual, usado = [], {}, base

    def cerrar():
        nonlocal actual, usado
        if actual:
            lotes.append(actual)
        actual, usado = {}, base

    def agregar(nombre, item, lista=True, clave=None):
        nonlocal usado
        p = _peso(item) + (len(clave.encode("utf-8")) + 4 if clave else 0)
        lleno = lista and nombre in actual and len(actual[nombre]) >= topes.get(nombre, 10 ** 9)
        if actual and (usado + p > tope_bytes or lleno):
            cerrar()
        if clave is not None:
            actual.setdefault(nombre, {})[clave] = item
        elif lista:
            actual.setdefault(nombre, []).append(item)
        else:
            actual[nombre] = item
        usado += p

    for nombre in ("tarjetas", "eventos", "comentarios", "fotos", "avisos", "actividad", "propuestas"):
        for item in bloques.get(nombre) or []:
            agregar(nombre, item)
    for clave, valor in (bloques.get("estados") or {}).items():
        agregar("estados", valor, clave=clave)
    for nombre in ("condiciones", "prs"):
        if bloques.get(nombre) is not None:
            agregar(nombre, bloques[nombre], lista=False)
    cerrar()
    if cabecera is not None:
        lotes = [{"puente": cabecera, **l} for l in lotes]
    return lotes


class Archivos:
    """JSON chicos de ~/pipeline/state con caché por mtime: no se vuelve a parsear lo que no cambió."""

    def __init__(self):
        self._cache: dict = {}

    def json(self, ruta, reintentos: int = 0):
        ruta = str(ruta)
        st = os.stat(ruta)
        marca = (st.st_mtime_ns, st.st_size)
        c = self._cache.get(ruta)
        if c and c[0] == marca:
            return c[1]
        ultimo = None
        for i in range(reintentos + 1):
            try:
                with open(ruta, "rb") as f:
                    d = json.loads(f.read().replace(b"\x00", b"").decode("utf-8", "replace"))
                self._cache[ruta] = (marca, d)
                return d
            except ValueError as e:   # varios emisores escriben sin archivo temporal: puede salir cortado
                ultimo = e
                time.sleep(0.3)
        raise ultimo

    def mtime(self, ruta) -> float | None:
        try:
            return os.stat(ruta).st_mtime
        except OSError:
            return None

    def texto(self, ruta, tope: int = 400) -> str | None:
        try:
            with open(ruta, "rb") as f:
                return f.read(tope * 4).decode("utf-8", "replace")[:tope]
        except OSError:
            return None


# ───────────────────────────── kanban.db (solo lectura, transacciones cortas) ─────────────────────────────

TERMINADAS = ("done", "archived")
KINDS_ESTADO = ("created", "claimed", "completed", "blocked", "unblocked", "archived", "block_loop_detected", "reclaimed",
                "promoted", "crashed", "gave_up", "rate_limited")


def trozos(lista, n):
    lista = list(lista)
    for i in range(0, len(lista), n):
        yield lista[i:i + n]


class Kanban:
    """kanban.db de hermes. Cada método abre en `mode=ro`, consulta por clave o por índice y cierra: nada queda abierto
    (una lectura larga frena el checkpoint del WAL). Nunca se lee la tabla entera ni `SELECT *` (los cuerpos pesan 17 MB)."""

    def __init__(self, ruta):
        self.ruta = str(ruta)

    def _abrir(self):
        con = sqlite3.connect("file:" + urllib.parse.quote(self.ruta) + "?mode=ro", uri=True, timeout=2.0)
        con.text_factory = lambda b: b.decode("utf-8", "replace")
        con.execute("PRAGMA query_only = ON")
        return con

    def consulta(self, sql, params=()):
        con = self._abrir()
        try:
            return con.execute(sql, tuple(params)).fetchall()
        finally:
            con.close()

    def conteo(self) -> dict:
        return {str(e): n for e, n in self.consulta("SELECT status, COUNT(*) FROM tasks GROUP BY status")}

    def estados_vivos(self) -> list:
        return [e for e in self.conteo() if e not in TERMINADAS]

    def ids_vivas(self) -> list:
        est = self.estados_vivos()
        if not est:
            return []
        return [r[0] for r in self.consulta(f"SELECT id FROM tasks WHERE status IN ({','.join('?' * len(est))})", est)]

    def mas_viejas(self) -> dict:
        est = self.estados_vivos()
        if not est:
            return {}
        q = f"SELECT status, COUNT(*), MIN(created_at) FROM tasks WHERE status IN ({','.join('?' * len(est))}) GROUP BY status"
        return {e: (n, viejo) for e, n, viejo in self.consulta(q, est)}

    def estado_de(self, tid) -> str | None:
        r = self.consulta("SELECT status FROM tasks WHERE id = ?", (tid,))
        return r[0][0] if r else None

    def primer_id(self, tabla: str, desde: float) -> int:
        """Primer id de la tabla con created_at >= desde, por bisección sobre la clave primaria (los ids crecen con el
        tiempo): unas 17 búsquedas puntuales en vez de recorrer 60.000 filas."""
        if tabla not in ("task_events", "task_comments"):
            raise ValueError(tabla)
        con = self._abrir()
        try:
            lo, hi = con.execute(f"SELECT MIN(id), MAX(id) FROM {tabla}").fetchone()
            if lo is None:
                return 1
            hi += 1
            while lo < hi:
                mid = (lo + hi) // 2
                x = con.execute(f"SELECT id, created_at FROM {tabla} WHERE id >= ? ORDER BY id LIMIT 1", (mid,)).fetchone()
                if x is None or (x[1] or 0) >= desde:
                    hi = mid
                else:
                    lo = x[0] + 1
            return lo
        finally:
            con.close()

    def eventos_desde(self, cursor: int, limite: int = 3000) -> list:
        """(id, task_id, kind, payload, created_at) con id > cursor, sin los `heartbeat`."""
        return self.consulta("SELECT id, task_id, kind, payload, created_at FROM task_events "
                             "WHERE id > ? AND kind <> 'heartbeat' ORDER BY id LIMIT ?", (cursor, limite))

    def comentarios_desde(self, cursor: int, limite: int = 1500) -> list:
        return self.consulta(f"SELECT id, task_id, author, substr(body, 1, {COMENTARIO_MAX + 200}), created_at "
                             "FROM task_comments WHERE id > ? ORDER BY id LIMIT ?", (cursor, limite))

    def tarjetas(self, ids) -> list:
        """[(fila, (bloqueos, movido_at), (autor, cuerpo, ts) del último comentario, autor del último comentario del runner)]"""
        out = []
        kq = ",".join(f"'{k}'" for k in KINDS_ESTADO)
        for tr in trozos(sorted(set(ids)), 300):
            q = ",".join("?" * len(tr))
            con = self._abrir()
            try:
                filas = con.execute(
                    f"SELECT id, title, substr(body, 1, {CUERPO_MAX + 200}), assignee, status, priority, created_at, started_at, "
                    f"completed_at, workspace_path, substr(result, 1, {RESULTADO_MAX + 200}), idempotency_key, block_kind "
                    f"FROM tasks WHERE id IN ({q})", tr).fetchall()
                agg = {r[0]: (r[1], r[2]) for r in con.execute(
                    f"SELECT task_id, SUM(kind = 'blocked'), MAX(CASE WHEN kind IN ({kq}) THEN created_at END) "
                    f"FROM task_events WHERE task_id IN ({q}) AND kind <> 'heartbeat' GROUP BY task_id", tr)}
                ult = {r[0]: (r[1], r[2], r[3]) for r in con.execute(
                    f"SELECT task_id, author, substr(body, 1, {ULTIMO_MAX + 200}), created_at FROM task_comments WHERE id IN "
                    f"(SELECT MAX(id) FROM task_comments WHERE task_id IN ({q}) GROUP BY task_id)", tr)}
                aut = {r[0]: r[1] for r in con.execute(
                    f"SELECT task_id, author FROM task_comments WHERE id IN (SELECT MAX(id) FROM task_comments "
                    f"WHERE task_id IN ({q}) AND author LIKE 'kiro-runner%' GROUP BY task_id)", tr)}
            finally:
                con.close()
            out.extend((f, agg.get(f[0]), ult.get(f[0]), aut.get(f[0])) for f in filas)
        return out

    def runs_en_curso(self) -> tuple[list, dict]:
        """Las corridas en curso de los tres VPS (los satélites usan este mismo kanban por ssh): [(id, tarjeta, perfil,
        inicio de la corrida, título, estado, workspace, asignado, inicio de la tarjeta, creada, clave, autor del runner)]
        y el último comentario del runner de cada una {tarjeta: (autor, texto, ts)}."""
        con = self._abrir()
        try:
            runs = con.execute(
                "SELECT r.id, r.task_id, r.profile, r.started_at, t.title, t.status, t.workspace_path, t.assignee, t.started_at, "
                "t.created_at, t.idempotency_key FROM task_runs r JOIN tasks t ON t.id = r.task_id "
                "WHERE r.status = 'running' ORDER BY r.started_at LIMIT 200").fetchall()
            ids = sorted({r[1] for r in runs})
            ult = {}
            for tr in trozos(ids, 300):
                q = ",".join("?" * len(tr))
                ult.update({r[0]: (r[1], r[2], r[3]) for r in con.execute(
                    f"SELECT task_id, author, substr(body, 1, 1400), created_at FROM task_comments WHERE id IN "
                    f"(SELECT MAX(id) FROM task_comments WHERE task_id IN ({q}) AND author LIKE 'kiro-runner%' GROUP BY task_id)", tr)})
        finally:
            con.close()
        return [(*r, (ult.get(r[1]) or (None,))[0]) for r in runs], ult

    def titulos(self, ids) -> dict:
        """{id: título} de unas tarjetas (solo esa columna, por clave primaria)."""
        out = {}
        for tr in trozos(sorted(set(ids)), 300):
            out.update({r[0]: r[1] for r in self.consulta(f"SELECT id, title FROM tasks WHERE id IN ({','.join('?' * len(tr))})", tr)})
        return out

    def bloqueadas(self) -> list:
        """Tarjetas en `blocked` con el motivo y la hora de su último bloqueo."""
        con = self._abrir()
        try:
            filas = con.execute("SELECT id, title, block_kind, created_at, workspace_path FROM tasks WHERE status = 'blocked'").fetchall()
            out = []
            for tid, titulo, kind, creado, ws in filas:
                ev = con.execute("SELECT payload, created_at FROM task_events WHERE task_id = ? AND kind = 'blocked' "
                                 "ORDER BY created_at DESC LIMIT 1", (tid,)).fetchone()
                aut = con.execute("SELECT author FROM task_comments WHERE task_id = ? AND author LIKE 'kiro-runner%' "
                                  "ORDER BY created_at DESC LIMIT 1", (tid,)).fetchone()
                out.append({"id": tid, "titulo": titulo, "block_kind": kind, "creado": creado, "ws": ws,
                            "motivo": (datos_evento(ev[0]) or {}).get("reason") if ev else None,
                            "desde": ev[1] if ev else None, "autor": aut[0] if aut else None})
            return out
        finally:
            con.close()


# ───────────────────────────── condiciones (avisos que duran mientras dura la causa) ─────────────────────────────

FOTO_VIEJA_P2, FOTO_VIEJA_P1 = 300, 900
CUPO_AVISO, MEM_MIN_MB, DISCO_MAX_PCT, ERRORES_HORA = 95, 2500, 85, 10
EXTERNO_VIGENTE_S = 1800     # externos.py da por cerrado lo que lleva más de 2 × 900 s sin verse
FRENOS_QUE_AVISAN = ("stop-all", "drenar", "no-push", "solo-pedidos", "merge-auto-off")
NIVEL_ORDEN = {"critico": 0, "alto": 1, "medio": 2, "bajo": 3}
SEV_ORDEN = {"p1": 0, "juan": 1, "p2": 2, "info": 3, "ok": 4}


def cond(clave, fuente, severidad, titulo, detalle=None, ts=None, tarjeta_id=None, url=None, vps=None) -> dict:
    """Una condición. `ts` = cuándo empezó la causa (epoch o ISO); None = «desde que el puente la vio»."""
    return {"clave": clave_segura(clave), "fuente": fuente, "severidad": severidad, "titulo": limpiar(titulo, 300) or "(sin título)",
            "detalle": limpiar(detalle, 4000), "canal": None, "mencion": severidad in ("p1", "juan"),
            "tarjeta_id": tarjeta_id if tarjeta_id and RE_TARJETA.fullmatch(tarjeta_id) else None,
            "url": url if url and len(url) <= 400 else None, "vps": vps if vps and len(vps) <= 40 else None, "ts": iso(ts)}


def apodo(vps) -> str:
    return APODOS.get(vps, str(vps))


def cond_flota(fotos: dict, ahora: float, esperados=()) -> list:
    """fotos = {vps: foto}. Runner caído, foto vieja, cupos, cuentas con error, unidades caídas, memoria, disco, errores."""
    out = []
    for vps in sorted(set(fotos) | set(esperados)):
        f, ap = fotos.get(vps), apodo(vps)
        if not isinstance(f, dict):
            out.append(cond(f"flota:{vps}:foto", "flota", "p1", f"{ap}: no hay foto de estado",
                            "El VPS figura en el reparto pero no dejó su foto en state/flota. Revisar el timer jerry-estado.", vps=vps))
            continue
        visto = max(a_epoch(f.get("ts")) or 0, a_epoch(f.get("recibido")) or 0)
        edad = ahora - visto
        if edad > FOTO_VIEJA_P2:
            out.append(cond(f"flota:{vps}:foto", "flota", "p1" if edad > FOTO_VIEJA_P1 else "p2",
                            f"{ap}: la foto de estado lleva más de {'15' if edad > FOTO_VIEJA_P1 else '5'} min sin llegar",
                            f"Última foto: {iso(visto)}. El timer jerry-estado manda una por minuto.", ts=visto + 60, vps=vps))
        # Solo el principal y los VPS del reparto corren kiro-runner; los talleres de encargos (jerry-5, Jerry 1.0) no.
        if edad <= FOTO_VIEJA_P1 and not f.get("runner") and (not esperados or vps in esperados):
            out.append(cond(f"flota:{vps}:runner", "flota", "p1", f"{ap}: el runner está caído",
                            "La foto no encuentra el proceso kiro-runner.py: este VPS no toma tarjetas.", vps=vps))
        cuentas = f.get("cuentas") if isinstance(f.get("cuentas"), dict) else {}
        con_error = []
        # 26-nov (sin Discord): las cuentas de Kiro ya no se vigilan desde la Torre (las maneja claude-tareas): solo Claude
        for c in cuentas.get("claude") or []:
            if not isinstance(c, dict) or not isinstance(c.get("alias"), str):
                continue
            alias = cortar(sanear(c["alias"]), 60)
            if c.get("error"):
                # Un 403 es una cuenta a la que la organización le quitó el asiento: no es un problema de este VPS (antes
                # contaba como «cuenta con error»). Lo muestra el panel de asientos y, si cambia, avisa.
                if lectura_error(c["error"]) != "sin_asiento":
                    con_error.append((f"Claude {alias}", limpiar(c["error"], 200)))
                continue   # con error el porcentaje es el último conocido: no se avisa por cupo
            altas = []
            for pct, reset, que in ((c.get("pct_5h"), c.get("reset_5h"), "de 5 h"), (c.get("pct_7d"), c.get("reset_7d"), "de 7 días")):
                vence = a_epoch(reset)
                if isinstance(pct, (int, float)) and pct >= CUPO_AVISO and not (vence and vence < ahora):
                    altas.append(f"{int(pct)} % del cupo {que}")
            if altas:
                out.append(cond(f"flota:{vps}:cupo:claude:{alias}", "flota", "p2",
                                f"{ap}: la cuenta de Claude {alias} va en {' y '.join(altas)}",
                                "Cuenta activa." if c.get("activa") else "Cuenta de reserva (no es la activa).", vps=vps))
        if con_error:
            out.append(cond(f"flota:{vps}:cuentas-error", "flota", "p2",
                            f"{ap}: {len(con_error)} cuenta{'s' if len(con_error) > 1 else ''} con error ({', '.join(n for n, _ in con_error[:6])})",
                            "\n".join(f"{n}: {e}" for n, e in con_error[:20]), vps=vps))
        caidos = [cortar(sanear(x), 80) for x in f.get("timers_caidos") or [] if isinstance(x, str)]
        if caidos:
            out.append(cond(f"flota:{vps}:timers", "flota", "p2",
                            f"{ap}: {len(caidos)} unidad{'es' if len(caidos) > 1 else ''} de systemd caída{'s' if len(caidos) > 1 else ''}",
                            ", ".join(caidos[:20]), vps=vps))
        maq = f.get("maquina") if isinstance(f.get("maquina"), dict) else {}
        mem = maq.get("mem_mb") if isinstance(maq.get("mem_mb"), dict) else {}
        disp = mem.get("disponible")
        if isinstance(disp, (int, float)) and disp < MEM_MIN_MB:
            out.append(cond(f"flota:{vps}:memoria", "flota", "p2", f"{ap}: memoria disponible bajo 2.500 MB",
                            f"Disponible: cerca de {int(round(disp, -2))} MB. Con menos de 2.500 MB el runner no arranca tareas nuevas.", vps=vps))
        disco = maq.get("disco_gb") if isinstance(maq.get("disco_gb"), dict) else {}
        tot, usado = disco.get("total"), disco.get("usado")
        if isinstance(tot, (int, float)) and isinstance(usado, (int, float)) and tot > 0 and usado / tot * 100 > DISCO_MAX_PCT:
            out.append(cond(f"flota:{vps}:disco", "flota", "p2", f"{ap}: disco sobre el 85 %",
                            f"Usado: {int(usado / tot * 100)} % ({int(usado)} de {int(tot)} GB).", vps=vps))
        rl = f.get("runner_log") if isinstance(f.get("runner_log"), dict) else {}
        eh = rl.get("errores_hora")
        if isinstance(eh, (int, float)) and eh >= ERRORES_HORA:
            ult = [x for x in rl.get("errores") or [] if isinstance(x, str)]
            out.append(cond(f"flota:{vps}:errores-runner", "flota", "p2", f"{ap}: 10 o más errores del runner en la última hora",
                            f"Errores en la última hora: {int(eh)}." + (f"\nÚltimo: {limpiar(ult[-1], 400)}" if ult else ""), vps=vps))
    return out


# ───────────────────────────── asientos de Claude (la misma regla que src/lib/ops/asientos.ts) ─────────────────────────────

ASIENTO_FOTO_MAX_S = FOTO_VIEJA_P1   # una foto de más de 15 min ya no dice nada del asiento
RE_ERR_403 = re.compile(r"\b403\b|forbidden|disabled claude subscription", re.I)
RE_ERR_401 = re.compile(r"\b401\b|unauthorized", re.I)
RE_ERR_429 = re.compile(r"\b429\b|too many requests", re.I)
LECTURA_TEXTO = {"ok": "responde", "sin_asiento": "da 403 (sin asiento)", "vencida": "da 401 (sesión vencida)",
                 "limite": "da 429 (sin dato)", "sin_dato": "sin medir (sin dato)", "otro": "da error"}


def lectura_error(error) -> str:
    """Qué dice el error de limits-watch de una cuenta de Claude: sin_asiento = 403 (la organización le quitó el
    asiento); vencida = 401 (venció la sesión de ese VPS); limite = 429 (se consultó de más: no dice nada del asiento);
    otro = cualquier otro error."""
    e = str(error)
    if RE_ERR_403.search(e):
        return "sin_asiento"
    if RE_ERR_401.search(e):
        return "vencida"
    if RE_ERR_429.search(e):
        return "limite"
    return "otro"


def lectura_cuenta(c: dict) -> str:
    """Qué dice la lectura de limits-watch de una cuenta de Claude en un VPS (la entrada entera de la foto). ok = responde:
    sin error y con algún porcentaje. sin_dato = no hay medición: la foto la trae con `sin_datos` (estado-flota.py la
    agrega así cuando la cuenta está en claude-cuentas.json y limits-watch todavía no la midió en ese VPS) o sin error y
    sin ningún porcentaje. Con error, lo que diga el error (lectura_error)."""
    if not isinstance(c, dict) or c.get("sin_datos"):
        return "sin_dato"
    if c.get("error"):
        return lectura_error(c["error"])
    return "ok" if _num(c.get("pct_5h")) is not None or _num(c.get("pct_7d")) is not None else "sin_dato"


def estado_asiento(lecturas) -> str:
    """activo si la cuenta responde en algún VPS; sin_asiento si no responde en ninguno y alguno da 403 (el asiento es
    de la cuenta: un 401, un 429 o una cuenta sin medir en otro VPS no lo desmiente); desconocido si solo hay 401, 429,
    cuentas sin medir u otros errores."""
    ls = set(lecturas)
    if "ok" in ls:
        return "activo"
    if "sin_asiento" in ls:
        return "sin_asiento"
    return "desconocido"


def _num(v) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and abs(v) != float("inf") else None


def con_cupo(cupo) -> bool:
    """El cupo trae algún porcentaje (un dict con todo en None no es un cupo)."""
    return isinstance(cupo, dict) and (_num(cupo.get("pct_5h")) is not None or _num(cupo.get("pct_7d")) is not None)


def asientos_de(fotos: dict, ahora: float) -> dict:
    """{alias: {"estado", "lecturas": {vps: lectura}, "cupo"}} con las fotos de los VPS. Las fotos de más de 15 min no
    cuentan. `cupo` = la lectura sin error y con algún porcentaje de la foto más reciente (el cupo es de la cuenta, igual
    en los tres VPS)."""
    out, cuando = {}, {}
    for vps in sorted(fotos):
        f = fotos[vps]
        if not isinstance(f, dict) or not RE_VPS.fullmatch(str(vps)):
            continue
        visto = max(a_epoch(f.get("ts")) or 0, a_epoch(f.get("recibido")) or 0)
        if ahora - visto > ASIENTO_FOTO_MAX_S:
            continue
        cuentas = f.get("cuentas") if isinstance(f.get("cuentas"), dict) else {}
        for c in cuentas.get("claude") or []:
            if not isinstance(c, dict) or not isinstance(c.get("alias"), str):
                continue
            alias = cortar(sanear(c["alias"]), 60)
            if not alias:
                continue
            a = out.setdefault(alias, {"estado": None, "lecturas": {}, "cupo": None})
            lec = lectura_cuenta(c)
            a["lecturas"][vps] = lec
            if lec == "ok" and con_cupo(c) and visto > cuando.get(alias, -1):
                cuando[alias] = visto
                a["cupo"] = {"pct_5h": _num(c.get("pct_5h")), "reset_5h": iso(c.get("reset_5h")),
                             "pct_7d": _num(c.get("pct_7d")), "reset_7d": iso(c.get("reset_7d")), "vps": vps, "ts": int(visto)}
    for a in out.values():
        a["estado"] = estado_asiento(a["lecturas"].values())
    return out


def texto_cupo(cupo: dict | None) -> str:
    if not isinstance(cupo, dict):
        return "sin lectura de cupo"
    partes = []
    for que, pct, reset in (("5 h", cupo.get("pct_5h"), cupo.get("reset_5h")), ("semana", cupo.get("pct_7d"), cupo.get("reset_7d"))):
        e = a_epoch(reset)
        partes.append(f"{que} {'?' if pct is None else int(round(pct))} %" + (f" (se renueva {fecha_corta(e)})" if e else ""))
    return " · ".join(partes)


def aviso_asiento(alias: str, antes: dict, actual: dict, cupo: dict | None, ahora: float) -> dict | None:
    """Aviso puntual de un cambio entre activo y sin_asiento. La clave lleva cuándo empezó el estado anterior: es única
    por cuenta y cambio, y si la vuelta no llega a la Torre la siguiente arma la misma (no se duplica)."""
    lecturas = actual.get("lecturas") or {}
    por_vps = ", ".join(f"{apodo(v)} {LECTURA_TEXTO.get(l, 'da error')}" for v, l in sorted(lecturas.items()))
    desde = int(antes.get("desde") or 0)
    if actual["estado"] == "activo":
        responde = [apodo(v) for v, l in sorted(lecturas.items()) if l == "ok"]
        det = f"Responde en {', '.join(responde)}. Por VPS: {por_vps}.\nCupo: {texto_cupo(cupo)}."
        return aviso(f"asiento:{alias}:recupero:{desde}", "asientos", "info", f"{alias} recuperó el asiento de Claude", ahora, det)
    ult = (f"Último cupo leído ({apodo(cupo.get('vps'))}, {fecha_corta(cupo['ts'])}): {texto_cupo(cupo)}."
           if isinstance(cupo, dict) and cupo.get("ts") else "No hay una lectura de cupo anterior.")
    det = f"Ningún VPS responde con esta cuenta. Por VPS: {por_vps}.\n{ult}"
    return aviso(f"asiento:{alias}:perdio:{desde}", "asientos", "p2", f"{alias} perdió el asiento de Claude", ahora, det)


def avance_asientos(previo: dict | None, actual: dict, ahora: float) -> tuple[dict, list]:
    """Compara el estado guardado ({alias: {estado, desde, cupo}}) con el de las fotos. Devuelve (nuevo guardado, avisos).
    Sin nada guardado de una cuenta solo se guarda (la primera vez no avisa). Desconocido (401, 429, otro error) no
    cambia lo guardado: un aviso sale solo cuando una cuenta pasa de activo a sin_asiento o al revés."""
    nuevo = {k: x for k, x in (previo or {}).items() if isinstance(x, dict)}   # las que hoy no aparecen quedan como estaban
    avisos = []
    for alias, a in sorted(actual.items()):
        antes = nuevo.get(alias)
        cupo = a.get("cupo") if con_cupo(a.get("cupo")) else (antes or {}).get("cupo")   # sin números no pisa el cupo bueno
        if a["estado"] not in ("activo", "sin_asiento"):
            if antes:
                nuevo[alias] = {**antes, "cupo": cupo}
            continue
        if antes and antes.get("estado") != a["estado"]:
            if (av := aviso_asiento(alias, antes, a, cupo, ahora)):
                avisos.append(av)
            nuevo[alias] = {"estado": a["estado"], "desde": int(ahora), "cupo": cupo}
        else:
            nuevo[alias] = {"estado": a["estado"], "desde": int((antes or {}).get("desde") or ahora), "cupo": cupo}
    return nuevo, avisos


def estado_asientos_publico(guardado: dict, actual: dict) -> dict:
    """Lo que se sube a ops_estado («asientos»): el estado guardado y, de las cuentas que hoy no responden en ningún VPS,
    el último cupo leído con su hora. Sin horas que cambien cada minuto: solo se sube cuando algo cambia."""
    out = {}
    for alias, g in sorted(guardado.items()):
        responde = (actual.get(alias) or {}).get("estado") == "activo"
        out[alias] = {"estado": g.get("estado"), "ultimo_ok": None if responde else g.get("cupo")}
    return out


def alarmas_activas(d: dict) -> list:
    al = d.get("alarmas") if isinstance(d, dict) else None
    if not isinstance(al, dict):
        raise ValueError("centinela-alarmas.json sin «alarmas»")
    return sorted(((n, a) for n, a in al.items() if isinstance(a, dict) and a.get("estado") == "ALARM"),
                  key=lambda x: (str(x[1].get("sev")) != "P1", x[0]))


def cond_alarmas(d: dict) -> list:
    return [cond(f"alarma:{n}", "alarmas", "p1" if str(a.get("sev")).upper() == "P1" else "p2", f"AWS: {n} en alarma",
                 f"Severidad {a.get('sev') or '?'} en centinela-alarmas (CloudWatch).", ts=a.get("alarma_desde"))
            for n, a in alarmas_activas(d)]


def vigia_caidos(d: dict) -> list:
    if not isinstance(d, dict):
        raise ValueError("vigia-prod.json ilegible")
    return [(n, s) for n, s in sorted(d.items())
            if isinstance(s, dict) and not n.startswith("_") and (s.get("caido_desde") or (s.get("fallos") or 0) >= 2)]


def cond_vigia(d: dict) -> list:
    # `motivo` conserva el último fallo histórico: solo se muestra con el servicio caído
    return [cond(f"vigia:{n}", "vigia", "p1", f"Caído en producción: {n}",
                 f"El vigía lleva {s.get('fallos') or 0} chequeos fallidos seguidos." + (f" Motivo: {s.get('motivo')}" if s.get("motivo") else ""),
                 ts=s.get("caido_desde")) for n, s in vigia_caidos(d)]


def externos_vigentes(d: dict, ahora: float) -> list:
    if not isinstance(d, dict):
        raise ValueError("externos.json ilegible")
    out = []
    for k, h in d.items():
        if not isinstance(h, dict) or re.search(r"@\d+$", k):   # «clave@inicio» = un episodio ya cerrado
            continue
        visto = a_epoch(h.get("visto"))
        if visto and ahora - visto <= EXTERNO_VIGENTE_S:
            out.append((k, h))
    return sorted(out, key=lambda x: (x[1].get("nivel") != "rojo", a_epoch(x[1].get("desde")) or 0))


def cond_externos(d: dict, ahora: float) -> list:
    return [cond(f"externo:{k}", "externos", "p1" if h.get("nivel") == "rojo" else "p2",
                 f"Causa externa: {h.get('texto') or k}", f"Fuente: {h.get('fuente') or '?'} · {k}", ts=h.get("desde"))
            for k, h in externos_vigentes(d, ahora)]


def cond_tarjetas(bloqueadas: list, reparto=None, home: str = "/home/hermes") -> list:
    return [cond(f"tarjeta:{b['id']}:bloqueada", "tarjetas", "juan", f"Bloqueada: {b.get('titulo') or b['id']}",
                 b.get("motivo") or "Sin motivo anotado en el kanban.", ts=b.get("desde"), tarjeta_id=b["id"],
                 vps=vps_de(b.get("autor"), b.get("titulo"), b.get("ws"), b.get("creado"), reparto, home))
            for b in bloqueadas if RE_TARJETA.fullmatch(str(b.get("id")))]


def cond_merge(merge: dict, aprobados=(), abiertos=None) -> list:
    """PRs en `humano` (espera a una persona; los críticos primero) y en `deploy_fallo`. Una condición por URL.
    `abiertos`: URLs en minúsculas de los PRs abiertos de la org (de cualquier autor) según la última búsqueda completa de GitHub, o None."""
    vistos, filas = set(), []
    for clave, e in merge.items():
        if not isinstance(e, dict) or e.get("estado") not in ("humano", "deploy_fallo"):
            continue
        url = e.get("pr")
        if not isinstance(url, str) or not RE_PR_CUALQUIERA.fullmatch(url) or (url, e["estado"]) in vistos:
            continue
        # 26-nov (cola de la Torre): merge-auto puede dejar en `humano` un PR ya mergeado. Con la lista completa de PRs abiertos,
        # un `humano` que no está abierto no avisa. Sin lista completa, o un PR de otra org (la búsqueda no lo cubre): como antes.
        if e["estado"] == "humano" and abiertos is not None and RE_PR.fullmatch(url) and url.lower() not in abiertos:
            continue
        vistos.add((url, e["estado"]))
        filas.append((NIVEL_ORDEN.get(e.get("nivel"), 4), clave, e, url))
    out = []
    for _, clave, e, url in sorted(filas, key=lambda x: (x[0], x[1])):
        titulo, nivel = e.get("titulo") or url, e.get("nivel") or "sin nivel"
        tid = clave if RE_TARJETA.fullmatch(clave) else None
        if e["estado"] == "humano":
            motivos = [str(x) for x in (e.get("motivos_gate") or []) + (e.get("motivos_revisar") or []) if x][:6]
            det = f"Nivel de riesgo: {nivel}." + (f"\nMotivos: {'; '.join(motivos)}" if motivos else "")
            if url in aprobados:
                det += "\nYa tiene aprobación en ok-juan-prs.json: merge-auto lo toma en su próxima pasada."
            out.append(cond(f"merge:{url}:humano", "merge", "juan",
                            ("Crítico · " if e.get("nivel") == "critico" else "") + f"PR espera a una persona: {titulo}",
                            det, tarjeta_id=tid, url=url))
        else:
            out.append(cond(f"merge:{url}:deploy_fallo", "merge", "p2", f"Falló el deploy: {titulo}",
                            f"Nivel de riesgo: {nivel}.\n{e.get('deploy') or ''}", ts=e.get("merged_at"), tarjeta_id=tid, url=url))
    return out


def proyectar_specs(d: dict) -> dict:
    """De specs.json (9 MB) solo lo que la Torre usa: conteo por estado, las que esperan a una persona y, para los ciclos,
    de qué issue es cada tarjeta y lo poco que hace falta de cada spec (título, estado, tarjetas, PRs, quién lo reportó)."""
    specs = d.get("specs") if isinstance(d, dict) else None
    if not isinstance(specs, dict):
        raise ValueError("specs.json sin «specs»")
    conteo, esperan, tarjetas, metas, claves = {}, [], {}, {}, {}
    for k, s in specs.items():
        if not isinstance(s, dict):
            continue
        st = str(s.get("status") or "?")
        conteo[st] = conteo.get(st, 0) + 1
        claves[sanear(k)] = st   # para las órdenes spec.decidir y spec.responder: la spec tiene que existir
        if (clave := normalizar_clave(k)):
            meta = meta_spec(s, k)
            metas[clave] = meta
            for tid in [meta["card"], *meta["impl"]]:
                if tid:
                    tarjetas[tid] = clave
        if st in ("aclarar", "aprobar"):
            pregs = [t for t in map(texto_pregunta, s.get("preguntas") if isinstance(s.get("preguntas"), list) else []) if t][:5]
            n, ver = str(s.get("n") or ""), s.get("version")
            esperan.append({"clave": sanear(k), "status": st, "titulo": limpiar(s.get("title") or k, 260),
                            "url": s.get("url") if isinstance(s.get("url"), str) and s["url"].startswith("https://") else None,
                            "desde": a_epoch(s.get("po_at")) or a_epoch(s.get("at")),
                            "tarjeta": s.get("card") if isinstance(s.get("card"), str) else None,
                            "resumen": limpiar(s.get("resumen"), 1200), "preguntas": [limpiar(p, 1200) for p in pregs],
                            # lo que la Torre necesita para decidir sin abrir Discord: su conversación (hilo), de qué es y la
                            # spec que escribió el PO (sin correos ni teléfonos)
                            "hilo": hilo_de_spec(k, s), "tipo": cortar(sanear(s["tipo"]), 30) if isinstance(s.get("tipo"), str) else None,
                            "repo": _repo(s.get("repo")), "issue": int(n) if n.isdigit() and len(n) <= 7 else None,
                            "ui": s.get("ui") is True, "version": ver if isinstance(ver, int) and not isinstance(ver, bool) else None,
                            "texto": texto_novedad(s.get("spec"), SPEC_TEXTO_MAX) or None})
    esperan.sort(key=lambda x: (x["desde"] or 0, x["clave"]))
    return {"conteo": conteo, "total": len(specs), "esperan": esperan, "tarjetas": tarjetas, "metas": metas, "claves": claves}


def specs_publico(proy: dict, tope: int = 60) -> dict:
    """Estado «specs»: el conteo por estado y las que esperan a una persona (las más viejas primero), con su hilo."""
    return {"total": proy["total"], "por_estado": proy["conteo"], "esperan_total": len(proy["esperan"]),
            "esperan": [{**s, "desde": iso(s["desde"])} for s in proy["esperan"][:tope]]}


def cond_specs(proy: dict, tope: int = 60) -> list:
    esperan = proy["esperan"]
    out = []
    for s in esperan[:tope]:
        aclarar = s["status"] == "aclarar"
        det = (s.get("resumen") or "") + ("\nPreguntas:\n- " + "\n- ".join(s["preguntas"]) if s.get("preguntas") else "")
        out.append(cond(f"spec:{s['clave']}:{s['status']}", "specs", "juan",
                        ("Spec con preguntas: " if aclarar else "Spec para aprobar: ") + s["titulo"],
                        det.strip() or None, ts=s.get("desde"), tarjeta_id=s.get("tarjeta"), url=s.get("url")))
    if len(esperan) > tope:
        out.append(cond("specs:resumen", "specs", "juan", f"Hay {len(esperan)} specs esperando a una persona",
                        f"Se muestran las {tope} más viejas; quedan {len(esperan) - tope} más recientes sin listar."))
    return out


def cond_frenos(frenos: dict) -> list:
    return [cond(f"freno:{n}", "frenos", "p2", f"Freno puesto: {n}",
                 (frenos[n].get("efecto") or "") + (f"\nNota: {frenos[n]['nota']}" if frenos[n].get("nota") else ""),
                 ts=frenos[n].get("desde"))
            for n in FRENOS_QUE_AVISAN if (frenos.get(n) or {}).get("activo")]


# (nombre, archivo relativo a ~/pipeline, campo con la última corrida o None = mtime, máximo sin correr en s, frenos que lo apagan)
VIGILANTES = (
    ("vigia-prod", "state/vigia-prod.json", "_ultima", 600, ()),
    ("centinela-alarmas", "state/centinela-alarmas.json", "_ultima", 600, ()),
    ("centinela-aws", "state/centinela-aws.json", "_ultima", 1500, ()),
    ("salud-mensajeria", "state/salud-mensajeria.json", "_ultima", 5400, ()),
    ("verificar-prod", "logs/verificar-prod.log", None, 1800, ()),
    ("github-watch", "state/github-watch.json", None, 1800, ("stop-all",)),
    ("pedidos-watch", "state/pedidos-tiempos.jsonl", None, 1800, ("stop-all",)),
    ("merge-auto", "state/merge-auto.json", None, 7200, ("stop-all", "merge-auto-off")),
    ("limits-watch", "state/limits.json", None, 2400, ()),
    ("guardian", "state/cpu-creditos.json", None, 900, ()),
    ("autoreparar", "logs/autoreparar.log", None, 3600, ()),
)


def cond_vigilantes(lecturas: list, ahora: float, frenos_activos=()) -> list:
    """lecturas = [(nombre, ultima_epoch|None, falla|None, maximo_s, apagan)]: sin correr demasiado o fallando."""
    out = []
    for nombre, ultima, falla, maximo, apagan in lecturas:
        if any(f in frenos_activos for f in apagan):
            continue
        if ultima is None:
            out.append(cond(f"vigilante:{nombre}:parado", "vigilantes", "p2", f"Vigilante sin estado: {nombre}",
                            "No encuentro su archivo de estado: no sé cuándo corrió por última vez."))
        elif ahora - ultima > maximo:
            out.append(cond(f"vigilante:{nombre}:parado", "vigilantes", "p2", f"Vigilante parado: {nombre}",
                            f"Última corrida: {iso(ultima)}. Debería correr al menos cada {maximo // 60} min.", ts=ultima + maximo))
        if isinstance(falla, dict) and (falla.get("n") or 0) >= 3:
            desde = a_epoch(falla.get("desde"))
            out.append(cond(f"vigilante:{nombre}:falla", "vigilantes", "p2", f"Vigilante fallando: {nombre}",
                            f"Lleva fallando desde {iso(desde) or falla.get('desde') or '?'}: está ciego hasta que se arregle.", ts=desde))
    return out


def acotar_condiciones(activas: list, tope: int = TOPE_CONDICIONES) -> list:
    if len(activas) <= tope:
        return activas
    orden = sorted(activas, key=lambda a: SEV_ORDEN.get(a["severidad"], 9))
    return orden[: tope - 1] + [cond("puente:condiciones-recortadas", "puente", "p2",
                                     f"Hay {len(activas)} avisos abiertos y solo se muestran {tope - 1}",
                                     "El esquema acepta 600 condiciones por lote: se dejaron fuera las menos graves.")]


# ───────────────────────────── avisos puntuales y actividad ─────────────────────────────

RESULTADO_VERIFICADO = {"verificado": "se ve en producción", "no_aparece": "NO aparece en producción",
                        "sin_superficie": "sin superficie para comprobar desde afuera", "error": "no se pudo comprobar"}


def titulo_actividad(d: dict) -> str:
    ev, t = str(d.get("evento") or "?"), str(d.get("titulo") or "").strip()
    if ev == "produccion":
        s = f"En producción: {t or d.get('pr') or '?'}"
    elif ev == "deploy_fallo":
        s = f"Falló el deploy: {t or d.get('pr') or '?'}"
    elif ev == "verificado":
        m = re.search(r"/([^/]+)/pull/(\d+)$", str(d.get("pr") or ""))
        que = f"{m.group(1)} PR #{m.group(2)}" if m else str(d.get("repo") or "?")
        s = f"Verificación de {que}: {RESULTADO_VERIFICADO.get(d.get('resultado'), d.get('resultado') or '?')}"
    elif ev == "hallazgo":
        s = f"Hallazgo ({d.get('fuente') or '?'}): {t or '?'}"
    elif ev == "req_finalizado":
        s = f"Requerimiento terminado: {t or d.get('spec') or '?'}"
    else:
        s = f"{ev}: {t}" if t else ev
    return limpiar(s, 400)


def actividad_de(des: int, d: dict, prefijo: str = "prod") -> dict | None:
    ts = iso(d.get("ts")) or iso(d.get("fecha"))
    if not ts:
        return None
    return {"uid": f"{prefijo}:{des}", "tipo": cortar(sanear(d.get("evento") or "?"), 40), "ts": ts,
            "titulo": titulo_actividad(d), "datos": recortar_obj(limpiar_obj(d, 600), 2000)}


def aviso(clave, fuente, severidad, titulo, ts, detalle=None, canal=None, mencion=False, tarjeta_id=None, url=None, vps=None) -> dict | None:
    t = iso(ts)
    if not t:
        return None
    return {"clave": clave_segura(clave), "fuente": cortar(sanear(fuente or "puente"), 40) or "puente",
            "severidad": severidad if severidad in SEV_ORDEN else "info", "titulo": limpiar(titulo, 300) or "(sin título)",
            "detalle": limpiar(detalle, 4000), "canal": limpiar(canal, 60), "mencion": bool(mencion),
            "tarjeta_id": tarjeta_id if tarjeta_id and RE_TARJETA.fullmatch(str(tarjeta_id)) else None,
            "url": url if isinstance(url, str) and url.startswith("https://") and len(url) <= 400 else None,
            "vps": vps if isinstance(vps, str) and len(vps) <= 40 else None, "ts": t}


def aviso_de_produccion(des: int, d: dict, prefijo: str = "prod") -> dict | None:
    """Los `hallazgo` y `deploy_fallo` de produccion.jsonl como avisos puntuales. produccion.jsonl no guarda la severidad:
    se deduce (P1 de los centinelas y caídas del vigía = p1; el resto, p2)."""
    ev = d.get("evento")
    if ev == "hallazgo":
        t, fuente = str(d.get("titulo") or "Hallazgo"), str(d.get("fuente") or "hallazgo")
        sev = "p1" if ("centinela-P1" in t or fuente == "vigia" or t.startswith("Caído")) else "p2"
        det = "\n".join(x for x in (d.get("detalle"), f"Acción: {d['accion']}" if d.get("accion") else None,
                                    f"Impacto: {d['impacto']}" if d.get("impacto") else None) if x)
        return aviso(f"{prefijo}:{des}", fuente, sev, t, d.get("ts"), det or None, canal="infra", mencion=sev == "p1")
    if ev == "deploy_fallo":
        return aviso(f"{prefijo}:{des}", "merge-auto", "p2", f"Falló el deploy: {d.get('titulo') or d.get('pr') or '?'}",
                     d.get("ts"), str(d.get("deploy") or "") or None, canal="infra", tarjeta_id=d.get("tarjeta"), url=d.get("pr"))
    return None


def aviso_de_evento(ev, tarjeta: dict | None) -> dict | None:
    """Un aviso por tarjeta que termina (ok, «Listo: …») o se bloquea (juan; `info` si el bloqueo es pasajero)."""
    eid, tid, kind, payload, creado = ev
    if kind not in ("completed", "blocked") or not RE_TARJETA.fullmatch(str(tid)):
        return None
    t = tarjeta or {}
    titulo, datos = t.get("titulo") or tid, datos_evento(payload) or {}
    if kind == "completed":
        resumen = datos.get("summary") if isinstance(datos.get("summary"), str) else None
        m = RE_PR_CUALQUIERA.search(resumen or "")
        return aviso(f"tarjeta:{tid}:listo:{eid}", "tarjetas", "ok", f"Listo: {titulo}", creado, resumen, canal="listos",
                     tarjeta_id=tid, url=t.get("pr_url") or (m.group(0) if m else None), vps=t.get("vps"))
    pasajero = t.get("block_kind") == "transient"
    return aviso(f"tarjeta:{tid}:bloqueada:{eid}", "tarjetas", "info" if pasajero else "juan",
                 ("Bloqueo pasajero: " if pasajero else "Bloqueada: ") + titulo, creado,
                 datos.get("reason") if isinstance(datos.get("reason"), str) else None, canal="bloqueados",
                 mencion=not pasajero, tarjeta_id=tid, vps=t.get("vps"))


# ───────────────────────────── novedades: el diario de lo que antes iba a Discord ─────────────────────────────

NOVEDADES_BYTES_VUELTA = 1_500_000         # la carga inicial (el diario entero) se reparte en varias vueltas
NOVEDADES_POR_VUELTA = TOPES["actividad"]  # y nunca más líneas que las que caben en un lote de actividad
NOVEDAD_TEXTO_MAX = 4000
RE_NOVEDAD_ID = re.compile(r"[A-Za-z0-9_-]{6,80}")
RE_HILO = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:#\-]{0,199}")   # spec:accounts#1887, reunion:<carpeta>, pedido:4, h_<uuid>…
RE_TEMA = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}")
RE_DISCORD_HORA = re.compile(r"<t:(\d{9,11})(?::[tTdDfFR])?>")
# Números largos que no son teléfonos: la hora de las carpetas de reuniones y encargos («1126-195900-qqc-bcde-fgc») y los
# ids de Sentry («sentry:issue-7861345396»). Solo ese tramo: lo que siga (un teléfono pegado al id) se sigue tachando.
RE_NUMERO_DE_ID = re.compile(r"\b\d{4}-\d{4,6}(?=-[a-z])|(?<=issue-)\d{6,13}\b|(?<=inv-)\d{6,13}\b")
# RE_CORREO, pero solo desde el comienzo de cada palabra y sin volver atrás: con una palabra larga sin espacios (una URL, un
# base64) RE_CORREO prueba desde cada letra (cuadrático: 8.000 letras = 5 ms por texto). Encuentra lo mismo.
RE_CORREO_RAPIDO = re.compile(r"(?<![\w.+\-])[\w.+\-]++@[\w\-]++\.[\w.\-]+")


def sin_contacto_texto(s: str) -> str:
    """sin_contacto para textos largos (las novedades): igual tacha correos y teléfonos de 9 dígitos o más, pero deja los
    números de los ids conocidos (RE_NUMERO_DE_ID), que en el diario aparecen a cada rato."""
    if "@" in s:
        s = RE_CORREO_RAPIDO.sub("[correo]", s)
    ids = [m.span() for m in RE_NUMERO_DE_ID.finditer(s)]

    def tel(m):
        if sum(c.isdigit() for c in m.group(0)) < 9 or any(a <= m.start() and m.end() <= b for a, b in ids):
            return m.group(0)
        return "[teléfono]"
    return RE_TELEFONO.sub(tel, s)


def texto_novedad(s, tope: int = NOVEDAD_TEXTO_MAX) -> str:
    """El texto de una novedad listo para subir: sin controles ni secretos, sin correos ni teléfonos y cortado. Las horas
    de Discord (<t:1795740000:t>) pasan a texto: en la Torre no se ven y su número parecería un teléfono."""
    s = sanear(s if isinstance(s, str) else "" if s is None else str(s)).replace("\r\n", "\n").replace("\r", "\n")
    s = RE_DISCORD_HORA.sub(lambda m: fecha_corta(int(m.group(1))), s)
    return cortar(sin_contacto_texto(redactar(s)).strip(), tope)


def archivo_novedad(a) -> dict | None:
    """Solo los metadatos del archivo adjunto: nombre (sin carpetas), tipo y bytes. La ruta nunca sale de hermes."""
    if not isinstance(a, dict):
        return None
    nombre = a.get("nombre")
    nombre = texto_novedad(re.split(r"[\\/]", nombre)[-1], 200) or None if isinstance(nombre, str) else None
    tipo = cortar(sanear(a["tipo"]), 40) or None if isinstance(a.get("tipo"), str) else None
    b = a.get("bytes")
    return {"nombre": nombre, "tipo": tipo,
            "bytes": int(b) if isinstance(b, (int, float)) and not isinstance(b, bool) and b == b and 0 <= b < 1e15 else None}


def novedad_de(d: dict) -> tuple[dict | None, dict | None]:
    """Una línea de state/novedades.jsonl → (fila de actividad de tipo «novedad», aviso para la campana o None). El aviso
    sale solo con severidad p1/p2 o con mención a Juan; es un aviso puntual (estado «evento»): no queda abierto."""
    ts = iso(d.get("ts"))
    if not ts:
        return None, None
    nid = d.get("id")
    uid = f"nov:{nid}" if isinstance(nid, str) and RE_NOVEDAD_ID.fullmatch(nid) else \
        "nov:h" + huella([d.get("ts"), d.get("emisor"), d.get("hilo"), d.get("texto")])
    texto = texto_novedad(d.get("texto"))
    archivo = archivo_novedad(d.get("archivo"))
    tema = d.get("tema") if isinstance(d.get("tema"), str) and RE_TEMA.fullmatch(d["tema"]) else "otros"
    hilo = d.get("hilo") if isinstance(d.get("hilo"), str) and RE_HILO.fullmatch(d["hilo"]) else None
    sev = str(d.get("severidad") or "info").lower()
    sev = sev if sev in ("info", "p2", "p1") else "info"
    mencion = d.get("mencion") is True
    primera = next((x.strip() for x in texto.splitlines() if x.strip()), "")
    titulo = cortar(primera, 200) if primera else (f"Archivo: {archivo['nombre']}" if archivo and archivo["nombre"] else "(sin texto)")
    datos = {"tema": tema, "hilo": hilo, "hilo_titulo": texto_novedad(d.get("hilo_titulo"), 200) or None if d.get("hilo_titulo") else None,
             "texto": texto, "emisor": cortar(sanear(d["emisor"]), 80) if isinstance(d.get("emisor"), str) else None,
             "severidad": sev, "mencion": mencion, "archivo": archivo}
    fila = {"uid": uid, "tipo": "novedad", "ts": ts, "titulo": cortar(titulo, 200), "datos": datos}
    av = None
    if sev in ("p1", "p2") or mencion:
        av = aviso(uid, "novedades", sev if sev != "info" else "juan", titulo, d.get("ts"), texto or None, canal=tema, mencion=mencion)
    return fila, av


# ───────────────────────────── reuniones: las del bot de Meet, las notas de Gemini y las programadas ─────────────────────────────

DIAS_REUNIONES, TOPE_REUNIONES, TOPE_PROXIMAS = 30, 40, 20
RE_REUNION_ID = re.compile(r"\d{4}-\d{4,6}(?:-[a-z0-9][a-z0-9-]{0,90})?")   # 1126-165900-qqb-bcde-fgb, 1126-184036-notas-daily…
RE_TIMER_REUNION = re.compile(r"fischer-reunion-(\d{4}-\d{4,6}(?:-[a-z0-9][a-z0-9-]{0,90})?)\.timer")
RE_MEET_CODIGO = re.compile(r"[a-z]{3}-[a-z]{4}-[a-z]{3}")
RE_MEET_URL = re.compile(r"https://meet\.google\.com/[a-z]{3}-[a-z]{4}-[a-z]{3}")
RE_ESTADO_REUNION = re.compile(r"[a-z][a-z_]{1,29}")
RE_ON_CALENDAR = re.compile(r"^OnCalendar=(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) UTC\s*$", re.M)
REUNION_ARCHIVOS = ("meta.json", "fuente.json", "omitida.json", "card", "oido.log", "requerimientos.json")
REUNION_JSON_MAX = 4_000_000   # meta.json lleva la lista de participantes (no viaja): pasa de 100 KB en una llamada larga
OIDO_MAX = 20_000_000
RESPUESTA_OIDO = "pedido «".encode("utf-8")   # oido.py anota «pedido «…» → «…»» cada vez que Jerry contesta en voz


def _json_reunion(ruta: Path) -> dict | None:
    """Un JSON de la carpeta de una reunión: archivo común (nunca un enlace) y no muy grande. None si no está o no sirve."""
    try:
        st = os.lstat(ruta)
        if not stat_mod.S_ISREG(st.st_mode) or st.st_size > REUNION_JSON_MAX:
            return None
        with open(ruta, "rb") as f:
            d = json.loads(f.read().replace(b"\x00", b"").decode("utf-8", "replace"))
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def respuestas_de_oido(ruta: Path) -> int | None:
    """Cuántas veces contestó Jerry en voz: las líneas de oido.log con «pedido «». Solo se cuentan; el texto no se lee."""
    try:
        st = os.lstat(ruta)
        if not stat_mod.S_ISREG(st.st_mode):
            return None
        n = 0
        with open(ruta, "rb") as f:
            for linea in f:
                n += RESPUESTA_OIDO in linea
                if f.tell() > OIDO_MAX:
                    break
        return n
    except OSError:
        return None


def inicio_por_nombre(nombre: str, mtime: float) -> float | None:
    """La hora del nombre de la carpeta («1126-165900-…» = 26-nov 16:59:00 UTC). El año no está: el de su fecha de
    modificación (o el anterior, si así quedaría en el futuro)."""
    m = re.match(r"(\d{2})(\d{2})-(\d{2})(\d{2})(\d{2})?", nombre)
    if not m:
        return None
    mes, dia, h, mi, s = (int(x or 0) for x in m.groups())
    anio = datetime.fromtimestamp(mtime, timezone.utc).year
    for a in (anio, anio - 1):
        try:
            t = datetime(a, mes, dia, h, mi, s, tzinfo=timezone.utc).timestamp()
        except ValueError:
            return None
        if t <= mtime + 2 * 86400:
            return t
    return None


def reunion_de(carpeta: Path, nombre: str, mtime: float, titulo_agenda=None) -> dict:
    """Lo que la Torre muestra de una reunión de ~/pipeline/reuniones/<nombre>: de meta.json (el bot), fuente.json,
    omitida.json, card, requerimientos.json (solo cuántos) y oido.log (solo cuántas veces contestó). Nunca la
    transcripción, las notas, vivo.txt, los participantes ni nada de lo que se dijo. Las privadas van sin título ni motivo."""
    meta = _json_reunion(carpeta / "meta.json")
    fuente = _json_reunion(carpeta / "fuente.json") or {}
    omitida = _json_reunion(carpeta / "omitida.json")
    reqs = _json_reunion(carpeta / "requerimientos.json")
    f = str(fuente.get("fuente") or "")
    if meta is not None or f == "bot":
        origen = "bot"
    elif f == "gemini" or (f == "transcripcion" and fuente.get("doc")):
        origen = "gemini"
    elif f == "whatsapp":
        origen = "whatsapp"   # las ideas del grupo del Comité tech (grupo-ideas.py): no son reuniones, no se listan
    elif not f and RE_MEET_CODIGO.fullmatch(nombre[-12:]):
        origen = "bot"        # el timer acaba de lanzar reunion.py y el bot todavía no escribió meta.json
    else:
        origen = "archivo"
    meta = meta or {}
    privada = any((fuente.get("privada") is True, (omitida or {}).get("privada") is True,
                   (omitida or {}).get("motivo") == "privada", fuente.get("omitida") is True))
    if omitida is not None:
        estado = "omitida"
    elif isinstance(meta.get("estado"), str) and RE_ESTADO_REUNION.fullmatch(meta["estado"]):
        estado = meta["estado"]
    else:
        estado = "terminada" if fuente else "iniciando"
    entro, salio = a_epoch(meta.get("entro_at")), a_epoch(meta.get("salio_at"))
    inicio = a_epoch(meta.get("pedido_at")) or entro or inicio_por_nombre(nombre, mtime) or a_epoch(fuente.get("fecha")) or mtime
    titulo = None
    for t in (meta.get("titulo"), fuente.get("titulo"), titulo_agenda, (reqs or {}).get("titulo")):
        if isinstance(t, str) and t.strip():
            titulo = texto_novedad(re.sub(r"^Meet:\s*", "", t.strip()), 200) or None
            break
    motivo = meta.get("motivo") if estado != "omitida" else (omitida or {}).get("motivo")
    n_reqs = reqs.get("requerimientos") if reqs is not None else None
    card = None
    try:
        if stat_mod.S_ISREG(os.lstat(carpeta / "card").st_mode):
            with open(carpeta / "card", "rb") as fh:
                c = fh.read(64).decode("utf-8", "replace").strip()
            card = c if RE_TARJETA.fullmatch(c) else None
    except OSError:
        pass
    oido = respuestas_de_oido(carpeta / "oido.log")
    rid, hilo = nombre, f"reunion:{nombre}"
    if privada and not RE_MEET_CODIGO.fullmatch(nombre[-12:]):
        # la carpeta de las notas lleva el título («…-notas-1-1-persona-desempeno»): de una privada viaja la hora y un hash
        rid, hilo = f"{nombre[:11]}-privada-{hashlib.sha1(nombre.encode('utf-8')).hexdigest()[:8]}", None
    return {"id": rid, "titulo": "Reunión privada" if privada else titulo, "fuente": origen, "estado": estado,
            "inicio": iso(inicio), "entro_at": iso(entro), "salio_at": iso(salio),
            "minutos": round((salio - entro) / 60) if entro and salio and salio >= entro else None,
            "motivo": None if privada or not isinstance(motivo, str) or not motivo.strip() else texto_novedad(motivo, 300),
            "privada": privada, "voz": {"respuestas": oido} if oido is not None else None,
            "requerimientos": len(n_reqs) if isinstance(n_reqs, list) else 0 if reqs is not None else None,
            "card": card, "hilo": hilo}


def titulos_agenda(d) -> dict:
    """{id de reunión: título} de state/agenda-jerry.json (lo que agenda-jerry.py programó desde el calendario)."""
    out = {}
    for v in ((d.get("programadas") or {}).values() if isinstance(d, dict) and isinstance(d.get("programadas"), dict) else []):
        if isinstance(v, dict) and isinstance(v.get("rid"), str) and isinstance(v.get("titulo"), str):
            rid = v["rid"].split()[0] if v["rid"].split() else ""
            if RE_REUNION_ID.fullmatch(rid):
                out[rid] = v["titulo"]
    return out


def proximas_de(timers: list, agenda: dict, ahora: float) -> list:
    """Las reuniones programadas: timers fischer-reunion-<id>.timer de systemd que todavía no corrieron (`next` en µs,
    como lo da `systemctl --user list-timers --output=json`). `inicio` = cuando entra Jerry."""
    out = []
    for t in timers:
        m = RE_TIMER_REUNION.fullmatch(str(t.get("unit") or "")) if isinstance(t, dict) else None
        nxt = t.get("next") if m else None
        if not m or not isinstance(nxt, (int, float)) or isinstance(nxt, bool) or nxt <= 0 or nxt / 1e6 < ahora - 60:
            continue
        rid = m.group(1)
        cod = RE_MEET_CODIGO.fullmatch(rid[-12:])
        titulo = agenda.get(rid)
        out.append({"id": rid, "titulo": texto_novedad(titulo, 200) or None if titulo else None, "inicio": iso(nxt / 1e6),
                    "meet": cod.group(0) if cod else None})
    return sorted(out, key=lambda x: (x["inicio"], x["id"]))[:TOPE_PROXIMAS]


def timers_de_archivos(base: Path) -> list:
    """Respaldo si systemctl no responde: los timers transitorios de systemd-run (su OnCalendar), en la misma forma."""
    out = []
    try:
        nombres = sorted(n for n in os.listdir(base) if RE_TIMER_REUNION.fullmatch(n))
    except OSError:
        return out
    for n in nombres[:200]:
        try:
            with open(base / n, "rb") as f:
                m = RE_ON_CALENDAR.search(f.read(8192).decode("utf-8", "replace"))
            if m:
                t = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).timestamp()
                out.append({"unit": n, "next": int(t * 1e6)})
        except (OSError, ValueError):
            continue
    return out


# ───────────────────────────── ciclos: los pasos de trazas.jsonl unidos por issue ─────────────────────────────

DIAS_TRAZAS = 7                 # carga inicial de trazas.jsonl; lo más viejo que esto no se manda
TRAZAS_BYTES_VUELTA = 600_000   # tope por vuelta (~2.000 pasos): la carga inicial se reparte en varias vueltas
DIAS_CICLOS_SPECS = 7           # specs que viajan en el estado «ciclos» (además de las que tienen pasos recientes)
TOPE_CICLOS_SPECS, TOPE_AVISOS_PROD = 600, 200
RE_CLAVE_ISSUE = re.compile(rf"({REPO})#(\d{{1,7}})")
RE_CLAVE_OTRA = re.compile(r"([a-z]{2,20}):([A-Za-z0-9][\w.:\-]{0,119})")
RE_T_REUNION = re.compile(r"^\[reunion\]\s*([\w.\-]{1,100})", re.I)
RE_T_SUELTO = re.compile(rf"^\[[^\]]*\]\s*({REPO})#(\d+)\b")
RE_REPORTADO = re.compile(r"[Rr]eportad[oa] por:\s*\**\s*([^\n]{1,300})")
RE_TELEFONO = re.compile(r"\+?\d[\d\s().\-]{6,}\d")
RE_CORREO = re.compile(r"[\w.+\-]+@[\w\-]+\.[\w.\-]+")


def normalizar_clave(s) -> str | None:
    """La clave de un ciclo: «accounts#1887», «pedido:4», «roadmap:3e70419efcff», «sentry:inv-7850676026»… None si no
    parece una (la de reserva, «tarjeta:t_…», solo la arma Ciclos)."""
    if not isinstance(s, str):
        return None
    t = sanear(s).strip()
    if m := RE_CLAVE_ISSUE.fullmatch(t):
        r = _repo(m.group(1))
        return f"{r}#{int(m.group(2))}" if r else None
    if m := re.fullmatch(r"pedido[-:](\d{1,6})", t, re.I):
        return f"pedido:{int(m.group(1))}"
    if (m := RE_CLAVE_OTRA.fullmatch(t)) and m.group(1) not in ("http", "https", "tarjeta"):
        return t
    return None


def clave_de_titulo(titulo) -> str | None:
    """La clave del issue según el prefijo del título de la tarjeta (las de roadmap no traen ninguna)."""
    t = sanear(titulo or "").strip()
    if not t.startswith("["):
        return None
    if m := RE_T_SPEC.match(t):
        return normalizar_clave(m.group(1).strip())
    if m := RE_T_PEDIDO.match(t):
        return f"pedido:{int(m.group(1))}"
    if m := (RE_T_REVISAR.match(t) or RE_T_PR.match(t)):
        return normalizar_clave(f"{m.group(1)}#{m.group(2)}")
    if m := RE_T_IMPACTO.match(t):   # [impacto nova] accounts#1510: el issue (o PR) de origen
        return normalizar_clave(f"{m.group(2)}#{m.group(3)}") if m.group(2) and m.group(3) else None
    if m := RE_T_ISSUE.match(t):
        return normalizar_clave(f"{m.group(1)}#{m.group(2)}")
    if m := RE_T_PUNTO.match(t):     # [frontend-library · accounts#1308]; «· roadmap» no dice cuál
        return normalizar_clave(m.group(2).strip())
    if m := RE_T_REUNION.match(t):
        return normalizar_clave(f"reunion:{m.group(1)}")
    if m := RE_T_SUELTO.match(t):    # [nova sync-2659] conversations#2659 …
        return normalizar_clave(f"{m.group(1)}#{m.group(2)}")
    return None


def reportado_de(cuerpo) -> str | None:
    """«Soporte: Laura (WhatsApp, grupo del equipo)» del «Reportado por:» del issue, sin teléfonos ni correos."""
    m = RE_REPORTADO.search(cuerpo) if isinstance(cuerpo, str) else None
    if not m:
        return None
    s = RE_CORREO.sub("[correo]", RE_TELEFONO.sub("[teléfono]", m.group(1).replace("**", "")))
    s = re.sub(r"\s+", " ", s).strip(" .:-—*")
    return limpiar(s, 120) if s else None


SPEC_TEXTO_MAX = 8000


def texto_pregunta(p) -> str | None:
    """Una pregunta del PO a Juan como texto. Las nuevas son {pregunta, opciones[], recomendacion}: van las tres."""
    if isinstance(p, (str, int, float)) and not isinstance(p, bool):
        return str(p)
    if not isinstance(p, dict) or not isinstance(p.get("pregunta"), str) or not p["pregunta"].strip():
        return None
    partes = [p["pregunta"].strip()]
    ops = [str(o).strip() for o in (p.get("opciones") if isinstance(p.get("opciones"), list) else []) if isinstance(o, (str, int, float))]
    if ops:
        partes.append("Opciones:\n" + "\n".join(f"- {o}" for o in ops[:8]))
    if isinstance(p.get("recomendacion"), str) and p["recomendacion"].strip():
        partes.append("Recomendación: " + p["recomendacion"].strip())
    return "\n".join(partes)


def hilo_de_spec(clave, s: dict) -> str | None:
    """La conversación de una spec en el diario de novedades: su campo `hilo` si lo tiene y, si no, «spec:<clave de
    specs.json>» (la que usa fischer_discord). `thread` no sirve: es el id del hilo de Discord."""
    h = s.get("hilo") if isinstance(s, dict) else None
    if isinstance(h, str) and RE_HILO.fullmatch(h):
        return h
    h = f"spec:{sanear(clave)}" if isinstance(clave, str) else None
    return h if h and RE_HILO.fullmatch(h) else None


def meta_spec(s: dict, clave=None) -> dict:
    """Lo que un ciclo necesita de una spec de specs.json (nunca el cuerpo: solo quién lo reportó, ya limpio)."""
    lista = lambda v: v if isinstance(v, list) else []
    impl = [x for x in [s.get("impl_card"), *lista(s.get("impl_cards")), s.get("impl_card_vieja")] if isinstance(x, str) and RE_TARJETA.fullmatch(x)]
    prs = [x for x in [*lista(s.get("prs")), s.get("pr")] if isinstance(x, str) and RE_PR_CUALQUIERA.fullmatch(x) and len(x) <= 300]
    url = s.get("url") if isinstance(s.get("url"), str) and s["url"].startswith("https://github.com/") and len(s["url"]) <= 300 else None
    rep = reportado_de(s.get("body"))
    titulo = re.sub(r"^(\s*\[[^\]]*\]\s*)+", "", sanear(s.get("title") or "")).strip()
    return {"titulo": limpiar(titulo, 160) or None, "status": cortar(sanear(s.get("status") or "?"), 30), "url": url,
            "repo": _repo(s.get("repo")),
            "card": s["card"] if isinstance(s.get("card"), str) and RE_TARJETA.fullmatch(s["card"]) else None,
            "impl": list(dict.fromkeys(impl))[:20], "prs": list(dict.fromkeys(prs))[:10], "reportado": rep,
            "whatsapp": bool(rep and "whatsapp" in rep.lower()),
            "at": iso(s.get("at")), "po_at": iso(s.get("po_at")), "aprobada_at": iso(s.get("aprobada_at")),
            "hilo": hilo_de_spec(clave, s)}


class Ciclos:
    """Une los pasos de trazas.jsonl por issue. Cada línea dice su tarjeta y, a veces, su spec o su título; de ahí se
    aprende de qué issue es cada tarjeta, para las líneas que no traen ni título (merge-auto) ni spec.

    Orden: la spec de la línea, specs.json (card, impl_card, impl_cards), las tarjetas que nombra una aprobación
    («juan → programador» trae `tarjetas`), el título, lo aprendido de otras líneas, el título en el kanban y, si nada
    sirve, «tarjeta:t_…» (un ciclo de una sola tarjeta)."""

    def __init__(self, de_specs: dict | None = None, titulo_kanban=None):
        self.mapa: dict = {}                 # aprendido del título de otra línea de la misma tarjeta
        self.enlaces: dict = {}              # dicho por una aprobación (`tarjetas`): manda sobre el título
        self.de_specs: dict = de_specs or {}
        self.titulo_kanban = titulo_kanban   # fn(id) -> título | None; se pregunta una vez por tarjeta
        self.consultadas: set = set()
        self.ultimo: dict = {}               # clave -> epoch del último paso

    def clave(self, d: dict, kanban: bool = True) -> str | None:
        tid = d.get("tarjeta") if isinstance(d.get("tarjeta"), str) and RE_TARJETA.fullmatch(d["tarjeta"]) else None
        k = normalizar_clave(d.get("spec"))
        if not k and d.get("de") == "investigador" and re.fullmatch(r"\d{4,20}", str(d.get("issue") or "")):
            k = f"sentry:inv-{d['issue']}"   # el investigador de Sentry, antes de que haya spec
        if not k and isinstance(d.get("reunion"), str):
            k = normalizar_clave(f"reunion:{d['reunion']}")
        if not k and tid:
            k = self.de_specs.get(tid) or self.enlaces.get(tid) or clave_de_titulo(d.get("titulo")) or self.mapa.get(tid)
            if not k and kanban and self.titulo_kanban and tid not in self.consultadas:
                self.consultadas.add(tid)
                try:
                    k = clave_de_titulo(self.titulo_kanban(tid))
                except sqlite3.Error:
                    k = None
            k = k or f"tarjeta:{tid}"
        if not k:
            return None
        if not k.startswith("tarjeta:"):
            if tid:
                self.mapa[tid] = k
            for x in d.get("tarjetas") if isinstance(d.get("tarjetas"), list) else []:
                if isinstance(x, str) and RE_TARJETA.fullmatch(x):
                    self.enlaces[x] = k
        ts = a_epoch(d.get("ts"))
        if ts and ts > self.ultimo.get(k, 0):
            self.ultimo[k] = ts
        return k

    def sin_clave(self) -> set:
        """Tarjetas vistas que todavía caen en «tarjeta:…» (para preguntar sus títulos al kanban de una vez)."""
        return {k.split(":", 1)[1] for k in self.ultimo if k.startswith("tarjeta:")} - set(self.mapa) - set(self.enlaces) - self.consultadas

    def recientes(self, desde: float) -> set:
        return {k for k, t in self.ultimo.items() if t >= desde}


def escanear_trazas(ruta, ciclos: Ciclos, corte: float, kanban=None) -> int:
    """Recorre trazas.jsonl entero para aprender de qué issue es cada tarjeta. Devuelve el desplazamiento del primer paso
    desde `corte` (donde empieza la carga inicial). Las tarjetas sin pista se preguntan al kanban en una sola consulta."""
    pos, inicio = 0, None
    while True:
        lineas, nueva, _ = leer_jsonl(ruta, pos)
        for des, d in lineas:
            ciclos.clave(d, kanban=False)
            if inicio is None and (a_epoch(d.get("ts")) or 0) >= corte:
                inicio = des
        if nueva == pos:
            break
        pos = nueva
    if kanban is not None and (faltan := ciclos.sin_clave()):
        try:
            for tid, titulo in kanban.titulos(faltan).items():
                if (k := clave_de_titulo(titulo)):
                    ciclos.mapa[tid] = k
        except sqlite3.Error:
            pass
        ciclos.consultadas.update(faltan)
    return pos if inicio is None else inicio


def uid_traza(d: dict) -> str:
    """El uid sale de lo que identifica al paso (no del lugar en el archivo ni de los campos largos, que un satélite
    recorta): si el archivo se rota, se relee o el paso llega dos veces, no se duplica en la Torre."""
    return "traza:" + huella([d.get(k) for k in ("ts", "tarjeta", "de", "a", "resultado", "spec", "ronda")])


def traza_de(des: int, d: dict, clave: str | None, vps: str | None = None) -> dict | None:
    """Un paso de trazas.jsonl como fila de actividad de tipo «traza» (con el VPS donde corrió, si se sabe)."""
    ts = iso(d.get("ts"))
    if not ts or not clave:
        return None
    de, a = cortar(sanear(d.get("de") or "?"), 40), cortar(sanear(d.get("a") or "?"), 40)
    res = limpiar(d.get("resultado"), 200) if d.get("resultado") is not None else None
    extra = recortar_obj(limpiar_obj({k: x for k, x in d.items() if k not in ("ts", "version", "titulo", "de", "a", "resultado", "tarjeta")}, 400), 1200)
    tid = d.get("tarjeta") if isinstance(d.get("tarjeta"), str) and RE_TARJETA.fullmatch(d["tarjeta"]) else None
    datos = {**extra, "ciclo": clave, "tarjeta": tid, "de": de, "a": a, "resultado": res, "titulo": limpiar(d.get("titulo"), 160) or None, "n": des,
             "vps": vps if isinstance(vps, str) and RE_VPS.fullmatch(vps) else None}
    return {"uid": uid_traza(d), "tipo": "traza", "ts": ts, "titulo": cortar(f"{de} → {a}" + (f": {res}" if res else ""), 400), "datos": datos}


def avisos_prod_de(d) -> dict:
    """Avisos prometidos por WhatsApp a quien reportó (whatsapp-jerry/avisar-en-prod.json). Nunca el jid ni el mensaje
    al que se responde: solo quién, cuándo se prometió, el PR, la nota y si ya se avisó."""
    out = {}
    for k, v in (d.items() if isinstance(d, dict) else []):
        clave = normalizar_clave(k)
        if not clave or not isinstance(v, dict):
            continue
        avisado = next((v[c] for c in ("avisado_at", "enviado_at", "avisado", "enviado") if v.get(c)), None)
        pr = next((v[c] for c in ("pr", "pr_monorepo") if isinstance(v.get(c), str) and RE_PR_CUALQUIERA.fullmatch(v[c])), None)
        out[clave] = {"quien": limpiar(v.get("quien"), 80), "prometido_at": iso(v.get("prometido_at")),
                      "tarjeta_po": v["tarjeta_po"] if isinstance(v.get("tarjeta_po"), str) and RE_TARJETA.fullmatch(v["tarjeta_po"]) else None,
                      "pr": pr if pr and len(pr) <= 300 else None, "nota": limpiar(v.get("nota"), 400),
                      "avisado": bool(avisado), "avisado_at": iso(avisado) if not isinstance(avisado, bool) else None}
        if len(out) >= TOPE_AVISOS_PROD:
            break
    return out


# ───────────────────────────── ejecutando: lo que corre ahora en los tres VPS ─────────────────────────────

TRAZAS_COLA_BYTES = 262_144     # cola de trazas.jsonl que se mira para el paso actual (~900 pasos)
HORAS_PASO_ACTUAL = 12


def ultimas_trazas(ruta, ahora: float, horas: float = HORAS_PASO_ACTUAL, tope: int = 80) -> list:
    """El último paso de cada tarjeta en las últimas `horas`, leyendo solo la cola de trazas.jsonl. Es lo mismo que un
    satélite puede poner en su foto (`trazas`) para que el puente sepa en qué paso va lo que corre allá."""
    try:
        tam = os.path.getsize(ruta)
        with open(ruta, "rb") as f:
            f.seek(max(0, tam - TRAZAS_COLA_BYTES))
            datos = f.read(TRAZAS_COLA_BYTES)
    except OSError:
        return []
    if tam > TRAZAS_COLA_BYTES:
        datos = datos[datos.find(b"\n") + 1:]   # la primera línea queda cortada
    ultimo = {}
    for cruda in datos.split(b"\n"):
        try:
            d = json.loads(cruda.replace(b"\x00", b"").decode("utf-8", "replace"))
        except ValueError:
            continue
        p = paso_de_traza(d) if isinstance(d, dict) else None
        if p and p["ts"] >= ahora - horas * 3600 and (p["tarjeta"] not in ultimo or p["ts"] >= ultimo[p["tarjeta"]]["ts"]):
            ultimo[p["tarjeta"]] = p
    return sorted(ultimo.values(), key=lambda x: -x["ts"])[:tope]


def paso_de_traza(d: dict) -> dict | None:
    """Lo que se muestra del paso actual de una tarjeta. Sirve igual para las líneas de hermes y para las que manda un
    satélite en su foto (que llegan sin revisar: se vuelven a sanear aquí)."""
    tid, ts = d.get("tarjeta"), a_epoch(d.get("ts"))
    if not (isinstance(tid, str) and RE_TARJETA.fullmatch(tid)) or not ts:
        return None
    ronda = d.get("ronda")
    return {"tarjeta": tid, "ts": int(ts), "de": cortar(sanear(d.get("de") or "?"), 40), "a": cortar(sanear(d.get("a") or "?"), 40),
            "resultado": limpiar(d.get("resultado"), 200) if d.get("resultado") is not None else None,
            "ronda": ronda if isinstance(ronda, int) and not isinstance(ronda, bool) else None,
            "motor": cortar(sanear(d["motor"]), 30) if isinstance(d.get("motor"), str) else None,
            "fallo": limpiar(d.get("fallo"), 200) if isinstance(d.get("fallo"), str) else None}


def agentes_de(foto: dict, ws, issue, home: str = "/home/hermes") -> list:
    """Procesos de Claude o Kiro de la foto de un VPS que trabajan en el worktree de la tarjeta (por su carpeta)."""
    ws = str(ws or "").rstrip("/")
    out = []
    ts = a_epoch(foto.get("ts")) if isinstance(foto, dict) else None
    for ag in (foto.get("agentes") if isinstance(foto, dict) else None) or []:
        if not isinstance(ag, dict):
            continue
        d = str(ag.get("dir") or "").rstrip("/")
        d = home + d[1:] if d.startswith("~") else d
        suyo = bool(ws) and (d == ws or d.startswith(ws + "/"))
        if not suyo and issue is not None and d:
            suyo = bool(re.search(rf"(?:issue|\w)[-_]{int(issue)}(?:[-_/]|$)", d))
        if suyo:
            seg = ag.get("seg") if isinstance(ag.get("seg"), (int, float)) else None
            out.append({"tipo": cortar(sanear(ag.get("tipo") or "?"), 20), "modelo": cortar(sanear(ag.get("modelo") or ""), 60) or None,
                        "desde": iso_minuto(ts - seg) if ts and seg is not None else None})
    return out[:6]


def cuentas_activas(foto: dict) -> dict:
    """La cuenta de Claude activa en ese VPS y el modo del runner. Las cuentas de Kiro ya no viajan (26-nov)."""
    c = foto.get("cuentas") if isinstance(foto, dict) and isinstance(foto.get("cuentas"), dict) else {}
    activa = next((cortar(sanear(x.get("alias")), 40) for x in c.get("claude") or [] if isinstance(x, dict) and x.get("activa") and x.get("alias")), None)
    return {"claude": activa, "modo": cortar(sanear(c["modo"]), 20) if isinstance(c.get("modo"), str) else None}


def foto_sin_kiro(f: dict) -> dict:
    """La foto de un VPS sin las cuentas de Kiro (26-nov: la Torre ya no las muestra). Lo de Claude queda igual."""
    if not isinstance(f.get("cuentas"), dict) or "kiro" not in f["cuentas"]:
        return f
    return {**f, "cuentas": {k: x for k, x in f["cuentas"].items() if k != "kiro"}}


def armar_ejecutando(runs: list, ultimos: dict, pasos: dict, fotos: dict, reparto, home: str = "/home/hermes") -> dict:
    """Estado «ejecutando»: cada corrida en curso con su VPS, el paso en que va (trazas), el último informe del runner,
    los procesos que la trabajan y la cuenta de Claude activa en ese VPS. Sin horas que cambien cada minuto."""
    out = []
    for (rid, tid, perfil, inicio, titulo, estado, ws, asignado, t_inicio, creado, clave, autor) in runs:
        if not RE_TARJETA.fullmatch(str(tid)):
            continue
        c = clasificar(titulo, clave, ws, home)
        vps = vps_de(autor, titulo, ws, creado, reparto, home)
        foto = fotos.get(vps) or {}
        ult = ultimos.get(tid)
        p = pasos.get(tid)
        out.append({"run": rid if isinstance(rid, int) else None, "tarjeta": tid, "titulo": limpiar(titulo or "(sin título)", 600),
                    "tipo": c["tipo"], "repo": c["repo"], "issue": c["issue"], "issue_url": c["issue_url"], "vps": vps,
                    "perfil": limpiar(perfil or asignado, 80), "estado": cortar(sanear(estado or "?"), 30),
                    "inicio": iso(inicio), "tarjeta_inicio": iso(t_inicio), "clave_ciclo": clave_de_titulo(titulo),
                    "paso": {**p, "ts": iso(p["ts"])} if p else None,
                    "comentario": {"autor": limpiar(ult[0], 80), "texto": limpiar(ult[1], 1400), "ts": iso(ult[2])} if ult else None,
                    "agentes": agentes_de(foto, ws, c["issue"], home), "cuentas": cuentas_activas(foto)})
    return {"runs": out, "trazas_de": sorted(v for v, f in fotos.items() if isinstance(f, dict) and isinstance(f.get("trazas"), list))}


def ciclos_publico(metas: dict, recientes: set, ahora: float) -> dict:
    """Estado «ciclos»: las specs con pasos en los últimos días, las tocadas hace poco y las que esperan a una persona."""
    corte = ahora - DIAS_CICLOS_SPECS * 86400
    elegidas = {}
    for k, m in metas.items():
        ult = max((a_epoch(m.get(c)) or 0 for c in ("at", "po_at", "aprobada_at")), default=0)
        if k in recientes or ult >= corte or m.get("status") in ("aclarar", "aprobar"):
            elegidas[k] = (ult, m)
    orden = sorted(elegidas.items(), key=lambda x: (x[0] not in recientes, -x[1][0]))[:TOPE_CICLOS_SPECS]
    return {"specs": {k: m for k, (_, m) in sorted(orden)}}


# ───────────────────────────── encargos: el trabajo de hermes que no pasa por el kanban ─────────────────────────────

HORAS_ENCARGOS_HECHOS = 48       # terminados y sin terminar que se siguen mostrando
TOPE_ENCARGOS = 60
ENCARGOS_A_MIRAR = 300           # carpetas más nuevas de ~/encargos que se leen en cada vuelta
ENCARGO_JSON_MAX = 256_000       # un estado.json o ENTREGA.json más grande que esto no se lee
ENCARGO_VIVO = {"corriendo": 0, "en_cola": 1, "pausado": 2}
ENCARGO_HECHO = ("terminado", "sin_terminar")
ORIGEN_PARA = (("wa:", "whatsapp"), ("dc:", "discord"), ("mail:", "correo"))
RE_ENCARGO_ID = re.compile(r"\d{4}-\d{6}-[a-z0-9-]{0,80}")
RE_CUENTA = re.compile(r"[A-Za-z0-9._-]{1,40}")
RE_ARRANCO = re.compile(r"(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) arranco\b")
DOMINIO_EQUIPO = "funnelchat.com"


def sin_contacto(s: str) -> str:
    """Sin correos ni teléfonos (9 dígitos o más: una fecha como 2026-11-18 se queda)."""
    s = RE_CORREO.sub("[correo]", s)
    return RE_TELEFONO.sub(lambda m: "[teléfono]" if sum(c.isdigit() for c in m.group(0)) >= 9 else m.group(0), s)


def nombre_de(quien) -> str | None:
    """Solo el nombre de quien pidió un encargo: «Laura (soporte), por el grupo…» → «Laura». Un correo del equipo da el
    nombre de su parte local («persona.francisco@funnelchat.com» → «Francisco Cid»); uno de afuera, nada."""
    if not isinstance(quien, str):
        return None
    q = sanear(quien).strip()
    if RE_CORREO.fullmatch(q):
        local, _, dom = q.rpartition("@")
        if dom.lower() != DOMINIO_EQUIPO:
            return None
        q = " ".join(p.capitalize() for p in re.split(r"[._\-]+", local.split("+")[0]) if p)
    q = sin_contacto(re.split(r"\s*[(<,;]", q, maxsplit=1)[0]).strip(" .:-—*")
    if not q or q.lower().startswith(("whatsapp", "alguien", "[", "<")):
        return None
    return cortar(q, 60)


def id_publico(eid: str, titulo) -> str:
    """encargo.py arma el id con la hora y los primeros 30 caracteres del título («1118-145209-llamar-al-573001112233»):
    si el título traía un teléfono o un correo, el id también. Entonces viaja la hora con un hash estable del id."""
    resto = eid[12:].replace("-", " ")
    t = sanear(titulo) if isinstance(titulo, str) else ""
    if sin_contacto(resto) == resto and sin_contacto(t) == t:
        return eid
    return f"{eid[:11]}-x{hashlib.sha1(eid.encode('utf-8')).hexdigest()[:12]}"


def json_chico(ruta, tope: int = ENCARGO_JSON_MAX):
    try:
        if os.path.getsize(ruta) > tope:
            return None
        with open(ruta, "rb") as f:
            return json.loads(f.read().replace(b"\x00", b"").decode("utf-8", "replace"))
    except (OSError, ValueError):
        return None


def inicio_encargo(ruta_log) -> float | None:
    """La hora del último «arranco» de encargo.log (encargo.py la escribe en la hora local de hermes)."""
    try:
        tam = os.path.getsize(ruta_log)
        with open(ruta_log, "rb") as f:
            f.seek(max(0, tam - 65536))
            datos = f.read(65536).decode("utf-8", "replace")
    except OSError:
        return None
    for linea in reversed(datos.splitlines()):
        if m := RE_ARRANCO.match(linea):
            try:
                return time.mktime(time.strptime(m.group(1), "%Y-%m-%d %H:%M:%S"))
            except (ValueError, OverflowError):
                return None
    return None


def armar_encargo(eid: str, st: dict, entrega=None, inicio=None, mtime=None, auto: str | None = None, es_auto: bool = False, agentes=()) -> dict:
    """Lo que la Torre muestra de un encargo. NUNCA `para` (el jid, el canal o el correo), `cita`, `clave`, `asunto`, el
    texto de ENTREGA.json ni ENCARGO.md: solo título, quién (el nombre), estado, fechas, cuenta, costo, PRs e issues."""
    estado = st.get("estado") if isinstance(st.get("estado"), str) else "?"
    para = st.get("para") if isinstance(st.get("para"), str) else ""
    origen = "auto" if es_auto else next((o for pre, o in ORIGEN_PARA if para.startswith(pre)), "manual")
    intentos = [i for i in st.get("intentos") or [] if isinstance(i, dict)] if isinstance(st.get("intentos"), list) else []
    usd = [x for x in (_num(i.get("usd")) for i in intentos) if x is not None]
    cuenta = next((i["cuenta"] for i in reversed(intentos) if isinstance(i.get("cuenta"), str) and RE_CUENTA.fullmatch(i["cuenta"])), None)
    creado = a_epoch(st.get("creado_at"))
    fin = (a_epoch(st.get("terminado_at")) or mtime) if estado in ENCARGO_HECHO else None
    prs, issues = [], []

    def pr(u):
        u = u.strip().rstrip("/") if isinstance(u, str) else ""
        if len(u) <= 300 and RE_PR_CUALQUIERA.fullmatch(u) and u not in prs:
            prs.append(u)

    def issue(c):
        k = normalizar_clave(c) if isinstance(c, str) else None
        if k and RE_CLAVE_ISSUE.fullmatch(k) and k not in issues:
            issues.append(k)

    issue(auto)
    for x in (entrega.get("prs") if isinstance(entrega, dict) and isinstance(entrega.get("prs"), list) else []):
        if isinstance(x, dict):
            pr(x.get("pr"))
            issue(x.get("clave"))
    for s in st.get("prs_anotados") or [] if isinstance(st.get("prs_anotados"), list) else []:
        if isinstance(s, str):   # «Funnelchat#504 → https://github.com/…/pull/518»
            if m := RE_PR_CUALQUIERA.search(s):
                pr(m.group(0))
            if m := re.match(rf"\s*({REPO}#\d{{1,7}})\b", s):
                issue(m.group(1))
    return {"id": id_publico(eid, st.get("titulo")), "titulo": limpiar(sin_contacto(sanear(st.get("titulo") or "(sin título)")), 200), "quien": nombre_de(st.get("quien")),
            "estado": cortar(sanear(estado), 20), "prioridad": bool(st.get("prioridad")), "de_juan": bool(st.get("de_juan")),
            "origen": origen, "creado_at": iso(creado), "inicio": iso(inicio) if estado == "corriendo" else None, "terminado_at": iso(fin),
            "minutos": round((fin - creado) / 60) if fin and creado and fin >= creado else None, "intentos": len(intentos),
            "cuenta": cuenta, "usd": round(sum(usd), 2) if usd else None,
            "entregado": st.get("entrega") == "entregado" if estado == "terminado" else None,
            "prs": prs[:10], "issues": issues[:10], "agentes": list(agentes)[:4]}


def encargos_de(base, registro, ahora: float, foto=None, home: str = "/home/hermes") -> dict:
    """Estado «encargos»: los de ~/encargos que corren, esperan turno o están pausados, y los que terminaron (o no
    pudieron) en las últimas 48 h. `registro` es state/encargos-auto.json ({"Funnelchat#N": {"encargo": id}}): esos son
    los automáticos y de ahí sale su issue. Los procesos de Claude que los trabajan salen de la foto de hermes."""
    auto = {}
    for clave, e in (registro.items() if isinstance(registro, dict) else []):
        eid = e.get("encargo") if isinstance(e, dict) else None
        if isinstance(eid, str) and RE_ENCARGO_ID.fullmatch(eid):
            auto[eid] = clave
    carpetas = []
    try:
        for d in os.scandir(base):
            if d.is_dir(follow_symlinks=False) and RE_ENCARGO_ID.fullmatch(d.name):
                try:
                    carpetas.append((os.stat(os.path.join(d.path, "estado.json")).st_mtime, d.name, d.path))
                except OSError:
                    continue
    except OSError:
        return {"lista": [], "horas": HORAS_ENCARGOS_HECHOS}
    corte = ahora - HORAS_ENCARGOS_HECHOS * 3600
    vivos, hechos = [], []
    for mtime, eid, ruta in sorted(carpetas, reverse=True)[:ENCARGOS_A_MIRAR]:
        st = json_chico(os.path.join(ruta, "estado.json"))
        if not isinstance(st, dict):
            continue
        estado = st.get("estado") if isinstance(st.get("estado"), str) else None
        if estado == "entregando":   # 18-nov (encargo.py): Claude terminó y se está mandando la entrega: sigue en curso
            estado = "corriendo"
            st = {**st, "estado": estado}
        if estado in ENCARGO_HECHO and (a_epoch(st.get("terminado_at")) or mtime) < corte:
            continue
        if estado not in ENCARGO_VIVO and estado not in ENCARGO_HECHO:
            continue
        corre = estado == "corriendo"
        e = armar_encargo(eid, st, entrega=json_chico(os.path.join(ruta, "ENTREGA.json")) if estado in ENCARGO_HECHO else None,
                          inicio=inicio_encargo(os.path.join(ruta, "encargo.log")) if corre else None, mtime=mtime,
                          auto=auto.get(eid), es_auto=eid in auto,
                          agentes=agentes_de(foto or {}, f"{home}/encargos/{eid}", None, home) if corre else ())
        (vivos if estado in ENCARGO_VIVO else hechos).append(e)
    vivos.sort(key=lambda e: (ENCARGO_VIVO[e["estado"]], e["creado_at"] or "", e["id"]))
    hechos.sort(key=lambda e: (e["terminado_at"] or "", e["id"]), reverse=True)
    return {"lista": (vivos + hechos)[:TOPE_ENCARGOS], "horas": HORAS_ENCARGOS_HECHOS}


# ───────────────────────────── requerimientos de las reuniones ─────────────────────────────
#
# El registro ~/pipeline/state/requerimientos-tablero.json lo arma requerimientos.py (cada 5 min) con lo que el PO sacó
# de cada reunión: {"version": 1, "items": {id: {...}}}. El puente sube los ítems (estado «requerimientos», solo los
# campos de la interfaz: nunca notas ni transcripciones) y ejecuta la orden «decidir_requerimiento» de la PO: aprueba
# (crea UN issue en el monorepo y lo deja en_cola) o descarta. Las escrituras del registro van con el candado
# requerimientos-tablero.lock (fcntl, el mismo que usa requerimientos.py) y temporal + rename.

MONOREPO = f"{ORG}/Funnelchat"
REQ_APPS = ("accounts", "communities", "conversations", "nova", "stats", "super-agents", "wapi-go", "webhook-service", "whalinks",
            "frontend-library", "platform-gate", "wapi-gateway")
REQ_ALIAS_APP = {"wha-link": "whalinks", "whalink": "whalinks", "wha-links": "whalinks", "sa": "super-agents",
                 "superagents": "super-agents", "fl": "frontend-library", "wapi": "wapi-go"}
REQ_TIPOS = ("feature", "mejora", "bug", "otro")
REQ_TIPOS_ISSUE = ("feature", "mejora", "bug")
REQ_PRIORIDADES = ("alta", "media", "baja", "sin_decir")
REQ_ESTADOS = ("propuesto", "aprobado", "descartado", "en_cola", "en_desarrollo", "en_produccion")
REQ_CON_ISSUE = ("en_cola", "en_desarrollo", "en_produccion")
REQ_FUENTES = ("gemini", "transcripcion", "bot", "whatsapp")   # whatsapp: grupo-ideas.py (26-nov, Comité tech)
REQ_FUENTE_TEXTO = {"gemini": "notas de Gemini", "transcripcion": "transcripción de la llamada", "bot": "bot de Meet",
                    "whatsapp": "el grupo de WhatsApp"}
REQ_EDITABLES = ("titulo", "problema", "app", "prioridad", "tipo")
RE_REQ_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{3,79}")
RE_FECHA_DIA = re.compile(r"\d{4}-\d{2}-\d{2}")
RE_ISSUE_CREADO = re.compile(r"https://github\.com/Funnelchat20/Funnelchat/issues/(\d{1,7})\b", re.I)
REQ_TOPE = 400             # ítems que viajan en el estado (lo vivo primero)
REQ_HISTORIAL = 20         # últimas entradas del historial de cada ítem
REQ_DIAS_CERRADOS = 120    # descartados y en producción que se siguen mostrando
# 18-nov: el monorepo no tiene «tipo:feature» (sí tipo:req, tipo:mejora, tipo:bug). Si alguien la crea, se usa; si no, tipo:req.
ETIQUETA_TIPO = {"feature": ("tipo:feature", "tipo:req"), "mejora": ("tipo:mejora",), "bug": ("tipo:bug",)}
GH_CUENTA_ISSUES = "jerry-funnelchat"


def app_canonica(v) -> str | None:
    """«wha-link» → «whalinks» (la carpeta y la etiqueta del monorepo). None si no es una app del monorepo."""
    if not isinstance(v, str):
        return None
    a = v.strip().lower().removeprefix("app:")
    a = REQ_ALIAS_APP.get(a, a)
    return a if a in REQ_APPS else None


def _req_txt(v, tope: int) -> str | None:
    """Texto libre del registro, listo para la Torre o para GitHub: saneado, sin secretos, sin correos ni teléfonos."""
    if not isinstance(v, str):
        return None
    t = sin_contacto(redactar(sanear(v))).strip()
    return cortar(t, tope) if t else None


def _req_enum(v, validos: tuple, defecto=None):
    if not isinstance(v, str):
        return defecto
    t = v.strip().lower().replace(" ", "_")
    return t if t in validos else defecto


def _req_fecha(v) -> str | None:
    if isinstance(v, str) and RE_FECHA_DIA.fullmatch(v.strip()):
        return v.strip()
    return iso(v)


def _req_issue(v) -> int | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, str) and v.strip().lstrip("#").isdigit():
        v = int(v.strip().lstrip("#"))
    return v if isinstance(v, int) and 0 < v < 10_000_000 else None


def _req_pr(v) -> str | None:
    n = _req_issue(v)
    if n is not None:
        return f"https://github.com/{MONOREPO}/pull/{n}"
    if isinstance(v, str) and RE_PR.fullmatch(v.strip().rstrip("/")):
        return v.strip().rstrip("/")
    return None


def requerimiento_publico(rid: str, it: dict) -> dict | None:
    """Un ítem del registro con solo los campos de la interfaz, recortados y limpios. None si no sirve."""
    if not isinstance(rid, str) or not RE_REQ_ID.fullmatch(rid) or not isinstance(it, dict):
        return None
    titulo = _req_txt(it.get("titulo"), 200)
    if not titulo:
        return None
    r = it.get("reunion") if isinstance(it.get("reunion"), dict) else {}
    rid_reunion = r.get("id") if isinstance(r.get("id"), str) and RE_REQ_ID.fullmatch(r.get("id") or "") else None
    historial = []
    for h in (it.get("historial") if isinstance(it.get("historial"), list) else [])[-REQ_HISTORIAL:]:
        if isinstance(h, dict):
            historial.append({"ts": iso(h.get("ts")), "por": _req_txt(h.get("por"), 80), "accion": _req_txt(h.get("accion"), 40) or "?",
                              "detalle": _req_txt(h.get("detalle"), 400)})
    citas = [c for c in (_req_txt(x, 300) for x in (it.get("citas") if isinstance(it.get("citas"), list) else [])) if c][:3]
    return {
        "id": rid,
        "reunion": {"id": rid_reunion, "titulo": _req_txt(r.get("titulo"), 200), "fecha": _req_fecha(r.get("fecha")),
                    "fuente": _req_enum(r.get("fuente"), REQ_FUENTES)},
        "titulo": titulo,
        "problema": _req_txt(it.get("problema"), 2000),
        "app": app_canonica(it.get("app")),
        "tipo": _req_enum(it.get("tipo"), REQ_TIPOS, "otro"),
        "prioridad": _req_enum(it.get("prioridad"), REQ_PRIORIDADES, "sin_decir"),
        "pedido_por": _req_txt(it.get("pedido_por"), 160),
        "citas": citas,
        "falta_definir": _req_txt(it.get("falta_definir"), 1500),
        "estado": _req_enum(it.get("estado"), REQ_ESTADOS, "propuesto"),
        "decidido_por": _req_txt(it.get("decidido_por"), 80),
        "decidido_at": iso(it.get("decidido_at")),
        "motivo": _req_txt(it.get("motivo"), 1000),
        "issue": _req_issue(it.get("issue")),
        "pr": _req_pr(it.get("pr")),
        "historial": historial,
    }


def requerimientos_publico(registro, ahora: float, apagado: bool = False) -> dict:
    """Estado «requerimientos»: los ítems del registro (lo que espera decisión y lo que está en curso primero; los
    descartados y los que ya están en producción, solo los de los últimos 120 días). Sin horas que cambien solas."""
    items = registro.get("items") if isinstance(registro, dict) and isinstance(registro.get("items"), dict) else {}
    vivos, cerrados, corte = [], [], ahora - REQ_DIAS_CERRADOS * 86400
    for rid, it in items.items():
        p = requerimiento_publico(rid, it)
        if not p:
            continue
        if p["estado"] in ("descartado", "en_produccion"):
            cuando = a_epoch(p["decidido_at"]) or a_epoch(p["reunion"]["fecha"]) or 0
            if cuando and cuando < corte:
                continue
            cerrados.append(p)
        else:
            vivos.append(p)
    orden = lambda p: (p["reunion"]["fecha"] or "", p["id"])
    vivos.sort(key=orden, reverse=True)
    cerrados.sort(key=orden, reverse=True)
    lista = (vivos + cerrados)[:REQ_TOPE]
    return {"existe": True, "apagado": apagado, "total": len(items), "lista": lista}


def cuerpo_issue_req(rid: str, p: dict, quien: str, ahora: float, nota: str | None = None) -> str:
    """El cuerpo del issue de un requerimiento aprobado. `p` es el ítem ya limpio (requerimiento_publico)."""
    r = p.get("reunion") or {}
    donde = "el grupo" if r.get("fuente") == "whatsapp" else "la reunión"   # 26-nov: ideas del Comité tech (grupo-ideas.py)
    partes = ["## Problema", p.get("problema") or f"_Sin descripción: ver {donde}._", ""]
    if p.get("citas"):
        partes += [f"## Lo que se dijo en {donde}", *[f"> «{c}»" for c in p["citas"]], ""]
    partes += ["## Falta definir", p.get("falta_definir") or "Nada anotado.", ""]
    fecha = r.get("fecha")
    fuente = REQ_FUENTE_TEXTO.get(r.get("fuente") or "", "reunión")
    partes += ["## De dónde sale",
               f"- {'Grupo' if donde == 'el grupo' else 'Reunión'}: «{r.get('titulo') or r.get('id') or 'sin título'}»"
               + (f" ({fecha[:10]})" if fecha else "") + f", desde {fuente}",
               f"- Pedido por: {p.get('pedido_por') or f'no quedó claro en {donde}'}",
               f"- Prioridad dicha en {donde}: {(p.get('prioridad') or 'sin_decir').replace('_', ' ')}",
               ""]
    partes.append(f"Aprobado por {quien} en la Torre ({fecha_corta(ahora)})." + (f" Nota: {nota}" if nota else ""))
    partes += ["", f"<sub>Requerimiento del tablero de reuniones: `{rid}`</sub>"]
    return "\n".join(partes)


def titulo_issue_req(p: dict) -> str:
    t = p.get("titulo") or "Requerimiento"
    return cortar(t if t.startswith("[") else f"[{p.get('app')}] {t}", 250)


def numero_issue_creado(salida: str) -> int | None:
    m = RE_ISSUE_CREADO.search(salida or "")
    return int(m.group(1)) if m else None


def etiquetas_req(app: str, tipo: str, existentes: set) -> list:
    """Las etiquetas del issue: app:<app> y la de su tipo (la primera que exista). Lanza Fallo si falta alguna."""
    app_l = f"app:{app}"
    if app_l not in existentes:
        raise Fallo(f"La etiqueta {app_l} no existe en {MONOREPO}: no creo el issue sin ella")
    for t in ETIQUETA_TIPO.get(tipo, ()):
        if t in existentes:
            return [app_l, t]
    raise Fallo(f"No hay etiqueta de tipo para «{tipo}» en {MONOREPO} ({' ni '.join(ETIQUETA_TIPO.get(tipo, ('?',)))})")


def aplicar_edicion(it: dict, editar: dict) -> list:
    """Aplica las ediciones rápidas de la PO a un ítem del registro. Devuelve qué cambió (para el historial)."""
    cambios = []
    for k in REQ_EDITABLES:
        if k not in editar or editar[k] is None:
            continue
        nuevo, antes = editar[k], it.get(k)
        if k == "app":
            antes = app_canonica(antes)
        elif k in ("prioridad", "tipo"):
            antes = _req_enum(antes, REQ_PRIORIDADES if k == "prioridad" else REQ_TIPOS, antes)
        if nuevo == antes:
            continue
        it[k] = nuevo
        if k in ("titulo", "problema"):
            cambios.append(f"{'título' if k == 'titulo' else 'problema'} editado")
        else:
            cambios.append(f"{k}: {antes.replace('_', ' ') if isinstance(antes, str) and antes else '—'} → {nuevo.replace('_', ' ')}")
    return cambios



# ───────────────────────────── propuestas de la flota de agentes (Instabox) ─────────────────────────────
#
# El recolector de la flota (instabox-flota/plan-18nov/recolector.sh, en la PC de Juan) deja cada 10 min en
# ~/entrada/instabox/<carpeta>/ lo que entregó cada agente: ENTREGA.json, resultado.json, informe.md, veredicto-N.json,
# chequeos.json, archivos.txt, cambios.patch, TAREA.md y medios/*. Las rehace enteras (tar sobre la carpeta), así que
# su fecha cambia aunque el contenido no: lo que manda es el contenido (huella y sha256).
#
# El puente sube cada propuesta (bloque «propuestas», solo los campos de la interfaz, saneados: sin rutas absolutas,
# secretos, correos ni teléfonos), sus medios (POST /api/v1/ops/medios, solo lo nuevo o lo que cambió, por sha256) y el
# estado «propuestas» (qué carpetas hay). La orden «decidir_propuesta» escribe DECISION.json en la carpeta (temporal +
# rename) solo si el sha256 de cambios.patch es el que vio quien decidió. Jerry importa las aprobadas cuyo sha256 coincide.

PROP_RE_CARPETA = re.compile(r"[a-z0-9][a-z0-9-]{2,80}")
RE_SHA256 = re.compile(r"[0-9a-f]{64}")
RE_MEDIO_NOMBRE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,119}")
MEDIO_TIPOS = {".png": ("imagen", "image/png"), ".jpg": ("imagen", "image/jpeg"), ".jpeg": ("imagen", "image/jpeg"),
               ".webp": ("imagen", "image/webp"), ".gif": ("imagen", "image/gif"), ".mp4": ("video", "video/mp4"),
               ".webm": ("video", "video/webm")}
MEDIO_MAX = 4_000_000            # un pedido a Vercel no pasa de ~4,5 MB: lo más pesado no se sube y la Torre lo avisa
MEDIOS_POR_VUELTA = 12_000_000   # bytes de medios que se suben por minuto como mucho (la carga inicial se reparte)
MEDIOS_TOPE = 12                 # medios por propuesta
PROP_TOPE = 600                  # carpetas que se leen (las más nuevas primero)
PROP_JSON_MAX = 512_000          # un JSON de la entrega más grande que esto no se lee
PROP_TEXTO_MAX = 200_000         # informe.md, archivos.txt y TAREA.md: se lee hasta aquí
PROP_REFRESCO_S = 6 * 3600       # cada tanto se reenvían todas (por si la Torre perdió algo)
PROP_TIPOS = ("rebase", "ci", "completar", "req")
PROP_DECISIONES = ("aprobado", "descartado")
PROP_MOTIVO_JUAN = "wapi-gateway"
RE_RUTA_ABS = re.compile(r"(?<![\w.:/~-])(?:~|/(?:home|data|tmp|root|srv|var|opt|mnt|Users|workspace|run|etc|usr))(?:/[^\s/'\"`<>()\[\]{},;|]+)+")
RE_NAME_STATUS = re.compile(r"([AMDRTCUX])(\d{0,3})\t([^\t]+)(?:\t([^\t]+))?")


def sin_rutas(s: str) -> str:
    """Las rutas absolutas de las máquinas (/data/home/tarea/salida/x.log, ~/Funnelchat) quedan en «…/x.log»: la
    Torre no necesita saber dónde corrió cada agente. Las rutas del repo (apps/conversations/…) se quedan."""
    return RE_RUTA_ABS.sub(lambda m: "…/" + m.group(0).rstrip("/").rsplit("/", 1)[-1], s)


def _prop_txt(v, tope: int) -> str | None:
    """Texto de la entrega listo para la Torre: saneado, sin secretos, sin rutas absolutas, sin correos ni teléfonos."""
    if not isinstance(v, str):
        return None
    t = sin_rutas(sin_contacto(redactar(sanear(v)))).strip()
    return cortar(t, tope) if t else None


def _prop_lista(v, tope_items: int, tope_txt: int) -> list:
    if isinstance(v, str):
        v = [v]
    return [t for t in (_prop_txt(x, tope_txt) for x in (v if isinstance(v, list) else [])[:tope_items]) if t]


def _prop_bool(v) -> bool:
    return v is True


def _prop_num(v, tope: int = 10_000_000) -> int | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, str) and v.strip().lstrip("#").isdigit():
        v = int(v.strip().lstrip("#"))
    return v if isinstance(v, int) and 0 < v < tope else None


def sha256_archivo(ruta) -> str:
    """sha256 de un archivo, por trozos. "" si no existe o está vacío (así lo pone ENTREGA.json: sin patch)."""
    try:
        h, n = hashlib.sha256(), 0
        with open(ruta, "rb") as f:
            while (trozo := f.read(1 << 20)):
                h.update(trozo)
                n += len(trozo)
        return h.hexdigest() if n else ""
    except (FileNotFoundError, IsADirectoryError, NotADirectoryError):
        return ""


def texto_chico(ruta, tope: int = PROP_TEXTO_MAX) -> str | None:
    try:
        with open(ruta, "rb") as f:
            return f.read(tope).replace(b"\x00", b"").decode("utf-8", "replace")
    except OSError:
        return None


def archivo_comun(ruta) -> bool:
    """Un archivo de verdad (no un enlace, no una carpeta)."""
    try:
        return stat_mod.S_ISREG(os.lstat(ruta).st_mode)
    except OSError:
        return False


def titulo_de_tarea(md: str | None) -> str | None:
    """La primera línea «# …» de TAREA.md, como la arma el recolector («TAREA — x» → «x»)."""
    for linea in (md or "").splitlines():
        if linea.startswith("#"):
            t = re.sub(r"^(TAREA|Tarea) *[—:-] *", "", linea.lstrip("#").strip())
            return t or None
    return None


def archivos_tocados(texto: str | None, tope: int = 400) -> tuple[list, int]:
    """archivos.txt (git name-status): [{estado: A|M|D|R…, ruta, de?}] y el total de líneas."""
    out, total = [], 0
    for linea in (texto or "").splitlines():
        m = RE_NAME_STATUS.fullmatch(linea.strip("\r"))
        if not m:
            continue
        total += 1
        if len(out) >= tope:
            continue
        estado, a, b = m.group(1), m.group(3), m.group(4)
        x = {"estado": estado, "ruta": _prop_txt(b if b and estado in "RC" else a, 300) or "?"}
        if b and estado in "RC":
            x["de"] = _prop_txt(a, 300)
        out.append(x)
    return out, total


def diff_de(diffstat: str | None) -> dict | None:
    """«21 files changed, 900 insertions(+), 120 deletions(-)» → {archivos, mas, menos}."""
    m = re.search(r"(\d+) files? changed(?:, (\d+) insertions?\(\+\))?(?:, (\d+) deletions?\(-\))?", diffstat or "")
    return {"archivos": int(m.group(1)), "mas": int(m.group(2) or 0), "menos": int(m.group(3) or 0)} if m else None


def decision_publica(d) -> dict | None:
    """DECISION.json, para la Torre: quién decidió va como nombre (nunca el correo)."""
    if not isinstance(d, dict) or d.get("decision") not in PROP_DECISIONES:
        return None
    sha = d.get("sha256_patch") if isinstance(d.get("sha256_patch"), str) else ""
    por = d.get("por")
    return {"decision": d["decision"], "por": nombre_de(por) or (_prop_txt(por, 60) if isinstance(por, str) and "@" not in por else None),
            "fecha": iso(d.get("fecha")), "sha256_patch": sha if RE_SHA256.fullmatch(sha) else "",
            "motivo": _prop_txt(d.get("motivo"), 1000)}


IMPORTACION_ESTADOS = ("importando", "pr_listo", "mergeado", "cerrado", "requiere_juan", "sin_patch", "no_autorizado",
                       "pr_cambio", "no_aplica", "conflicto_con_main", "error")


def importacion_publica(d) -> dict | None:
    """IMPORTACION.json, que deja el importador de Jerry: {estado, pr, url, fecha, error, sha, rama, sha256_patch,
    aprobado_por, aprobado_fecha}. Quien aprobó va como nombre (nunca el correo); el error, saneado y corto."""
    if not isinstance(d, dict):
        return None
    pr = d.get("pr")
    url = d.get("url") if isinstance(d.get("url"), str) else (pr if isinstance(pr, str) else None)
    url = url.strip().rstrip("/") if isinstance(url, str) and RE_PR.fullmatch(url.strip().rstrip("/")) else None
    estado = d.get("estado") if d.get("estado") in IMPORTACION_ESTADOS else ("error" if d.get("estado") else None)
    sha256 = d.get("sha256_patch") if isinstance(d.get("sha256_patch"), str) and RE_SHA256.fullmatch(d.get("sha256_patch")) else None
    commit = d.get("sha") if isinstance(d.get("sha"), str) and re.fullmatch(r"[0-9a-f]{7,40}", d.get("sha")) else None
    por = d.get("aprobado_por")
    out = {"estado": estado, "pr": _prop_num(pr) or (int(url.rsplit("/", 1)[1]) if url else None), "url": url,
           "fecha": iso(d.get("fecha")), "error": _prop_txt(d.get("error"), 600), "rama": _prop_txt(d.get("rama"), 200),
           "sha": commit[:12] if commit else None, "sha256_patch": sha256,
           "aprobado_por": nombre_de(por) or (_prop_txt(por, 60) if isinstance(por, str) and "@" not in por else None),
           "aprobado_fecha": iso(d.get("aprobado_fecha"))}
    return out if any(v is not None for v in out.values()) else None


def medios_de(carpeta: Path, entrega: dict, resultado: dict, hashes: dict) -> list:
    """Los medios de la carpeta (medios/*.png|jpg|webp|gif|mp4|webm, archivos comunes): primero los de la evidencia de
    ENTREGA.json, después el resto. `hashes` es la caché {nombre: ((mtime_ns, size), sha256)} de la carpeta."""
    d = carpeta / "medios"
    try:
        nombres = sorted(n for n in os.listdir(d) if RE_MEDIO_NOMBRE.fullmatch(n) and os.path.splitext(n)[1].lower() in MEDIO_TIPOS)
    except OSError:
        return []
    que = {}
    for m in resultado.get("medios") if isinstance(resultado.get("medios"), list) else []:
        if isinstance(m, dict) and isinstance(m.get("archivo"), str):
            que[m["archivo"].strip().removeprefix("./")] = m.get("que_muestra")
    orden = [e.removeprefix("medios/") for e in entrega.get("evidencia") or [] if isinstance(e, str) and e.startswith("medios/")]
    nombres = [n for n in orden if n in nombres] + [n for n in nombres if n not in orden]
    out = []
    for n in nombres[:MEDIOS_TOPE]:
        ruta = d / n
        try:
            st = os.lstat(ruta)
        except OSError:
            continue
        if not stat_mod.S_ISREG(st.st_mode) or st.st_size == 0:
            continue
        firma = (st.st_mtime_ns, st.st_size)
        ya = hashes.get(n)
        sha = ya[1] if ya and ya[0] == firma else sha256_archivo(ruta)
        hashes[n] = (firma, sha)
        tipo, _ = MEDIO_TIPOS[os.path.splitext(n)[1].lower()]
        out.append({"archivo": f"medios/{n}", "tipo": tipo, "que_muestra": _prop_txt(que.get(f"medios/{n}"), 400),
                    "sha256": sha, "bytes": st.st_size, "omitido": "pesado" if st.st_size > MEDIO_MAX else None})
    for n in list(hashes):
        if n not in nombres:
            hashes.pop(n, None)
    return out


def ultimo_veredicto(carpeta: Path) -> dict:
    """El veredicto-N.json de número más alto (la última ronda del verificador)."""
    mejor, n_mejor = None, -1
    try:
        for n in os.listdir(carpeta):
            m = re.fullmatch(r"veredicto-(\d{1,3})\.json", n)
            if m and int(m.group(1)) > n_mejor and archivo_comun(carpeta / n):
                mejor, n_mejor = n, int(m.group(1))
    except OSError:
        return {}
    d = json_chico(carpeta / mejor, PROP_JSON_MAX) if mejor else None
    return d if isinstance(d, dict) else {}


def propuesta_de(carpeta: Path, sha_patch: str, hashes_medios: dict) -> dict | None:
    """Una carpeta de ~/entrada/instabox armada para la Torre: {carpeta, huella, tarjeta, detalle}. None si todavía no
    tiene ENTREGA.json legible (el recolector la está copiando). `sha_patch` es el sha256 de cambios.patch, ya calculado."""
    nombre = carpeta.name
    if not PROP_RE_CARPETA.fullmatch(nombre):
        return None
    e = json_chico(carpeta / "ENTREGA.json", PROP_JSON_MAX) if archivo_comun(carpeta / "ENTREGA.json") else None
    if not isinstance(e, dict):
        return None
    r = json_chico(carpeta / "resultado.json", PROP_JSON_MAX) if archivo_comun(carpeta / "resultado.json") else None
    r = r if isinstance(r, dict) else {}
    v = ultimo_veredicto(carpeta)
    ch = json_chico(carpeta / "chequeos.json", PROP_JSON_MAX) if archivo_comun(carpeta / "chequeos.json") else None
    ch = ch if isinstance(ch, dict) else {}
    tarea = texto_chico(carpeta / "TAREA.md", 8000) if archivo_comun(carpeta / "TAREA.md") else None
    app = e.get("app") if isinstance(e.get("app"), str) and re.fullmatch(r"[a-z0-9][a-z0-9-]{1,40}", e.get("app") or "") else None
    estado = _prop_txt(e.get("estado") or r.get("estado"), 40)
    # Si la entrega dice explícitamente que no trae patch, no se puede aprobar aunque haya un cambios.patch.
    tiene_patch = bool(sha_patch) and e.get("tiene_patch") is not False
    # El recolector viejo no escribía estos campos: se deducen igual que él (flota, cmd_entregar).
    solo_diag = _prop_bool(e.get("solo_diagnostico")) or not tiene_patch or estado in ("diagnostico", "bloqueado", "sin_cambios")
    juan = _prop_bool(e.get("requiere_juan_a_mano")) or app in ("wapi-gateway",)
    archivos, total = archivos_tocados(texto_chico(carpeta / "archivos.txt") if archivo_comun(carpeta / "archivos.txt") else None)
    if not juan and any(re.search(r"(^|/)(packages/wapi-gateway|apps/wapi-go)/", a["ruta"]) for a in archivos):
        juan = True
    medios = medios_de(carpeta, e, r, hashes_medios)
    dec = json_chico(carpeta / "DECISION.json", 64_000) if archivo_comun(carpeta / "DECISION.json") else None
    imp = json_chico(carpeta / "IMPORTACION.json", 64_000) if archivo_comun(carpeta / "IMPORTACION.json") else None
    diffstat = texto_chico(carpeta / "diffstat.txt", 20_000) if archivo_comun(carpeta / "diffstat.txt") else None
    tarjeta = {
        "carpeta": nombre,
        "origen": _prop_txt(e.get("origen"), 40),
        "lote": _prop_txt(e.get("lote"), 80),
        "id": _prop_txt(e.get("id") if isinstance(e.get("id"), str) else str(e.get("id") or ""), 80),
        "app": app,
        "tipo": _req_enum(e.get("tipo"), PROP_TIPOS, "otro"),
        "issue": _prop_num(e.get("issue")),
        "pr": _prop_num(e.get("pr")),
        "rama": _prop_txt(e.get("rama"), 200),
        "titulo": _prop_txt(e.get("titulo"), 300) or _prop_txt(titulo_de_tarea(tarea), 300) or nombre,
        "resumen": _prop_txt(e.get("resumen") or r.get("resumen"), 3000),
        "verificador": _prop_txt(e.get("verificador") or v.get("resumen"), 2500),
        "veredicto": _prop_txt(e.get("veredicto") or v.get("veredicto"), 40),
        "estado": estado,
        "tiene_patch": tiene_patch,
        "sha256_patch": sha_patch,
        "commits": _prop_num(e.get("commits") if e.get("commits") is not None else ch.get("commits"), 100_000),
        "solo_diagnostico": solo_diag,
        "requiere_migracion": _prop_bool(e.get("requiere_migracion")) or _prop_bool(r.get("requiere_migracion")) or bool(ch.get("migraciones_nuevas")),
        "requiere_juan_a_mano": juan,
        "front_visible": _prop_bool(e.get("front_visible")) or _prop_bool(r.get("toca_front")) or bool(medios),
        "que_hacer": _prop_txt(e.get("que_hacer"), 400),
        "archivos_n": total or _prop_num(ch.get("total_archivos"), 100_000),
        "diff": diff_de(diffstat),
        "medios": medios,
        "decision": decision_publica(dec),
        "importacion": importacion_publica(imp),
    }
    pe = r.get("pr_existente") if isinstance(r.get("pr_existente"), dict) else {}
    detalle = {
        "informe": _prop_txt(texto_chico(carpeta / "informe.md") if archivo_comun(carpeta / "informe.md") else None, 20000),
        "causa_raiz": _prop_txt(r.get("causa_raiz"), 6000),
        "pruebas": _prop_txt(r.get("pruebas"), 6000),
        "riesgos": _prop_txt(r.get("riesgos"), 4000),
        "decisiones": _prop_lista(r.get("decisiones"), 30, 1500),
        "hallazgos": _prop_lista(r.get("hallazgos"), 30, 1500),
        "tests_nuevos": _prop_lista(r.get("tests_nuevos"), 40, 400),
        "test_falla_sin_arreglo": r.get("test_falla_sin_arreglo") if isinstance(r.get("test_falla_sin_arreglo"), bool) else None,
        "problemas": _prop_lista(v.get("problemas"), 30, 1500),
        "pr_existente": {"numero": _prop_num(pe.get("numero")), "evaluacion": _prop_txt(pe.get("evaluacion"), 2000)} if pe else None,
        "archivos": archivos,
        "chequeos": {k: (len(ch[k]) if isinstance(ch.get(k), list) else ch.get(k) if isinstance(ch.get(k), (int, bool)) else None)
                     for k in ("commits", "total_archivos", "migraciones_nuevas", "migraciones_editadas", "tests_borrados",
                               "archivos_sensibles", "fuera_de_la_app", "commits_con_coautor", "en_main")},
        "base": _prop_txt(e.get("base"), 64),
    }
    item = {"carpeta": nombre, "tarjeta": tarjeta, "detalle": detalle}
    item["huella"] = huella(item)
    return item


# ───────────────────────────── PRs de GitHub ─────────────────────────────

CONSULTA_PRS = """query($q: String!, $despues: String) {
  rateLimit { cost remaining }
  search(query: $q, type: ISSUE, first: 50, after: $despues) {
    pageInfo { hasNextPage endCursor }
    nodes { ... on PullRequest {
      number title url isDraft headRefName createdAt updatedAt mergeable reviewDecision
      author { login } repository { name } labels(first: 20) { nodes { name } }
      commits(last: 1) { nodes { commit { statusCheckRollup { state
        contexts(first: 60) { nodes { ... on CheckRun { name conclusion status } ... on StatusContext { context state } } }
      } } } }
    } }
  }
}"""
# 26-nov: PRs abiertos de toda la org, sin filtro de autor, solo para cond_merge. Únicamente la URL: 1 punto de cupo por página.
CONSULTA_ABIERTOS = """query($q: String!, $despues: String) {
  rateLimit { cost remaining }
  search(query: $q, type: ISSUE, first: 100, after: $despues) {
    issueCount
    pageInfo { hasNextPage endCursor }
    nodes { ... on PullRequest { url } }
  }
}"""
RAMAS_JERRY = re.compile(r"(agent|hermes|jerry)/")
CI_ROJO = {"FAILURE", "ERROR", "TIMED_OUT", "CANCELLED", "ACTION_REQUIRED"}
# 17-nov (cuenta propia): cuentas con las que Jerry 2.0 abre PRs. La de Juan queda por los PRs viejos; jerry-funnelchat la usa
# también Jerry 1.0, pero sus PRs van en fix/*, feat/*… y RAMAS_JERRY los deja afuera.
GH_AUTORES = ("jerry-funnelchat", "juanmanuelcanchala-ai")


def autores_gh(valor) -> list:
    """Cuentas para la búsqueda de PRs: `valor` (texto con comas o lista) o GH_AUTORES. Solo logins válidos de GitHub."""
    partes = re.split(r"[,\s]+", valor) if isinstance(valor, str) else list(valor or [])
    autores = [a for a in partes if isinstance(a, str) and re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})", a)]
    return list(dict.fromkeys(autores)) or list(GH_AUTORES)


def ci_de(nodo: dict) -> str:
    """Misma regla que la consola (web/src/lib/servidor/prs.ts): rojo si algún check falló."""
    try:
        roll = nodo["commits"]["nodes"][0]["commit"]["statusCheckRollup"]
    except (KeyError, IndexError, TypeError):
        roll = None
    if not roll:
        return "sin-ci"
    for c in ((roll.get("contexts") or {}).get("nodes") or []):
        if isinstance(c, dict) and str(c.get("conclusion") or c.get("state") or "").upper() in CI_ROJO:
            return "rojo"
    return "verde" if roll.get("state") == "SUCCESS" else "pendiente"


def merge_por_pr(merge: dict) -> dict:
    """url del PR -> (clave, entrada). Si varias tarjetas comparten PR gana la que sigue abierta; si empatan, la última."""
    abiertas, out, rango = {"humano", "nuevo", "deploy_fallo", "mergeado"}, {}, {}
    for clave, e in merge.items():
        if isinstance(e, dict) and isinstance(e.get("pr"), str):
            r = (e.get("estado") in abiertas, RE_TARJETA.fullmatch(clave) is not None)
            if e["pr"] not in out or r >= rango[e["pr"]]:
                out[e["pr"]], rango[e["pr"]] = (clave, e), r
    return out


def armar_pr(nodo: dict, por_pr: dict, aprobados) -> dict | None:
    url = nodo.get("url")
    if not isinstance(url, str) or not RE_PR_CUALQUIERA.fullmatch(url) or not RAMAS_JERRY.match(str(nodo.get("headRefName") or "")):
        return None
    clave, e = por_pr.get(url, (None, None))
    mergeable = nodo.get("mergeable")
    return {
        "url": url,
        "repo": cortar(sanear((nodo.get("repository") or {}).get("name") or url.split("/")[4]), 80),
        "numero": int(nodo.get("number") or url.rsplit("/", 1)[1]),
        "titulo": limpiar(nodo.get("title") or "", 400),
        "rama": limpiar(nodo.get("headRefName"), 200),
        "autor": limpiar((nodo.get("author") or {}).get("login"), 80),
        "borrador": bool(nodo.get("isDraft")),
        "ci": ci_de(nodo),
        "revision": limpiar(nodo.get("reviewDecision"), 30),
        "conflictos": True if mergeable == "CONFLICTING" else False if mergeable == "MERGEABLE" else None,
        "etiquetas": [cortar(sanear(x.get("name") or ""), 60) for x in ((nodo.get("labels") or {}).get("nodes") or [])
                      if isinstance(x, dict) and x.get("name")][:30],
        "tarjeta_id": clave if clave and RE_TARJETA.fullmatch(clave) else None,
        "merge": proyectar_merge(e, url in aprobados),
        "ok_juan": url in aprobados,
        "creado_at": iso(nodo.get("createdAt")),
        "actualizado_at": iso(nodo.get("updatedAt")),
    }


# ───────────────────────────── órdenes: lista cerrada y validación ─────────────────────────────

def corre_guion(cmdline: bytes, guion: str) -> bool:
    """True si esa línea de comandos (argumentos separados por NUL, como en /proc/<pid>/cmdline) EJECUTA el guion: es el
    programa o el primer argumento de un intérprete (`bash guion.sh`). Que el nombre aparezca en otro lado (un grep, un
    editor, un `ssh host '… guion.sh …'`) no cuenta."""
    args = [a.decode("utf-8", "replace") for a in cmdline.split(b"\0") if a]
    if not args:
        return False
    if os.path.basename(args[0]) == guion:
        return True
    interprete = os.path.basename(args[0]) in ("bash", "sh", "dash", "zsh", "env")
    resto = [a for a in args[1:] if not a.startswith("-")]
    return interprete and bool(resto) and os.path.basename(resto[0]) == guion


class Rechazo(Exception):
    """La orden no se ejecuta (no se reconoce, venció, está apagada o no aplica)."""


class Fallo(Exception):
    """La orden se intentó y falló."""


# Frenos de la lista del servidor que el puente SÍ maneja: banderas que los scripts solo consultan con .exists().
FRENOS_TORRE = {
    "drenar": "El runner de hermes no arranca nada nuevo; lo que corre termina (kiro-runner.py: memoria_ok)",
    "no-push": "Los agentes trabajan pero el arreglo queda en la rama local, sin push ni PR (kiro-runner.py: no_push)",
    "freno-qa": "Con el QA con video en rojo, el PR queda para una persona (merge-auto.py: FRENO_QA)",
    "merge-auto-off": "merge-auto sale sin hacer nada: ningún PR va solo a producción (merge-auto.py:82)",
}
# Frenos de la lista del servidor que el puente NO maneja, con el motivo que se le devuelve a la Torre.
FRENOS_FUERA = {
    "stop-all": "stop-all no se maneja desde la Torre: en hermes el freno total es `~/pipeline/fischer frena|sigue`, que además "
                "pausa y reanuda los crons, avisa en Discord y arranca el runner. Tocar solo la bandera deja el sistema a medias.",
    "solo-pedidos": "solo-pedidos no se maneja desde la Torre: solo tiene efecto con stop-all puesto y va por "
                    "`~/pipeline/fischer solo-pedidos` (reanuda el cron de pedidos y arranca el runner).",
}
PARAMS = {"tarjeta.comentar": {"texto"}, "tarjeta.destrabar": {"texto"}, "pr.aprobar": {"nota"}, "freno.poner": {"nota"},
          "freno.quitar": set(), "decidir_requerimiento": {"decision", "motivo", "editar"},
          "decidir_propuesta": {"decision", "motivo", "sha256_patch", "por"},
          # 26-nov (sin Discord): lo que Juan hacía en los hilos de #specs-fischer y #reuniones. Las ejecuta jerry-orden.py
          "spec.decidir": {"spec", "decision", "nota"}, "spec.responder": {"spec", "texto"},
          "reunion.salir": {"reunion"}, "reunion.entrar": {"url"}}
# La clave de cada orden de jerry-orden.py: puede venir en `objetivo`, en params o en los dos (entonces, iguales).
RE_SPEC_CLAVE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_#:\-]{1,119}")   # accounts#1887, sentry:issue-7861345396, roadmap:3f30…
CLAVE_JERRY = {"spec.decidir": ("spec", RE_SPEC_CLAVE, "Clave de spec inválida"),
               "spec.responder": ("spec", RE_SPEC_CLAVE, "Clave de spec inválida"),
               "reunion.salir": ("reunion", RE_REUNION_ID, "Id de reunión inválido"),
               "reunion.entrar": ("url", RE_MEET_URL, "El link debe ser https://meet.google.com/xxx-xxxx-xxx")}
JERRY_ORDEN_S = 90


def respuesta_jerry(out: str | None) -> dict | None:
    """La línea JSON {"ok": bool, "mensaje": str} que imprime jerry-orden.py: la última línea que lo sea (antes puede
    haber trazas). None si no hay ninguna."""
    for linea in reversed((out or "").splitlines()[-50:]):
        linea = linea.strip()
        if not linea.startswith("{"):
            continue
        try:
            d = json.loads(linea)
        except ValueError:
            continue
        if isinstance(d, dict) and isinstance(d.get("ok"), bool):
            m = d.get("mensaje")
            return {"ok": d["ok"], "mensaje": cortar(redactar(sanear(m)).strip(), 1500) if isinstance(m, str) else ""}
    return None


def _texto_orden(v, tope: int, nombre: str, obligatorio: bool = False) -> str | None:
    if v is None:
        if obligatorio:
            raise Rechazo(f"Falta «{nombre}»")
        return None
    if not isinstance(v, str):
        raise Rechazo(f"«{nombre}» debe ser texto")
    t = _CTRL.sub("", v.replace("\r\n", "\n").replace("\r", "\n")).encode("utf-8", "replace").decode("utf-8").strip()
    if u16(t) > tope:
        raise Rechazo(f"«{nombre}» es muy largo (máximo {tope})")
    if not t:
        if obligatorio:
            raise Rechazo(f"«{nombre}» está vacío")
        return None
    return t


def quien_pide(o) -> str:
    """Nombre de quien pidió la orden, sin nada que pueda romper un comentario o una línea de log."""
    q = o.get("pedido_por_nombre") if isinstance(o, dict) else None
    q = re.sub(r"\s+", " ", re.sub(r"[\[\]|\x00-\x1f\x7f]", " ", q)).strip() if isinstance(q, str) else ""
    return cortar(q, 60) or "alguien"


def validar_edicion(e) -> dict:
    """Las ediciones rápidas de la PO al decidir un requerimiento: solo esos cinco campos, cada uno con su forma."""
    if e is None:
        return {}
    if not isinstance(e, dict) or set(e) - set(REQ_EDITABLES):
        raise Rechazo("Ediciones no reconocidas")
    out = {}
    if e.get("titulo") is not None:
        t = _texto_orden(e["titulo"], 200, "titulo", obligatorio=True)
        if len(t) < 3 or "\n" in t:
            raise Rechazo("El título debe tener entre 3 y 200 caracteres, en una línea")
        out["titulo"] = t
    if e.get("problema") is not None:
        out["problema"] = _texto_orden(e["problema"], 4000, "problema", obligatorio=True)
    if e.get("app") is not None:
        if not isinstance(e["app"], str) or e["app"] not in REQ_APPS:
            raise Rechazo("Esa app no es del monorepo")
        out["app"] = e["app"]
    for k, validos in (("prioridad", REQ_PRIORIDADES), ("tipo", REQ_TIPOS)):
        if e.get(k) is not None:
            if e[k] not in validos:
                raise Rechazo(f"«{k}» inválido")
            out[k] = e[k]
    return out


def validar_orden(o, ahora: float) -> dict:
    """Vuelve a validar TODO lo que llega de internet contra la lista cerrada. Devuelve la orden normalizada o lanza Rechazo."""
    if not isinstance(o, dict):
        raise Rechazo("La orden no es un objeto")
    oid, tipo, objetivo, params = o.get("id"), o.get("tipo"), o.get("objetivo"), o.get("params")
    if not isinstance(oid, str) or not RE_UUID.fullmatch(oid):
        raise Rechazo("Id de orden inválido")
    if not isinstance(tipo, str) or tipo not in PARAMS:
        raise Rechazo(f"Tipo de orden desconocido: {cortar(sanear(tipo), 40)!r}")
    if not isinstance(objetivo, str):
        raise Rechazo("Objetivo inválido")
    params = {} if params is None else params
    if not isinstance(params, dict) or set(params) - PARAMS[tipo]:
        raise Rechazo("Parámetros no reconocidos")
    vence = a_epoch(o.get("vence_at"))
    if vence is None:
        raise Rechazo("La orden no trae vencimiento")
    if vence <= ahora:
        raise Rechazo(f"La orden venció a las {iso(vence)}: no se ejecuta tarde")
    n = {"id": oid.lower(), "tipo": tipo, "objetivo": objetivo, "quien": quien_pide(o), "params": {}}
    if tipo.startswith("tarjeta."):
        if not RE_TARJETA.fullmatch(objetivo):
            raise Rechazo("Id de tarjeta inválido")
        n["params"]["texto"] = _texto_orden(params.get("texto"), 2000, "texto", obligatorio=tipo == "tarjeta.comentar")
    elif tipo == "pr.aprobar":
        if not RE_PR.fullmatch(objetivo) or objetivo.split("/")[4].startswith((".", "-")):
            raise Rechazo("URL de PR inválida")
        n["params"]["nota"] = _texto_orden(params.get("nota"), 500, "nota")
    elif tipo == "decidir_requerimiento":
        if not RE_REQ_ID.fullmatch(objetivo):
            raise Rechazo("Id de requerimiento inválido")
        decision = params.get("decision")
        if decision not in ("aprobar", "descartar"):
            raise Rechazo("La decisión debe ser «aprobar» o «descartar»")
        n["params"] = {"decision": decision,
                       "motivo": _texto_orden(params.get("motivo"), 1000, "motivo", obligatorio=decision == "descartar"),
                       "editar": validar_edicion(params.get("editar"))}
    elif tipo == "decidir_propuesta":
        if not PROP_RE_CARPETA.fullmatch(objetivo):
            raise Rechazo("Carpeta de propuesta inválida")
        decision = params.get("decision")
        if decision not in PROP_DECISIONES:
            raise Rechazo("La decisión debe ser «aprobado» o «descartado»")
        sha = params.get("sha256_patch")
        if not isinstance(sha, str) or not (sha == "" or RE_SHA256.fullmatch(sha)):
            raise Rechazo("Falta el sha256 de cambios.patch que se revisó (sha256_patch)")
        por = params.get("por")
        if not isinstance(por, str) or len(por) > 200 or not RE_CORREO.fullmatch(por.strip()):
            raise Rechazo("Falta el correo de quien decide («por»)")
        n["params"] = {"decision": decision, "sha256_patch": sha, "por": por.strip().lower(),
                       "motivo": _texto_orden(params.get("motivo"), 1000, "motivo")}
    elif tipo in CLAVE_JERRY:
        campo, patron, error = CLAVE_JERRY[tipo]
        valores = [x for x in (objetivo, params.get(campo)) if x not in (None, "")]
        if not valores:
            raise Rechazo(f"Falta «{campo}»")
        if any(not isinstance(x, str) or not patron.fullmatch(x) for x in valores):
            raise Rechazo(error)
        if len(set(valores)) > 1:
            raise Rechazo(f"«{campo}» no coincide con el objetivo de la orden")
        n["objetivo"] = valores[0]
        n["params"] = {campo: valores[0]}
        if tipo == "spec.decidir":
            if params.get("decision") not in ("aprobar", "descartar"):
                raise Rechazo("La decisión debe ser «aprobar» o «descartar»")
            n["params"]["decision"] = params["decision"]
            if (nota := _texto_orden(params.get("nota"), 1000, "nota")):
                n["params"]["nota"] = nota
        elif tipo == "spec.responder":
            n["params"]["texto"] = _texto_orden(params.get("texto"), 4000, "texto", obligatorio=True)
    else:
        if objetivo in FRENOS_FUERA:
            raise Rechazo(FRENOS_FUERA[objetivo])
        if objetivo not in FRENOS_TORRE:
            raise Rechazo("Freno desconocido")
        if tipo == "freno.poner":
            n["params"]["nota"] = _texto_orden(params.get("nota"), 500, "nota")
    return n


# ───────────────────────────── la Torre (HTTPS) ─────────────────────────────

class ErrorTemporal(Exception):
    """Red caída, 5xx o 503: se reintenta con espera creciente."""


class ErrorAuth(Exception):
    """401 o 403: se registra y se espera 5 minutos."""


class ErrorLote(Exception):
    """El servidor rechazó el contenido (4xx que no es de autenticación)."""


class Torre:
    """Cliente mínimo de la Torre: una conexión HTTPS que se reutiliza, el secreto solo en el header."""

    def __init__(self, url: str, key: str):
        u = urllib.parse.urlsplit(url.strip().rstrip("/"))
        local = u.hostname in ("127.0.0.1", "localhost", "::1")
        if u.scheme != "https" and not (u.scheme == "http" and local):
            raise ValueError("TORRE_URL debe ser https://")
        if not u.hostname or not key.strip():
            raise ValueError("TORRE_URL o TORRE_KEY vacíos")
        self._tls, self._host, self._puerto, self._base = u.scheme == "https", u.hostname, u.port, u.path.rstrip("/")
        self._cab = {"Authorization": "Bearer " + key.strip(), "User-Agent": f"jerry-puente/{VERSION}", "Accept": "application/json"}
        self._con = None

    def cerrar(self):
        try:
            if self._con:
                self._con.close()
        finally:
            self._con = None

    def pedir(self, metodo: str, ruta: str, cuerpo=None, timeout: float = 75, reintentar: bool = True, tipo: str = "application/json"):
        """Devuelve (status, json|None). Lanza ErrorTemporal, ErrorAuth o ErrorLote. `tipo`: Content-Type del cuerpo
        (los medios van crudos, con el suyo)."""
        datos = None if cuerpo is None else (cuerpo if isinstance(cuerpo, bytes) else json.dumps(cuerpo, ensure_ascii=False).encode("utf-8"))
        cab = dict(self._cab)
        if datos is not None:
            cab["Content-Type"] = tipo
        ultimo = None
        for intento in (0, 1):   # una conexión reutilizada puede haber caducado: se reabre una vez
            try:
                if self._con is None:
                    clase = http.client.HTTPSConnection if self._tls else http.client.HTTPConnection
                    self._con = clase(self._host, self._puerto, timeout=timeout)
                self._con.request(metodo, self._base + ruta, body=datos, headers=cab)
                r = self._con.getresponse()
                crudo, st = r.read(4_000_000), r.status
                if not r.isclosed():   # respuesta más larga de lo esperado: esa conexión no se reutiliza
                    self.cerrar()
                break
            except (OSError, http.client.HTTPException) as e:
                self.cerrar()
                ultimo = e
                if intento or not reintentar or isinstance(e, TimeoutError):
                    raise ErrorTemporal(f"{type(e).__name__}") from None
        else:
            raise ErrorTemporal(f"{type(ultimo).__name__}")
        try:
            d = json.loads(crudo.decode("utf-8", "replace")) if crudo else None
        except ValueError:
            d = None
        if st in (401, 403):
            raise ErrorAuth(f"HTTP {st}")
        if st >= 500 or st in (408, 425, 429):
            self.cerrar()
            raise ErrorTemporal(f"HTTP {st}")
        if st >= 400 and st != 409:
            raise ErrorLote(f"HTTP {st}: {resumen_rechazo(d)}")
        return st, d


def resumen_rechazo(d) -> str:
    """Qué rechazó el esquema, sin copiar contenido: rutas de los campos y el mensaje corto."""
    if isinstance(d, dict) and isinstance(d.get("issues"), list):
        partes = [".".join(str(p) for p in (i.get("path") or [])) + ": " + str(i.get("message") or "")[:60]
                  for i in d["issues"][:6] if isinstance(i, dict)]
        return "; ".join(partes)[:500]
    if isinstance(d, dict) and d.get("error"):
        return str(d["error"])[:200]
    return "sin detalle"


def leer_secreto(ruta) -> tuple[str, str]:
    """TORRE_URL y TORRE_KEY de ~/.hermes/torre-control.env. Exige 0600: un secreto legible por otros no se usa."""
    st = os.stat(ruta)
    if st.st_mode & 0o077:
        raise PermissionError(f"{ruta} debe ser 0600 (chmod 600)")
    v = {}
    with open(ruta, encoding="utf-8") as f:
        for linea in f:
            linea = linea.strip()
            if linea and not linea.startswith("#") and "=" in linea:
                k, _, val = linea.partition("=")
                v[k.strip().removeprefix("export ").strip()] = val.strip().strip("'\"")
    if not v.get("TORRE_URL") or not v.get("TORRE_KEY"):
        raise ValueError(f"a {ruta} le falta TORRE_URL o TORRE_KEY")
    return v["TORRE_URL"], v["TORRE_KEY"]


# ───────────────────────────── sesiones: transcripciones en vivo (desde 1.5.0) ─────────────────────────────
#
# Lo que hace cada agente en su sesión (los JSONL de Claude Code de los encargos y del pipeline), las reuniones NO privadas
# a las que entra Jerry (vivo.txt mientras dura, transcripcion.txt al terminar) y el chat de WhatsApp de cada encargo
# (conversacion.txt). Cada 30 s se lee solo lo nuevo (offsets en ~/pipeline/state/torre-sesiones.json), se condensa, se
# tapa (secretos, teléfonos, correos y jids) y se manda a POST /api/v1/ops/sesiones. Contrato: docs/SESIONES.md.
# Interruptor: ~/pipeline/state/torre-sesiones-off. Un fallo de este bloque nunca frena el resto del puente.

CADA_SESIONES = 30
SESIONES_HORAS_INICIAL = 24          # la primera vez, solo las sesiones de Claude tocadas en estas horas
SESIONES_DIAS = 14                   # retención en la Torre: lo más viejo que se sube (reuniones y chats)
SESION_QUIETA_S = 30 * 60            # un JSONL sin cambios en 30 min es una sesión terminada
SESIONES_TOPE_EVENTOS = 2000         # eventos por pasada (el resto sale en la siguiente)
SESIONES_TOPE_CLAUDE = 1400          # de esos, lo más que se llevan los agentes: reuniones y chats no se quedan sin turno
SESIONES_LOTE_EVENTOS, SESIONES_LOTE_SESIONES, SESIONES_LOTE_BYTES = 2500, 40, 1_800_000
SESION_LEER_MAX = 1_000_000          # bytes de un JSONL que se leen por pasada (menos si queda poco presupuesto)
SESION_LINEA_MAX = 8_000_000         # una línea más larga que esto (un resultado enorme) se salta
SESION_TEXTO_MAX, SESION_RESULTADO_MAX, SESION_PENSAMIENTO_MAX, SESION_ENTRADA_MAX = 6000, 1500, 1500, 600
SESION_NOMBRES_MAX = 64              # ids de herramientas que se recuerdan para nombrar su resultado
WA_MENSAJES = 80                     # mensajes de conversacion.txt antes de crear el encargo
REUNION_TXT_MAX = 400_000            # una transcripción más grande que esto se corta
GEMINI_PARRAFOS = 200
REUNION_FUENTES = ("bot", "gemini", "archivo")   # nunca «whatsapp» (las ideas del grupo del Comité)
VPS_HERMES = "jerry-2"

# Carpetas de proyectos de Claude Code que se miran (relativas al home). Desde el 23-nov todo corre con ~/.claude-reserva.
CLAUDE_PROYECTOS = (".claude-reserva/projects", ".claude/projects")
# Solo estos proyectos: los encargos y los repos del pipeline. Nunca /tmp, cachés ni el home (sesiones a mano de una persona).
RE_PROYECTO_ENCARGO = re.compile(r"-home-hermes-encargos-(\d{4}-\d{6}-[a-z0-9-]{0,80})")
RE_PROYECTO_REPO = re.compile(r"-home-hermes-repos-[A-Za-z0-9._-]{1,160}")
RE_SESION_STEM = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
RE_TARJETA_SESION = re.compile(r"(t_[0-9a-f]{8})(-[a-z]{1,8})?\.txt")

# El rol de una sesión del pipeline sale de su primer mensaje (el prompt con que la lanzan). En orden: lo más específico primero.
ROLES_PROMPT = (
    ("segundo revisor", "gatekeeper"), ("juez de specs", "po"), ("analista de specs", "analista"), ("aprobador de specs", "aprobador"),
    ("investigador de bugs", "investigador"), ("feedback de usuarios", "po"), ("product owner", "po"), ("estima el esfuerzo", "po"),
    ("eres el atacante", "atacante"), ("eres el auditor", "auditor"), ("eres el revisor", "revisor"), ("eres el qa", "qa"),
    ("test-writer", "tests"), ("eres el analista", "analista"), ("centinela", "centinela"), ("eres el evaluador", "evaluador"),
    ("mantenimiento", "mantenimiento"),
)
TITULO_ROL = {"implementador": "Encargo", "po": "Agente de producto", "analista": "Analista", "aprobador": "Aprobación de spec",
              "gatekeeper": "Segundo revisor", "investigador": "Investigador", "atacante": "Atacante", "auditor": "Auditor",
              "revisor": "Revisor", "qa": "QA", "tests": "Tests", "centinela": "Centinela", "evaluador": "Evaluador",
              "mantenimiento": "Mantenimiento", "programador": "Programador", "jerry": "Jerry"}
SUFIJO_ROL = {"-tw": "tests"}
# Mensajes «de usuario» que en realidad son avisos del sistema al agente (una tarea de fondo terminó, un recordatorio…)
RE_AVISO_AGENTE = re.compile(r"\s*<(?:task-notification|system-reminder|local-command-[a-z]+|command-[a-z]+)>")
RE_REF_ISSUE = re.compile(r"\b((?:Funnelchat|funnelchat|nova|fun-api|funnelchat-mobile|accounts|conversations|communities|stats|super-agents)#\d{1,7})\b")
RE_REF_PR = re.compile(r"https://github\.com/[\w.-]+/([\w.-]+)/pull/(\d{1,7})")

# Reuniones y chats
RE_LINEA_REUNION = re.compile(r"\[(\d{1,2}):(\d{2}):(\d{2})\]\s+([^:\n]{1,120}?):\s?(.*)")
RE_LINEA_VIVO = re.compile(r"\[(\d{1,2}):(\d{2}):(\d{2})\]\s+(.*)")
RE_CARPETA_REUNION = re.compile(r"\d{4}-\d{6}-[A-Za-z0-9._-]{1,120}")   # «1128-231018-qqd-bcde-fgd»; nunca __pycache__ ni .venv
RE_LINEA_WA = re.compile(r"\[(\d{1,2})-([a-z]{3})\s+(\d{1,2}):(\d{2})\]\s+([^:\n]{1,80}?):\s?(.*)")

# Lo que `redactar` no cubre: claves privadas, llaves de Google, líneas de .env y los datos de contacto.
_SECRETOS_SESION = (
    (re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|$)"), "[clave privada]"),
    (re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b"), "[redactado]"),
    (re.compile(r"\b([A-Z][A-Z0-9_]*(?:KEY|TOKEN|SECRET|PASSWORD|PASS|PWD|DSN|CREDENTIALS?)[A-Z0-9_]*)=(?!\[redactado\])(\"[^\"\n]*\"|'[^'\n]*'|[^\s\"'`]+)"),
     r"\1=[redactado]"),
)
RE_JID = re.compile(r"(?i)\b\d{5,}(?:-\d+)?@(?:s\.whatsapp\.net|g\.us|c\.us|lid|broadcast)\b")
RE_CORREO_SESION = re.compile(r"(?<![\w.+\-])[\w.+\-]+@[\w\-]+(?:\.[\w\-]+)*\.[A-Za-z]{2,}\b")
RE_TEL_MAS = re.compile(r"\+\d[\d\s().\-]{7,}\d")
# Sin «+»: celular colombiano (3 + 9 dígitos) o con indicativo de país (57, 52, 54, 34, 593…; 1 + 10 dígitos). Un epoch
# (17…, 10 dígitos), un id de Sentry (7…) o de una corrida de GitHub (4…, 11 dígitos) se quedan.
RE_TEL_PELADO = re.compile(r"(?<![\w./#\-])(?:3\d{9}|(?:5[1-8]|59\d|50[2-7]|34)\d{8,11}|1\d{10})(?![\w./\-])")
# Una mención de WhatsApp que quedó como «@<número>» y no es un teléfono conocido: casi siempre el LID de la persona.
# Nunca un epoch (`date -d @1773335974`): 10 o 13 dígitos que empiezan por 15–19 se quedan.
RE_MENCION_WA = re.compile(r"(?<![\w@.])@(?!1[5-9]\d{8}(?!\d)|1[5-9]\d{11}(?!\d))\d{8,16}(?!\d)")


def tapar(s) -> str:
    """Texto de una transcripción listo para subir: sin controles, sin secretos, sin teléfonos, correos ni jids.
    Los mismos patrones que taparSecretos en src/lib/ops/sesiones.ts (allá se repite como defensa en profundidad)."""
    s = sanear(s)
    if len(s) >= 8:
        s = redactar(s)
        for patron, reemplazo in _SECRETOS_SESION:
            s = patron.sub(reemplazo, s)
    s = RE_JID.sub("[whatsapp]", s)
    s = RE_CORREO_SESION.sub("[correo]", s)
    s = RE_TEL_MAS.sub(lambda m: "[teléfono]" if sum(c.isdigit() for c in m.group(0)) >= 9 else m.group(0), s)
    s = RE_TEL_PELADO.sub("[teléfono]", s)
    return RE_MENCION_WA.sub("@[whatsapp]", s)


def texto_sesion(s, tope: int = SESION_TEXTO_MAX) -> str | None:
    if s is None:
        return None
    return cortar(tapar(s), tope)


def datos_sesion(d) -> dict | None:
    """`datos` de un evento o sesión: tapado y acotado (el servidor rechaza nada, pero recorta a 8 KB)."""
    if not d:
        return None
    def rec(o, prof=0):
        if isinstance(o, str):
            return texto_sesion(o, 2000)
        if isinstance(o, bool) or o is None or isinstance(o, int):
            return o
        if isinstance(o, float):
            return o if o == o and abs(o) != float("inf") else None
        if prof >= 5:
            return texto_sesion(json.dumps(o, ensure_ascii=False, default=str), 400)
        if isinstance(o, dict):
            return {cortar(sanear(k), 80): rec(v, prof + 1) for k, v in list(o.items())[:60]}
        if isinstance(o, (list, tuple)):
            return [rec(v, prof + 1) for v in list(o)[:100]]
        return texto_sesion(str(o), 400)
    return recortar_obj(rec(d), 6000)


def _cortar_crudo(v, tope: int) -> str:
    s = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, default=str)
    return s if len(s) <= tope else s[: tope - 1] + "…"


def resumen_herramienta(nombre: str, entrada) -> tuple[str, dict]:
    """(texto de una línea, entrada resumida) de un tool_use: el comando, el archivo o el patrón; nunca el contenido que escribe."""
    e = entrada if isinstance(entrada, dict) else {}
    n = (nombre or "").strip()
    corto = lambda k, t=SESION_ENTRADA_MAX: _cortar_crudo(e.get(k), t) if e.get(k) is not None else None
    if n == "Bash":
        d = {"comando": corto("command"), "descripcion": corto("description", 200)}
        return (d["descripcion"] + ": " if d["descripcion"] else "") + (d["comando"] or ""), d
    if n in ("Read", "NotebookRead"):
        d = {"archivo": corto("file_path", 300) or corto("notebook_path", 300), "desde": e.get("offset"), "lineas": e.get("limit")}
        return d["archivo"] or "", d
    if n in ("Edit", "MultiEdit", "Write", "NotebookEdit"):
        cambios = e.get("edits") if isinstance(e.get("edits"), list) else None
        d = {"archivo": corto("file_path", 300) or corto("notebook_path", 300),
             "cambios": len(cambios) if cambios is not None else None,
             "largo": len(e["content"]) if isinstance(e.get("content"), str) else None}
        return d["archivo"] or "", d
    if n == "Grep":
        d = {"patron": corto("pattern", 300), "ruta": corto("path", 300), "glob": corto("glob", 120)}
        return " ".join(x for x in (d["patron"], d["ruta"], d["glob"]) if x), d
    if n == "Glob":
        d = {"patron": corto("pattern", 300), "ruta": corto("path", 300)}
        return " ".join(x for x in (d["patron"], d["ruta"]) if x), d
    if n == "WebFetch":
        d = {"url": corto("url", 400)}
        return d["url"] or "", d
    if n == "WebSearch":
        d = {"busqueda": corto("query", 300)}
        return d["busqueda"] or "", d
    if n in ("Task", "Agent"):
        d = {"descripcion": corto("description", 300), "tipo": corto("subagent_type", 80)}
        return d["descripcion"] or "", d
    if n == "TodoWrite":
        todos = e.get("todos") if isinstance(e.get("todos"), list) else []
        items = [_cortar_crudo(t.get("content"), 120) for t in todos[:12] if isinstance(t, dict) and t.get("content")]
        return f"{len(todos)} pendientes", {"pendientes": items}
    texto = _cortar_crudo(e, SESION_ENTRADA_MAX) if e else ""
    return texto, {"entrada": texto} if texto else {}


def texto_resultado(contenido) -> str:
    """El contenido de un tool_result (texto o lista de bloques): solo el texto; las imágenes se nombran."""
    if isinstance(contenido, str):
        return contenido
    partes = []
    for b in contenido if isinstance(contenido, list) else []:
        if isinstance(b, dict):
            if b.get("type") == "text" and isinstance(b.get("text"), str):
                partes.append(b["text"])
            elif b.get("type") == "image":
                partes.append("[imagen]")
    return "\n".join(partes)


def eventos_de_linea(o: dict, nombres: dict) -> tuple[list, str | None, str | None]:
    """(eventos sin seq, modelo, primer texto del usuario) de una línea del JSONL de Claude Code. `nombres` guarda
    id de tool_use → nombre para poner el nombre de la herramienta en su resultado (puede llegar en otra pasada)."""
    if not isinstance(o, dict):
        return [], None, None
    tipo, msg = o.get("type"), o.get("message") if isinstance(o.get("message"), dict) else {}
    ts = o.get("timestamp") if isinstance(o.get("timestamp"), str) else None
    contenido = msg.get("content")
    out, modelo, pedido = [], None, None
    if tipo == "user":
        if isinstance(contenido, str):
            if contenido.strip():
                aviso = bool(RE_AVISO_AGENTE.match(contenido))
                pedido = None if aviso else contenido
                out.append({"ts": ts, "rol": "sistema", "tipo": "mensaje", "autor": "Aviso" if aviso else "Pedido", "texto": texto_sesion(contenido)})
            return out, None, pedido
        for b in contenido if isinstance(contenido, list) else []:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "tool_result":
                tid = b.get("tool_use_id") if isinstance(b.get("tool_use_id"), str) else None
                datos = {"error": True} if b.get("is_error") else {}
                if tid:
                    datos["id"] = tid[-24:]
                out.append({"ts": ts, "rol": "herramienta", "tipo": "resultado", "herramienta": nombres.get(tid) if tid else None,
                            "texto": texto_sesion(texto_resultado(b.get("content")), SESION_RESULTADO_MAX), "datos": datos or None})
            elif b.get("type") == "text" and isinstance(b.get("text"), str) and b["text"].strip():
                aviso = bool(RE_AVISO_AGENTE.match(b["text"]))
                pedido = pedido or (None if aviso else b["text"])
                out.append({"ts": ts, "rol": "sistema", "tipo": "mensaje", "autor": "Aviso" if aviso else "Pedido", "texto": texto_sesion(b["text"])})
        return out, None, pedido
    if tipo == "assistant":
        modelo = msg.get("model") if isinstance(msg.get("model"), str) and msg.get("model") != "<synthetic>" else None
        for b in contenido if isinstance(contenido, list) else []:
            if not isinstance(b, dict):
                continue
            t = b.get("type")
            if t == "text" and isinstance(b.get("text"), str) and b["text"].strip():
                out.append({"ts": ts, "rol": "agente", "tipo": "texto", "texto": texto_sesion(b["text"])})
            elif t == "thinking" and isinstance(b.get("thinking"), str) and b["thinking"].strip():
                out.append({"ts": ts, "rol": "agente", "tipo": "pensamiento", "texto": texto_sesion(b["thinking"], SESION_PENSAMIENTO_MAX)})
            elif t == "tool_use":
                nombre = b.get("name") if isinstance(b.get("name"), str) else "?"
                tid = b.get("id") if isinstance(b.get("id"), str) else None
                if tid:
                    nombres[tid] = nombre
                    while len(nombres) > SESION_NOMBRES_MAX:
                        nombres.pop(next(iter(nombres)))
                texto, entrada = resumen_herramienta(nombre, b.get("input"))
                datos = {k: v for k, v in entrada.items() if v not in (None, "", [])}
                if tid:
                    datos["id"] = tid[-24:]
                out.append({"ts": ts, "rol": "agente", "tipo": "herramienta", "herramienta": cortar(sanear(nombre), 120),
                            "texto": texto_sesion(texto, SESION_ENTRADA_MAX), "datos": datos_sesion(datos)})
    return out, modelo, pedido


def rol_de_prompt(texto) -> str | None:
    """El rol de una sesión del pipeline por su primer mensaje (None si no se reconoce)."""
    if not isinstance(texto, str):
        return None
    bajo = texto[:60000].lower()
    return next((rol for marca, rol in ROLES_PROMPT if marca in bajo), None)


def titulo_de_prompt(rol: str, texto) -> str:
    """«Segundo revisor · funnelchat PR #1554», «Analista · nova#12»… sin copiar el prompt."""
    base = TITULO_ROL.get(rol, rol.capitalize())
    if isinstance(texto, str):
        t = texto[:60000]
        if m := RE_REF_PR.search(t):
            return f"{base} · {m.group(1)} PR #{m.group(2)}"
        if m := RE_REF_ISSUE.search(t):
            return f"{base} · {m.group(1)}"
    return base


def leer_lineas(ruta, pos: int, tope: int = SESION_LEER_MAX) -> tuple[list, int]:
    """[(fin_en_bytes, línea)] completas desde `pos` (unos `tope` bytes) y la posición hasta donde se leyó entero. Si la
    primera línea no cabe en `tope`, se sigue leyendo hasta su fin (máximo SESION_LINEA_MAX); una más larga se salta."""
    with open(ruta, "rb") as f:
        f.seek(pos)
        datos = f.read(max(1, tope))
        if not datos:
            return [], pos
        corte = datos.rfind(b"\n")
        larga = corte < 0
        while corte < 0:                  # la primera línea es más larga que el tope
            if len(datos) > SESION_LINEA_MAX:
                salto = pos + len(datos)
                while True:               # gigante: se busca su fin y se salta entera
                    trozo = f.read(1_000_000)
                    if not trozo:
                        return [], pos
                    k = trozo.find(b"\n")
                    if k >= 0:
                        return [], salto + k + 1
                    salto += len(trozo)
            trozo = f.read(1_000_000)
            if not trozo:
                return [], pos            # todavía se está escribiendo
            k = trozo.find(b"\n")
            datos += trozo if k < 0 else trozo[: k + 1]
            corte = datos.rfind(b"\n")
        if larga and corte + 1 > SESION_LINEA_MAX:
            return [], pos + corte + 1    # terminó en el último trozo pero pasa el máximo: se salta igual
        lineas, inicio = [], 0
        for linea in datos[: corte + 1].split(b"\n")[:-1]:
            inicio += len(linea) + 1
            lineas.append((pos + inicio, linea))
        return lineas, pos + corte + 1


def epoch_de_hora(base: float, h: int, mi: int, s: int) -> float:
    """La hora «hh:mm:ss» (UTC, como escribe hermes) del día de `base`; si queda más de 1 h antes de `base`, es del día siguiente."""
    d = datetime.fromtimestamp(base, timezone.utc)
    t = d.replace(hour=h % 24, minute=mi % 60, second=s % 60, microsecond=0).timestamp()
    return t + 86400 if t < base - 3600 else t


def eventos_transcripcion(texto: str, base: float | None) -> list:
    """Eventos de transcripcion.txt de una reunión. Con el formato del bot («[00:02:18] A: …», PANTALLA…) uno por
    intervención; si no (notas de Gemini) uno por párrafo, como mensaje del sistema."""
    texto = texto[:REUNION_TXT_MAX].replace("\r\n", "\n").replace("\r", "\n")   # las notas de Gemini llegan por correo, con CRLF
    lineas = texto.splitlines()
    if any(RE_LINEA_REUNION.match(l) for l in lineas[:40]):
        out = []
        for l in lineas:
            if m := RE_LINEA_REUNION.match(l):
                h, mi, s, autor, cuerpo = int(m.group(1)), int(m.group(2)), int(m.group(3)), m.group(4).strip(), m.group(5)
                pantalla = autor.upper().startswith("PANTALLA")
                ts = iso(base + h * 3600 + mi * 60 + s) if base else None
                out.append({"ts": ts, "rol": "sistema" if pantalla else "hablante", "tipo": "pantalla" if pantalla else "mensaje",
                            "autor": "PANTALLA" if pantalla else cortar(tapar(autor), 60), "texto": cuerpo,
                            "datos": {"t": f"{h:02d}:{mi:02d}:{s:02d}"}})
            elif out and l.strip():
                out[-1]["texto"] += "\n" + l.strip()
        for e in out:
            e["texto"] = texto_sesion(e["texto"])
        return out
    parrafos = [p.strip() for p in re.split(r"\n\s*\n", texto) if p.strip()][:GEMINI_PARRAFOS]
    return [{"ts": iso(base) if base else None, "rol": "sistema", "tipo": "mensaje", "autor": "Notas de Gemini", "texto": texto_sesion(p)}
            for p in parrafos]


def eventos_vivo(lineas: list, base: float | None) -> list:
    """Eventos de vivo.txt (lo que Jerry oye y contesta mientras dura la reunión): «[23:11:17] texto» o «[…] JERRY: texto»."""
    out = []
    for l in lineas:
        m = RE_LINEA_VIVO.match(l)
        if not m:
            if out and l.strip():
                out[-1]["texto"] += "\n" + l.strip()
            continue
        h, mi, s, cuerpo = int(m.group(1)), int(m.group(2)), int(m.group(3)), m.group(4)
        jerry = cuerpo.startswith("JERRY:")
        out.append({"ts": iso(epoch_de_hora(base, h, mi, s)) if base else None, "rol": "agente" if jerry else "hablante",
                    "tipo": "mensaje", "autor": "JERRY" if jerry else "Sala", "texto": cuerpo[6:].strip() if jerry else cuerpo})
    for e in out:
        e["texto"] = texto_sesion(e["texto"])
    return out


def mensajes_wa(texto: str, anio: int) -> list:
    """Mensajes de conversacion.txt: «[17-nov 15:53] JERRY: texto» y las líneas siguientes con sangría. Hora de hermes (UTC)."""
    out = []
    for l in texto.splitlines():
        m = RE_LINEA_WA.match(l)
        if m and m.group(2) in MESES:
            dia, mes, h, mi = int(m.group(1)), MESES.index(m.group(2)) + 1, int(m.group(3)), int(m.group(4))
            try:
                ts = datetime(anio, mes, dia, h, mi, tzinfo=timezone.utc).timestamp()
            except ValueError:
                ts = None
            out.append({"ts": ts, "autor": m.group(5).strip(), "texto": m.group(6)})
        elif out and l.strip():
            out[-1]["texto"] += "\n" + l.strip()
    # un chat de 30 días puede cruzar el año: lo que quede «en el futuro» es del año anterior
    tope = datetime(anio, 12, 31, 23, 59, tzinfo=timezone.utc).timestamp()
    for x in out:
        if x["ts"] and x["ts"] > tope:
            x["ts"] -= 365 * 86400
    return out


def evento_wa(x: dict) -> dict:
    jerry = x["autor"].upper() == "JERRY"
    return {"ts": iso(x["ts"]) if x["ts"] else None, "rol": "agente" if jerry else "persona", "tipo": "mensaje",
            "autor": "JERRY" if jerry else cortar(tapar(x["autor"]), 60), "texto": texto_sesion(x["texto"])}


def lotes_sesiones(sesiones: list) -> list:
    """Parte la lista de sesiones (cada una con sus eventos) en lotes que el servidor acepta: ≤ 40 sesiones, ≤ 2.500
    eventos y ≤ 1,8 MB. Una sesión con muchos eventos se parte en varias entradas con el mismo id (el upsert las junta)."""
    lotes, actual, n_ev, peso = [], [], 0, 0

    def tam(o) -> int:
        return len(json.dumps(o, ensure_ascii=False).encode("utf-8"))

    def cerrar():
        nonlocal actual, n_ev, peso
        if actual:
            lotes.append({"sesiones": actual})
        actual, n_ev, peso = [], 0, 0

    for s in sesiones:
        cab = {k: v for k, v in s.items() if k != "eventos"}
        p_cab = tam(cab) + 20
        evs = s.get("eventos") or []
        i = 0
        while True:
            if len(actual) >= SESIONES_LOTE_SESIONES or peso + p_cab > SESIONES_LOTE_BYTES or (i < len(evs) and n_ev >= SESIONES_LOTE_EVENTOS):
                cerrar()
            trozo = []
            peso += p_cab
            while i < len(evs):
                pe = tam(evs[i]) + 2
                if trozo and (n_ev + 1 > SESIONES_LOTE_EVENTOS or peso + pe > SESIONES_LOTE_BYTES):
                    break
                trozo.append(evs[i])
                n_ev, peso, i = n_ev + 1, peso + pe, i + 1
            actual.append({**cab, "eventos": trozo})
            if i >= len(evs):
                break
            cerrar()
    cerrar()
    return lotes


def id_sesion(prefijo: str, x: str) -> str:
    """Id que el servidor acepta (RE_ID_SESION): solo letras, números y . _ : -, hasta 160."""
    return f"{prefijo}:{re.sub(r'[^A-Za-z0-9._:-]', '-', x)[:160] or 'x'}"


class Sesiones:
    """Lee lo nuevo de las tres fuentes y arma las sesiones a subir. El estado (offsets, seq) solo avanza con `confirmar`,
    cuando la Torre recibió todo."""

    def __init__(self, rutas, kanban=None, log=print, host: str = VPS_HERMES):
        self.r, self.kanban, self.log, self.host = rutas, kanban, log, host
        self.estado = self._leer()
        self.pendiente: dict | None = None
        self.tarjetas: dict = {}          # id de sesión de Claude -> (tarjeta, sufijo), de state/claude-sessions
        self._tarjetas_hasta = 0.0
        self._titulos: dict = {}          # tarjeta -> título del kanban

    def _leer(self) -> dict:
        try:
            with open(self.r.sesiones_estado, encoding="utf-8") as f:
                d = json.load(f)
            if isinstance(d, dict):
                return {"claude": d.get("claude") or {}, "reunion": d.get("reunion") or {}, "wa": d.get("wa") or {}}
        except (OSError, ValueError):
            pass
        return {"claude": {}, "reunion": {}, "wa": {}}

    def guardar(self):
        tmp = self.r.sesiones_estado.with_name(self.r.sesiones_estado.name + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.estado, f, ensure_ascii=False, separators=(",", ":"))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.r.sesiones_estado)

    def confirmar(self):
        if self.pendiente is None:
            return
        if not any(self.pendiente.values()):
            self.pendiente = None
            return
        for fuente, cambios in self.pendiente.items():
            for k, v in cambios.items():
                if v is None:
                    self.estado[fuente].pop(k, None)
                else:
                    self.estado[fuente][k] = v
        self.pendiente = None
        self.guardar()

    # ── fuentes ──
    def _indice_tarjetas(self, ahora: float):
        """state/claude-sessions/t_XXXXXXXX[-sufijo].txt = «cuenta id-de-sesión»: de qué tarjeta es cada sesión del kanban."""
        base = self.r.claude_sessions
        if ahora - self._tarjetas_hasta < 300:
            return
        desde = self._tarjetas_hasta or ahora - 7 * 86400
        try:
            for d in os.scandir(base):
                m = RE_TARJETA_SESION.fullmatch(d.name)
                if not m:
                    continue
                try:
                    if d.stat().st_mtime < desde - 60:
                        continue
                    with open(d.path, "rb") as f:
                        partes = f.read(200).decode("utf-8", "replace").split()
                except OSError:
                    continue
                sid = next((p for p in partes if RE_SESION_STEM.fullmatch(p)), None)
                if sid:
                    self.tarjetas[sid] = (m.group(1), m.group(2) or "")
        except OSError:
            pass
        self._tarjetas_hasta = ahora

    def _meta_encargo(self, eid: str) -> tuple[dict, bool]:
        """(meta pública del encargo, ¿terminó?) desde ~/encargos/<eid>/estado.json, con los mismos campos que la Torre ya ve."""
        st = json_chico(self.r.encargos / eid / "estado.json")
        if not isinstance(st, dict):
            return {"id": id_publico(eid, None), "titulo": None}, False
        e = armar_encargo(eid, st)
        return e, (st.get("estado") in ENCARGO_HECHO)

    def _titulo_tarjeta(self, tid: str) -> str | None:
        if tid in self._titulos:
            return self._titulos[tid]
        t = None
        if self.kanban is not None:
            try:
                t = self.kanban.titulos([tid]).get(tid)
            except Exception:
                t = None
        if len(self._titulos) > 500:
            self._titulos.clear()
        self._titulos[tid] = t
        return t

    def _claude(self, ahora: float, presupuesto: list, cambios: dict, out: list):
        conocidos = self.estado["claude"]
        vistos = set()
        corte_inicial = ahora - SESIONES_HORAS_INICIAL * 3600
        archivos = []
        for rel in CLAUDE_PROYECTOS:
            try:
                proyectos = [d for d in os.scandir(self.r.home / rel) if d.is_dir(follow_symlinks=False)]
            except OSError:
                continue
            for d in proyectos:
                enc = RE_PROYECTO_ENCARGO.fullmatch(d.name)
                if not enc and not RE_PROYECTO_REPO.fullmatch(d.name):
                    continue
                try:
                    entradas = list(os.scandir(d.path))
                except OSError:
                    continue
                for f in entradas:
                    if not f.name.endswith(".jsonl") or not RE_SESION_STEM.fullmatch(f.name[:-6]):
                        continue
                    try:
                        st = f.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if not stat_mod.S_ISREG(st.st_mode):
                        continue
                    vistos.add(f.path)
                    previo = conocidos.get(f.path)
                    if previo is None and st.st_mtime < corte_inicial:
                        continue
                    if previo is not None and previo.get("fin") and st.st_size == previo.get("pos") and st.st_ino == previo.get("ino"):
                        continue   # terminada y sin nada nuevo: ni se mira
                    archivos.append((st.st_mtime, f.path, f.name[:-6], st, enc.group(1) if enc else None, d.name, previo))
        for ruta, v in list(conocidos.items()):   # olvidar lo que ya no existe o pasó la retención
            if ruta not in vistos or (v.get("mtime") or 0) < ahora - (SESIONES_DIAS + 1) * 86400:
                cambios[ruta] = None
        self._indice_tarjetas(ahora)
        for mtime, ruta, stem, st, eid, proyecto, previo in sorted(archivos, reverse=True):   # lo más vivo primero
            v = dict(previo or {"pos": 0, "seq": 0, "nombres": {}, "fin": False})
            if v.get("ino") not in (None, st.st_ino) or st.st_size < v.get("pos", 0):
                v["pos"] = 0   # otro archivo con el mismo nombre: se lee de nuevo (los seq siguen, no se pisan)
            v["ino"] = st.st_ino
            hay_nuevo = st.st_size > v["pos"]
            if hay_nuevo and presupuesto[0] <= 0:
                continue       # sin presupuesto: la próxima pasada
            meta_enc, enc_fin = self._meta_encargo(eid) if eid else ({}, False)
            eventos = []
            if hay_nuevo:
                nombres = dict(v.get("nombres") or {})
                try:
                    lineas, fin_lectura = leer_lineas(ruta, v["pos"], max(65536, min(SESION_LEER_MAX, presupuesto[0] * 4096)))
                except OSError:
                    continue
                pos = v["pos"] if lineas else fin_lectura
                for fin, crudo in lineas:
                    try:
                        o = json.loads(crudo.decode("utf-8", "replace"))
                    except ValueError:
                        pos = fin
                        continue
                    evs, modelo, pedido = eventos_de_linea(o, nombres)
                    if eventos and len(eventos) + len(evs) > presupuesto[0]:
                        break
                    if modelo:
                        v["modelo"] = cortar(sanear(modelo), 120)
                    if pedido and not v.get("rol"):
                        v["rol"] = "implementador" if eid else (rol_de_prompt(pedido) or ("programador" if "-wt-" in proyecto else "jerry"))
                        v["titulo"] = None if eid else titulo_de_prompt(v["rol"], pedido)
                    for e in evs:
                        e["seq"] = v["seq"]
                        v["seq"] += 1
                        eventos.append(e)
                    pos = fin
                presupuesto[0] -= len(eventos)
                v["pos"], v["nombres"] = pos, nombres
                hay_nuevo = st.st_size > pos
            fin_ahora = (ahora - mtime > SESION_QUIETA_S or enc_fin) and not hay_nuevo
            cambio_estado = previo is None or bool(previo.get("fin")) != fin_ahora
            v["mtime"], v["fin"] = mtime, fin_ahora
            if not v.get("inicio") and eventos and eventos[0].get("ts"):
                v["inicio"] = eventos[0]["ts"]
            cambios[ruta] = v
            if not eventos and not cambio_estado:
                continue       # nada que contar (p. ej. una línea a medio escribir)
            tarjeta = self.tarjetas.get(stem)
            rol = v.get("rol") or ("implementador" if eid else None)
            if tarjeta and tarjeta[1] in SUFIJO_ROL:
                rol = SUFIJO_ROL[tarjeta[1]]
            titulo = meta_enc.get("titulo") if eid else v.get("titulo")
            if tarjeta and not eid:
                t = self._titulo_tarjeta(tarjeta[0])
                if t:
                    titulo = f"{TITULO_ROL.get(rol or '', 'Jerry')} · {t}"
            datos = {k: meta_enc.get(k) for k in ("quien", "origen", "issues", "prs", "usd") if meta_enc.get(k) not in (None, [], "")}
            if meta_enc.get("estado"):
                datos["encargo_estado"] = meta_enc["estado"]
            out.append({"id": id_sesion("claude", stem), "tipo": "agente", "agente": rol,
                        "encargo_id": meta_enc.get("id") if eid else None, "tarjeta_id": tarjeta[0] if tarjeta else None,
                        "titulo": texto_sesion(titulo, 600) if titulo else None, "modelo": v.get("modelo"), "vps": self.host,
                        "estado": "terminada" if fin_ahora else "en_curso", "iniciada_at": v.get("inicio"),
                        "datos": datos_sesion(datos), "eventos": eventos})

    def _reuniones(self, ahora: float, presupuesto: list, cambios: dict, out: list):
        conocidas = self.estado["reunion"]
        corte = ahora - SESIONES_DIAS * 86400
        try:
            carpetas = [(d.stat().st_mtime, d.name, Path(d.path)) for d in os.scandir(self.r.reuniones)
                        if d.is_dir(follow_symlinks=False) and RE_CARPETA_REUNION.fullmatch(d.name)]
        except OSError:
            return
        vistas = set()
        for mtime, nombre, carpeta in sorted(carpetas, reverse=True):
            if mtime < corte:
                continue
            vistas.add(nombre)
            previo = conocidas.get(nombre)
            if previo is not None and previo.get("transcripcion"):
                continue   # ya subida entera
            try:
                meta = reunion_de(carpeta, nombre, mtime)
            except Exception:
                continue
            if meta.get("privada") or meta.get("fuente") not in REUNION_FUENTES or meta.get("estado") == "omitida":
                continue   # nunca las privadas ni las ideas del grupo de WhatsApp
            v = dict(previo or {"seq": 0, "vivo_pos": 0, "transcripcion": False, "estado": None})
            base_t = None
            try:
                t0 = (carpeta / "audio-t0").read_text(encoding="utf-8", errors="replace").strip()
                base_t = a_epoch(float(t0)) if t0 else None
            except (OSError, ValueError):
                base_t = None
            base_t = base_t or a_epoch(meta.get("entro_at")) or a_epoch(meta.get("inicio"))
            txt, viva = carpeta / "transcripcion.txt", carpeta / "vivo.txt"
            try:
                hay_txt = stat_mod.S_ISREG(os.lstat(txt).st_mode)
            except OSError:
                hay_txt = False
            evs = []
            if hay_txt:
                try:
                    with open(txt, "rb") as f:
                        crudo = f.read(REUNION_TXT_MAX).decode("utf-8", "replace")
                except OSError:
                    continue
                evs = eventos_transcripcion(crudo, base_t)
                if v["seq"] > 0:
                    evs.insert(0, {"ts": iso(ahora), "rol": "sistema", "tipo": "mensaje", "autor": "Jerry",
                                   "texto": "Terminó la reunión: abajo va la transcripción completa."})
                if len(evs) > presupuesto[0] and presupuesto[0] < SESIONES_TOPE_EVENTOS:
                    continue   # una transcripción va entera: si no cabe en esta pasada, va en la siguiente
                evs = evs[:SESIONES_TOPE_EVENTOS]
                v["transcripcion"] = True
            else:
                lineas, fin = [], v["vivo_pos"]
                try:
                    if stat_mod.S_ISREG(os.lstat(viva).st_mode):
                        lineas, fin = leer_lineas(viva, v["vivo_pos"], 400_000)
                except OSError:
                    pass
                evs = eventos_vivo([c.decode("utf-8", "replace") for _, c in lineas], base_t)
                if len(evs) > presupuesto[0] and presupuesto[0] < SESIONES_TOPE_EVENTOS:
                    continue   # lo de vivo.txt va junto: si no cabe, en la siguiente
                v["vivo_pos"] = fin
            en_curso = not v["transcripcion"] and meta.get("estado") not in ("terminada", "omitida")
            estado = "en_curso" if en_curso else "terminada"
            if not evs and previo is not None and previo.get("estado") == estado:
                continue
            eventos = []
            for e in evs:
                e["seq"] = v["seq"]
                v["seq"] += 1
                eventos.append(e)
            presupuesto[0] -= len(eventos)
            v["estado"] = estado
            datos = {k: meta.get(k) for k in ("fuente", "minutos", "requerimientos", "hilo") if meta.get(k) not in (None, "")}
            out.append({"id": id_sesion("reunion", meta["id"]), "tipo": "reunion", "agente": "reuniones", "encargo_id": None,
                        "tarjeta_id": meta.get("card"), "titulo": texto_sesion(meta.get("titulo") or "Reunión", 600), "modelo": None,
                        "vps": self.host, "estado": estado, "iniciada_at": meta.get("inicio"), "datos": datos_sesion(datos),
                        "eventos": eventos})
            cambios[nombre] = v
        for nombre in list(conocidas):
            if nombre not in vistas:
                cambios[nombre] = None

    def _whatsapp(self, ahora: float, presupuesto: list, cambios: dict, out: list):
        conocidos = self.estado["wa"]
        corte = ahora - SESIONES_DIAS * 86400
        carpetas = []
        try:
            for d in os.scandir(self.r.encargos):
                if d.is_dir(follow_symlinks=False) and RE_ENCARGO_ID.fullmatch(d.name):
                    try:
                        st = os.stat(os.path.join(d.path, "conversacion.txt"))
                        st_e = os.stat(os.path.join(d.path, "estado.json"))
                    except OSError:
                        continue
                    carpetas.append((max(st.st_mtime, st_e.st_mtime), st.st_size, st_e.st_mtime, d.name, Path(d.path)))
        except OSError:
            return
        vistos = set()
        for mtime, tam, mtime_estado, eid, carpeta in sorted(carpetas, reverse=True)[:ENCARGOS_A_MIRAR]:
            if mtime < corte:
                continue
            vistos.add(eid)
            previo = conocidos.get(eid)
            if previo is not None and tam == previo.get("tam") and previo.get("fin") and mtime_estado == previo.get("mtime_estado"):
                continue   # chat cerrado y sin cambios: ni se lee estado.json
            meta, terminado = self._meta_encargo(eid)
            v = dict(previo or {"seq": 0, "n": 0, "tam": -1, "fin": None})
            if previo is not None and tam == v["tam"] and v.get("fin") == terminado:
                v["mtime_estado"] = mtime_estado
                cambios[eid] = v
                continue
            eventos = []
            if tam != v["tam"]:
                st = json_chico(carpeta / "estado.json") or {}
                creado = a_epoch(st.get("creado_at")) or mtime
                try:
                    with open(carpeta / "conversacion.txt", "rb") as f:
                        crudo = f.read(4_000_000).decode("utf-8", "replace")
                except OSError:
                    continue
                msgs = mensajes_wa(crudo, datetime.fromtimestamp(creado, timezone.utc).year)
                nuevos = msgs[-WA_MENSAJES:] if previo is None else msgs[v["n"]:]
                if len(nuevos) > presupuesto[0] and presupuesto[0] < SESIONES_TOPE_EVENTOS:
                    continue   # en la siguiente pasada
                for x in nuevos[:SESIONES_TOPE_EVENTOS]:
                    e = evento_wa(x)
                    e["seq"] = v["seq"]
                    v["seq"] += 1
                    eventos.append(e)
                presupuesto[0] -= len(eventos)
                v["n"], v["tam"] = len(msgs), tam
            v["fin"], v["mtime_estado"] = terminado, mtime_estado
            if not v.get("inicio") and eventos and eventos[0].get("ts"):
                v["inicio"] = eventos[0]["ts"]
            titulo = meta.get("titulo")
            datos = {k: meta.get(k) for k in ("quien", "origen") if meta.get(k)}
            datos["mensajes"] = v["n"]
            out.append({"id": id_sesion("whatsapp", meta["id"]), "tipo": "whatsapp", "agente": "bandeja", "encargo_id": meta["id"],
                        "tarjeta_id": None, "titulo": texto_sesion(f"WhatsApp · {titulo}" if titulo else "WhatsApp", 600), "modelo": None,
                        "vps": self.host, "estado": "terminada" if terminado else "en_curso", "iniciada_at": v.get("inicio"),
                        "datos": datos_sesion(datos), "eventos": eventos})
            cambios[eid] = v
        for eid in list(conocidos):
            if eid not in vistos:
                cambios[eid] = None

    def armar(self, ahora: float | None = None) -> list:
        """Las sesiones con lo nuevo desde la última vez (cada una con sus eventos) y lo que se confirma si la Torre las recibe."""
        ahora = ahora or time.time()
        presupuesto = [min(SESIONES_TOPE_CLAUDE, SESIONES_TOPE_EVENTOS)]
        self.pendiente = {"claude": {}, "reunion": {}, "wa": {}}
        out: list = []
        for nombre, fn, fuente in (("claude", self._claude, "claude"), ("reuniones", self._reuniones, "reunion"), ("whatsapp", self._whatsapp, "wa")):
            try:
                fn(ahora, presupuesto, self.pendiente[fuente], out)
            except Exception as e:   # una fuente rota no tapa las otras
                self.log(f"sesiones/{nombre}: {type(e).__name__}: {str(e)[:200]}")
            if fuente == "claude":   # reuniones y chats: lo que dejaron los agentes más su parte fija
                presupuesto[0] += SESIONES_TOPE_EVENTOS - SESIONES_TOPE_CLAUDE
        return out


# ───────────────────────────── el puente ─────────────────────────────

BANDERAS = {   # nombre: (clase, efecto)
    "stop-all": ("freno", "Freno total: no se toman tarjetas y nada sale a GitHub. Se maneja con ~/pipeline/fischer"),
    "solo-pedidos": ("freno", "Con stop-all puesto, igual se atienden pedidos y tarjetas autorizadas"),
    "no-push": ("freno", "Los agentes trabajan pero el arreglo queda en la rama local, sin push ni PR"),
    "drenar": ("freno", "El runner de hermes no arranca nada nuevo; lo que corre termina"),
    "freno-qa": ("freno", "Con el QA con video en rojo, el PR queda para una persona"),
    "merge-auto-off": ("freno", "merge-auto apagado: ningún PR va solo a producción"),
    "aprobador-off": ("apagado", "Aprobador de specs apagado"),
    "limpieza-off": ("apagado", "Limpieza de worktrees apagada"),
    "orden-off": ("apagado", "Orden diario apagado"),
    "alcance-completo-off": ("apagado", "«Completo para el issue» apagado"),
    "rescate-dry": ("apagado", "El rescate diario de PRs corre en seco"),
    "cpu-ahorro": ("auto", "Créditos de CPU bajos: el runner no arranca tareas nuevas (lo pone creditos.py)"),
    "cpu-turbo": ("auto", "Créditos de CPU de sobra: más tareas en paralelo (lo pone creditos.py)"),
    "qa-repetir": ("interruptor", "Repetición del QA en rojo prendida"),
    "requerimientos-on": ("interruptor", "Canal de requerimientos prendido"),
    "torre-puente-off": ("puente", "El puente no empuja nada a la Torre"),
    "torre-ordenes-off": ("puente", "El puente rechaza las órdenes de la Torre"),
}


class Rutas:
    def __init__(self, home=None, propio=None):
        self.home = Path(home or os.environ.get("PUENTE_HOME") or Path.home())
        self.propio = Path(propio or os.environ.get("PUENTE_DIR") or Path(__file__).resolve().parent)
        self.pipeline = self.home / "pipeline"
        self.state = self.pipeline / "state"
        self.flota = self.state / "flota"
        self.logs = self.pipeline / "logs"
        self.kanban = self.home / ".hermes" / "kanban.db"
        self.secreto = self.home / ".hermes" / "torre-control.env"
        self.estado = self.propio / "estado.json"
        self.ordenes_on = self.propio / "ordenes-on"
        self.log = self.logs / "torre-puente.log"
        self.log_ordenes = self.logs / "torre-ordenes.log"
        self.hermes = self.home / ".local" / "bin" / "hermes"
        self.avisar_prod = self.home / "whatsapp-jerry" / "avisar-en-prod.json"
        self.encargos = self.home / "encargos"
        self.encargos_auto = self.state / "encargos-auto.json"
        self.req_registro = self.state / "requerimientos-tablero.json"
        self.req_candado = self.state / "requerimientos-tablero.lock"
        self.instabox = self.home / "entrada" / "instabox"
        self.novedades = self.state / "novedades.jsonl"
        self.reuniones = self.pipeline / "reuniones"
        self.agenda = self.state / "agenda-jerry.json"
        self.voz_off = self.state / "voz-jerry-off"
        self.jerry_orden = self.pipeline / "jerry-orden.py"
        self.sesiones_estado = self.state / "torre-sesiones.json"   # offsets de las transcripciones en vivo (1.5.0)
        self.claude_sessions = self.state / "claude-sessions"       # t_XXXXXXXX.txt = «cuenta id-de-sesión» de cada tarjeta
        # los timers de systemd-run --user (si systemctl no responde, se leen de aquí)
        self.transitorias = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}") / "systemd" / "transient"


class Vuelta:
    """Lo que una vuelta quiere mandar y qué cursores avanzan si la Torre lo recibe (200)."""

    def __init__(self):
        self.ids: set = set()
        self.eventos_crudos: list = []
        self.b: dict = {"fotos": [], "tarjetas": [], "eventos": [], "comentarios": [], "avisos": [], "actividad": [], "estados": {},
                        "propuestas": []}
        self.confirmar: list = []
        self.latido = False

    def bloques(self, solo=None) -> dict:
        out = {}
        for k, val in self.b.items():
            if (val is not None) if k in ("condiciones", "prs") else bool(val):
                if not solo or k in solo:
                    out[k] = val
        return out


class Puente:
    def __init__(self, rutas: Rutas, torre: Torre | None = None, seco: bool = False, gh_autor: str | None = None):
        self.r, self.torre, self.seco = rutas, torre, seco
        self.home = str(rutas.home)
        self.arch = Archivos()
        self.kanban = Kanban(rutas.kanban)
        # 17-nov (cuenta propia): Jerry 2.0 abre sus PRs con jerry-funnelchat; los viejos son de juanmanuelcanchala-ai. Se
        # buscan los de las dos cuentas (o los de PUENTE_GH_AUTOR, separados por comas) y armar_pr deja solo las ramas de Jerry.
        self.gh_autores = autores_gh(gh_autor or os.environ.get("PUENTE_GH_AUTOR"))
        self.gh_autor = ",".join(self.gh_autores)
        self.estado: dict = {} if seco and not rutas.estado.exists() else self._leer_estado()
        self.merge: dict | None = None        # merge-auto.json sin las claves internas `_…`
        self.specs: dict | None = None        # proyección de specs.json
        self.specs_marca = None
        self.merge_marca = None
        self.ciclos: Ciclos | None = None      # de qué issue es cada tarjeta (se arma al leer trazas.jsonl)
        self.trazas_vistas: dict = {}          # uid -> ts de los pasos de satélites que la Torre ya recibió
        self.prs_abiertos: set = set(self.estado.get("prs_urls") or [])
        self.prs_meta: dict | None = None
        self.prs_vigentes: tuple | None = None   # 26-nov: (cuándo, URLs abiertas, URLs de merge-auto) de la última búsqueda completa de la org, para cond_merge
        self.prox_minuto = self.prox_lento = 0.0
        self.espera_hasta, self.fallos, self.rechazos = 0.0, 0, 0
        self.salir = False
        self._apagado_avisado = False
        self.stats = {"lotes": 0, "bytes": 0, "descartados": 0}
        self._gh_cuenta: str | None = None          # cuenta de gh comprobada para crear issues
        self._gh_etiquetas: tuple | None = None     # (cuándo, etiquetas del monorepo)
        self.prop_cache: dict = {}                  # carpeta -> {firma, item, medios, sha}: solo se rearma lo que cambió
        self.prop_items: list | None = None         # las propuestas de la última vuelta (para subir sus medios)
        self.medios_espera: dict = {}               # "carpeta/archivo" -> (sha256, hasta): la Torre lo rechazó; no insistir
        self.reu_cache: dict = {}                   # carpeta de reunión -> (firma, item): solo se relee la que cambió
        self._timers_fallo = False                  # para anotar una sola vez que systemctl no responde
        self.sesiones: Sesiones | None = None       # transcripciones en vivo (1.5.0): se arma en la primera pasada
        self.prox_sesiones = 0.0
        self.sesiones_rechazos = 0
        self._sesiones_fallos = 0

    # ── estado propio, log ──
    def _leer_estado(self) -> dict:
        try:
            with open(self.r.estado, encoding="utf-8") as f:
                d = json.load(f)
            return d if isinstance(d, dict) else {}
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as e:
            self.log(f"estado.json ilegible ({type(e).__name__}): empiezo sin cursores (carga inicial)")
            return {}

    def guardar_estado(self):
        if self.seco:
            return
        self.r.propio.mkdir(parents=True, exist_ok=True)
        tmp = self.r.estado.with_name(self.r.estado.name + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.estado, f, ensure_ascii=False, separators=(",", ":"))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.r.estado)

    def log(self, msg: str):
        linea = f"{datetime.now().astimezone():%Y-%m-%d %H:%M:%S} {redactar(sanear(msg))[:600]}\n"
        if self.seco:
            sys.stderr.write(linea)
            return
        try:
            self.r.logs.mkdir(parents=True, exist_ok=True)
            try:
                if os.path.getsize(self.r.log) > 5_000_000:   # rotación a mano
                    os.replace(self.r.log, str(self.r.log) + ".1")
            except OSError:
                pass
            with open(self.r.log, "a", encoding="utf-8") as f:
                f.write(linea)
        except OSError:
            sys.stderr.write(linea)

    def correr(self, argv: list, timeout: float = 60, env_extra: dict | None = None):
        """Un comando externo, siempre con los argumentos en lista (nunca un shell) y con tope de tiempo."""
        env = {**os.environ, "PATH": f"{self.home}/.local/bin:/usr/local/bin:/usr/bin:/bin", "GH_PROMPT_DISABLED": "1", **(env_extra or {})}
        try:
            p = subprocess.run([str(a) for a in argv], capture_output=True, text=True, timeout=timeout, env=env,
                               stdin=subprocess.DEVNULL, errors="replace")
            return p.returncode, p.stdout, p.stderr
        except subprocess.TimeoutExpired:
            return 124, "", f"se pasó de {int(timeout)} s"
        except OSError as e:
            return 127, "", f"{type(e).__name__}: {e}"

    # ── fuentes base ──
    def bandera(self, nombre: str) -> bool:
        return (self.r.state / nombre).exists()

    def reparto(self):
        try:
            d = self.arch.json(self.r.state / "reparto.json")
            return d if isinstance(d, dict) and d.get("principal") else None
        except (OSError, ValueError):
            return None

    def aprobados(self) -> set:
        try:
            d = self.arch.json(self.r.state / "ok-juan-prs.json")
            return set((d.get("prs") or {})) if isinstance(d, dict) else set()
        except (OSError, ValueError):
            return set()

    def cargar_merge(self) -> bool:
        """merge-auto.json (1 MB, se reescribe sin archivo temporal): si sale cortado queda lo anterior y se reintenta."""
        ruta = self.r.state / "merge-auto.json"
        try:
            st = os.stat(ruta)
            marca = (st.st_mtime_ns, st.st_size)
            if self.merge is not None and marca == self.merge_marca:
                return True
            d = self.arch.json(ruta, reintentos=2)
            if not isinstance(d, dict):
                raise ValueError("no es un objeto")
            self.merge = {k: v for k, v in d.items() if isinstance(v, dict) and not k.startswith("_")}
            self.merge_marca = marca
            self.arch._cache.pop(str(ruta), None)   # no hace falta guardar dos copias
            return True
        except (OSError, ValueError) as e:
            self.log(f"merge-auto.json: no pude leerlo ({type(e).__name__}); sigo con lo anterior")
            return False

    def cargar_specs(self) -> bool:
        """specs.json (9 MB): se parsea solo si cambió su mtime y solo queda la proyección chica."""
        ruta = self.r.state / "specs.json"
        try:
            st = os.stat(ruta)
            marca = (st.st_mtime_ns, st.st_size)
            if self.specs is not None and marca == self.specs_marca:
                return True
            with open(ruta, "rb") as f:
                d = json.loads(f.read())
            self.specs, self.specs_marca = proyectar_specs(d), marca
            del d
            return True
        except (OSError, ValueError) as e:
            self.log(f"specs.json: no pude leerlo ({type(e).__name__}); sigo con lo anterior")
            return False

    def fotos_todas(self) -> dict:
        out = {}
        for nombre in sorted(os.listdir(self.r.flota)):
            if not re.fullmatch(r"jerry-\d{1,2}\.json", nombre):
                continue
            try:
                d = self.arch.json(self.r.flota / nombre, reintentos=1)
            except (OSError, ValueError):
                continue
            if isinstance(d, dict):
                out[nombre[:-5]] = d
        return out

    def frenos(self) -> dict:
        nombres = list(BANDERAS)
        try:
            nombres += sorted(n for n in os.listdir(self.r.state) if n.startswith("claude-off-") and len(n) < 60)
        except OSError:
            pass
        out = {}
        for n in nombres:
            ruta = self.r.state / n
            clase, efecto = BANDERAS.get(n, ("cuenta", "Cuenta de Claude en pausa"))
            try:
                st = os.stat(ruta)
                nota = limpiar((self.arch.texto(ruta, 300) or "").strip(), 300) or None
                out[n] = {"activo": True, "nota": nota, "desde": iso(st.st_mtime), "clase": clase, "efecto": efecto,
                          "torre": n in FRENOS_TORRE}
            except OSError:
                out[n] = {"activo": False, "nota": None, "desde": None, "clase": clase, "efecto": efecto, "torre": n in FRENOS_TORRE}
        return out

    def ordenes_activas(self) -> tuple[bool, str]:
        if self.bandera("torre-ordenes-off"):
            nota = (self.arch.texto(self.r.state / "torre-ordenes-off", 160) or "").strip()
            return False, "Las órdenes están apagadas en hermes (state/torre-ordenes-off)" + (f": {limpiar(nota, 160)}" if nota else "")
        if not self.r.ordenes_on.exists():
            return False, "Las órdenes están apagadas en hermes: falta el archivo ordenes-on del puente (apagadas por defecto)"
        return True, ""

    # ── pasos de una vuelta ──
    def merge_listo(self) -> bool:
        """Sin merge-auto.json leído no se arman tarjetas: saldrían con `merge` en null y pisarían el dato bueno de la Torre."""
        return self.merge is not None or not (self.r.state / "merge-auto.json").exists()

    def paso_kanban(self, v: Vuelta, completo: bool, ahora: float):
        if not self.merge_listo():
            raise RuntimeError("merge-auto.json todavía no se pudo leer: las tarjetas esperan a la vuelta siguiente")
        ek = self.estado.get("kanban") or {}
        inicial = completo or not ek.get("inicial")
        if inicial:
            desde = ahora - DIAS_INICIAL * 86400
            cur_ev = self.kanban.primer_id("task_events", desde) - 1
            cur_co = self.kanban.primer_id("task_comments", desde) - 1
            v.ids.update(self.kanban.ids_vivas())
        else:
            cur_ev, cur_co = int(ek.get("ev") or 0), int(ek.get("co") or 0)
        evs, cos = [], []
        while True:   # en la carga inicial se trae todo por tandas; después, una tanda por vuelta
            tanda = self.kanban.eventos_desde(cur_ev, TOPES["eventos"])
            evs += tanda
            cur_ev = tanda[-1][0] if tanda else cur_ev
            if not inicial or len(tanda) < TOPES["eventos"]:
                break
        while True:
            tanda = self.kanban.comentarios_desde(cur_co, TOPES["comentarios"])
            cos += tanda
            cur_co = tanda[-1][0] if tanda else cur_co
            if not inicial or len(tanda) < TOPES["comentarios"]:
                break
        malos = 0
        for eid, tid, kind, payload, creado in evs:
            ts = iso(creado)
            if not RE_TARJETA.fullmatch(str(tid)) or not ts or not isinstance(eid, int) or eid <= 0:
                malos += 1
                continue
            v.ids.add(tid)
            v.b["eventos"].append({"id": eid, "tarjeta_id": tid, "tipo": cortar(sanear(kind or "?"), 40),
                                   "datos": datos_evento(payload), "ts": ts})
            if kind in ("completed", "blocked") and not (inicial and (creado or 0) < ahora - HORAS_AVISOS_INICIAL * 3600):
                v.eventos_crudos.append((eid, tid, kind, payload, creado))
        for cid, tid, autor, cuerpo, creado in cos:
            ts = iso(creado)
            if not RE_TARJETA.fullmatch(str(tid)) or not ts or not isinstance(cid, int) or cid <= 0:
                malos += 1
                continue
            v.ids.add(tid)
            v.b["comentarios"].append({"id": cid, "tarjeta_id": tid, "autor": limpiar(autor, 80),
                                       "cuerpo": limpiar(cuerpo, COMENTARIO_MAX), "ts": ts})
        if malos:
            self.log(f"kanban: {malos} filas con id o fecha fuera de formato, no se mandan")
        if inicial or evs or cos:
            v.confirmar.append(lambda: self.estado.__setitem__("kanban", {"inicial": True, "ev": cur_ev, "co": cur_co}))

    def paso_tarjetas(self, v: Vuelta):
        if not v.ids or not self.merge_listo():
            return
        reparto, aprobados, merge = self.reparto(), self.aprobados(), self.merge or {}
        porid = {}
        for fila, agg, ult, aut in self.kanban.tarjetas(v.ids):
            if RE_TARJETA.fullmatch(str(fila[0])):
                porid[fila[0]] = armar_tarjeta(fila, agg, ult, aut, reparto, merge, aprobados, self.home)
        v.b["tarjetas"] = [porid[i] for i in sorted(porid)]
        # un evento o comentario cuya tarjeta ya no existe en el kanban no se manda
        v.b["eventos"] = [e for e in v.b["eventos"] if e["tarjeta_id"] in porid]
        v.b["comentarios"] = [c for c in v.b["comentarios"] if c["tarjeta_id"] in porid]
        for ev in v.eventos_crudos:
            a = aviso_de_evento(ev, porid.get(ev[1]))
            if a and ev[1] in porid:
                v.b["avisos"].append(a)

    def paso_fotos(self, v: Vuelta, completo: bool):
        vistas = {} if completo else dict(self.estado.get("fotos") or {})
        reparto = self.reparto() or {}
        nuevas = {}
        for vps, f in self.fotos_todas().items():
            ts = a_epoch(f.get("ts"))
            if not ts or not RE_VPS.fullmatch(vps) or vistas.get(vps) == int(ts):
                continue
            # `trazas` (los últimos pasos que manda un satélite) viaja en el estado «ejecutando», no en la foto; las cuentas
            # de Kiro, desde el 26-nov, no viajan
            foto = limpiar_obj({k: x for k, x in foto_sin_kiro(f).items() if k not in ("runner_log", "trazas")}, 600)
            rl = f.get("runner_log")
            if isinstance(rl, dict):   # el log del runner es texto crudo: se redacta línea por línea
                foto["runner_log"] = {**limpiar_obj({k: x for k, x in rl.items() if k not in ("errores", "cola_log")}, 200),
                                      "errores": [limpiar(x, 300) for x in (rl.get("errores") or [])[:30] if isinstance(x, str)],
                                      "cola_log": [limpiar(x, 300) for x in (rl.get("cola_log") or [])[:30] if isinstance(x, str)]}
            v.b["fotos"].append({"vps": vps, "apodo": apodo(vps), "principal": bool(f.get("principal")) or reparto.get("principal") == vps,
                                 "ts": iso_minuto(ts), "foto": foto})
            nuevas[vps] = int(ts)
        if nuevas:
            v.confirmar.append(lambda: self.estado.__setitem__("fotos", {**(self.estado.get("fotos") or {}), **nuevas}))

    def paso_asientos(self, v: Vuelta, ahora: float, estados: dict | None = None):
        """Asiento de Claude de cada cuenta con las fotos de los tres VPS. Si una pasa de activo a sin_asiento (o al revés)
        sale un aviso a la Torre (antes iba a #infra). Lo guardado solo avanza cuando la Torre recibe la vuelta."""
        actual = asientos_de(self.fotos_todas(), ahora)
        previo = self.estado.get("asientos")
        nuevo, avisos = avance_asientos(previo if isinstance(previo, dict) else None, actual, ahora)
        v.b["avisos"].extend(avisos)
        if estados is not None:
            estados["asientos"] = estado_asientos_publico(nuevo, actual)
        if nuevo != previo:
            v.confirmar.append(lambda: self.estado.__setitem__("asientos", nuevo))

    def _paso_jsonl(self, v: Vuelta, nombre: str, clave_estado: str, prefijo: str, completo: bool, ahora: float, convertir):
        e = {} if completo else dict(self.estado.get(clave_estado) or {})
        pos, gen = int(e.get("pos") or 0), int(e.get("gen") or 0)
        inicial = completo or clave_estado not in self.estado
        lineas, nueva, reinicio = leer_jsonl(self.r.state / nombre, pos)
        if reinicio:
            gen += 1   # el archivo se rotó: otra generación para que los uid no choquen con los viejos
        pre = prefijo if gen == 0 else f"{prefijo}:g{gen}"
        for des, d in lineas:
            convertir(des, d, pre, inicial and (a_epoch(d.get("ts")) or 0) < ahora - HORAS_AVISOS_INICIAL * 3600)
        if nueva != pos or reinicio or inicial:
            v.confirmar.append(lambda: self.estado.__setitem__(clave_estado, {"pos": nueva, "gen": gen}))

    def paso_produccion(self, v: Vuelta, completo: bool, ahora: float):
        def convertir(des, d, pre, viejo):
            a = actividad_de(des, d, pre)
            if a:
                v.b["actividad"].append(a)
            if not viejo and (av := aviso_de_produccion(des, d, pre)):
                v.b["avisos"].append(av)
        self._paso_jsonl(v, "produccion.jsonl", "prod", "prod", completo, ahora, convertir)

    def paso_novedades(self, v: Vuelta, completo: bool, ahora: float):
        """state/novedades.jsonl (lo que antes iba a Discord) como actividad de tipo «novedad», por cursor de bytes. La
        primera vez (o con --completo) se sube el diario entero desde el principio, repartido en vueltas (NOVEDADES_*). El
        uid sale del id de la línea: si el archivo se rota y se relee, la Torre no duplica nada."""
        ruta = self.r.novedades
        if not ruta.exists():
            return
        e = {} if completo else dict(self.estado.get("novedades") or {})
        inicial = completo or "novedades" not in self.estado
        pos = int(e.get("pos") or 0)
        lineas, nueva, reinicio = leer_jsonl(ruta, pos, NOVEDADES_BYTES_VUELTA)
        if reinicio:
            self.log("novedades.jsonl se achicó: lo vuelvo a leer desde el principio (lo repetido no se duplica)")
        if len(lineas) > NOVEDADES_POR_VUELTA:   # lo que no entra sigue en la vuelta siguiente
            nueva, lineas = lineas[NOVEDADES_POR_VUELTA][0], lineas[:NOVEDADES_POR_VUELTA]
        corte = ahora - HORAS_AVISOS_INICIAL * 3600   # una novedad vieja (carga inicial, puente caído) no suena en la campana
        for _, d in lineas:
            fila, av = novedad_de(d)
            if fila:
                v.b["actividad"].append(fila)
            if av and (a_epoch(d.get("ts")) or 0) >= corte:
                v.b["avisos"].append(av)
        if nueva != pos or reinicio or inicial:
            v.confirmar.append(lambda: self.estado.__setitem__("novedades", {"pos": nueva}))

    def _aprender_trazas(self, ruta, corte: float) -> int:
        self.ciclos = Ciclos((self.specs or {}).get("tarjetas"), lambda tid: self.kanban.titulos([tid]).get(tid))
        return escanear_trazas(ruta, self.ciclos, corte, self.kanban if self.r.kanban.exists() else None)

    def paso_trazas(self, v: Vuelta, completo: bool, ahora: float):
        """trazas.jsonl (una línea por paso del pipeline) como actividad de tipo «traza», con la clave de su issue. Por
        cursor de bytes; la primera vez (o con --completo) arranca en el primer paso de los últimos DIAS_TRAZAS días."""
        ruta = self.r.state / "trazas.jsonl"
        if not ruta.exists():
            return
        if self.specs is None:
            self.cargar_specs()
        corte = ahora - DIAS_TRAZAS * 86400
        e = {} if completo else dict(self.estado.get("trazas") or {})
        inicial = completo or "trazas" not in self.estado
        inicio = 0
        if self.ciclos is None or inicial:   # al arrancar el proceso se aprende el archivo entero (~0,2 s)
            inicio = self._aprender_trazas(ruta, corte)
        self.ciclos.de_specs = (self.specs or {}).get("tarjetas") or self.ciclos.de_specs
        antes = inicio if inicial else int(e.get("pos") or 0)
        lineas, nueva, reinicio = leer_jsonl(ruta, antes, TRAZAS_BYTES_VUELTA)
        if reinicio:   # se achicó (lo rotaron): se vuelve a aprender y se retoma desde los últimos días
            self.log("trazas.jsonl se achicó: lo vuelvo a leer desde los últimos días (los pasos repetidos no se duplican)")
            lineas, nueva, _ = leer_jsonl(ruta, self._aprender_trazas(ruta, corte), TRAZAS_BYTES_VUELTA)
        principal = (self.reparto() or {}).get("principal") or "jerry-2"
        for des, d in lineas:
            clave = self.ciclos.clave(d)
            if (a_epoch(d.get("ts")) or 0) >= corte and (fila := traza_de(des, d, clave, principal)):
                v.b["actividad"].append(fila)
        if nueva != antes or inicial or reinicio:
            v.confirmar.append(lambda: self.estado.__setitem__("trazas", {"pos": nueva}))
        self.trazas_satelites(v, ahora, corte, principal)

    def trazas_satelites(self, v: Vuelta, ahora: float, corte: float, principal: str):
        """Los pasos de vps2 y vps3: hermes no entra a los satélites; cada satélite manda en su foto (cada minuto, por el
        mismo ssh de siempre) la lista `trazas` con sus pasos de las últimas horas. Se mandan solo los que la Torre no
        recibió todavía (uid por contenido; lo ya visto se recuerda 24 h en memoria)."""
        nuevos = {}
        for vps, f in sorted(self.fotos_todas().items()):
            lista = f.get("trazas") if vps != principal else None
            if not isinstance(lista, list):
                continue
            for i, d in enumerate(lista[-400:]):
                if not isinstance(d, dict):
                    continue
                uid, ts = uid_traza(d), a_epoch(d.get("ts")) or 0
                if ts < corte or uid in self.trazas_vistas or uid in nuevos:
                    continue
                if (fila := traza_de(i, d, self.ciclos.clave(d), vps)):
                    v.b["actividad"].append(fila)
                    nuevos[uid] = ts
        limite = ahora - 86400

        def recordar():
            self.trazas_vistas = {u: t for u, t in {**self.trazas_vistas, **nuevos}.items() if t >= limite}
        if nuevos:
            v.confirmar.append(recordar)

    def estados_minuto(self, ahora: float) -> dict:
        """Estados chicos y baratos. Sin horas que cambien en cada vuelta: así solo se suben cuando algo cambió."""
        est, st = {}, self.r.state
        frenos = self.frenos()
        est["frenos"] = frenos
        est["modo"] = {"modo": (self.arch.texto(st / "mode", 20) or "").strip() or None,
                       "forzado": (self.arch.texto(st / "force-mode", 20) or "").strip() or None,
                       "turbo": frenos["cpu-turbo"]["activo"], "ahorro": frenos["cpu-ahorro"]["activo"]}
        if (rep := self.reparto()):
            est["reparto"] = limpiar_obj(rep, 300)
        activas, motivo = self.ordenes_activas()
        est["ordenes_puente"] = {"activas": activas, "version": VERSION, "motivo": motivo or None,
                                 "frenos": sorted(FRENOS_TORRE), "frenos_fuera": sorted(FRENOS_FUERA)}
        try:
            est["kanban_conteo"] = self.kanban.conteo()
        except sqlite3.Error as e:
            self.log(f"kanban: no pude contar ({type(e).__name__})")
        try:
            d = self.arch.json(st / "vigia-prod.json", reintentos=1)
            est["vigia"] = {"servicios": {cortar(sanear(n), 80): {
                "ok": not (s.get("caido_desde") or (s.get("fallos") or 0) >= 2), "fallos": s.get("fallos") or 0,
                "desde": iso(s.get("caido_desde")), "lento": bool(s.get("lento_avisado")),
                "motivo": limpiar(s.get("motivo"), 200) if (s.get("fallos") or 0) > 0 else None}
                for n, s in sorted(d.items()) if isinstance(s, dict) and not n.startswith("_")}}
        except (OSError, ValueError, AttributeError):
            pass
        try:
            d = self.arch.json(st / "centinela-alarmas.json", reintentos=1)
            al = {n: a for n, a in (d.get("alarmas") or {}).items() if isinstance(a, dict)}
            por = {}
            for a in al.values():
                por[str(a.get("estado"))] = por.get(str(a.get("estado")), 0) + 1
            dia = (d.get("eventos") or {}).get("dia") or []
            est["alarmas"] = {
                "total": len(al), "por_estado": por,
                "en_alarma": [{"nombre": cortar(sanear(n), 120), "sev": a.get("sev"), "desde": iso(a.get("alarma_desde"))}
                              for n, a in alarmas_activas(d)],
                "sin_datos": sorted(cortar(sanear(n), 120) for n, a in al.items() if a.get("estado") == "INSUFFICIENT_DATA")[:50],
                "eventos_dia": [{"ts": iso(x[0]), "sev": x[1], "texto": limpiar(x[2], 400)} for x in dia[-30:]
                                if isinstance(x, list) and len(x) >= 3]}
        except (OSError, ValueError, AttributeError):
            pass
        try:
            d = self.arch.json(st / "externos.json", reintentos=1)
            est["externos"] = [{"clave": cortar(sanear(k), 200), "fuente": h.get("fuente"), "nivel": h.get("nivel"),
                                "desde": iso(h.get("desde")), "texto": limpiar(h.get("texto"), 300)}
                               for k, h in externos_vigentes(d, ahora)]
        except (OSError, ValueError, AttributeError):
            pass
        try:
            lim = self.arch.json(st / "limites.json")
            est["limites_carga"] = {"normal": lim.get("normal"), "turbo": lim.get("turbo"),
                                    "en_uso": "turbo" if frenos["cpu-turbo"]["activo"] else "normal",
                                    "ahorro": frenos["cpu-ahorro"]["activo"], "mem_min_mb": MEM_MIN_MB}
        except (OSError, ValueError, AttributeError):
            pass
        if (esp := self.esperan(ahora)):
            est["esperan"] = esp
        try:
            est["ejecutando"] = self.ejecutando(ahora)
        except sqlite3.Error as e:
            self.log(f"ejecutando: no pude leer las corridas ({type(e).__name__})")
        try:   # avisos prometidos por WhatsApp a quien reportó (no está en ~/pipeline: lo escribe la bandeja de WhatsApp)
            est["avisos_prod"] = avisos_prod_de(self.arch.json(self.r.avisar_prod, reintentos=1))
        except (OSError, ValueError):
            pass
        try:   # el trabajo que corre en hermes fuera del kanban (encargo.py y encargos-auto.py)
            est["encargos"] = self.encargos(ahora)
        except (OSError, ValueError, AttributeError, TypeError) as e:
            self.log(f"encargos: no pude leerlos ({type(e).__name__})")
        try:   # los requerimientos de las reuniones (requerimientos.py) y lo que decidió la PO
            est["requerimientos"] = self.requerimientos(ahora)
        except (OSError, ValueError, AttributeError, TypeError) as e:
            self.log(f"requerimientos: no pude leer el registro ({type(e).__name__})")
        try:   # las reuniones (bot de Meet, notas de Gemini) y las programadas; solo se sube si cambió
            if (reu := self.reuniones(ahora)) is not None:
                est["reuniones"] = reu
        except (OSError, ValueError, AttributeError, TypeError, KeyError) as e:
            self.log(f"reuniones: no pude leerlas ({type(e).__name__}: {str(e)[:100]})")
        return est

    def encargos(self, ahora: float) -> dict:
        principal = (self.reparto() or {}).get("principal") or "jerry-2"
        foto = self.fotos_todas().get(principal) or {}
        if (a_epoch(foto.get("ts")) or 0) < ahora - FOTO_VIEJA_P1:
            foto = {}
        try:
            registro = self.arch.json(self.r.encargos_auto, reintentos=1)
        except (OSError, ValueError):
            registro = {}
        return encargos_de(self.r.encargos, registro, ahora, foto, self.home)

    def timers_reunion(self) -> list:
        """Los timers fischer-reunion-*.timer del usuario (systemctl, solo lectura). Si systemctl no responde, los archivos
        de las unidades transitorias de systemd-run."""
        rc, out, err = self.correr(["systemctl", "--user", "list-timers", "--all", "--output=json", "--no-pager",
                                    "fischer-reunion-*.timer"], timeout=15)
        if rc == 0:
            try:
                d = json.loads(out or "[]")
                if isinstance(d, list):
                    self._timers_fallo = False
                    return [t for t in d if isinstance(t, dict)]
            except ValueError:
                pass
        if not self._timers_fallo:
            self.log(f"reuniones: systemctl --user list-timers no respondió (rc={rc}): leo los timers de {self.r.transitorias}")
            self._timers_fallo = True
        return timers_de_archivos(self.r.transitorias)

    def reuniones(self, ahora: float) -> dict | None:
        """Estado «reuniones»: las de los últimos DIAS_REUNIONES días (de las carpetas de ~/pipeline/reuniones; las más
        nuevas primero, TOPE_REUNIONES como mucho) y las programadas (timers). Sin horas que cambien solas: `ts` es lo
        último que pasó en las reuniones listadas. None si hermes no tiene la carpeta de reuniones."""
        base = self.r.reuniones
        try:
            entradas = list(os.scandir(base))
        except OSError:
            return None
        try:
            agenda = titulos_agenda(self.arch.json(self.r.agenda, reintentos=1))
        except (OSError, ValueError):
            agenda = {}
        corte = ahora - DIAS_REUNIONES * 86400
        items, vistas = [], set()
        for e in entradas:
            if not RE_REUNION_ID.fullmatch(e.name):
                continue
            try:
                st = e.stat(follow_symlinks=False)
            except OSError:
                continue
            if not stat_mod.S_ISDIR(st.st_mode) or st.st_mtime < corte - 86400:   # nunca un enlace; lo viejo ni se mira
                continue
            vistas.add(e.name)
            firma = [st.st_mtime_ns, agenda.get(e.name)]
            for a in REUNION_ARCHIVOS:
                try:
                    s = os.lstat(os.path.join(e.path, a))
                    firma.append((a, s.st_mtime_ns, s.st_size))
                except OSError:
                    pass
            c = self.reu_cache.get(e.name)
            if c and c[0] == firma:
                item = c[1]
            else:
                item = reunion_de(Path(e.path), e.name, st.st_mtime, agenda.get(e.name))
                self.reu_cache[e.name] = (firma, item)
            if item["fuente"] != "whatsapp" and (a_epoch(item["inicio"]) or 0) >= corte:
                items.append(item)
        for n in list(self.reu_cache):
            if n not in vistas:
                del self.reu_cache[n]
        items.sort(key=lambda i: (i["inicio"] or "", i["id"]), reverse=True)
        recientes = items[:TOPE_REUNIONES]
        hechos = [x for i in recientes for x in (i["inicio"], i["entro_at"], i["salio_at"]) if x]
        return {"ts": max(hechos, default=None), "voz_activa": not self.r.voz_off.exists(),
                "proximas": proximas_de(self.timers_reunion(), agenda, ahora), "recientes": recientes}

    def ejecutando(self, ahora: float) -> dict:
        """Lo que corre ahora en los tres VPS. El paso actual sale de trazas.jsonl: el de hermes se lee aquí; el de cada
        satélite llega en su foto (`trazas`, si su estado-flota.py ya las manda). Si no, la Torre usa el último informe
        del runner."""
        runs, ultimos = self.kanban.runs_en_curso()
        fotos = {v: f for v, f in self.fotos_todas().items() if (a_epoch(f.get("ts")) or 0) >= ahora - FOTO_VIEJA_P1}
        principal = (self.reparto() or {}).get("principal") or "jerry-2"
        pasos = {}
        fuentes = [(v, f.get("trazas")) for v, f in fotos.items() if v != principal and isinstance(f.get("trazas"), list)]
        fuentes.append((principal, ultimas_trazas(self.r.state / "trazas.jsonl", ahora)))
        for vps, lista in fuentes:
            for d in lista[-400:]:
                p = paso_de_traza(d) if isinstance(d, dict) else None
                if p and p["ts"] >= ahora - HORAS_PASO_ACTUAL * 3600 and (p["tarjeta"] not in pasos or p["ts"] >= pasos[p["tarjeta"]]["ts"]):
                    pasos[p["tarjeta"]] = {**p, "vps": vps}
        res = armar_ejecutando(runs, ultimos, pasos, fotos, self.reparto(), self.home)
        res["trazas_de"] = sorted({v for v, _ in fuentes} if (self.r.state / "trazas.jsonl").exists() else {v for v, _ in fuentes[:-1]})
        return res

    def esperan(self, ahora: float) -> dict | None:
        """Resumen de lo que espera a una persona."""
        try:
            viejas = self.kanban.mas_viejas()
        except sqlite3.Error:
            return None
        out = {"bloqueadas": (viejas.get("blocked") or (0, None))[0], "triage": (viejas.get("triage") or (0, None))[0],
               "mas_vieja": {"bloqueadas": iso((viejas.get("blocked") or (0, None))[1]), "triage": iso((viejas.get("triage") or (0, None))[1])}}
        if self.merge is not None:
            humano = {e["pr"]: e.get("nivel") for e in self.merge.values() if e.get("estado") == "humano" and isinstance(e.get("pr"), str)}
            out["prs_humano"] = len(humano)
            out["prs_humano_criticos"] = sum(1 for n in humano.values() if n == "critico")
            out["deploys_fallidos"] = len({e.get("pr") for e in self.merge.values() if e.get("estado") == "deploy_fallo"})
        if self.specs is not None:
            for st_ in ("aclarar", "aprobar"):
                xs = [s for s in self.specs["esperan"] if s["status"] == st_]
                out[f"specs_{st_}"] = len(xs)
                out["mas_vieja"][f"specs_{st_}"] = iso(min((s["desde"] for s in xs if s["desde"]), default=None))
        try:
            ped = self.arch.json(self.r.state / "pedidos.json")
            out["pedidos_escalados"] = sum(1 for p in (ped.get("pedidos") or {}).values() if isinstance(p, dict) and p.get("status") == "escalado")
        except (OSError, ValueError, AttributeError):
            pass
        out["total"] = sum(out.get(k) or 0 for k in ("bloqueadas", "prs_humano", "specs_aclarar", "specs_aprobar", "pedidos_escalados"))
        return out

    def estados_lentos(self, ahora: float, v: Vuelta | None = None, completo: bool = False) -> dict:
        est, st = {}, self.r.state
        if self.merge is not None:
            por_estado, por_nivel, dias, repos = {}, {}, {}, {}
            corte = ahora - 30 * 86400
            for e in self.merge.values():
                por_estado[str(e.get("estado"))] = por_estado.get(str(e.get("estado")), 0) + 1
                if e.get("nivel"):
                    por_nivel[str(e["nivel"])] = por_nivel.get(str(e["nivel"]), 0) + 1
                m = a_epoch(e.get("merged_at"))
                if m and m >= corte:
                    d = dia_utc(m)
                    dias[d] = dias.get(d, 0) + 1
                    r = str(e.get("repo") or "?").split("/")[-1][:60]
                    repos.setdefault(d, {})[r] = repos.setdefault(d, {}).get(r, 0) + 1
            humano = {}
            for e in self.merge.values():
                if e.get("estado") == "humano":
                    humano[str(e.get("nivel") or "sin nivel")] = humano.get(str(e.get("nivel") or "sin nivel"), 0) + 1
            est["merge_auto"] = {"total": len(self.merge), "por_estado": por_estado, "por_nivel": por_nivel, "humano_por_nivel": humano}
            est["merge_dias"] = {"dias": dict(sorted(dias.items())), "por_repo": dict(sorted(repos.items()))}
        if self.specs is not None:
            est["specs"] = specs_publico(self.specs)
            recientes = self.ciclos.recientes(ahora - DIAS_TRAZAS * 86400) if self.ciclos else set()
            est["ciclos"] = ciclos_publico(self.specs.get("metas") or {}, recientes, ahora)
        try:
            d = self.arch.json(st / "vigia-prod-dias.json", reintentos=1)
            dias = sorted(k for k in d if re.fullmatch(r"\d{4}-\d{2}-\d{2}", k))[-31:]
            est["vigia_dias"] = {k: {cortar(sanear(n), 80): {"ok": s.get("ok"), "total": s.get("total"), "caido_s": s.get("caido_s")}
                                     for n, s in d[k].items() if isinstance(s, dict)} for k in dias if isinstance(d[k], dict)}
        except (OSError, ValueError, AttributeError):
            pass
        if (ses := self.sesiones_dia(ahora, v, completo)) is not None:
            est["sesiones_dia"] = ses
        if self.prs_meta is not None:
            est["prs_meta"] = self.prs_meta
        return est

    def sesiones_dia(self, ahora: float, v: Vuelta | None = None, completo: bool = False) -> dict | None:
        """usd equiv, llamadas y segundos por día (30 días) del principal, leyendo sesiones.jsonl solo desde el cursor. Los
        créditos de Kiro ya no se suman ni viajan (26-nov)."""
        e = {} if completo else self.estado.get("sesiones") or {}
        pos = int(e.get("pos") or 0)
        dias = {k: {c: x.get(c) or 0 for c in ("usd", "llamadas", "seg")} for k, x in (e.get("dias") or {}).items() if isinstance(x, dict)}
        ruta = self.r.state / "sesiones.jsonl"
        if not ruta.exists():
            return None
        while True:
            lineas, nueva, reinicio = leer_jsonl(ruta, pos)
            if reinicio:
                dias = {}
            for _, d in lineas:
                dia = dia_utc(d.get("ts"))
                if not dia:
                    continue
                a = dias.setdefault(dia, {"usd": 0.0, "llamadas": 0, "seg": 0.0})
                a["llamadas"] += 1
                for campo in ("usd", "seg"):
                    x = d.get(campo)
                    if isinstance(x, (int, float)) and not isinstance(x, bool) and x == x:
                        a[campo] += x
            if nueva == pos:
                break
            pos = nueva
        corte = dia_utc(ahora - 31 * 86400)
        dias = {k: {"usd": round(x["usd"], 2), "llamadas": x["llamadas"], "seg": round(x["seg"], 1)}
                for k, x in sorted(dias.items()) if k >= corte}
        if v is not None:
            v.confirmar.append(lambda: self.estado.__setitem__("sesiones", {"pos": pos, "dias": dias}))
        return {"vps": (self.reparto() or {}).get("principal") or "jerry-2", "dias": dias}

    def paso_condiciones(self, v: Vuelta, ahora: float, completo: bool):
        """Cada fuente se declara solo si se pudo leer: el servidor cierra lo que falte de las fuentes declaradas."""
        fuentes, activas = ["puente"], []
        frenos = self.frenos()
        frenos_activos = {n for n, f in frenos.items() if f["activo"]}

        def fuente(nombre, fn):
            try:
                r = fn()
            except Exception as e:   # una fuente rota no se declara: sus avisos quedan como estaban
                self.log(f"condiciones: no pude leer «{nombre}» ({type(e).__name__}: {str(e)[:100]})")
                return
            if r is not None:
                fuentes.append(nombre)
                activas.extend(r)

        rep = self.reparto()
        esperados = set()
        if rep:
            esperados = {rep.get("principal"), rep.get("resto"), *(rep.get("repos") or {}).values()}
            for c in rep.get("compartir") or []:
                for hosts in ((c.get("repos") or {}) if isinstance(c, dict) else {}).values():
                    esperados.update(hosts if isinstance(hosts, list) else [hosts])
            esperados = {h for h in esperados if isinstance(h, str) and RE_VPS.fullmatch(h)}
        fuente("flota", lambda: cond_flota(self.fotos_todas(), ahora, esperados))
        fuente("alarmas", lambda: cond_alarmas(self.arch.json(self.r.state / "centinela-alarmas.json", reintentos=1)))
        fuente("vigia", lambda: cond_vigia(self.arch.json(self.r.state / "vigia-prod.json", reintentos=1)))
        fuente("externos", lambda: cond_externos(self.arch.json(self.r.state / "externos.json", reintentos=1), ahora))
        fuente("tarjetas", lambda: cond_tarjetas(self.kanban.bloqueadas(), rep, self.home))
        # 26-nov: solo una lista de PRs abiertos completa y reciente apaga los `humano` ya cerrados (ver cond_merge)
        vig = self.prs_vigentes if self.prs_vigentes and ahora - self.prs_vigentes[0] <= PRS_VIGENTES_S else None
        # 26-nov: un PR que merge-auto anotó después de la búsqueda no puede estar en ella: cuenta como abierto hasta la próxima
        abiertos = lambda: None if vig is None else vig[1] | {e["pr"].lower() for e in self.merge.values()
                                                              if isinstance(e.get("pr"), str) and e["pr"].lower() not in vig[2]}
        fuente("merge", lambda: cond_merge(self.merge, self.aprobados(), abiertos()) if self.merge is not None else None)
        fuente("specs", lambda: cond_specs(self.specs) if self.specs is not None else None)
        fuente("vigilantes", lambda: cond_vigilantes(self.lecturas_vigilantes(), ahora, frenos_activos))
        fuente("frenos", lambda: cond_frenos(frenos))
        activas = acotar_condiciones(activas)
        ec = {} if completo else self.estado.get("cond") or {}
        desde = dict(ec.get("desde") or {})
        vistas, unicas = set(), []
        for a in activas:
            if a["clave"] in vistas:
                continue
            vistas.add(a["clave"])
            if not a["ts"]:   # sin inicio conocido: desde que el puente la vio por primera vez
                a["ts"] = iso(desde.setdefault(a["clave"], int(ahora)))
            unicas.append(a)
        h = huella([sorted(fuentes), sorted((a["clave"], a["severidad"], a["titulo"], a["detalle"]) for a in unicas)])
        if h == ec.get("hash") and ahora - (ec.get("ts") or 0) < 600:
            return   # nada cambió: no hace falta que el servidor las repase (igual se reenvían cada 10 min)
        v.b["condiciones"] = {"fuentes": fuentes, "activas": unicas}
        v.confirmar.append(lambda: self.estado.__setitem__(
            "cond", {"hash": h, "ts": int(ahora), "desde": {k: t for k, t in desde.items() if k in vistas}}))

    def lecturas_vigilantes(self) -> list:
        out = []
        for nombre, rel, campo, maximo, apagan in VIGILANTES:
            ruta = self.r.pipeline / rel
            ultima = self.arch.mtime(ruta)
            falla = None
            if campo and ultima is not None:
                try:
                    d = self.arch.json(ruta, reintentos=1)
                    ultima = a_epoch(d.get(campo)) or ultima
                    falla = d.get("_falla")
                except (OSError, ValueError, AttributeError):
                    pass
            out.append((nombre, ultima, falla, maximo, apagan))
        return out

    def paso_merge_cambios(self, v: Vuelta, completo: bool):
        """Diff por clave de merge-auto.json: se reenvían las tarjetas cuyo estado de merge cambió (cambia sin evento)."""
        if self.merge is None:
            return
        aprobados = self.aprobados()
        nuevo = {k: huella([proyectar_merge(e, e.get("pr") in aprobados), e.get("pr")])[:10] for k, e in self.merge.items()}
        viejo = None if completo else (self.estado.get("merge") or {}).get("hash")
        if viejo is not None:
            v.ids.update(k for k, h in nuevo.items() if viejo.get(k) != h and RE_TARJETA.fullmatch(k))
        if viejo != nuevo:
            v.confirmar.append(lambda: self.estado.__setitem__("merge", {"hash": nuevo}))

    def paso_prs(self, v: Vuelta):
        """PRs abiertos de la org con ramas agent/, hermes/ y jerry/. Si `gh` falla no se manda el bloque."""
        # varios author: en la búsqueda de GitHub se suman (OR): una sola consulta para todas las cuentas
        q = f"org:{ORG} is:pr is:open " + " ".join(f"author:{a}" for a in self.gh_autores)
        nodos, despues, t0, costo, restante = [], None, time.time(), 0, None
        for _ in range(20):
            argv = ["gh", "api", "graphql", "-f", f"query={CONSULTA_PRS}", "-f", f"q={q}"] + (["-f", f"despues={despues}"] if despues else [])
            rc, out, err = self.correr(argv, timeout=45)
            if rc != 0:
                self.log(f"prs: gh falló (rc={rc}): {err.strip()[:160]}")
                self.prs_meta = {"ok": False, "error": limpiar(err.strip(), 200) or f"rc={rc}", "ts": iso(t0)}
                return
            try:
                datos = json.loads(out)["data"]
                s, rl = datos["search"], datos.get("rateLimit") or {}
                costo, restante = costo + int(rl.get("cost") or 0), rl.get("remaining")
                nodos += [n for n in s.get("nodes") or [] if isinstance(n, dict) and n.get("url")]
                despues = s["pageInfo"]["endCursor"] if s["pageInfo"]["hasNextPage"] else None
            except (ValueError, KeyError, TypeError):
                self.log("prs: respuesta de gh ilegible")
                self.prs_meta = {"ok": False, "error": "respuesta de gh ilegible", "ts": iso(t0)}
                return
            if not despues:
                break
            if isinstance(restante, int) and restante < 500:
                # el cupo de la API de GitHub es el mismo que usan el runner y merge-auto: el puente no se lo come
                self.log(f"prs: quedan {restante} puntos del cupo de GitHub: dejo la consulta para la próxima vuelta")
                self.prs_meta = {"ok": False, "error": f"cupo de GitHub bajo ({restante})", "ts": iso(t0)}
                return
        por_pr, aprobados = merge_por_pr(self.merge or {}), self.aprobados()
        lista, vistos = [], set()
        for n in nodos:
            p = armar_pr(n, por_pr, aprobados)
            if p and p["url"] not in vistos:
                vistos.add(p["url"])
                lista.append(p)
        completo = len(lista) <= TOPE_PRS and not despues
        if not completo:
            self.log(f"prs: {len(lista)} PRs abiertos no caben en un lote ({TOPE_PRS}): se mandan los primeros sin cerrar el resto")
        v.b["prs"] = {"completo": completo, "lista": lista[:TOPE_PRS]}
        self.prs_abiertos = vistos
        self.prs_meta = {"ok": True, "total": len(lista), "de_github": len(nodos), "autor": self.gh_autor, "completo": completo,
                         "seg": round(time.time() - t0, 1), "ts": iso(t0), "costo_api": costo, "cupo_restante": restante}
        v.confirmar.append(lambda: self.estado.__setitem__("prs_urls", sorted(vistos)))

    def paso_abiertos(self):
        """26-nov (cola de la Torre): URLs de todos los PRs abiertos de la org, de cualquier autor, para que cond_merge apague el
        `humano` solo de los PRs cerrados o mergeados de verdad. Aparte de paso_prs: no sube nada. Si falla, si el cupo está bajo o
        si no sale completa, queda la lista anterior hasta su vencimiento (PRS_VIGENTES_S); sin lista vigente se avisa como antes."""
        q, urls, despues, t0, total = f"org:{ORG} is:pr is:open", set(), None, time.time(), None
        for _ in range(TOPE_BUSQUEDA_GH // 100):
            argv = ["gh", "api", "graphql", "-f", f"query={CONSULTA_ABIERTOS}", "-f", f"q={q}"] + (["-f", f"despues={despues}"] if despues else [])
            rc, out, err = self.correr(argv, timeout=45)
            if rc != 0:
                self.log(f"prs abiertos: gh falló (rc={rc}): {err.strip()[:160]}; sigue la lista anterior mientras esté vigente")
                return
            try:
                datos = json.loads(out)["data"]
                s, rl = datos["search"], datos.get("rateLimit") or {}
                total, restante = int(s["issueCount"]), rl.get("remaining")
                urls.update(str(n["url"]).lower() for n in s.get("nodes") or [] if isinstance(n, dict) and n.get("url"))
                despues = s["pageInfo"]["endCursor"] if s["pageInfo"]["hasNextPage"] else None
            except (ValueError, KeyError, TypeError):
                self.log("prs abiertos: respuesta de gh ilegible; sigue la lista anterior mientras esté vigente")
                return
            if not despues:
                break
            if isinstance(restante, int) and restante < 500:
                self.log(f"prs abiertos: quedan {restante} puntos del cupo de GitHub: dejo la consulta para la próxima vuelta")
                return
        # completa = sin más páginas, todos los que cuenta GitHub y por debajo del tope de 1000 de su búsqueda
        if despues or total is None or len(urls) < total or total >= TOPE_BUSQUEDA_GH:
            self.log(f"prs abiertos: búsqueda incompleta ({len(urls)} de {total}); sigue la lista anterior mientras esté vigente")
            return
        # los PRs que merge-auto ya conocía al buscar: si no salieron abiertos, están cerrados o mergeados
        self.prs_vigentes = (t0, urls, {e["pr"].lower() for e in (self.merge or {}).values() if isinstance(e.get("pr"), str)})

    def filtrar_estados(self, v: Vuelta, todos: dict, ahora: float, completo: bool):
        ee = {} if completo else self.estado.get("estados") or {}
        hashes, refresco = dict(ee.get("hash") or {}), ahora - (ee.get("todo") or 0) > 3600
        nuevos = {}
        for clave, valor in todos.items():
            if valor is None:
                continue
            h = huella(valor)
            if refresco or hashes.get(clave) != h:
                v.b["estados"][clave] = valor
                nuevos[clave] = h
        if nuevos:
            v.confirmar.append(lambda: self.estado.__setitem__(
                "estados", {"hash": {**hashes, **nuevos}, "todo": int(ahora) if refresco else ee.get("todo") or 0}))

    def armar_vuelta(self, minuto: bool, lento: bool, completo: bool = False, solo=None) -> Vuelta:
        """Arma lo que toca mandar. Cada fuente va en su propio try: una rota no frena a las demás."""
        v, ahora = Vuelta(), time.time()
        quiere = lambda *b: not solo or any(x in solo for x in b)

        def paso(nombre, fn):
            try:
                fn()
            except Exception as e:
                self.log(f"{nombre}: {type(e).__name__}: {str(e)[:160]}")

        if lento or self.merge is None:
            self.cargar_merge()
        if (lento or self.specs is None) and quiere("condiciones", "estados"):
            self.cargar_specs()
        if lento and quiere("prs"):
            paso("prs", lambda: self.paso_prs(v))
            paso("prs abiertos", self.paso_abiertos)   # 26-nov: aparte, sin filtro de autor, solo para cond_merge
        if quiere("tarjetas", "eventos", "comentarios", "avisos"):
            paso("kanban", lambda: self.paso_kanban(v, completo, ahora))
        if quiere("avisos", "actividad"):   # cada 15 s: el diario reemplaza a Discord, que llegaba al instante
            paso("novedades", lambda: self.paso_novedades(v, completo, ahora))
        if minuto:
            v.latido = True
            if quiere("fotos"):
                paso("fotos", lambda: self.paso_fotos(v, completo))
            if quiere("avisos", "actividad"):
                paso("produccion", lambda: self.paso_produccion(v, completo, ahora))
            if quiere("actividad"):
                paso("trazas", lambda: self.paso_trazas(v, completo, ahora))
        estados = {}
        if minuto and quiere("estados"):
            paso("estados", lambda: estados.update(self.estados_minuto(ahora)))
        if minuto and quiere("avisos", "estados"):
            paso("asientos", lambda: self.paso_asientos(v, ahora, estados if quiere("estados") else None))
        if minuto and quiere("propuestas", "estados"):
            paso("propuestas", lambda: self.paso_propuestas(v, ahora, completo, estados if quiere("estados") else None))
        if lento:
            if quiere("tarjetas"):
                paso("merge", lambda: self.paso_merge_cambios(v, completo))
                paso("vivas", lambda: v.ids.update(self.kanban.ids_vivas()))   # su estado de merge cambia sin evento
            if quiere("estados"):
                paso("estados lentos", lambda: estados.update(self.estados_lentos(ahora, v, completo)))
        if minuto and quiere("condiciones"):
            paso("condiciones", lambda: self.paso_condiciones(v, ahora, completo))
        if quiere("tarjetas", "eventos", "comentarios", "avisos"):
            paso("tarjetas", lambda: self.paso_tarjetas(v))
        if estados:
            self.filtrar_estados(v, estados, ahora, completo)
        return v

    def lotes_de(self, v: Vuelta, solo=None) -> list:
        cab = {"version": VERSION, "host": socket.gethostname()[:80], "ts": iso(time.time())}
        lotes = partir_lotes(v.bloques(solo), cab)
        return lotes or ([{"puente": cab}] if v.latido else [])   # el latido del minuto va aunque no haya nada que contar

    def enviar(self, v: Vuelta):
        for lote in self.lotes_de(v):
            cuerpo = json.dumps(lote, ensure_ascii=False).encode("utf-8")
            try:
                self.torre.pedir("POST", "/api/v1/ops/ingesta", cuerpo)
            except ErrorLote as e:
                # El esquema rechazó el lote. Reintentarlo igual no sirve y trabaría todo: se reintenta dos vueltas y se descarta.
                self.rechazos += 1
                self.log(f"lote rechazado ({self.rechazos}/3): {e} · bloques {sorted(k for k in lote if k != 'puente')} · {len(cuerpo)} bytes")
                if self.rechazos < 3:
                    raise
                self.stats["descartados"] += 1
                self.log("LOTE DESCARTADO tras 3 rechazos: los cursores avanzan para no trabar el puente; revisar el esquema")
            self.stats["lotes"] += 1
            self.stats["bytes"] += len(cuerpo)
        self.rechazos = 0
        self.confirmar(v)

    def confirmar(self, v: Vuelta):
        """Los cursores solo avanzan cuando todo lo de la vuelta entró."""
        for fn in v.confirmar:
            fn()
        if v.confirmar:
            self.guardar_estado()

    # ── órdenes ──
    def log_orden(self, n: dict, estado: str, resultado: str):
        linea = (f"{datetime.now().astimezone():%Y-%m-%d %H:%M:%S} | {n.get('id')} | {n.get('tipo')} | {n.get('objetivo')} | "
                 f"{n.get('quien')} | {estado} | {redactar(sanear(resultado)).replace(chr(10), ' ')[:400]}\n")
        if self.seco:
            return
        try:
            self.r.logs.mkdir(parents=True, exist_ok=True)
            with open(self.r.log_ordenes, "a", encoding="utf-8") as f:
                f.write(linea)
        except OSError as e:
            self.log(f"no pude anotar la orden en torre-ordenes.log ({type(e).__name__})")

    def ejecutar_orden(self, o, seco: bool = False) -> tuple[str, str]:
        """(estado, resultado) con estado = hecha | fallo | rechazada. Nunca lanza."""
        n = {"id": o.get("id") if isinstance(o, dict) else None, "tipo": o.get("tipo") if isinstance(o, dict) else None,
             "objetivo": o.get("objetivo") if isinstance(o, dict) else None, "quien": quien_pide(o)}
        try:
            n = validar_orden(o, time.time())
            activas, motivo = self.ordenes_activas()
            if not activas and not seco:
                raise Rechazo(motivo)
            fn = {"tarjeta.comentar": self._o_comentar, "tarjeta.destrabar": self._o_destrabar, "pr.aprobar": self._o_aprobar,
                  "freno.poner": self._o_freno_poner, "freno.quitar": self._o_freno_quitar,
                  "decidir_requerimiento": self._o_decidir, "decidir_propuesta": self._o_propuesta,
                  **{t: self._o_jerry for t in CLAVE_JERRY}}[n["tipo"]]
            estado, resultado = "hecha", fn(n, seco)
            if seco and not activas:
                resultado += f" · OJO: hoy se rechazaría ({motivo})"
        except Rechazo as e:
            estado, resultado = "rechazada", str(e)
        except Fallo as e:
            estado, resultado = "fallo", str(e)
        except Exception as e:
            estado, resultado = "fallo", f"Error inesperado en el puente: {type(e).__name__}"
        resultado = cortar(redactar(sanear(resultado)), 3900)
        if not seco:
            self.log_orden({k: cortar(sanear(str(x)), 120) for k, x in n.items() if k != "params"}, estado, resultado)
        return estado, resultado

    def _kb(self, argv: list, que: str):
        rc, out, err = self.correr([self.r.hermes, "kanban", *argv], timeout=90)
        if rc != 0:
            raise Fallo(f"{que}: hermes kanban {argv[0]} salió con {rc}. {(err or out).strip()[-300:]}")

    def _o_comentar(self, n, seco):
        if self.kanban.estado_de(n["objetivo"]) is None:
            raise Rechazo("Esa tarjeta no existe en el kanban de hermes")
        texto = f"[Torre · {n['quien']}] {n['params']['texto']}"
        if seco:
            return f"Correría: hermes kanban comment {n['objetivo']} «{cortar(texto, 200)}»"
        self._kb(["comment", n["objetivo"], texto], "No se pudo comentar")
        return "Comentario agregado a la tarjeta"

    def _o_destrabar(self, n, seco):
        estado = self.kanban.estado_de(n["objetivo"])
        if estado is None:
            raise Rechazo("Esa tarjeta no existe en el kanban de hermes")
        if estado != "blocked":
            raise Rechazo(f"La tarjeta no está bloqueada (está en «{estado}»): no hay nada que destrabar")
        texto = n["params"].get("texto")
        if seco:
            return (f"Comentaría «{cortar('[Torre · ' + n['quien'] + '] ' + texto, 160)}» y " if texto else "") + \
                f"correría: hermes kanban unblock {n['objetivo']}"
        if texto:
            self._kb(["comment", n["objetivo"], f"[Torre · {n['quien']}] {texto}"], "No se pudo comentar antes de destrabar")
        self._kb(["unblock", n["objetivo"]], "No se pudo destrabar")
        return f"Destrabada: la tarjeta quedó en «{self.kanban.estado_de(n['objetivo']) or '?'}»" + (" (con comentario)" if texto else "")

    def _o_aprobar(self, n, seco):
        """Agrega el PR a state/ok-juan-prs.json, el archivo de aprobaciones que merge-auto solo LEE (B58). merge-auto.py no usa
        lock para ese archivo: lo lee entero con json.loads y si falla lo trata como vacío, así que alcanza con una escritura
        atómica (temporal + rename). Nunca toca merge-auto.json ni escribe «prompt_nova» (eso es solo de Juan)."""
        url, ruta = n["objetivo"], self.r.state / "ok-juan-prs.json"
        if not self.cargar_merge() and url not in self.prs_abiertos:
            raise Fallo("No pude leer merge-auto.json para comprobar el PR; se reintenta pidiendo la orden de nuevo")
        registros = [e for e in (self.merge or {}).values() if e.get("pr") == url]
        if not registros and url not in self.prs_abiertos:
            raise Rechazo("Ese PR no figura en merge-auto.json ni entre los PRs abiertos de Jerry")
        if registros and url not in self.prs_abiertos and all(e.get("estado") == "en_produccion" for e in registros):
            raise Rechazo("Ese PR ya está en producción según merge-auto: no hay nada que aprobar")
        ahora = time.time()
        entrada = {"por": f"{n['quien']} desde la Torre de los VPS, {fecha_corta(ahora)}: {n['params'].get('nota') or 'sin nota'}",
                   "reabrir": True, "at": int(ahora)}
        ojo = [f for f in ("merge-auto-off", "stop-all") if self.bandera(f)]
        cola = f" Ojo: está puesta la bandera {', '.join(ojo)}: no saldrá hasta que se quite." if ojo else ""
        for _ in range(3):
            try:
                st = os.stat(ruta)
                with open(ruta, encoding="utf-8") as f:
                    d = json.load(f)
            except FileNotFoundError:
                raise Fallo("No existe state/ok-juan-prs.json en hermes: no lo creo desde la Torre") from None
            except (OSError, ValueError) as e:
                raise Fallo(f"No pude leer state/ok-juan-prs.json ({type(e).__name__}): no lo piso") from None
            if not isinstance(d, dict) or not isinstance(d.get("prs"), dict):
                raise Fallo("state/ok-juan-prs.json no tiene la forma esperada ({\"prs\": {...}}): no lo piso")
            antes = d["prs"].get(url)
            d["prs"][url] = {**(antes if isinstance(antes, dict) else {}), **entrada}   # conserva p. ej. prompt_nova de Juan
            if seco:
                return f"Escribiría en ok-juan-prs.json[{url}] = {json.dumps(entrada, ensure_ascii=False)}" + \
                    (" (ya tenía una aprobación: se actualiza)" if antes else "") + cola
            tmp = ruta.with_name(".ok-juan-prs.json.torre-tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(json.dumps(d, indent=1, ensure_ascii=False))
                f.flush()
                os.fsync(f.fileno())
            os.chmod(tmp, st.st_mode & 0o777)
            ahora_st = os.stat(ruta)
            if (ahora_st.st_mtime_ns, ahora_st.st_size) != (st.st_mtime_ns, st.st_size):
                os.unlink(tmp)   # alguien lo editó mientras tanto (el operador lo edita a mano): se vuelve a leer
                continue
            os.replace(tmp, ruta)
            return ("Aprobación actualizada" if antes else "Aprobado") + ": merge-auto lo toma en su próxima pasada (unos 5 min)." + cola
        raise Fallo("ok-juan-prs.json cambió tres veces mientras lo escribía: no lo pisé; reintentar")

    def _o_jerry(self, n, seco):
        """spec.decidir, spec.responder, reunion.salir y reunion.entrar: las hace ~/pipeline/jerry-orden.py (lo que Juan
        hacía en los hilos de Discord). Se le pasan el tipo y los parámetros ya validados como JSON, en una lista de
        argumentos (nunca un shell), con 90 s de tope; el id de la orden y quién la pidió van en JERRY_ORDEN_ID y
        JERRY_ORDEN_QUIEN. Contesta una línea JSON {"ok": bool, "mensaje": str}."""
        tipo, params = n["tipo"], n["params"]
        if tipo.startswith("spec."):
            self.cargar_specs()   # solo se vuelve a leer si specs.json cambió
            if self.specs is not None and params["spec"] not in self.specs.get("claves", {}):
                raise Rechazo("Esa spec no está en specs.json de hermes")
        elif tipo == "reunion.salir":
            try:
                st = os.lstat(self.r.reuniones / params["reunion"])
            except OSError:
                st = None
            if st is None or not stat_mod.S_ISDIR(st.st_mode):
                raise Rechazo("Esa reunión no está en hermes (~/pipeline/reuniones)")
        guion = self.r.jerry_orden
        crudo = json.dumps(params, ensure_ascii=False)
        if seco:
            return (f"Correría: ~/pipeline/jerry-orden.py {tipo} --json '{crudo}'"
                    + ("" if guion.is_file() else " · OJO: hoy falta ese script en hermes"))
        if not guion.is_file():
            raise Fallo("Falta ~/pipeline/jerry-orden.py en hermes: esta orden todavía no se puede ejecutar")
        argv = ([guion] if os.access(guion, os.X_OK) else [sys.executable, guion]) + [tipo, "--json", crudo]
        rc, out, err = self.correr(argv, timeout=JERRY_ORDEN_S, env_extra={"JERRY_ORDEN_ID": n["id"], "JERRY_ORDEN_QUIEN": n["quien"]})
        res = respuesta_jerry(out)
        if rc == 124 and res is None:
            raise Fallo(f"jerry-orden.py no terminó en {JERRY_ORDEN_S} s: no sé si la orden se cumplió")
        if rc != 0:
            detalle = res["mensaje"] if res else (err or out or "").strip()[-300:]
            raise Fallo(f"jerry-orden.py falló (salió con {rc})" + (f": {detalle}" if detalle else ""))
        if res is None:
            raise Fallo("jerry-orden.py no contestó la línea JSON {\"ok\", \"mensaje\"}: no sé si la orden se cumplió")
        if not res["ok"]:
            raise Fallo(res["mensaje"] or "jerry-orden.py no pudo cumplir la orden (no dijo por qué)")
        return res["mensaje"] or "Hecho"

    def _o_freno_poner(self, n, seco):
        nombre, ruta = n["objetivo"], self.r.state / n["objetivo"]
        if ruta.exists():
            nota = (self.arch.texto(ruta, 160) or "").strip()
            return f"El freno {nombre} ya estaba puesto" + (f" ({nota})" if nota else "") + ": no cambié nada"
        contenido = f"{datetime.now().astimezone().isoformat(timespec='seconds')} [Torre · {n['quien']}] {n['params'].get('nota') or 'sin nota'}\n"
        if seco:
            return f"Crearía {ruta} con «{contenido.strip()}». Efecto: {FRENOS_TORRE[nombre]}"
        try:
            fd = os.open(ruta, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o664)
        except FileExistsError:
            return f"El freno {nombre} ya estaba puesto: no cambié nada"
        except OSError as e:
            raise Fallo(f"No pude crear la bandera {nombre} ({type(e).__name__})") from None
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(contenido)
        return f"Freno {nombre} puesto. {FRENOS_TORRE[nombre]}"

    def _o_freno_quitar(self, n, seco):
        nombre, ruta = n["objetivo"], self.r.state / n["objetivo"]
        if not ruta.exists():
            return f"El freno {nombre} no estaba puesto: no cambié nada"
        if nombre == "drenar" and self.hay_proceso("drenar-cuando-baje.sh"):
            raise Rechazo("Hay un drenaje en curso (drenar-cuando-baje.sh): él mismo quita la bandera al reiniciar el runner. "
                          "Quitarla ahora dejaría que el runner tome tareas justo antes del reinicio.")
        antes = (self.arch.texto(ruta, 200) or "").strip()
        if seco:
            return f"Borraría {ruta}" + (f" (decía: «{antes}»)" if antes else "")
        try:
            os.unlink(ruta)
        except FileNotFoundError:
            return f"El freno {nombre} no estaba puesto: no cambié nada"
        except OSError as e:
            raise Fallo(f"No pude borrar la bandera {nombre} ({type(e).__name__})") from None
        return f"Freno {nombre} quitado" + (f". Decía: «{antes}»" if antes else "")

    # ── requerimientos de las reuniones ──
    def requerimientos(self, ahora: float) -> dict:
        """Estado «requerimientos» (ver requerimientos_publico). Sin registro todavía: lista vacía con existe=False."""
        apagado = self.bandera("requerimientos-off")
        try:
            reg = self.arch.json(self.r.req_registro, reintentos=1)
        except FileNotFoundError:
            return {"existe": False, "apagado": apagado, "total": 0, "lista": []}
        return requerimientos_publico(reg, ahora, apagado)

    @contextlib.contextmanager
    def candado_registro(self, espera: float = 20.0):
        """El candado del registro (fcntl sobre state/requerimientos-tablero.lock), el mismo que toma requerimientos.py."""
        fd = os.open(self.r.req_candado, os.O_RDWR | os.O_CREAT, 0o664)
        try:
            limite = time.monotonic() + espera
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= limite:
                        raise Fallo("El registro de requerimientos está ocupado (requerimientos.py lo está escribiendo); "
                                    "reintentar en un minuto") from None
                    time.sleep(0.2)
            yield
        finally:
            os.close(fd)   # suelta el candado

    def cambiar_registro(self, fn, seco: bool = False):
        """Lee el registro con el candado, corre fn(registro) -> (resultado, escribir) y, si toca, lo escribe con temporal +
        rename. Si fn lanza no se escribe nada; en seco tampoco. Si el archivo cambió mientras tanto (alguien lo escribió
        sin el candado), se vuelve a leer y a aplicar."""
        ruta = self.r.req_registro
        for _ in range(3):
            with self.candado_registro():
                try:
                    st = os.stat(ruta)
                    with open(ruta, encoding="utf-8") as f:
                        reg = json.load(f)
                except FileNotFoundError:
                    raise Rechazo("hermes todavía no tiene el registro de requerimientos (state/requerimientos-tablero.json)") from None
                except (OSError, ValueError) as e:
                    raise Fallo(f"No pude leer el registro de requerimientos ({type(e).__name__}): no lo piso") from None
                if not isinstance(reg, dict) or not isinstance(reg.get("items"), dict):
                    raise Fallo("El registro de requerimientos no tiene la forma esperada ({\"items\": {...}}): no lo piso")
                resultado, escribir = fn(reg)
                if seco or not escribir:
                    return resultado
                tmp = ruta.with_name(".requerimientos-tablero.json.torre-tmp")
                with open(tmp, "w", encoding="utf-8") as f:
                    f.write(json.dumps(reg, indent=1, ensure_ascii=False))
                    f.flush()
                    os.fsync(f.fileno())
                os.chmod(tmp, st.st_mode & 0o777)
                ahora_st = os.stat(ruta)
                if (ahora_st.st_mtime_ns, ahora_st.st_size) != (st.st_mtime_ns, st.st_size):
                    os.unlink(tmp)
                    continue
                os.replace(tmp, ruta)
                return resultado
        raise Fallo("El registro de requerimientos cambió tres veces mientras lo escribía: no lo pisé; reintentar")

    def _gh_json(self, argv: list, que: str, timeout: float = 60):
        rc, out, err = self.correr(["gh", *argv], timeout=timeout)
        if rc != 0:
            raise Fallo(f"{que}: gh salió con {rc}. {limpiar((err or out).strip()[-300:], 300)}")
        try:
            return json.loads(out) if out.strip() else None
        except ValueError:
            raise Fallo(f"{que}: respuesta de gh ilegible") from None

    def gh_cuenta_ok(self):
        """Los issues de los requerimientos los abre Jerry con su cuenta (jerry-funnelchat), nunca otra."""
        if self._gh_cuenta == GH_CUENTA_ISSUES:
            return
        rc, out, err = self.correr(["gh", "api", "user", "--jq", ".login"], timeout=30)
        cuenta = out.strip() if rc == 0 else ""
        if cuenta != GH_CUENTA_ISSUES:
            raise Fallo(f"gh en hermes no está con la cuenta {GH_CUENTA_ISSUES} ({cortar(sanear(cuenta), 40) or 'no respondió'}): "
                        "no creo el issue")
        self._gh_cuenta = cuenta

    def gh_etiquetas(self) -> set:
        """Las etiquetas del monorepo (se miran una vez por hora)."""
        if self._gh_etiquetas and time.time() - self._gh_etiquetas[0] < 3600:
            return self._gh_etiquetas[1]
        d = self._gh_json(["label", "list", "-R", MONOREPO, "--limit", "300", "--json", "name"], "No pude leer las etiquetas del monorepo")
        nombres = {x["name"] for x in (d if isinstance(d, list) else []) if isinstance(x, dict) and isinstance(x.get("name"), str)}
        if not nombres:
            raise Fallo("gh no devolvió etiquetas del monorepo: no creo el issue a ciegas")
        self._gh_etiquetas = (time.time(), nombres)
        return nombres

    def issue_de_requerimiento(self, rid: str) -> int | None:
        """El issue que ya se creó para este requerimiento (lleva su id en el cuerpo): así un reintento no lo duplica."""
        d = self._gh_json(["issue", "list", "-R", MONOREPO, "--state", "all", "--search", f'"{rid}" in:body', "--limit", "5",
                           "--json", "number,body"], "No pude buscar si el issue ya existía")
        for x in d if isinstance(d, list) else []:
            if isinstance(x, dict) and isinstance(x.get("body"), str) and f"`{rid}`" in x["body"]:
                n = _req_issue(x.get("number"))
                if n:
                    return n
        return None

    def crear_issue(self, titulo: str, cuerpo: str, etiquetas: list) -> int:
        argv = ["gh", "issue", "create", "-R", MONOREPO, "--title", titulo, "--body", cuerpo]
        for e in etiquetas:
            argv += ["--label", e]
        rc, out, err = self.correr(argv, timeout=90)
        if rc != 0:
            raise Fallo(f"gh issue create salió con {rc}: {limpiar((err or out).strip()[-300:], 300)}")
        n = numero_issue_creado(out)
        if not n:
            raise Fallo("gh no devolvió la URL del issue: revisar en GitHub antes de reintentar (al reintentar se busca por su id)")
        return n

    def _anotar_req(self, rid: str, accion: str, detalle: str, quien: str):
        """Una línea más en el historial del ítem (lo mejor posible: si falla, solo queda en el log)."""
        def fn(reg):
            it = reg["items"].get(rid)
            if not isinstance(it, dict):
                return None, False
            hist = it["historial"] if isinstance(it.get("historial"), list) else []
            it["historial"] = hist + [{"ts": iso(time.time()), "por": quien, "accion": accion, "detalle": cortar(sanear(detalle), 400)}]
            return None, True
        try:
            self.cambiar_registro(fn)
        except (Fallo, Rechazo, OSError) as e:
            self.log(f"requerimiento {rid}: no pude anotar «{accion}» en el historial ({e})")

    def _o_decidir(self, n, seco):
        """La PO aprueba o descarta un requerimiento. Aprobar crea UN issue en el monorepo (con su id en el cuerpo, para no
        duplicarlo si se reintenta) y lo deja en_cola; descartar pide motivo. Lo ya decidido no se vuelve a decidir igual."""
        rid, p, quien, ahora = n["objetivo"], n["params"], n["quien"], time.time()
        dec, motivo, editar = p["decision"], p.get("motivo"), p.get("editar") or {}

        def decidir(reg):
            it = reg["items"].get(rid)
            if not isinstance(it, dict):
                raise Rechazo("Ese requerimiento no está en el registro de hermes")
            estado = _req_enum(it.get("estado"), REQ_ESTADOS, "propuesto")
            issue = _req_issue(it.get("issue"))
            hist = it["historial"] if isinstance(it.get("historial"), list) else []
            if dec == "descartar":
                if issue or estado in REQ_CON_ISSUE:
                    raise Rechazo(f"Ya está en la cola de desarrollo (issue #{issue or '?'}): si ya no va, hay que cerrar el issue en GitHub")
                cambios = aplicar_edicion(it, editar)
                if estado == "descartado" and not cambios and it.get("motivo") == motivo:
                    return ("igual", "Ya estaba descartado con ese motivo: no cambié nada"), False
                it.update(estado="descartado", decidido_por=quien, decidido_at=iso(ahora), motivo=motivo)
                it["historial"] = hist + [{"ts": iso(ahora), "por": quien, "accion": "descartó", "detalle": "; ".join([*cambios, motivo or ""]).strip("; ")}]
                return ("hecho", "Descartado: no sale a la cola de desarrollo" + (f" ({', '.join(cambios)})" if cambios else "")), True
            if issue:
                return ("igual", f"Ya estaba aprobado: issue #{issue} en {MONOREPO}. No cambié nada"), False
            if estado in REQ_CON_ISSUE:
                # sin número anotado no se sabe cuál es su issue: volver a «aprobado» crearía otro
                return ("igual", f"Ya está en la cola de desarrollo ({estado.replace('_', ' ')}), aunque el registro no tiene "
                                 "el número del issue. No cambié nada"), False
            cambios = aplicar_edicion(it, editar)
            app, tipo = app_canonica(it.get("app")), _req_enum(it.get("tipo"), REQ_TIPOS)
            if not app:
                raise Rechazo("Para aprobarlo hay que elegir la app del monorepo")
            if tipo not in REQ_TIPOS_ISSUE:
                raise Rechazo("Para aprobarlo hay que elegir si es feature, mejora o bug")
            it["app"] = app
            reintento = estado == "aprobado"
            it.update(estado="aprobado", decidido_por=quien, decidido_at=iso(ahora), motivo=motivo)
            detalle = "; ".join([*cambios, motivo or ""]).strip("; ") or None
            it["historial"] = hist + [{"ts": iso(ahora), "por": quien, "accion": "reintentó el issue" if reintento else "aprobó", "detalle": detalle}]
            return ("crear", requerimiento_publico(rid, it), cambios), True

        r = self.cambiar_registro(decidir, seco=seco)
        if r[0] != "crear":
            return r[1]
        _, pub, cambios = r
        titulo, cuerpo = titulo_issue_req(pub), cuerpo_issue_req(rid, pub, quien, ahora, motivo)
        if seco:
            return (f"Aprobaría «{pub['titulo']}» y crearía en {MONOREPO} el issue «{cortar(titulo, 120)}» con las etiquetas "
                    f"app:{pub['app']} y la de tipo {pub['tipo']}" + (f" ({', '.join(cambios)})" if cambios else ""))
        try:
            self.gh_cuenta_ok()
            etiquetas = etiquetas_req(pub["app"], pub["tipo"], self.gh_etiquetas())
            numero, encontrado = self.issue_de_requerimiento(rid), True
            if not numero:
                numero, encontrado = self.crear_issue(titulo, cuerpo, etiquetas), False
        except Fallo as e:
            self._anotar_req(rid, "no pudo crear el issue", str(e), "hermes")
            raise

        def anotar(reg):
            it = reg["items"].get(rid)
            if not isinstance(it, dict) or _req_issue(it.get("issue")) == numero:
                return None, False
            it["issue"] = numero
            if _req_enum(it.get("estado"), REQ_ESTADOS, "propuesto") == "aprobado":
                it["estado"] = "en_cola"
            hist = it["historial"] if isinstance(it.get("historial"), list) else []
            it["historial"] = hist + [{"ts": iso(time.time()), "por": "hermes", "accion": "encontró el issue" if encontrado else "creó el issue",
                                       "detalle": f"#{numero} en {MONOREPO} ({' y '.join(etiquetas)})"}]
            return None, True
        try:
            self.cambiar_registro(anotar)
        except (Fallo, Rechazo) as e:
            raise Fallo(f"El issue #{numero} quedó en GitHub, pero no pude anotarlo en el registro ({e}). Al aprobarlo de nuevo "
                        "se reconoce por su id y no se duplica.") from None
        return (f"Aprobado: issue #{numero} en {MONOREPO} ({' y '.join(etiquetas)}), en la cola de desarrollo"
                + (" (ya existía de un intento anterior)" if encontrado else "") + (f". Cambios: {', '.join(cambios)}" if cambios else ""))

    # ── propuestas de la flota de agentes (Instabox) ──
    def _firma_carpeta(self, ruta: Path) -> tuple:
        """Nombre, mtime y tamaño de cada archivo de la carpeta y de medios/: si no cambió nada, no se vuelve a leer."""
        out = []
        for d in (ruta, ruta / "medios"):
            try:
                with os.scandir(d) as it:
                    for e in it:
                        try:
                            st = e.stat(follow_symlinks=False)
                        except OSError:
                            continue
                        out.append((d.name if d != ruta else "", e.name, st.st_mtime_ns, st.st_size, stat_mod.S_IFMT(st.st_mode)))
            except OSError:
                continue
        return tuple(sorted(out))

    def propuestas(self) -> tuple[list, dict]:
        """(items, meta) de ~/entrada/instabox. Solo se rearma la carpeta cuyos archivos cambiaron; el sha256 de
        cambios.patch y de cada medio se recalcula solo si cambió su fecha o su tamaño."""
        base = self.r.instabox
        try:
            nombres = [n for n in os.listdir(base) if PROP_RE_CARPETA.fullmatch(n)]
        except FileNotFoundError:
            self.prop_cache = {}
            return [], {"existe": False, "total": 0, "carpetas": [], "pesados": 0, "incompletas": 0}
        carpetas = []
        for n in nombres:
            try:
                st = os.lstat(base / n)
            except OSError:
                continue
            if stat_mod.S_ISDIR(st.st_mode):   # nunca un enlace
                carpetas.append((st.st_mtime, n))
        carpetas.sort(reverse=True)
        items, vistos = [], set()
        for _, n in carpetas[:PROP_TOPE]:
            ruta = base / n
            firma = self._firma_carpeta(ruta)
            c = self.prop_cache.get(n)
            if c and c["firma"] == firma:
                item = c["item"]
            else:
                hashes = c["medios"] if c else {}
                patch = ruta / "cambios.patch"
                try:
                    st = os.lstat(patch)
                    fp = (st.st_mtime_ns, st.st_size) if stat_mod.S_ISREG(st.st_mode) else None
                except OSError:
                    fp = None
                sha = c["sha"][1] if c and fp and c["sha"][0] == fp else (sha256_archivo(patch) if fp else "")
                item = propuesta_de(ruta, sha, hashes)
                self.prop_cache[n] = {"firma": firma, "item": item, "medios": hashes, "sha": (fp, sha)}
            vistos.add(n)
            if item:
                items.append(item)
        for n in list(self.prop_cache):
            if n not in vistos:
                del self.prop_cache[n]
        items.sort(key=lambda i: i["carpeta"])
        meta = {"existe": True, "total": len(items), "carpetas": [i["carpeta"] for i in items],
                "pesados": sum(1 for i in items for m in i["tarjeta"]["medios"] if m["omitido"]),
                "incompletas": len(vistos) - len(items), "medio_max": MEDIO_MAX}
        return items, meta

    def paso_propuestas(self, v: Vuelta, ahora: float, completo: bool, estados: dict | None):
        """Las propuestas que cambiaron (por huella) van en el bloque «propuestas»; qué carpetas hay, en el estado."""
        items, meta = self.propuestas()
        self.prop_items = items
        if estados is not None:
            estados["propuestas"] = meta
        ep = {} if completo else self.estado.get("propuestas") or {}
        hashes = ep.get("hash") or {}
        refresco = ahora - (ep.get("todo") or 0) > PROP_REFRESCO_S
        nuevos = {i["carpeta"]: i["huella"] for i in items}
        v.b["propuestas"] = [i for i in items if refresco or hashes.get(i["carpeta"]) != i["huella"]]
        if v.b["propuestas"] or nuevos != hashes:
            todo = int(ahora) if refresco else ep.get("todo") or 0
            v.confirmar.append(lambda: self.estado.__setitem__("propuestas", {"hash": nuevos, "todo": todo}))

    def subir_medios(self, tope_bytes: int = MEDIOS_POR_VUELTA) -> int:
        """Sube a la Torre los medios nuevos o que cambiaron (por sha256), hasta `tope_bytes` por vuelta. Los de más de
        MEDIO_MAX no se suben (la Torre lo avisa en la tarjeta). Lo subido queda en estado.json (`medios`)."""
        if self.seco or self.torre is None or self.prop_items is None:
            return 0
        subidos = self.estado.setdefault("medios", {})
        vivos, usado, n, cambio, ahora = set(), 0, 0, False, time.time()
        try:
            for it in self.prop_items:
                c = it["carpeta"]
                for m in it["tarjeta"]["medios"]:
                    clave = f"{c}/{m['archivo']}"
                    vivos.add(clave)
                    sha = m["sha256"]
                    if m["omitido"] or not sha or subidos.get(clave) == sha:
                        continue
                    espera = self.medios_espera.get(clave)
                    if espera and espera[0] == sha and espera[1] > ahora:
                        continue
                    if usado and usado + m["bytes"] > tope_bytes:
                        continue   # en la vuelta siguiente
                    ruta = self.r.instabox / c / m["archivo"]
                    try:
                        if not archivo_comun(ruta):
                            continue
                        with open(ruta, "rb") as f:
                            datos = f.read(MEDIO_MAX + 1)
                    except OSError:
                        continue
                    if len(datos) > MEDIO_MAX or hashlib.sha256(datos).hexdigest() != sha:
                        continue   # cambió mientras tanto: la vuelta siguiente lo vuelve a mirar
                    q = urllib.parse.urlencode({"carpeta": c, "archivo": m["archivo"], "sha256": sha})
                    tipo = MEDIO_TIPOS[os.path.splitext(m["archivo"])[1].lower()][1]
                    try:
                        self.torre.pedir("POST", f"/api/v1/ops/medios?{q}", datos, timeout=120, tipo=tipo)
                    except ErrorLote as e:
                        self.log(f"medio {clave}: la Torre no lo aceptó ({e}); reintento en 1 h")
                        self.medios_espera[clave] = (sha, ahora + 3600)
                        continue
                    subidos[clave] = sha
                    usado += len(datos)
                    n += 1
                    cambio = True
            for k in list(subidos):
                if k not in vivos:
                    del subidos[k]
                    cambio = True
        finally:
            if cambio:
                self.guardar_estado()
        if n:
            self.log(f"medios: {n} subido(s) a la Torre ({usado} bytes)")
        return n

    def _o_propuesta(self, n, seco):
        """Aprueba o descarta una propuesta de la flota: escribe DECISION.json en su carpeta (temporal + rename), solo si
        el sha256 de cambios.patch es el que vio quien decidió. Lo que haga Jerry después (importar las aprobadas) no
        pasa por aquí."""
        carpeta, p, ahora = n["objetivo"], n["params"], time.time()
        base, ruta = self.r.instabox, self.r.instabox / carpeta
        try:
            st = os.lstat(ruta)
        except OSError:
            raise Rechazo("Esa propuesta ya no está en hermes (~/entrada/instabox)") from None
        if not stat_mod.S_ISDIR(st.st_mode) or ruta.resolve().parent != base.resolve():
            raise Rechazo("Esa propuesta no es una carpeta de ~/entrada/instabox")
        entrega = json_chico(ruta / "ENTREGA.json", PROP_JSON_MAX) if archivo_comun(ruta / "ENTREGA.json") else None
        if not isinstance(entrega, dict):
            raise Rechazo("La propuesta todavía no tiene ENTREGA.json (el recolector la está copiando): reintentar en un minuto")
        patch = ruta / "cambios.patch"
        sha = sha256_archivo(patch) if archivo_comun(patch) else ""
        if sha != p["sha256_patch"]:
            raise Rechazo("La entrega cambió: vuelve a revisarla")
        aprobar = p["decision"] == "aprobado"
        if aprobar and (not sha or entrega.get("solo_diagnostico") is True or entrega.get("tiene_patch") is False
                        or entrega.get("estado") in ("diagnostico", "bloqueado", "sin_cambios")):
            raise Rechazo("Es solo diagnóstico o no trae cambios: no se puede aprobar para producción, solo archivarla")
        dest = ruta / "DECISION.json"
        previa = json_chico(dest, 64_000) if archivo_comun(dest) else None
        doc = {"decision": p["decision"], "por": p["por"], "fecha": iso(ahora), "sha256_patch": sha}
        if p.get("motivo"):
            doc["motivo"] = p["motivo"]
        nombre = "aprobada" if aprobar else "descartada"
        if isinstance(previa, dict) and all(previa.get(k) == doc.get(k) for k in ("decision", "sha256_patch", "motivo")):
            return f"Ya estaba {nombre} con esta misma entrega: no cambié nada"
        avisos = []
        if aprobar and (entrega.get("requiere_juan_a_mano") is True or entrega.get("app") == "wapi-gateway"):
            avisos.append("requiere a Juan a mano: aprobarla no la sube sola")
        if aprobar and entrega.get("requiere_migracion") is True:
            avisos.append("la migración la corre Juan")
        if seco:
            return (f"Escribiría {carpeta}/DECISION.json: {p['decision']} por {p['por']} "
                    f"(cambios.patch {sha[:12] or 'vacío'})" + (f" · {'; '.join(avisos)}" if avisos else ""))
        tmp = ruta / ".DECISION.json.torre-tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o644)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(json.dumps(doc, ensure_ascii=False, indent=1) + "\n")
                f.flush()
                os.fsync(f.fileno())
            os.chmod(tmp, 0o644)
            os.replace(tmp, dest)
        except OSError as e:
            with contextlib.suppress(OSError):
                os.unlink(tmp)
            raise Fallo(f"No pude escribir DECISION.json ({type(e).__name__})") from None
        self.prop_cache.pop(carpeta, None)   # la vuelta siguiente la vuelve a leer con su decisión
        if aprobar:
            return ("Aprobada: quedó DECISION.json y Jerry la importa y la lleva por su merge a producción"
                    + (f". OJO: {'; '.join(avisos)}" if avisos else ""))
        return "Descartada por ahora: quedó DECISION.json; Jerry no la toca y queda archivada"

    def hay_proceso(self, guion: str) -> bool:
        """¿Corre ahora ese guion? Mira /proc (solo lectura)."""
        try:
            pids = [p for p in os.listdir("/proc") if p.isdigit()]
        except OSError:
            return False
        for p in pids:
            try:
                with open(f"/proc/{p}/cmdline", "rb") as f:
                    if corre_guion(f.read(4096), guion):
                        return True
            except OSError:
                continue
        return False

    def informar_pendientes(self):
        """Informa las órdenes ya ejecutadas. El resultado queda en estado.json hasta que la Torre lo recibe."""
        pendientes = self.estado.get("informes") or []
        if not pendientes:
            return
        try:
            while pendientes:
                inf = pendientes[0]
                try:
                    self.torre.pedir("POST", f"/api/v1/ops/ordenes/{inf['id']}",
                                     {"estado": inf["estado"], "resultado": inf["resultado"]}, timeout=30)
                except ErrorLote as e:   # la orden ya no estaba «tomada» o el informe no pasa el esquema: no se insiste
                    self.log(f"orden {inf['id']}: la Torre no aceptó el informe ({e}); se descarta")
                pendientes.pop(0)
        finally:
            self.estado["informes"] = pendientes
            self.guardar_estado()

    def atender_ordenes(self):
        self.informar_pendientes()
        # Conexión nueva y sin reintento: el GET marca las órdenes como «tomadas», y repetirlo tras un corte las perdería.
        self.torre.cerrar()
        _, d = self.torre.pedir("GET", "/api/v1/ops/ordenes", timeout=30, reintentar=False)
        ordenes = d.get("ordenes") if isinstance(d, dict) else None
        for o in (ordenes if isinstance(ordenes, list) else [])[:20]:
            oid = o.get("id") if isinstance(o, dict) else None
            estado, resultado = self.ejecutar_orden(o)
            if not isinstance(oid, str) or not RE_UUID.fullmatch(oid):
                self.log("llegó una orden sin id válido: no se puede informar")
                continue
            # primero se guarda el resultado y después se informa: si la red se cae, se informa en la vuelta siguiente
            self.estado.setdefault("informes", []).append({"id": oid.lower(), "estado": estado, "resultado": resultado})
            self.guardar_estado()
            self.log(f"orden {oid} {o.get('tipo')}: {estado}")
        if ordenes:
            self.informar_pendientes()

    # ── sesiones (transcripciones en vivo) ──
    def subir_sesiones(self, ahora: float) -> dict:
        """Bloque «sesiones»: lo nuevo de las transcripciones a POST /api/v1/ops/sesiones. Va aparte del lote de ingesta y
        NUNCA lanza: si falla, los offsets no avanzan y se reintenta en la pasada siguiente. Devuelve un resumen."""
        resumen = {"sesiones": 0, "eventos": 0, "lotes": 0}
        if self.bandera("torre-sesiones-off"):
            return resumen
        try:
            if self.sesiones is None:
                self.sesiones = Sesiones(self.r, self.kanban, self.log, (socket.gethostname() or VPS_HERMES)[:40])
            lista = self.sesiones.armar(ahora)
            resumen["sesiones"], resumen["eventos"] = len(lista), sum(len(s["eventos"]) for s in lista)
            for lote in lotes_sesiones(lista):
                cuerpo = json.dumps(lote, ensure_ascii=False).encode("utf-8")
                try:
                    self.torre.pedir("POST", "/api/v1/ops/sesiones", cuerpo, timeout=60)
                except ErrorLote as e:
                    self.sesiones_rechazos += 1
                    self.log(f"sesiones: lote rechazado ({self.sesiones_rechazos}/3): {e} · {len(lote['sesiones'])} sesiones, {len(cuerpo)} bytes")
                    if self.sesiones_rechazos < 3:
                        self.sesiones.pendiente = None
                        return resumen
                    self.log("sesiones: LOTE DESCARTADO tras 3 rechazos; los offsets avanzan para no trabar el bloque")
                resumen["lotes"] += 1
                self.stats["bytes"] += len(cuerpo)
            self.sesiones_rechazos = 0       # tras un descarte, el lote siguiente vuelve a tener sus 3 intentos
            self.sesiones.confirmar()
            if self._sesiones_fallos:
                self.log(f"sesiones: la Torre volvió a recibirlas tras {self._sesiones_fallos} fallo(s)")
            self._sesiones_fallos = 0
        except (ErrorTemporal, ErrorAuth) as e:
            if self.sesiones is not None:
                self.sesiones.pendiente = None
            self._sesiones_fallos += 1
            if self._sesiones_fallos in (1, 5) or self._sesiones_fallos % 50 == 0:
                self.log(f"sesiones: no llegaron a la Torre ({e}), intento {self._sesiones_fallos}; los offsets no avanzan")
        except Exception as e:   # nada de este bloque tumba el puente
            if self.sesiones is not None:
                self.sesiones.pendiente = None
            self.log(f"sesiones: error inesperado: {type(e).__name__}: {str(e)[:200]}")
        return resumen

    # ── bucle ──
    def tick(self, completo: bool = False) -> bool:
        """Una pasada del bucle. Devuelve True si pudo hablar con la Torre."""
        ahora = time.time()
        if self.bandera("torre-puente-off"):
            if not self._apagado_avisado:
                self.log("apagado por state/torre-puente-off: no empujo nada ni pido órdenes")
                self._apagado_avisado = True
            return False
        self._apagado_avisado = False
        if ahora < self.espera_hasta:
            return False
        try:
            self.atender_ordenes()
            minuto, lento = ahora >= self.prox_minuto, ahora >= self.prox_lento
            v = self.armar_vuelta(minuto, lento, completo)
            self.enviar(v)
            if minuto:
                self.prox_minuto = ahora + CADA_MINUTO - 1
            if lento:
                self.prox_lento = ahora + CADA_LENTO - 1
            if minuto:
                self.subir_medios()   # después de los datos: un medio que no sube no traba nada más
            if ahora >= self.prox_sesiones:   # 1.5.0: transcripciones en vivo, cada 30 s (nunca lanza)
                self.prox_sesiones = ahora + CADA_SESIONES - 1
                self.subir_sesiones(ahora)
            if self.fallos:
                self.log(f"la Torre volvió a responder tras {self.fallos} intento(s) fallido(s)")
            self.fallos = 0
            return True
        except ErrorAuth as e:
            self.espera_hasta = time.time() + 300
            self.log(f"la Torre rechazó la key ({e}): espero 5 min. Revisar TORRE_KEY y que la key tenga alcance «ops»")
        except ErrorLote as e:
            self.espera_hasta = time.time() + 60
            self.log(f"la Torre rechazó el contenido ({e}): reintento en 1 min")
        except ErrorTemporal as e:
            self.fallos += 1
            espera = min(300, 5 * 2 ** min(self.fallos - 1, 6))   # 5, 10, 20, 40, 80, 160, 300 s
            self.espera_hasta = time.time() + espera
            if self.fallos in (1, 5) or self.fallos % 20 == 0:
                self.log(f"no llego a la Torre ({e}), intento {self.fallos}: reintento en {espera} s; los cursores no avanzan")
        return False

    def bucle(self, completo: bool = False):
        self.log(f"puente {VERSION} arranca (órdenes: {'activas' if self.ordenes_activas()[0] else 'apagadas'})")
        signal.signal(signal.SIGTERM, lambda *_: setattr(self, "salir", True))
        signal.signal(signal.SIGINT, lambda *_: setattr(self, "salir", True))
        while not self.salir:
            t0 = time.monotonic()
            try:
                if self.tick(completo):
                    completo = False
            except Exception as e:   # nada debe tumbar el bucle
                self.log(f"error inesperado en la vuelta: {type(e).__name__}: {str(e)[:200]}")
                self.espera_hasta = time.time() + 30
            while not self.salir and time.monotonic() - t0 < CADA_ORDENES:
                time.sleep(min(2.0, max(0.05, CADA_ORDENES - (time.monotonic() - t0))))
        self.log("puente detenido")


# ───────────────────────────── modos de línea de comandos ─────────────────────────────

def _cpu() -> float:
    yo, hijos = resource.getrusage(resource.RUSAGE_SELF), resource.getrusage(resource.RUSAGE_CHILDREN)
    return yo.ru_utime + yo.ru_stime + hijos.ru_utime + hijos.ru_stime


def contar(lotes: list) -> dict:
    cuenta = {}
    for lote in lotes:
        for k, x in lote.items():
            if k != "puente":
                cuenta[k] = cuenta.get(k, 0) + (len(x["activas"]) if k == "condiciones" else len(x["lista"]) if k == "prs" else len(x))
    return cuenta


def modo_volcar(rutas: Rutas, solo, completo: bool) -> int:
    p = Puente(rutas, None, seco=True)
    t0, c0 = time.time(), _cpu()
    v = p.armar_vuelta(True, True, completo=completo or not rutas.estado.exists(), solo=solo)
    lotes = p.lotes_de(v, solo)
    pesos = []
    for lote in lotes:
        linea = json.dumps(lote, ensure_ascii=False)
        pesos.append(len(linea.encode("utf-8")))
        sys.stdout.write(linea + "\n")
    sys.stdout.flush()
    sys.stderr.write(f"volcado: {len(lotes)} lotes, {sum(pesos)} bytes, el mayor {max(pesos, default=0)} bytes; "
                     f"{json.dumps(contar(lotes), ensure_ascii=False)}; {time.time() - t0:.2f} s de reloj, {_cpu() - c0:.2f} s de CPU\n")
    return 0


def modo_medir(rutas: Rutas) -> int:
    """Tiempo y CPU de cada vuelta, con cursores solo en memoria: no escribe nada ni habla con la Torre (sí con GitHub)."""
    p = Puente(rutas, None, seco=True)
    p.estado = {}
    out = {}

    def medir(nombre, minuto, lento, completo=False, solo=None):
        t0, c0 = time.time(), _cpu()
        v = p.armar_vuelta(minuto, lento, completo, solo)
        lotes = p.lotes_de(v)
        cuerpo = [json.dumps(l, ensure_ascii=False).encode("utf-8") for l in lotes]
        for fn in v.confirmar:
            fn()
        out[nombre] = {"reloj_s": round(time.time() - t0, 3), "cpu_s": round(_cpu() - c0, 3), "lotes": len(lotes),
                       "bytes": sum(len(c) for c in cuerpo), "bloques": contar(lotes)}

    medir("carga_inicial", True, True, completo=True)
    medir("vuelta_15s", False, False)
    medir("vuelta_60s", True, False)
    medir("vuelta_300s", True, True)
    medir("vuelta_300s_sin_prs", True, True, solo=set(BLOQUES) - {"prs"})
    out["memoria_max_mb"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


def modo_orden_seca(rutas: Rutas, crudo: str) -> int:
    p = Puente(rutas, None, seco=True)
    try:
        o = json.loads(crudo)
    except ValueError:
        print(json.dumps({"estado": "rechazada", "resultado": "La orden no es JSON válido"}, ensure_ascii=False))
        return 2
    if isinstance(o, dict):   # para probar a mano no hace falta inventar id ni vencimiento
        o.setdefault("id", "00000000-0000-4000-8000-000000000000")
        o.setdefault("vence_at", iso(time.time() + 600))
        o.setdefault("pedido_por_nombre", "prueba en seco")
    p.cargar_merge()
    estado, resultado = p.ejecutar_orden(o, seco=True)
    print(json.dumps({"estado": "valida" if estado == "hecha" else estado, "resultado": resultado,
                      "ordenes_activas": p.ordenes_activas()[0]}, ensure_ascii=False))
    return 0 if estado == "hecha" else 1


def modo_volcar_sesiones(rutas: Rutas, desde_cero: bool) -> int:
    """Imprime los lotes de sesiones que mandaría (uno por línea), sin red y sin guardar offsets. Con --completo, como si
    fuera la primera vez (sin el estado guardado)."""
    t0, c0 = time.time(), _cpu()
    s = Sesiones(rutas, Kanban(rutas.kanban), lambda m: sys.stderr.write(m + "\n"), (socket.gethostname() or VPS_HERMES)[:40])
    if desde_cero:
        s.estado = {"claude": {}, "reunion": {}, "wa": {}}
    lista = s.armar()
    lotes = lotes_sesiones(lista)
    for lote in lotes:
        sys.stdout.write(json.dumps(lote, ensure_ascii=False) + "\n")
    sys.stdout.flush()
    por_tipo: dict = {}
    for x in lista:
        t = por_tipo.setdefault(x["tipo"], [0, 0])
        t[0] += 1
        t[1] += len(x["eventos"])
    sys.stderr.write(f"sesiones: {len(lotes)} lotes, {sum(len(json.dumps(l, ensure_ascii=False).encode()) for l in lotes)} bytes; "
                     f"{json.dumps({k: {'sesiones': v[0], 'eventos': v[1]} for k, v in por_tipo.items()}, ensure_ascii=False)}; "
                     f"{time.time() - t0:.2f} s de reloj, {_cpu() - c0:.2f} s de CPU\n")
    return 0


def _torre_de(args, rutas: Rutas) -> Torre:
    if args.url and args.archivo_key:
        st = os.stat(args.archivo_key)
        if st.st_mode & 0o077:
            raise PermissionError(f"{args.archivo_key} debe ser 0600")
        with open(args.archivo_key, encoding="utf-8") as f:
            return Torre(args.url, f.read().strip())
    return Torre(*leer_secreto(rutas.secreto))


def modo_enviar(torre: Torre, archivo: str) -> int:
    """Manda los lotes de un volcado (uno por línea). Para probar contra un servidor; no toca cursores."""
    ok = 0
    with open(archivo, "rb") as f:
        for i, linea in enumerate(f, 1):
            linea = linea.strip()
            if not linea:
                continue
            t0 = time.time()
            try:
                st, d = torre.pedir("POST", "/api/v1/ops/ingesta", linea)
            except (ErrorLote, ErrorAuth, ErrorTemporal) as e:
                print(f"lote {i}: {len(linea)} bytes -> {type(e).__name__}: {e}")
                return 1
            ok += 1
            print(f"lote {i}: {len(linea)} bytes -> {st} en {time.time() - t0:.1f} s · {json.dumps((d or {}).get('recibido'), ensure_ascii=False)}")
    print(f"{ok} lotes enviados")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Puente de hermes hacia la Torre de los VPS")
    ap.add_argument("--una-vez", action="store_true", help="una vuelta completa y sale")
    ap.add_argument("--volcar", nargs="?", const="", metavar="BLOQUES", help="imprime los lotes (uno por línea) sin red ni cursores")
    ap.add_argument("--completo", action="store_true", help="rehace la carga inicial")
    ap.add_argument("--orden-seca", metavar="JSON", help="valida una orden y dice qué haría")
    ap.add_argument("--medir", action="store_true", help="mide tiempo y CPU por vuelta, sin red ni escrituras")
    ap.add_argument("--enviar", metavar="ARCHIVO", help="manda a la Torre los lotes de un volcado")
    ap.add_argument("--url", help="con --enviar o --una-vez: URL de la Torre en vez de la del archivo de secreto")
    ap.add_argument("--archivo-key", help="con --url: archivo (0600) que contiene solo la key")
    ap.add_argument("--volcar-sesiones", action="store_true", help="imprime los lotes de transcripciones sin red ni offsets (con --completo: desde cero)")
    ap.add_argument("--version", action="version", version=VERSION)
    args = ap.parse_args(argv)
    rutas = Rutas()

    if args.orden_seca is not None:
        return modo_orden_seca(rutas, args.orden_seca)
    if args.volcar is not None:
        solo = {b.strip() for b in args.volcar.split(",") if b.strip()} or None
        if solo and solo - set(BLOQUES):
            ap.error(f"bloques desconocidos: {', '.join(sorted(solo - set(BLOQUES)))}. Válidos: {', '.join(BLOQUES)}")
        return modo_volcar(rutas, solo, args.completo)
    if args.medir:
        return modo_medir(rutas)
    if args.volcar_sesiones:
        return modo_volcar_sesiones(rutas, args.completo)
    try:
        torre = _torre_de(args, rutas)
    except FileNotFoundError:
        sys.stderr.write(f"Falta el archivo de secreto {rutas.secreto} (TORRE_URL y TORRE_KEY, 0600): no arranco.\n")
        return 78
    except (PermissionError, ValueError) as e:
        sys.stderr.write(f"Secreto inválido: {e}\n")
        return 78
    if args.enviar:
        return modo_enviar(torre, args.enviar)
    p = Puente(rutas, torre)
    if args.una_vez:
        ok = p.tick(completo=args.completo)
        p.log(f"una vuelta: {'ok' if ok else 'no se pudo'} · {p.stats['lotes']} lotes, {p.stats['bytes']} bytes")
        return 0 if ok else 1
    p.bucle(completo=args.completo)
    return 0


if __name__ == "__main__":
    sys.exit(main())
