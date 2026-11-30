#!/usr/bin/env python3
"""¿Existe o existió un contacto (teléfono) en una cuenta de Funnelchat? Solo lectura.

Uso:
    consultar_contacto.py <correo o id de la cuenta> <teléfono>

Abre un túnel por el jumpbox (llave restringida a túneles RDS) y consulta con el usuario
`developer` (solo SELECT) las bases users y contacts. Las consultas son fijas: el teléfono
se busca por sus últimos 10 dígitos, siempre dentro de la cuenta (dueño y subcuentas).
Imprime un JSON con lo que encontró y una conclusión en texto.
"""
import ast
import json
import os
import re
import socket
import subprocess
import sys
import time

import pymysql

JUMPBOX = os.environ.get("FC_JUMPBOX", "bastion.example.com")
# Jerry 1 (contenedor de Hermes) usa los valores por defecto; Jerry 2.0 (servidor hermes) pasa FC_JUMPBOX_KEY y
# FC_CONTACTOS_CRED (JSON {cluster: {host, db, user, pass}} con solo users-devices-payments y contacts-tags-messages).
KEY = os.environ.get("FC_JUMPBOX_KEY", "/home/hermes/.hermes/workspace/.secrets/funnelchat_bastion.pem")
INVENTARIO = "/home/hermes/.hermes/profiles/discord-intake/workspace/inventario_bd.py"
CRED_JSON = os.environ.get("FC_CONTACTOS_CRED", "")
CLUSTERS = ("users-devices-payments", "contacts-tags-messages")
# Desde el 29-jul-2026 cada contacto borrado deja una «lápida» (solo el id, sin teléfono).
LAPIDAS_DESDE = "2026-07-29"
TOPE_MS = 20000  # MAX_EXECUTION_TIME por consulta


def credenciales():
    """FC_CONTACTOS_CRED si está; si no, el dict CLUSTERS de inventario_bd.py sin importarlo (ese archivo importa
    sshtunnel)."""
    if CRED_JSON:
        with open(CRED_JSON, encoding="utf-8") as f:
            return json.load(f)
    with open(INVENTARIO, encoding="utf-8") as f:
        arbol = ast.parse(f.read())
    for nodo in arbol.body:
        if isinstance(nodo, ast.Assign) and any(getattr(t, "id", "") == "CLUSTERS" for t in nodo.targets):
            return ast.literal_eval(nodo.value)
    raise RuntimeError("no encontré CLUSTERS en inventario_bd.py")


def puerto_libre():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def abrir_tunel(cfg):
    puertos = {c: puerto_libre() for c in CLUSTERS}
    args = ["ssh", "-N", "-i", KEY, "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes",
            "-o", "StrictHostKeyChecking=accept-new", "-o", "ExitOnForwardFailure=yes",
            "-o", "ConnectTimeout=15", "-o", "ServerAliveInterval=15"]
    for c, p in puertos.items():
        args += ["-L", f"127.0.0.1:{p}:{cfg[c]['host']}:3306"]
    args.append(f"ec2-user@{JUMPBOX}")
    proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    fin = time.time() + 25
    while time.time() < fin:
        if proc.poll() is not None:
            raise RuntimeError("el túnel no abrió: " + proc.stderr.read().decode(errors="replace")[-300:])
        try:
            for p in puertos.values():
                socket.create_connection(("127.0.0.1", p), 2).close()
            return proc, puertos
        except OSError:
            time.sleep(0.5)
    proc.kill()
    raise RuntimeError("el túnel no respondió a tiempo")


def conectar(cfg, cluster, puerto):
    c = cfg[cluster]
    return pymysql.connect(host="127.0.0.1", port=puerto, user=c["user"], password=c["pass"],
                           database=c["db"], connect_timeout=15, read_timeout=60,
                           cursorclass=pymysql.cursors.DictCursor, autocommit=True)


def q(con, sql, params=()):
    sql = sql.replace("SELECT", f"SELECT /*+ MAX_EXECUTION_TIME({TOPE_MS}) */", 1)
    with con.cursor() as cur:
        cur.execute(sql, params)
        return list(cur.fetchall())  # pymysql devuelve () cuando no hay filas


def fmt(v):
    if not hasattr(v, "isoformat"):
        return v
    try:
        return v.isoformat(sep=" ")
    except TypeError:  # date (sin hora)
        return v.isoformat()


def limpiar(filas):
    return [{k: fmt(v) for k, v in f.items()} for f in filas]


