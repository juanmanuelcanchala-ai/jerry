"""Una sola lista de cuentas internas para todos los dominios (riesgo 6 del diseño).

Regla: internal_user=1, correo @funnelchat.(com|app), plan «Funnelchat Soporte» o ids fijos (equipo), más sus
subcuentas (owner_id). El correo solo se usa para filtrar dentro de MySQL: nunca se selecciona ni se guarda.
En la foto queda la cantidad y el sha256 de los ids, no los ids.
"""

import hashlib


def cargar(base_users, cfg):
    c = cfg["internas"]
    fijos = ",".join(str(int(x)) for x in c["ids_fijos"])
    directas = base_users.q(
        "SELECT id, owner_id FROM users WHERE id IN (%s) OR email REGEXP %%s OR plan_name = %%s OR internal_user = 1" % fijos,
        (c["regex_correo"], c["plan"]))
    ids = {int(r["id"]) for r in directas}
    subs = base_users.q("SELECT id, owner_id FROM users WHERE owner_id IN (%s)" % ",".join(str(i) for i in sorted(ids)))
    todas = {int(r["id"]): r.get("owner_id") for r in directas + subs}
    lista = sorted(todas)
    cuentas = {int(o) if o else i for i, o in todas.items()}
    return {
        "ids": lista,
        "cuentas": len(lista),
        "titulares": len(cuentas),
        "sha256": hashlib.sha256(",".join(map(str, lista)).encode()).hexdigest(),
    }


def sql_lista(internas):
    """Los ids para un NOT IN (...) de SQL (siempre con al menos un elemento)."""
    return ",".join(str(int(i)) for i in internas["ids"]) or "0"
