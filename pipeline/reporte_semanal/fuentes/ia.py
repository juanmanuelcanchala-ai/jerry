"""Dominio «Cobros por IA y llaves» (es metricas_ia.py de la investigación, para UNA semana).

DB users: ai_quota_ledger_entries (frontera por PK), ai_quota_purchase_attempts, ai_quotas (foto).
DB contacts: llm_usage_logs (FORCE INDEX ix_llm_usage_logs_created_at), ai_usage_events, chat_ai_usage_events,
ai_llm_provider_keys y ai_assistants (fotos). Costo a precio LiteLLM: antes del corte (#565) Gemini se recalcula con
tokens × precio de lista × factor medido en la semana posterior al corte (queda guardado en el estado).
"""

import datetime as dt
import json
import os

PROVEEDOR = [("gemini", "google"), ("google", "google"), ("vertex", "google"), ("openai", "openai"),
             ("elevenlabs", "elevenlabs"), ("fireworks", "fireworks"), ("anthropic", "anthropic")]


def proveedor(p):
    p = str(p or "").lower()
    for k, v in PROVEEDOR:
        if k in p:
            return v
    return "otros"


def _factor_gemini(ctx, il):
    """costo LiteLLM registrado / precio de lista, por modelo Gemini, en [corte, corte + 7 días). Se guarda."""
    cfg = ctx.cfg["ia"]
    p = os.path.join(ctx.estado, "factor-gemini.json")
    if os.path.exists(p):
        return json.load(open(p))
    corte = dt.datetime.fromisoformat(cfg["corte_litellm"])
    fin = corte + dt.timedelta(days=7)
    filas = ctx.base("contacts").q(
        """SELECT model, SUM(cost_usd) usd, SUM(tokens_input - COALESCE(cache_read_tokens, 0)) t_in,
             SUM(COALESCE(cache_read_tokens, 0)) t_cache, SUM(COALESCE(tokens_output, 0)) t_out,
             SUM(COALESCE(reasoning_tokens, 0)) t_razon
           FROM llm_usage_logs FORCE INDEX (ix_llm_usage_logs_created_at)
           WHERE created_at >= %s AND created_at < %s AND status = 'success'
             AND (user_id IS NULL OR user_id NOT IN (""" + il + """)) GROUP BY model""",
        (cfg["corte_litellm"], fin.strftime("%Y-%m-%d %H:%M:%S")))
    fac = {}
    for m, (pi, pc, po) in cfg["lista_litellm"].items():
        f = next((x for x in filas if x["model"] == m), None)
        lis = (f["t_in"] * pi + f["t_cache"] * pc + (f["t_out"] + f["t_razon"]) * po) if f else 0
        fac[m] = round((f["usd"] or 0) / lis, 4) if lis else 1.0
    tmp = p + ".tmp"
    json.dump(fac, open(tmp, "w"), indent=1)
    os.replace(tmp, p)
    return fac


