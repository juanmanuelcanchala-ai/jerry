"""Dominio «Pagos y suscripciones» (DB users: payments, billing_change_requests; DB contacts: feature_limit_notices).

USD de precio de lista (lo cobrado va en moneda local). MRR aproximado por el último cobro vigente de cada cuenta.
"""

APROBADO = "p.payment_event IN ('PURCHASE_APPROVED','invoice.payment_succeeded') AND p.payment_status = '0' AND p.plan_value > 0"


def medir(ctx, sem):
    il = ctx.il()
    A, B = sem["A"], sem["B"]
    M, D = {}, {}
    u = ctx.base("users")
    r = u.q("""SELECT SUM(""" + APROBADO + """) cobros,
          SUM(CASE WHEN """ + APROBADO + """ THEN p.plan_value ELSE 0 END) usd_lista,
          SUM(""" + APROBADO + """ AND p.payment_event = 'PURCHASE_APPROVED') hotmart,
          SUM(""" + APROBADO + """ AND p.payment_event = 'invoice.payment_succeeded') stripe,
          SUM(p.payment_event IN ('PURCHASE_DELAYED','PURCHASE_CANCELED','invoice.payment_failed')) fallidos,
          COUNT(DISTINCT CASE WHEN p.payment_event IN ('PURCHASE_DELAYED','PURCHASE_CANCELED','invoice.payment_failed') THEN p.user_id END) cuentas_fallidas,
          SUM(p.payment_event = 'invoice.payment_failed') fallidos_stripe,
          SUM(p.payment_event IN ('PURCHASE_DELAYED','PURCHASE_CANCELED')) fallidos_hotmart,
          SUM(p.concept_kind = 'upgrade_prorated' AND p.payment_event IN ('PURCHASE_APPROVED','invoice.payment_succeeded') AND p.payment_status = '0') upgrades
        FROM payments p WHERE p.date >= %s AND p.date < %s
          AND (p.user_id IS NULL OR p.user_id NOT IN (""" + il + "))", (A, B))[0]
    M["pagos.cobros"] = int(r["cobros"] or 0)
    M["pagos.usd_lista"] = round(r["usd_lista"] or 0, 2)
    M["pagos.cobros_hotmart"] = int(r["hotmart"] or 0)
    M["pagos.cobros_stripe"] = int(r["stripe"] or 0)
    M["pagos.intentos_fallidos"] = int(r["fallidos"] or 0)
    M["pagos.cuentas_fallidas"] = int(r["cuentas_fallidas"] or 0)
    M["pagos.fallidos_stripe"] = int(r["fallidos_stripe"] or 0)
    M["pagos.fallidos_hotmart"] = int(r["fallidos_hotmart"] or 0)
    M["pagos.upgrades"] = int(r["upgrades"] or 0)
    al = u.q("""SELECT COUNT(*) altas, SUM(f.plan_value) usd FROM (
          SELECT p.user_id, MIN(p.date) primera,
                 SUBSTRING_INDEX(GROUP_CONCAT(p.plan_value ORDER BY p.date), ',', 1) + 0 plan_value
          FROM payments p WHERE """ + APROBADO + """ AND p.user_id IS NOT NULL AND p.user_id NOT IN (""" + il + """)
          GROUP BY p.user_id) f WHERE f.primera >= %s AND f.primera < %s""", (A, B))[0]
    M["pagos.altas"] = int(al["altas"] or 0)
    M["pagos.altas_usd"] = round(al["usd"] or 0, 2)
    b = u.q("""SELECT
          SUM(type = 'cancellation' AND created_at >= %s AND created_at < %s) pedidos,
          SUM(type = 'cancellation' AND status = 'confirmed' AND COALESCE(resolved_at, updated_at) >= %s AND COALESCE(resolved_at, updated_at) < %s) confirmadas,
          SUM(type = 'cancellation' AND status = 'won_back' AND COALESCE(resolved_at, updated_at) >= %s AND COALESCE(resolved_at, updated_at) < %s) recuperadas,
          SUM(type = 'cancellation' AND origin = 'nova' AND created_at >= %s AND created_at < %s) por_nova,
          SUM(type = 'plan_change' AND feature IS NOT NULL AND created_at >= %s AND created_at < %s) tope
        FROM billing_change_requests WHERE user_id NOT IN (""" + il + """)
          AND (created_at >= %s OR COALESCE(resolved_at, updated_at) >= %s)""", (A, B) * 5 + (A, A))[0]
    M["pagos.pedidos_baja"] = int(b["pedidos"] or 0)
    M["pagos.bajas_confirmadas"] = int(b["confirmadas"] or 0)
    M["pagos.bajas_recuperadas"] = int(b["recuperadas"] or 0)
    M["pagos.bajas_por_nova"] = int(b["por_nova"] or 0)
    M["pagos.pedidos_tope"] = int(b["tope"] or 0)
    tope = u.q("""SELECT domain dominio, feature, COUNT(*) n FROM billing_change_requests
        WHERE type = 'plan_change' AND feature IS NOT NULL AND created_at >= %s AND created_at < %s
          AND user_id NOT IN (""" + il + ") GROUP BY 1, 2", (A, B))
    D["pedidos_tope"] = tope
    M["comunidades.pedidos_tope"] = int(sum(x["n"] for x in tope if "communit" in str(x["dominio"]).lower()))
    mrr = u.q("""WITH base AS (
          SELECT p.user_id, p.date, p.expiration, p.plan_value, p.concept_kind FROM payments p
          WHERE """ + APROBADO + """ AND COALESCE(p.concept_kind, '') <> 'upgrade_prorated'
            AND p.user_id IS NOT NULL AND p.user_id NOT IN (""" + il + """) AND p.date >= '2025-10-01' AND p.date < %s),
        r AS (SELECT b.*, ROW_NUMBER() OVER (PARTITION BY b.user_id ORDER BY b.date DESC) rn FROM base b)
        SELECT COUNT(*) cuentas, SUM(CASE WHEN concept_kind = 'annual' OR DATEDIFF(expiration, date) > 200
                                      THEN plan_value / 12 ELSE plan_value END) mrr
        FROM r WHERE rn = 1 AND expiration >= %s""", (B, B))[0]
    M["pagos.mrr_usd"] = round(mrr["mrr"] or 0, 2)
    M["pagos.cuentas_pagas"] = int(mrr["cuentas"] or 0)
    c = ctx.base("contacts")
    f = c.q("""SELECT COUNT(*) avisos, COUNT(DISTINCT user_id) cuentas, SUM(cta_clicked_at IS NOT NULL) clics
        FROM feature_limit_notices WHERE COALESCE(shown_at, created_at) >= %s AND COALESCE(shown_at, created_at) < %s
          AND user_id NOT IN (""" + il + ")", (A, B))[0]
    M["pagos.avisos_tope"] = int(f["avisos"] or 0)
    M["pagos.avisos_tope_cuentas"] = int(f["cuentas"] or 0)
    M["pagos.avisos_tope_clics"] = int(f["clics"] or 0)
    return {"metricas": M, "detalle": {"pagos": D}}
