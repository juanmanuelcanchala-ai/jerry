#!/usr/bin/env python3
"""Consultas de SOLO LECTURA a las bases de producción de FunnelChat, para los encargos de Jerry 2.0 (25-nov).

Antes los encargos no sabían que existía esta vía: buscaban credenciales a mano (el bastión, ~/.hermes/secretos) y
terminaban en «no tengo lectura de la base». Esto es lo único que hace falta:

    bd-ro.py bases                                   qué hay en cada base
    bd-ro.py <base> tablas [texto]                   las tablas (con un filtro opcional)
    bd-ro.py <base> columnas <tabla>                 las columnas de una tabla
    bd-ro.py <base> "SELECT …" [--max N] [--tope-s S]
    bd-ro.py contacto <correo o id de la cuenta> <teléfono>   ¿existe o existió ese contacto en la cuenta?

Bases: accounts, conversations, communities, flows (abajo, qué tiene cada una).

Reglas (las hace cumplir el script, igual que el reporte semanal: reporte_semanal/sqlro.py):
- Una sola sentencia SELECT, WITH, SHOW o EXPLAIN. La sesión queda READ ONLY y cada consulta tiene un tope de tiempo
  (20 s por defecto, hasta 120 s).
- Nunca se nombran columnas sensibles: claves, tokens, teléfonos, texto de mensajes, «number». Los correos se pueden usar
  para FILTRAR (WHERE email = '…') pero no se devuelven.
- Antes de correr se mira el EXPLAIN: un recorrido completo (type=ALL) de messages, contacts,
  broadcast_delivery_records o message_deliveries no corre. Filtra por una columna con índice (id, user_id…).
- Devuelve hasta 200 filas (--max hasta 2000) y corta cada valor en 2000 caracteres.
- Cada consulta queda en ~/pipeline/logs/bd-ro.log (sin los literales). Tope: 3000 consultas por día (29-nov: el de 400 se agotaba a media tarde y trababa los diagnósticos de soporte).
- Las credenciales nunca se imprimen ni se leen a mano: no abras ~/.hermes/secretos.
"""
import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

HOME = Path.home()
VENV_PY = HOME / ".local/share/venv-contactos/bin/python"
sys.path.insert(0, str(HOME / "pipeline" / "reporte_semanal"))
import sqlro  # noqa: E402

BASES = {
    "accounts": ("users", "cuentas, usuarios y asientos, dispositivos y números (también los del pool de EE.UU.), "
                          "planes, pagos y suscripciones (Stripe, Hotmart, manual), betas (user_feature_versions), "
                          "workspaces y roles"),
    "conversations": ("contacts", "contactos, etiquetas y mensajes del chat (sin el texto de los mensajes)"),
    "communities": ("groups", "grupos y comunidades de WhatsApp, campañas, envíos programados a grupos "
                              "(scheduled_messages, group_message_template, group_chat_messages)"),
    "flows": ("flows", "automatizaciones (flows) y sus corridas"),
}
ALIAS = {"users": "accounts", "contacts": "conversations", "groups": "communities", "flows": "flows"}
LOG = HOME / "pipeline" / "logs" / "bd-ro.log"
CUENTA = HOME / "pipeline" / "state" / "bd-ro-dia.json"
TOPE_DIA = 3000   # 29-nov: 400 se llenó el 26, 27 y 28-nov y dejó sin datos 4 diagnósticos de soporte
MAX_DEF, MAX_MAX = 200, 2000
TOPE_S_DEF, TOPE_S_MAX = 20, 120
CELDA_MAX = 2000
TABLA_RE = re.compile(r"^[A-Za-z0-9_]{1,64}$")


def _log(base, sql, extra):
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        limpio = re.sub(r"\s+", " ", sqlro._sin_literales(sql)).strip()[:300]
        h = hashlib.sha256(limpio.encode()).hexdigest()[:10]
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(f"{dt.datetime.now(dt.timezone.utc):%Y-%m-%d %H:%M:%S} {base} {h} cwd={os.getcwd()} "
                    f"{extra} | {limpio}\n")
        os.chmod(LOG, 0o600)
    except Exception:
        pass


def _contar():
    """Suma 1 a las consultas del día; False si ya se llegó al tope."""
    hoy = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
    try:
        d = json.loads(CUENTA.read_text())
    except Exception:
        d = {}
    n = int(d.get(hoy, 0))
    if n >= TOPE_DIA:
        return False
    CUENTA.parent.mkdir(parents=True, exist_ok=True)
    tmp = CUENTA.with_suffix(".tmp")
    tmp.write_text(json.dumps({hoy: n + 1}))
    os.replace(tmp, CUENTA)
    return True


def _celda(v):
    v = sqlro._conv(v)
    if isinstance(v, str) and len(v) > CELDA_MAX:
        return v[:CELDA_MAX] + f"…(+{len(v) - CELDA_MAX})"
    return v


def _salir(msg, rc=2):
    print(json.dumps({"error": msg}, ensure_ascii=False))
    sys.exit(rc)


def _base(nombre):
    n = ALIAS.get(nombre, nombre)
    if n not in BASES:
        _salir(f"base desconocida {nombre!r}: usa {', '.join(BASES)}")
    return n