def medir(ctx, sem):
    cfg = ctx.cfg["ia"]
    il = ctx.il()
    A, B = sem["A"], sem["B"]
    M, D, F = {}, {}, {}
    u = ctx.base("users")
    # ---------------------------------------------------------------- libro de créditos (frontera por PK)
    fr = u.q("SELECT id FROM ai_quota_ledger_entries WHERE created_at < %s ORDER BY id DESC LIMIT 1", (A,))
    fid = fr[0]["id"] if fr else 0
    cred = u.q("""
      SELECT type tipo,
        CASE WHEN external_reference LIKE 'nova_turn:%%' THEN 'nova'
             WHEN external_reference LIKE 'flow_q_val:%%' THEN 'flujos'
             WHEN external_reference LIKE 'social_caption:%%' THEN 'redes'
             WHEN JSON_UNQUOTE(JSON_EXTRACT(detail,'$.message_type')) IN ('response','follow_up','insistence','transfer','unknown') THEN 'agentes'
             WHEN type IN ('debit','debit_rejected','debit_exempt') THEN 'otro' ELSE '-' END origen,
        COUNT(*) filas, SUM(quantity)/100 creditos, COUNT(DISTINCT user_id) cuentas, SUM(quantity = -200) dobles
      FROM ai_quota_ledger_entries
      WHERE id > %s AND created_at >= %s AND created_at < %s AND user_id NOT IN (""" + il + """)
      GROUP BY 1, 2""", (fid, A, B))
    D["creditos"] = cred
    deb = {r["origen"]: -(r["creditos"] or 0) for r in cred if r["tipo"] == "debit"}
    M["ia.creditos_consumidos"] = round(sum(deb.values()))
    for k in ("nova", "agentes", "flujos", "redes", "otro"):
        M["ia.creditos_" + k] = round(deb.get(k, 0))
    por_tipo = {}
    for r in cred:
        por_tipo[r["tipo"]] = por_tipo.get(r["tipo"], 0) + (r["creditos"] or 0)
    M["ia.creditos_plan"] = round(por_tipo.get("plan_grant", 0))
    M["ia.creditos_vencidos"] = round(-por_tipo.get("plan_expire", 0))
    M["ia.creditos_comprados"] = round(por_tipo.get("purchase", 0))
    M["ia.creditos_soporte"] = round(por_tipo.get("admin_credit", 0))
    M["ia.debitos_dobles"] = int(sum((r["dobles"] or 0) for r in cred if r["tipo"] == "debit" and r["origen"] == "agentes"))
    cc = u.q("""
      SELECT COUNT(DISTINCT CASE WHEN type = 'debit' THEN user_id END) debitadas,
             COUNT(DISTINCT CASE WHEN type = 'debit_rejected' THEN user_id END) rechazadas
      FROM ai_quota_ledger_entries
      WHERE id > %s AND created_at >= %s AND created_at < %s AND user_id NOT IN (""" + il + """)
        AND type IN ('debit', 'debit_rejected')""", (fid, A, B))[0]
    M["ia.cuentas_consumen"] = int(cc["debitadas"] or 0)
    M["ia.cuentas_debito_rechazado"] = int(cc["rechazadas"] or 0)
    # ---------------------------------------------------------------- paquetes de créditos (ingreso por IA)
    paq = u.q("""
      SELECT status estado, package_key paquete, COUNT(*) intentos, SUM(quantity) creditos,
        SUM(COALESCE(collected_amount_cents, amount_cents))/100 usd, COUNT(DISTINCT user_id) cuentas
      FROM ai_quota_purchase_attempts
      WHERE COALESCE(paid_at, created_at) >= %s AND COALESCE(paid_at, created_at) < %s AND user_id NOT IN (""" + il + """)
      GROUP BY 1, 2""", (A, B))
    D["paquetes"] = paq
    ok = [r for r in paq if r["estado"] == "succeeded"]
    M["ia.paquetes_usd"] = round(sum(r["usd"] or 0 for r in ok), 2)
    M["ia.paquetes_compras"] = int(sum(r["intentos"] for r in ok))
    M["ia.paquetes_creditos"] = int(sum(r["creditos"] or 0 for r in ok))
    M["ia.paquetes_fallidos"] = int(sum(r["intentos"] for r in paq if r["estado"] == "failed"))
    M["ia.paquetes_fallidos_usd"] = round(sum(r["usd"] or 0 for r in paq if r["estado"] == "failed"), 2)
    cu = u.q("""SELECT COUNT(DISTINCT user_id) n FROM ai_quota_purchase_attempts
      WHERE status = 'succeeded' AND COALESCE(paid_at, created_at) >= %s AND COALESCE(paid_at, created_at) < %s
        AND user_id NOT IN (""" + il + ")", (A, B))
    M["ia.paquetes_cuentas"] = int(cu[0]["n"] or 0)
    D["paquetes_por_tipo"] = {r["paquete"]: int(r["intentos"]) for r in ok}
    if sem.get("foto_viva"):
        s = u.q("""SELECT COUNT(*) billeteras, SUM(remaining > 0) con_saldo, ROUND(SUM(GREATEST(remaining, 0))/100) saldo,
                     SUM(auto_refill_enabled) autorrecarga, SUM(frozen_at IS NOT NULL) congeladas
                   FROM ai_quotas WHERE user_id NOT IN (""" + il + ")")[0]
        F["billeteras"] = s
        M["ia.billeteras"] = int(s["billeteras"] or 0)
        M["ia.billeteras_con_saldo"] = int(s["con_saldo"] or 0)
        M["ia.saldo_creditos"] = int(s["saldo"] or 0)
        M["ia.autorrecarga"] = int(s["autorrecarga"] or 0)
    # ---------------------------------------------------------------- costo de proveedores (llm_usage_logs)
    c = ctx.base("contacts")
    llm = c.q("""
      SELECT model, provider, operation_type op,
        CASE WHEN key_source = 'byok' THEN 'byok' WHEN key_source = 'platform' THEN 'plataforma' ELSE 'sin_marca' END llave,
        created_at >= %s litellm, user_id IS NULL sin_usuario, COUNT(*) llamadas, SUM(cost_usd) usd,
        SUM(tokens_input - COALESCE(cache_read_tokens, 0)) t_in, SUM(COALESCE(cache_read_tokens, 0)) t_cache,
        SUM(COALESCE(tokens_output, 0)) t_out, SUM(COALESCE(reasoning_tokens, 0)) t_razon
      FROM llm_usage_logs FORCE INDEX (ix_llm_usage_logs_created_at)
      WHERE created_at >= %s AND created_at < %s AND status = 'success'
        AND (user_id IS NULL OR user_id NOT IN (""" + il + """))
      GROUP BY 1, 2, 3, 4, 5, 6""", (cfg["corte_litellm"], A, B))
    necesita_factor = any(not f["litellm"] and f["model"] in cfg["lista_litellm"] for f in llm)
    fac = _factor_gemini(ctx, il) if necesita_factor else {}
    plat, byok, reg = 0.0, 0.0, 0.0
    prov, modelo = {}, {}
    sin_marca = sin_usuario = 0.0
    for f in llm:
        v = f["usd"] or 0
        if not f["litellm"] and f["model"] in cfg["lista_litellm"]:
            pi, pc, po = cfg["lista_litellm"][f["model"]]
            v = (f["t_in"] * pi + f["t_cache"] * pc + (f["t_out"] + f["t_razon"]) * po) * fac.get(f["model"], 1.0)
        if f["llave"] == "byok":
            byok += v
            continue
        plat += v
        reg += f["usd"] or 0
        p = proveedor(f["provider"])
        prov[p] = prov.get(p, 0) + v
        modelo[f["model"]] = modelo.get(f["model"], 0) + v
        if f["llave"] == "sin_marca":
            sin_marca += v
        if f["sin_usuario"]:
            sin_usuario += v
    M["ia.costo_plataforma_usd"] = round(plat, 2)
    M["ia.costo_registrado_usd"] = round(reg, 2)
    M["ia.costo_byok_usd"] = round(byok, 2)
    M["ia.costo_sin_marca_usd"] = round(sin_marca, 2)
    M["ia.costo_sin_usuario_usd"] = round(sin_usuario, 2)
    for p in ("google", "openai", "elevenlabs", "fireworks", "anthropic", "otros"):
        M["ia.costo_" + p + "_usd"] = round(prov.get(p, 0), 2)
    D["costo_por_modelo"] = sorted(([m, round(v, 2)] for m, v in modelo.items()), key=lambda x: -x[1])[:8]
    D["factor_gemini"] = fac
    # ---------------------------------------------------------------- uso (ai_usage_events)
    uso = c.q("""
      SELECT feature_key funcion, CASE WHEN key_source = 'byok' THEN 'byok' ELSE 'plataforma' END llave,
        COALESCE(served_by, 'sin_dato') servida, SUM(quantity) cantidad
      FROM ai_usage_events
      WHERE environment = 'production' AND occurred_at >= %s AND occurred_at < %s AND owner_user_id NOT IN (""" + il + """)
      GROUP BY 1, 2, 3""", (A, B))
    resp = [r for r in uso if r["funcion"] in ("ai_text_response", "ai_voice_response")]
    rp = sum(r["cantidad"] for r in resp if r["llave"] == "plataforma")
    rb = sum(r["cantidad"] for r in resp if r["llave"] == "byok")
    M["ia.respuestas"] = int(round(rp + rb))
    M["ia.respuestas_plataforma"] = int(round(rp))
    M["ia.respuestas_byok"] = int(round(rb))
    M["ia.pct_byok"] = round(100.0 * rb / (rp + rb), 1) if rp + rb else 0.0
    M["ia.respuestas_pro"] = int(round(sum(r["cantidad"] for r in resp if r["servida"] == "funnelchat_pro")))
    M["ia.usd_por_respuesta"] = round(plat / rp, 4) if rp else None
    if M["ia.usd_por_respuesta"] is None:
        del M["ia.usd_por_respuesta"]
    uc = c.q("""
      SELECT COUNT(DISTINCT CASE WHEN feature_key IN ('ai_text_response','ai_voice_response') THEN owner_user_id END) cuentas,
        COUNT(DISTINCT CASE WHEN key_source = 'byok' THEN owner_user_id END) cuentas_byok,
        COUNT(DISTINCT CASE WHEN feature_key IN ('ai_text_response','ai_voice_response') THEN contact_id END) contactos,
        COUNT(DISTINCT ai_assistant_id) agentes
      FROM ai_usage_events
      WHERE environment = 'production' AND occurred_at >= %s AND occurred_at < %s AND owner_user_id NOT IN (""" + il + ")",
               (A, B))[0]
    M["ia.cuentas_con_ia"] = int(uc["cuentas"] or 0)
    M["ia.cuentas_byok"] = int(uc["cuentas_byok"] or 0)
    M["ia.contactos"] = int(uc["contactos"] or 0)
    M["ia.agentes"] = int(uc["agentes"] or 0)
    if M["ia.cuentas_con_ia"]:
        M["ia.usd_por_cuenta"] = round(plat / M["ia.cuentas_con_ia"], 2)
    agentes_cred = M.get("ia.creditos_agentes") or 0
    if agentes_cred:
        costo_credito = plat / agentes_cred
        precios = cfg["precio_credito_paquete"]
        M["ia.costo_por_credito_usd"] = round(costo_credito, 4)
        M["ia.margen_min_pct"] = round(100 * (min(precios.values()) - costo_credito) / min(precios.values()), 1)
        M["ia.margen_max_pct"] = round(100 * (max(precios.values()) - costo_credito) / max(precios.values()), 1)
    # ---------------------------------------------------------------- IA del chat de conversations (estimada)
    ch = c.q("""
      SELECT feature funcion, status estado, model modelo, COUNT(*) usos, COUNT(DISTINCT owner_user_id) cuentas,
        SUM(COALESCE(audio_seconds, 0)) audio_s, SUM(COALESCE(prompt_tokens, 0)) t_in, SUM(COALESCE(completion_tokens, 0)) t_out
      FROM chat_ai_usage_events
      WHERE occurred_at >= %s AND occurred_at < %s AND owner_user_id NOT IN (""" + il + """)
      GROUP BY 1, 2, 3""", (A, B))
    pc = cfg["precio_chat"]
    costo_chat, minutos, trans = 0.0, 0.0, 0
    for r in ch:
        if r["estado"] != "ok":
            continue
        if r["modelo"] == "whisper-1":
            costo_chat += (r["audio_s"] or 0) * pc["whisper-1_por_s"]
            minutos += (r["audio_s"] or 0) / 60.0
            trans += int(r["usos"])
        elif r["modelo"] in pc:
            costo_chat += (r["t_in"] or 0) * pc[r["modelo"]][0] + (r["t_out"] or 0) * pc[r["modelo"]][1]
    M["ia.chat_ia_usd"] = round(costo_chat, 2)
    M["ia.chat_minutos"] = round(minutos, 1)
    M["ia.chat_transcripciones"] = trans
    cc2 = c.q("""SELECT COUNT(DISTINCT owner_user_id) n FROM chat_ai_usage_events
      WHERE occurred_at >= %s AND occurred_at < %s AND status = 'ok' AND owner_user_id NOT IN (""" + il + ")", (A, B))
    M["ia.chat_cuentas"] = int(cc2[0]["n"] or 0)
    M["ia.costo_total_medido_usd"] = round(plat + costo_chat, 2)
    # ---------------------------------------------------------------- fotos al corte (contacts)
    if sem.get("foto_viva"):
        ll = c.q("""SELECT provider proveedor, COUNT(*) llaves, SUM(last_error IS NOT NULL) con_error
          FROM ai_llm_provider_keys WHERE is_active = 1 AND user_id NOT IN (""" + il + ") GROUP BY 1 ORDER BY 2 DESC")
        F["llaves_ia"] = ll
        M["ia.llaves_byok"] = int(sum(r["llaves"] for r in ll))
        M["ia.llaves_byok_error"] = int(sum(r["con_error"] or 0 for r in ll))
        M["ia.llaves_byok_cuentas"] = int(c.q("""SELECT COUNT(DISTINCT user_id) n FROM ai_llm_provider_keys
          WHERE is_active = 1 AND user_id NOT IN (""" + il + ")")[0]["n"] or 0)
        ag = c.q("""SELECT COUNT(*) encendidos, SUM(use_funnelchat_credits = 0) propia,
            COUNT(DISTINCT CASE WHEN use_funnelchat_credits = 0 THEN user_id END) cuentas_propia
          FROM ai_assistants WHERE status = 1 AND user_id NOT IN (""" + il + ")")[0]
        M["ia.agentes_encendidos"] = int(ag["encendidos"] or 0)
        M["ia.agentes_llave_propia"] = int(ag["propia"] or 0)
        M["ia.agentes_llave_propia_cuentas"] = int(ag["cuentas_propia"] or 0)
    return {"metricas": M, "detalle": {"ia": D}, "fotos": F}
