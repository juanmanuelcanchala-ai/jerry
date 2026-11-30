"""Dominio «Nueva API» (API pública /api/v1, API keys de FunnelChat y webhooks).

Desde hermes se leen el api_call_log de accounts (DB users) y de conversations (DB contacts), las API keys
(personal_access_tokens kind=api_key, sin la columna del token), revoked_api_keys, la beta «API Keys», los webhooks y
message_api_keys. Lo que hermes no alcanza:
- api_call_log de communities (cluster groups): se toma de lo medido en la PC el 23-nov (datos/) para las semanas que
  cubre; después, «Sin medición» hasta que Juan decida la credencial.
- el mapa key_id → key: el del 23-nov (datos/keymap-23nov.json, generado dentro de la Lambda sin sacar el secreto). Una
  key que no está en el mapa se cuenta como externa y se avisa (keys_sin_mapa).
"""

import collections
import json


def _pct(hist, q):
    tot = sum(hist.values())
    if not tot:
        return None
    acc = 0
    for b in sorted(hist):
        acc += hist[b]
        if acc >= q * tot:
            return b + 5
    return max(hist) + 5


def _codigos(ext, cta):
    k = collections.Counter()
    for r in ext:
        if r["cuenta"] == cta and 400 <= int(r["status_code"]) < 500:
            k["%s %s %s" % (r["status_code"], r["method"], r["route"].replace("api/v1/", ""))] += r["n"]
    return dict(k.most_common(3))