def main():
    if len(sys.argv) != 3:
        print(__doc__)
        sys.exit(2)
    cuenta, tel = sys.argv[1].strip(), re.sub(r"\D", "", sys.argv[2])
    if len(tel) < 7:
        print(json.dumps({"ok": False, "error": "el teléfono debe tener al menos 7 dígitos"}, ensure_ascii=False))
        sys.exit(2)
    sufijo = "%" + tel[-10:]

    cfg = credenciales()
    proc, puertos = abrir_tunel(cfg)
    try:
        users = conectar(cfg, "users-devices-payments", puertos["users-devices-payments"])
        contacts = conectar(cfg, "contacts-tags-messages", puertos["contacts-tags-messages"])

        campo = "id" if cuenta.isdigit() else "email"
        u = q(users, f"SELECT id, email, name, owner_id, created_at FROM users WHERE {campo} = %s", (cuenta,))
        if not u:
            print(json.dumps({"ok": False, "error": f"no existe una cuenta con {campo} {cuenta}"}, ensure_ascii=False))
            return
        u = u[0]
        dueno = u["owner_id"] or u["id"]
        ids = [dueno] + [r["id"] for r in q(users, "SELECT id FROM users WHERE owner_id = %s", (dueno,))]
        marcas = ",".join(["%s"] * len(ids))

        hoy = q(contacts, f"SELECT id, user_id, name, phone, created_at, last_message_time FROM contacts "
                          f"WHERE user_id IN ({marcas}) AND phone LIKE %s", (*ids, sufijo))
        mac = q(contacts, f"SELECT period_start, first_interaction_at, channel, contact_id FROM monthly_active_contacts "
                          f"WHERE user_id IN ({marcas}) AND contact_phone LIKE %s ORDER BY first_interaction_at", (*ids, sufijo))
        difusiones = q(contacts, f"SELECT broadcast_id, contact_id, contact_name, status, sent_at, created_at "
                                 f"FROM broadcast_delivery_records WHERE user_id IN ({marcas}) AND contact_phone LIKE %s "
                                 f"ORDER BY id", (*ids, sufijo))
        ia = q(users, f"SELECT contact_id, contact_name_snapshot, created_at FROM ai_quota_ledger_entries "
                      f"WHERE user_id IN ({marcas}) AND contact_phone_snapshot LIKE %s ORDER BY id", (*ids, sufijo))
        borrados = q(contacts, f"SELECT COUNT(*) n, MIN(deleted_at) desde, MAX(deleted_at) hasta FROM deletion_tombstones "
                               f"WHERE user_id IN ({marcas}) AND entity_type = 'contacts'", tuple(ids))[0]
        mas_viejo = q(contacts, "SELECT MIN(created_at) m FROM contacts WHERE user_id = %s", (dueno,))[0]["m"]
        mac_desde = q(contacts, f"SELECT MIN(period_start) m FROM monthly_active_contacts WHERE user_id IN ({marcas})",
                      tuple(ids))[0]["m"]

        ids_hoy = {r["id"] for r in hoy}
        ids_historicos = sorted({r["contact_id"] for r in mac + difusiones + ia if r.get("contact_id")} - ids_hoy)
        borrado_confirmado = []
        if ids_historicos:
            m2 = ",".join(["%s"] * len(ids_historicos))
            borrado_confirmado = q(contacts, f"SELECT entity_id contact_id, deleted_at FROM deletion_tombstones "
                                             f"WHERE user_id IN ({marcas}) AND entity_type = 'contacts' AND entity_id IN ({m2}) "
                                             f"ORDER BY deleted_at DESC",
                                   (*ids, *ids_historicos))  # el primero es el borrado más reciente

        rastros = bool(mac or difusiones or ia)
        if hoy:
            conclusion = (f"El contacto EXISTE hoy en la cuenta (creado el "
                          f"{fmt(min(r['created_at'] for r in hoy))[:10]}).")
            if borrado_confirmado:
                conclusion += (f" Antes hubo otra ficha con ese número que se borró el "
                               f"{fmt(borrado_confirmado[0]['deleted_at'])[:16]} UTC.")
        elif rastros:
            fechas = [fmt(r.get("first_interaction_at") or r.get("sent_at") or r.get("created_at")) for r in mac + difusiones + ia]
            fechas = sorted(f for f in fechas if f)
            conclusion = (f"El contacto EXISTIÓ en la cuenta y ya no está: hay registros con ese número entre "
                          f"{fechas[0][:10]} y {fechas[-1][:10]}.")
            if borrado_confirmado:
                conclusion += f" Se borró el {fmt(borrado_confirmado[0]['deleted_at'])[:16]} UTC."
            else:
                conclusion += (f" No hay registro de cuándo se borró (o se borró antes del {LAPIDAS_DESDE}, "
                               f"o se reemplazó al cambiarle el número).")
        else:
            conclusion = (
                "No hay ningún rastro de ese número en la cuenta: no existe hoy, no tuvo conversaciones "
                f"registradas (contactos activos del mes, que la cuenta tiene desde {fmt(mac_desde) or 'nunca'}) "
                "ni recibió difusiones ni respuestas de IA. "
                "Ojo: un contacto que se importó o creó y se borró sin haber conversado no deja el teléfono "
                "guardado, así que eso no se puede descartar del todo.")
            if borrados["n"]:
                conclusion += (f" En la cuenta se borraron {borrados['n']} contactos entre "
                               f"{fmt(borrados['desde'])[:10]} y {fmt(borrados['hasta'])[:10]}.")

        print(json.dumps({
            "ok": True,
            "cuenta": {"id": u["id"], "email": u["email"], "nombre": u["name"], "dueno_id": dueno,
                       "subcuentas": ids[1:], "creada": fmt(u["created_at"])},
            "telefono_buscado": tel, "busqueda": "últimos 10 dígitos",
            "existe_hoy": limpiar(hoy),
            "contactos_activos_del_mes": limpiar(mac),
            "difusiones": {"total": len(difusiones), "primeras": limpiar(difusiones[:10])},
            "respuestas_de_ia": {"total": len(ia), "primeras": limpiar(ia[:5])},
            "borrado_confirmado": limpiar(borrado_confirmado),
            "contactos_borrados_en_la_cuenta": {k: fmt(v) for k, v in borrados.items()},
            "contacto_mas_viejo_que_sigue": fmt(mas_viejo),
            "contactos_activos_registrados_desde": fmt(mac_desde),
            "conclusion": conclusion,
            "alcance": ("contactos activos del mes desde dic-2025; lápidas de borrado desde "
                        f"{LAPIDAS_DESDE} (solo id, sin teléfono)"),
        }, ensure_ascii=False, indent=1, default=str))
    finally:
        proc.terminate()


if __name__ == "__main__":
    main()
