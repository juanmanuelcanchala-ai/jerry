"""Cliente de SOLO LECTURA a las bases MySQL de producción (users / contacts) para el reporte semanal.

Misma vía que ~/pipeline/consultar_contacto.py y que ia-cobros/sqlro.py de la investigación:
- túnel `ssh -N -L 127.0.0.1:<puerto libre>` por el jumpbox con ~/.ssh/jumpbox_contactos y ExitOnForwardFailure;
- credencial ~/.hermes/secretos/FC_BD_CONTACTOS_RO (usuario developer, solo SELECT), que nunca se imprime;
- sesión READ ONLY comprobada con @@transaction_read_only = 1 y MAX_EXECUTION_TIME en cada SELECT;
- lista blanca de sentencias (SELECT, WITH, EXPLAIN, SHOW) y lista negra de columnas sensibles;
- EXPLAIN automático la primera vez que corre una consulta y cada vez que cambia su texto: si sale type=ALL sobre
  messages, contacts, broadcast_delivery_records o message_deliveries, la consulta NO corre (PlanInseguro) y esa
  fuente queda «Sin medición: plan inseguro».
"""

import decimal
import datetime as dt
import hashlib
import json
import os
import re
import socket
import subprocess
import time

JUMPBOX = "bastion.example.com"
KEY = os.path.expanduser("~/.ssh/jumpbox_contactos")
CRED = os.path.expanduser("~/.hermes/secretos/FC_BD_CONTACTOS_RO")
CLUSTER = {"users": "users-devices-payments", "contacts": "contacts-tags-messages", "groups": "groups",
           "flows": "flows"}   # 25-nov: flows (jerry_ro, FC_BD_DOMINIOS_RO) para bd-ro.py
# 23-nov: groups (comunidades) con el usuario jerry_ro (solo SELECT sobre la base de la app), por el mismo túnel.
CRED_DOMINIOS = os.path.expanduser("~/.hermes/secretos/FC_BD_DOMINIOS_RO")
TABLAS_GRANDES = {"messages", "contacts", "broadcast_delivery_records", "message_deliveries"}

# Nunca, en ninguna parte de la consulta (fuera de literales): secretos, llaves, teléfonos y texto de mensajes.
PROHIBIDAS = [r"\w*password\w*", r"\b\w*token\b", r"\bapi_key(_enc)?\b", r"\w*phone\w*", r"\w*telefono\w*",
              r"\w*secret\w*", r"\btext\b", r"\bbody\b", r"\bnumber\b", r"\bwhatsapp_id\b", r"\bcontact_name\w*"]
# Solo prohibidas en lo que se selecciona (se pueden usar para filtrar, como la regla de cuentas internas).
PROHIBIDAS_EN_SELECT = [r"\w*email\w*"]


class SoloLectura(Exception):
    pass


class PlanInseguro(Exception):
    pass


def _sin_literales(sql):
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.S)
    sql = re.sub(r"--[^\n]*", " ", sql)
    sql = re.sub(r"'(?:[^'\\]|\\.)*'", "''", sql)
    return sql


def _proyeccion(sql):
    """El texto entre el primer SELECT y su FROM del mismo nivel (lo que se devuelve)."""
    s = sql
    m = re.search(r"\bselect\b", s, re.I)
    if not m:
        return ""
    i, nivel = m.end(), 0
    while i < len(s):
        c = s[i]
        if c == "(":
            nivel += 1
        elif c == ")":
            nivel -= 1
        elif nivel == 0 and re.match(r"\bfrom\b", s[i:i + 5], re.I) and (i == 0 or not (s[i - 1].isalnum() or s[i - 1] == "_")):
            return s[m.end():i]
        i += 1
    return s[m.end():]


def validar(sql):
    """Levanta SoloLectura si la sentencia no es de lectura o nombra columnas sensibles."""
    limpio = _sin_literales(sql).strip()
    cab = limpio.lower().lstrip("( \n\t")
    if not cab.startswith(("select", "with", "explain", "show")):
        raise SoloLectura("solo lectura: " + cab[:40])
    if ";" in limpio.rstrip().rstrip(";"):
        raise SoloLectura("una sola sentencia por consulta")
    # WITH ... UPDATE/DELETE existe en MySQL: se rechaza cualquier verbo de escritura o bloqueo (la sesión además
    # es READ ONLY). updated_at, deleted_at o created_at no coinciden por el \b.
    if re.search(r"\b(insert|update|delete|alter|drop|create|truncate|grant|revoke|rename|call|load|handler|lock|unlock)\b"
                 r"|\breplace\s+into\b|\binto\s+(outfile|dumpfile|@)|\bfor\s+(update|share)\b|\block\s+in\s+share\b", cab):
        raise SoloLectura("sentencia de escritura o bloqueo")
    for p in PROHIBIDAS:
        if re.search(p, limpio, re.I):
            raise SoloLectura("columna sensible en la consulta: " + p)
    proy = _proyeccion(limpio)
    for p in PROHIBIDAS_EN_SELECT:
        if re.search(p, proy, re.I):
            raise SoloLectura("columna sensible en lo seleccionado: " + p)
    return True


def plan_inseguro(filas):
    """Las filas de un EXPLAIN con type=ALL sobre una tabla grande (o None si el plan es seguro)."""
    malas = [f for f in filas if str(f.get("type") or "").upper() == "ALL"
             and str(f.get("table") or "").strip("`").lower() in TABLAS_GRANDES]
    return malas or None