def consultar(base, sql, maximo=MAX_DEF, tope_s=TOPE_S_DEF, conectar=None):
    """Corre una consulta validada y devuelve {"base", "filas", "n", "truncado"}. Lanza sqlro.SoloLectura,
    sqlro.PlanInseguro o ConnectionError."""
    sqlro.validar(sql)
    if not _contar():
        raise sqlro.SoloLectura(f"tope de {TOPE_DIA} consultas por día")
    maximo = max(1, min(int(maximo), MAX_MAX))
    tope_ms = max(1, min(int(tope_s), TOPE_S_MAX)) * 1000
    t0 = dt.datetime.now()
    abrir = conectar or (lambda b, ms: sqlro.Base(BASES[b][0], tope_ms=ms))
    try:
        with abrir(base, tope_ms) as db:
            filas = db.q(sql)
    except Exception as e:
        _log(base, sql, f"ERROR {type(e).__name__}")
        raise
    seg = (dt.datetime.now() - t0).total_seconds()
    _log(base, sql, f"{len(filas)} filas {seg:.1f}s")
    out = [{k: _celda(v) for k, v in f.items()} for f in filas[:maximo]]
    return {"base": base, "n": len(filas), "truncado": len(filas) > maximo, "filas": out}


def _opcion(args, nombre, defecto):
    if nombre in args:
        i = args.index(nombre)
        try:
            v = int(args[i + 1])
        except (IndexError, ValueError):
            _salir(f"{nombre} necesita un número")
        del args[i:i + 2]
        return v
    return defecto


def main(argv):
    args = list(argv)
    if not args or args[0] in ("-h", "--help", "ayuda"):
        print(__doc__)
        print("Qué hay en cada base:")
        for k, (_, que) in BASES.items():
            print(f"  {k}: {que}")
        return 0
    if args[0] == "bases":
        print(json.dumps({k: que for k, (_, que) in BASES.items()}, ensure_ascii=False, indent=1))
        return 0
    if args[0] == "contacto":
        if len(args) != 3:
            _salir("uso: bd-ro.py contacto <correo o id de la cuenta> <teléfono>")
        env = dict(os.environ, FC_JUMPBOX_KEY=str(HOME / ".ssh/jumpbox_contactos"),
                   FC_CONTACTOS_CRED=str(HOME / ".hermes/secretos/FC_BD_CONTACTOS_RO"))
        if not _contar():
            _salir(f"tope de {TOPE_DIA} consultas por día")
        _log("contacto", "consultar_contacto", "")
        return subprocess.run([str(VENV_PY), str(HOME / "pipeline/consultar_contacto.py"), args[1], args[2]],
                              env=env).returncode
    if len(args) < 2:
        _salir("uso: bd-ro.py <base> tablas | columnas <tabla> | \"SELECT …\"")
    base = _base(args[0])
    maximo = _opcion(args, "--max", MAX_DEF)
    tope_s = _opcion(args, "--tope-s", TOPE_S_DEF)
    if args[1] == "tablas":
        sql = "SHOW TABLES"
        filtro = args[2] if len(args) > 2 else ""
        if filtro:
            if not TABLA_RE.match(filtro):
                _salir("el filtro de tablas solo lleva letras, números y _")
            sql = f"SHOW TABLES LIKE '%{filtro}%'"
        maximo = max(maximo, 1000)
    elif args[1] == "columnas":
        if len(args) < 3 or not TABLA_RE.match(args[2]):
            _salir("uso: bd-ro.py <base> columnas <tabla>")
        sql = f"SHOW COLUMNS FROM `{args[2]}`"
        maximo = max(maximo, 500)
    else:
        sql = " ".join(args[1:]).strip().rstrip(";")
    try:
        r = consultar(base, sql, maximo, tope_s)
    except sqlro.SoloLectura as e:
        _salir(f"no corre: {e}")
    except sqlro.PlanInseguro as e:
        _salir(f"no corre: plan inseguro ({e}); filtra por una columna con índice")
    except ConnectionError as e:
        _salir(f"sin conexión: {e}", 3)
    except Exception as e:   # error de MySQL (sintaxis, columna que no existe, tope de tiempo…)
        _salir(f"{type(e).__name__}: {str(e)[:300]}")
    if args[1] in ("tablas", "columnas"):
        if args[1] == "tablas":
            r["filas"] = [next(iter(f.values())) for f in r["filas"]]
        else:
            r["filas"] = [{k: f.get(k) for k in ("Field", "Type", "Key")} for f in r["filas"]]
    print(json.dumps(r, ensure_ascii=False, default=str))
    return 0


def _asegurar_venv():
    """pymysql está en el venv de contactos: si este python no lo tiene, se vuelve a lanzar con ese (una vez)."""
    try:
        import pymysql  # noqa: F401  (sqlro lo importa adentro)
    except ImportError:
        if VENV_PY.exists() and not os.environ.get("BD_RO_VENV"):   # el venv apunta al mismo python: no sirve resolve()
            os.environ["BD_RO_VENV"] = "1"
            os.execv(str(VENV_PY), [str(VENV_PY), os.path.abspath(__file__), *sys.argv[1:]])
        raise


if __name__ == "__main__":
    _asegurar_venv()
    sys.exit(main(sys.argv[1:]))