def medir(ctx, sem):
    cfg = ctx.cfg["api"]
    il = ctx.il()
    internas = set(ctx.internas()["ids"])
    A, B = sem["A"], sem["B"]
    M, D = {}, {}
    u = ctx.base("users")
    c = ctx.base("contacts")
    keymap = json.load(open(ctx.dato(cfg["keymap"])))
    toks = u.q("""SELECT id, tokenable_id cuenta, created_at, last_used_at FROM personal_access_tokens
                  WHERE kind = 'api_key' AND tokenable_type LIKE %s""", ("%User",))
    revs = u.q("SELECT id, user_id cuenta, created_at, revoked_at FROM revoked_api_keys")
    tok_cuenta = {int(t["id"]): int(t["cuenta"]) for t in toks}
    tok_cuenta.update({int(r["id"]): int(r["cuenta"]) for r in revs if r["cuenta"]})
    owners = {}
    ids_cuentas = sorted(set(tok_cuenta.values()))
    if ids_cuentas:
        for r in u.q("SELECT id, owner_id, name FROM users WHERE id IN (%s)" % ",".join(map(str, ids_cuentas))):
            owners[int(r["id"])] = (int(r["owner_id"]) if r["owner_id"] else int(r["id"]), (r["name"] or "")[:40])

    def cuenta_de_key(k):
        tid = keymap.get(k)
        if tid is None:
            return None, "sin_mapa"
        cta = tok_cuenta.get(int(tid))
        if cta is None:
            return None, "sin_mapa"
        tit = owners.get(cta, (cta, ""))[0]
        return tit, ("interna" if cta in internas or tit in internas else "externa")

    filas = []
    sql = """SELECT key_id, method, route, status_code, DATE(occurred_at - INTERVAL 5 HOUR) dia, COUNT(*) n,
               SUM(duration_ms) ms FROM api_call_log WHERE occurred_at >= %s AND occurred_at < %s
             GROUP BY key_id, method, route, status_code, dia"""
    for dom, base in (("accounts", u), ("conversations", c)):
        for r in base.q(sql, (A, B)):
            r["dom"] = dom
            filas.append(r)
    com = [r for r in json.load(open(ctx.dato(cfg["communities_pc"]))) if r["semana"] == str(sem["lunes"])]
    com_medido = "2026-10-12" <= str(sem["lunes"]) <= "2026-11-16"  # semanas que cubre lo medido en la PC el 23-nov
    for r in com:
        filas.append({"key_id": r["key_id"], "method": r["method"], "route": r["route"], "status_code": r["status_code"],
                      "dia": None, "n": r["n"], "ms": float(r["ms"]), "dom": "communities"})
    ext, internas_n, sin_mapa_keys = [], 0, set()
    for r in filas:
        cta, tipo = cuenta_de_key(r["key_id"])
        if tipo == "interna":
            internas_n += r["n"]
            continue
        if tipo == "sin_mapa":
            sin_mapa_keys.add(r["key_id"])
        r["cuenta"] = cta if cta is not None else "?" + r["key_id"][-6:]
        ext.append(r)
    n = sum(r["n"] for r in ext)
    por_dom = collections.Counter()
    for r in ext:
        por_dom[r["dom"]] += r["n"]
    M["api.llamadas"] = n
    M["api.llamadas_accounts"] = por_dom["accounts"]
    M["api.llamadas_conversations"] = por_dom["conversations"]
    if com_medido:
        M["api.llamadas_communities"] = por_dom["communities"]
    M["api.llamadas_sin_communities"] = por_dom["accounts"] + por_dom["conversations"]
    M["api.llamadas_internas"] = internas_n
    M["api.keys_sin_mapa"] = len(sin_mapa_keys)
    por_cta = collections.Counter()
    for r in ext:
        por_cta[r["cuenta"]] += r["n"]
    M["api.cuentas"] = len(por_cta)
    M["api.keys_con_llamadas"] = len({r["key_id"] for r in ext})
    e4 = sum(r["n"] for r in ext if 400 <= int(r["status_code"]) < 500)
    e5 = sum(r["n"] for r in ext if int(r["status_code"]) >= 500)
    M["api.err_4xx"] = e4
    M["api.err_5xx"] = e5
    M["api.err_429"] = sum(r["n"] for r in ext if int(r["status_code"]) == 429)
    M["api.tasa_error_pct"] = round(100.0 * (e4 + e5) / n, 2) if n else 0.0
    envio = {tuple(x) for x in cfg["rutas_envio"]}
    M["api.envios_ok"] = sum(r["n"] for r in ext if (r["method"], r["route"]) in envio and int(r["status_code"]) < 300)
    M["api.envios_rechazados"] = sum(r["n"] for r in ext if (r["method"], r["route"]) in envio and int(r["status_code"]) >= 400)
    ep = collections.Counter()
    for r in ext:
        ep[(r["method"], r["route"].replace("api/v1/", ""))] += r["n"]
    M["api.endpoints"] = len(ep)
    D["top_endpoints"] = [[m_ + " " + r_, v] for (m_, r_), v in ep.most_common(8)]
    M["api.pct_get"] = round(100.0 * sum(r["n"] for r in ext if r["method"] == "GET") / n, 1) if n else 0.0
    if por_cta:
        top_id, top_n = por_cta.most_common(1)[0]
        M["api.llamadas_sin_top"] = n - top_n
        D["top_cuenta"] = {"id": top_id, "nombre": owners.get(top_id, (top_id, ""))[1] if isinstance(top_id, int) else "",
                           "valor": top_n, "parte_pct": round(100.0 * top_n / n, 1)}
    # rechazos 4xx por cuenta y por día (para la caja de acción)
    rech = collections.Counter()
    for r in ext:
        if 400 <= int(r["status_code"]) < 500:
            rech[r["cuenta"]] += r["n"]
    if rech:
        cta, v = rech.most_common(1)[0]
        dias = collections.Counter()
        for r in ext:
            if r["cuenta"] == cta and 400 <= int(r["status_code"]) < 500 and r["dia"]:
                dias[str(r["dia"])] += r["n"]
        D["rechazos_top"] = {"id": cta, "nombre": owners.get(cta, (cta, ""))[1] if isinstance(cta, int) else "",
                             "valor": v, "por_dia": dict(sorted(dias.items())),
                             "codigos": _codigos(ext, cta)}
    top = []
    for i, v in por_cta.most_common(30):
        if isinstance(i, int):
            top.append({"id": i, "nombre": owners.get(i, (i, ""))[1], "valor": v})
    # latencia: histograma de 5 ms de las keys externas (accounts y conversations; communities de la PC si la hay)
    keys_ext = sorted({r["key_id"] for r in ext})
    hist, p95_dom = collections.Counter(), {}
    if keys_ext:
        ph = ",".join(["%s"] * len(keys_ext))
        for dom, base in (("accounts", u), ("conversations", c)):
            h = collections.Counter()
            for r in base.q("SELECT FLOOR(duration_ms / 5) * 5 b, COUNT(*) n FROM api_call_log WHERE key_id IN (" + ph +
                            ") AND occurred_at >= %s AND occurred_at < %s GROUP BY b", tuple(keys_ext) + (A, B)):
                h[int(r["b"] or 0)] += int(r["n"])
            hist.update(h)
            p95_dom[dom] = _pct(h, 0.95)
    if str(sem["lunes"]) in ("2026-11-09", "2026-11-16"):
        tag = "act" if str(sem["lunes"]) == "2026-11-16" else "ant"
        h = collections.Counter()
        for r in json.load(open(ctx.dato(cfg["communities_latencia_pc"]))):
            if r["semana"] == tag:
                h[int(r["b"])] += int(r["n"])
        hist.update(h)
        p95_dom["communities"] = _pct(h, 0.95)
    for q, k in ((0.5, "p50"), (0.95, "p95"), (0.99, "p99")):
        v = _pct(hist, q)
        if v is not None:
            M["api." + k + "_ms"] = v
    D["p95_por_backend"] = p95_dom
    D["latencia_con_communities"] = "communities" in p95_dom
    # ---------------------------------------------------------------- keys, beta, webhooks, mensajes por API
    ext_toks = [t for t in toks if int(t["cuenta"]) not in internas and owners.get(int(t["cuenta"]), (0,))[0] not in internas]
    M["api.keys_creadas"] = sum(1 for t in ext_toks if A <= str(t["created_at"]) < B)
    viv = [t for t in ext_toks if str(t["created_at"]) < B]
    M["api.keys_vivas"] = len(viv)
    M["api.keys_vivas_cuentas"] = len({int(t["cuenta"]) for t in viv})
    M["api.keys_revocadas"] = sum(1 for r in revs if r["cuenta"] and int(r["cuenta"]) not in internas
                                  and r["revoked_at"] and A <= str(r["revoked_at"]) < B)
    beta = u.q("""SELECT COUNT(*) n, SUM(migrated_at >= %s) nuevas FROM user_feature_versions
                  WHERE feature = 'api_keys' AND version <> 'stable' AND rolled_back_at IS NULL AND migrated_at < %s
                    AND user_id NOT IN (""" + il + ")", (A, B))[0]
    M["api.beta_cuentas"] = int(beta["n"] or 0)
    M["api.beta_nuevas"] = int(beta["nuevas"] or 0)
    wh = u.q("""SELECT s.owner_id cuenta, COUNT(*) intentos, SUM(d.response_status BETWEEN 200 AND 299) ok
                FROM webhook_subscriptions s
                JOIN webhook_subscription_deliveries d ON d.webhook_subscription_id = s.id
                     AND d.attempted_at >= %s AND d.attempted_at < %s
                WHERE s.owner_id NOT IN (""" + il + ") GROUP BY s.owner_id", (A, B))
    ent = sum(int(r["intentos"]) for r in wh)
    M["api.webhooks_entregas"] = ent
    M["api.webhooks_ok_pct"] = round(100.0 * sum(int(r["ok"] or 0) for r in wh) / ent, 2) if ent else 0.0
    M["api.webhooks_cuentas"] = len(wh)
    whtop = sorted(wh, key=lambda r: -int(r["intentos"]))[:30]
    nm = {}
    if whtop:
        nm = {int(r["id"]): (r["name"] or "")[:40] for r in u.q(
            "SELECT id, name FROM users WHERE id IN (%s)" % ",".join(str(int(r["cuenta"])) for r in whtop))}
    top_wh = [{"id": int(r["cuenta"]), "nombre": nm.get(int(r["cuenta"]), ""), "valor": int(r["intentos"])} for r in whtop]
    if sem.get("foto_viva"):
        subs = u.q("""SELECT status estado, COUNT(*) n, SUM(created_by_api_key_id IS NOT NULL) por_api
                      FROM webhook_subscriptions WHERE owner_id NOT IN (""" + il + ") GROUP BY status")
        M["api.webhooks_subs"] = int(sum(r["n"] for r in subs))
        M["api.webhooks_subs_activas"] = int(sum(r["n"] for r in subs if str(r["estado"]).lower() in ("active", "activa", "1")))
        M["api.webhooks_subs_por_api"] = int(sum(r["por_api"] or 0 for r in subs))
        D["webhooks_subs"] = subs
    mk = c.q("""SELECT COUNT(*) mensajes, COUNT(DISTINCT m.user_id) cuentas, COUNT(DISTINCT mk.api_key_id) llaves,
                  SUM(m.status IN (3, 9)) con_error
                FROM message_api_keys mk JOIN messages m ON m.id = mk.message_id
                WHERE m.created_at >= %s AND m.created_at < %s AND m.user_id NOT IN (""" + il + ")", (A, B))[0]
    M["api.msgs_api"] = int(mk["mensajes"] or 0)
    M["api.msgs_api_cuentas"] = int(mk["cuentas"] or 0)
    M["api.msgs_api_llaves"] = int(mk["llaves"] or 0)
    M["api.msgs_api_error"] = int(mk["con_error"] or 0)
    D["communities_fuente"] = "PC 23-nov (Lambda de accounts)" if com_medido else None
    return {"metricas": M, "detalle": {"api": D}, "top_cuentas": {"api.llamadas": top, "api.webhooks": top_wh}}