def _conv(v):
    if isinstance(v, decimal.Decimal):
        return float(v)
    if isinstance(v, (dt.datetime, dt.date)):
        return v.isoformat(sep=" ") if isinstance(v, dt.datetime) else v.isoformat()
    if isinstance(v, bytes):
        return v.decode(errors="replace")
    return v


def _libre():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class Base:
    """Una conexión de solo lectura a `users`, `contacts` o `groups` por su propio túnel. Usar con `with`."""

    def __init__(self, base, tope_ms=90000, cache_explain=None, log=None):
        import pymysql  # en hermes: ~/.local/share/venv-contactos/bin/python

        self.base, self.tope_ms, self.log = base, int(tope_ms), log or (lambda m: None)
        self.cache_explain = cache_explain
        self._explain = {}
        if cache_explain and os.path.exists(cache_explain):
            try:
                self._explain = json.load(open(cache_explain))
            except Exception:
                self._explain = {}
        cfg = json.load(open(CRED_DOMINIOS if base in ("groups", "flows") else CRED))[CLUSTER[base]]
        self.p = _libre()
        self.proc = subprocess.Popen(
            ["ssh", "-N", "-i", KEY, "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes",
             "-o", "StrictHostKeyChecking=accept-new", "-o", "ExitOnForwardFailure=yes", "-o", "ConnectTimeout=15",
             "-o", "ServerAliveInterval=15", "-L", f"127.0.0.1:{self.p}:{cfg['host']}:{int(cfg.get('port') or 3306)}", f"ec2-user@{JUMPBOX}"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        fin = time.time() + 30
        while True:
            try:
                socket.create_connection(("127.0.0.1", self.p), 2).close()
                break
            except OSError:
                if time.time() > fin or self.proc.poll() is not None:
                    self.proc.kill()
                    raise ConnectionError("túnel al cluster %s no abrió" % CLUSTER[base])
                time.sleep(0.5)
        self.con = pymysql.connect(host="127.0.0.1", port=self.p, user=cfg["user"], password=cfg["pass"],
                                   database=cfg["db"], connect_timeout=15, read_timeout=self.tope_ms // 1000 + 60,
                                   cursorclass=pymysql.cursors.DictCursor, charset="utf8mb4", autocommit=True)
        del cfg
        with self.con.cursor() as c:
            c.execute("SET SESSION TRANSACTION READ ONLY")
            c.execute("SET SESSION MAX_EXECUTION_TIME=%d" % self.tope_ms)
            c.execute("SET time_zone = '+00:00'")
            c.execute("SET SESSION group_concat_max_len = 4000000")
            c.execute("SELECT @@transaction_read_only ro")
            if int(c.fetchone()["ro"]) != 1:
                self.cerrar()
                raise SoloLectura("la sesión no quedó en solo lectura")

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.cerrar()

    def _crudo(self, sql, args=None):
        with self.con.cursor() as c:
            c.execute(sql, args)
            return [{k: _conv(v) for k, v in r.items()} for r in c.fetchall()]

    def explain(self, sql, args=None):
        h = hashlib.sha256(re.sub(r"\s+", " ", sql).strip().encode()).hexdigest()[:16]
        if h in self._explain:
            if self._explain[h].get("inseguro"):
                raise PlanInseguro(self._explain[h]["inseguro"])
            return
        if not sql.lstrip().lower().startswith(("select", "with")):
            return
        filas = self._crudo("EXPLAIN " + sql, args)
        malas = plan_inseguro(filas)
        resumen = [{k: f.get(k) for k in ("table", "type", "key", "rows")} for f in filas]
        self._explain[h] = {"plan": resumen, "inseguro": (
            "type=ALL sobre " + ", ".join(sorted({str(f["table"]) for f in malas}))) if malas else None,
            "at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
        if self.cache_explain:
            tmp = self.cache_explain + ".tmp"
            json.dump(self._explain, open(tmp, "w"), indent=1)
            os.replace(tmp, self.cache_explain)
        self.log("EXPLAIN %s %s: %s" % (self.base, h, resumen))
        if malas:
            raise PlanInseguro(self._explain[h]["inseguro"])

    def q(self, sql, args=None, explicar=True):
        validar(sql)
        if explicar:
            self.explain(sql, args)
        t0 = time.time()
        filas = self._crudo(sql, args)
        self.log("SQL %s %.2fs %d filas" % (self.base, time.time() - t0, len(filas)))
        return filas

    def cerrar(self):
        try:
            self.con.close()
        except Exception:
            pass
        try:
            self.proc.kill()
        except Exception:
            pass


def acu_contactos(minutos=10):
    """ACU promedio de los últimos `minutos` del cluster contacts-tags-messages (CloudWatch, IAM jerry de solo
    lectura), o None si no se pudo leer."""
    fin = dt.datetime.now(dt.timezone.utc)
    ini = fin - dt.timedelta(minutes=minutos)
    try:
        r = subprocess.run(
            [os.path.expanduser("~/.local/bin/aws"), "cloudwatch", "get-metric-statistics", "--namespace", "AWS/RDS",
             "--metric-name", "ServerlessDatabaseCapacity", "--dimensions",
             "Name=DBClusterIdentifier,Value=contacts-tags-messages", "--start-time", ini.isoformat(),
             "--end-time", fin.isoformat(), "--period", "60", "--statistics", "Average", "--output", "json"],
            capture_output=True, text=True, timeout=60)
        pts = json.loads(r.stdout or "{}").get("Datapoints") or []
        return round(sum(p["Average"] for p in pts) / len(pts), 1) if pts else None
    except Exception:
        return None
