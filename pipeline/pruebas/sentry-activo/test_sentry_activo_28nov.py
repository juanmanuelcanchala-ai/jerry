"""28-nov (Juan: «sí, haz el 1»), lo que mostró la revisión del 27 y el 28-nov:

1. Una clasificación que falló (sin cuenta de Claude) esperaba 24 h, pero gastaba cupo en cada pasada: el 28-nov el tope de
   60 se llenó a las ~10 UTC con 3 fallas del 27-nov y lo nuevo (ACCOUNTS-20, AI-AGENT-API-NH) quedó sin clasificar.
2. 5H y GW subieron al resumen de Juan y la misma pasada los volvió a clasificar (crecieron 5 veces): duplicado() vio el
   encargo viejo y quedaron en «duplicado», fuera del resumen.
3. Lo que un encargo cerró sin PR se relanzaba como si hubiera un arreglo en producción: 13 encargos sin PR entre el 27 y
   el 28-nov. Ahora, si la conclusión espera un PR abierto o pide un paso a mano, va a Juan; y lo que reabre el issue son
   los eventos de sus propios issues de Sentry, no los de un «gemelo» con el mismo texto (GX, #1122).

Usa los dobles de test_sentry_activo.py y test_sentry_activo_26nov.py (misma carpeta).
"""
import pytest

from test_sentry_activo import T0, iso, issue_sentry, reg, sa  # noqa: F401  (sa es el fixture)
from test_sentry_activo_26nov import Mundo26, _con_entrega, editar_reg, item_reg, s26  # noqa: F401  (s26 es el fixture)


# ---------------------------------------------------------------- 1. la falla de clasificación no gasta cupo

def test_clasificacion_que_fallo_espera_sin_gastar_cupo(s26):
    sa = s26
    m = Mundo26([issue_sentry("ACCOUNTS-API-77", 7000000077, "accounts-api", count=40)], claude=["nada", "nada"])
    sa.pasada(m)
    assert m.llamadas["claude"] == 2 and "ACCOUNTS-API-77" in reg(sa)["fallas_clasif"]
    assert reg(sa)["dia"]["clasificaciones"] == 2
    for _ in range(5):   # 5 pasadas dentro de las 24 h: no llama a Claude ni descuenta cupo
        m.t += 1800
        sa.pasada(m)
    assert m.llamadas["claude"] == 2
    assert reg(sa)["dia"]["clasificaciones"] == 2
    assert any("su clasificación falló el" in l for l in sa._salida)


def test_falla_no_le_quita_el_turno_a_lo_nuevo(s26, monkeypatch):
    sa = s26
    monkeypatch.setattr(sa, "CLASIFICA_POR_PASADA", 1)
    m = Mundo26([issue_sentry("ACCOUNTS-API-77", 7000000077, "accounts-api", count=40)], claude=["nada", "nada"])
    sa.pasada(m)
    m.t += 1800
    m.issues.append(issue_sentry("ACCOUNTS-API-88", 7000000088, "accounts-api", count=30, titulo="RuntimeException: otro"))
    sa.pasada(m)
    assert item_reg(sa, "ACCOUNTS-API-88").get("clasif"), sa._salida   # con 1 por pasada, la falla no se lo gastó


# ---------------------------------------------------------------- 2. lo que subió a Juan no queda en «duplicado»

def test_lo_que_subio_a_juan_no_se_reclasifica(s26):
    sa = s26
    m = Mundo26([issue_sentry("ACCOUNTS-API-77", 7000000077, "accounts-api", count=5)])
    sa.pasada(m)
    [enc] = m.llamadas["encargo"]
    [iss] = m.creados()
    m.estados[enc["id"]] = "terminado"
    m.encargos_.append((enc["id"], "terminado", enc["texto"]))   # su ENCARGO.md lo nombra
    editar_reg(sa, "ACCOUNTS-API-77", estado="juan", digest="pendiente", relanzamientos=2, count24=5,
               motivo=f"sigue en Sentry después de 3 encargos de #{iss['number']}")
    m.issues[0] = issue_sentry("ACCOUNTS-API-77", 7000000077, "accounts-api", count=300)   # creció 60 veces
    m.t += 1800
    sa.pasada(m)
    x = item_reg(sa, "ACCOUNTS-API-77")
    assert x["estado"] == "juan" and x["digest"] != "duplicado", sa._salida
    assert not any("no lo tomo" in l for l in sa._salida)
    assert any("3 encargos" in t for t, _ in m.llamadas["aviso"])   # sale en el resumen de las 13 UTC


# ---------------------------------------------------------------- 3. cerrado sin PR que vuelve

def _vuelve_despues_del_cierre(sa, m, texto):
    enc, iss = _con_entrega(sa, m, texto)
    sa.pasada(m)   # cerrar_sin_pr
    assert [c[0] for c in m.cerrados] == [iss["number"]]
    m.t += 3 * 3600
    m.en_sentry(7000000077, m.t - 60, 40)   # sigue más de 1 h después del cierre
    sa.pasada(m)
    return enc, iss


def test_cerrado_sin_pr_que_espera_un_pr_abierto_va_a_juan(s26):
    sa = s26
    m = Mundo26([issue_sentry("ACCOUNTS-API-77", 7000000077, "accounts-api", count=40)])
    m.estado_pr[1413] = "OPEN"
    enc, iss = _vuelve_despues_del_cierre(sa, m, "No abrí PR nuevo, porque ya lo cubre tu PR #1413.")
    x = item_reg(sa, "ACCOUNTS-API-77")
    assert x["estado"] == "juan" and "PR #1413" in x["motivo"] and "sigue abierto" in x["motivo"], sa._salida
    assert m.reabiertos == [] and len(m.llamadas["encargo"]) == 1


def test_cerrado_sin_pr_que_pide_un_paso_a_mano_va_a_juan(s26):
    sa = s26
    m = Mundo26([issue_sentry("ACCOUNTS-API-77", 7000000077, "accounts-api", count=40)])
    enc, iss = _vuelve_despues_del_cierre(sa, m, "No es un problema de código: quedan 34 filas en received. Falta cerrar "
                                                 "esas filas con tinker en Vapor.")
    x = item_reg(sa, "ACCOUNTS-API-77")
    assert x["estado"] == "juan" and "paso a mano" in x["motivo"] and "tinker" in x["motivo"], sa._salida
    assert m.reabiertos == [] and len(m.llamadas["encargo"]) == 1


def test_cerrado_sin_pr_con_un_pr_ya_cerrado_se_relanza(s26):
    sa = s26
    m = Mundo26([issue_sentry("ACCOUNTS-API-77", 7000000077, "accounts-api", count=40)])
    m.estado_pr[1356] = "MERGED"
    enc, iss = _vuelve_despues_del_cierre(sa, m, "Esto ya lo arregló el PR #1356; no hace falta otro.")
    assert m.reabiertos == [iss["number"]], sa._salida
    assert len(m.llamadas["encargo"]) == 2


def test_cerrado_sin_pr_se_relanza_sin_decir_que_hubo_arreglo(s26):
    sa = s26
    m = Mundo26([issue_sentry("ACCOUNTS-API-77", 7000000077, "accounts-api", count=40)])
    comentarios, gh = [], m.gh

    def gh_que_anota(*a, timeout=120):
        if a[:2] == ("issue", "reopen"):
            comentarios.append(a[a.index("--comment") + 1])
        return gh(*a, timeout=timeout)

    m.gh = gh_que_anota
    enc, iss = _vuelve_despues_del_cierre(sa, m, "Revisé el job y no encontré la causa; no abrí PR.")
    assert m.reabiertos == [iss["number"]] and len(m.llamadas["encargo"]) == 2, sa._salida
    [com] = comentarios
    assert "se cerró sin PR" in com and "arreglo" not in com
    assert any(f"después de cerrarse #{iss['number']} sin PR" in l for l in sa._salida)
    assert not any("después del arreglo" in l for l in sa._salida)
    assert "conclusion" not in item_reg(sa, "ACCOUNTS-API-77")   # el encargo nuevo deja la suya al terminar


def test_gemelo_que_sigue_no_reabre_y_se_trabaja_aparte(s26, monkeypatch):
    sa = s26
    monkeypatch.setattr(sa, "huella_de", lambda it: f"{it.get('proyecto')}|{it.get('titulo_crudo') or it.get('titulo')}")
    t3024 = "QueryException: SQLSTATE[HY000]: General error: 3024 Query execution was interrupted"
    m = Mundo26([issue_sentry("CONVERSATIONS-API-GX", 7000000077, "conversations-api", count=40, titulo=t3024),
                 issue_sentry("CONVERSATIONS-API-GH", 7000000078, "conversations-api", count=20, titulo=t3024)],
                claude=[{"tipo": "codigo", "app": "conversations", "archivo": "", "resumen": "3024 en la auditoría",
                         "por_que": "-", "importancia": "media"}] * 3)
    m.cortos["CONVERSATIONS-API-GH"] = "7000000078"
    sa.pasada(m)
    assert item_reg(sa, "CONVERSATIONS-API-GX")["otros_shorts"] == ["CONVERSATIONS-API-GH"], sa._salida
    [enc] = m.llamadas["encargo"]
    [iss] = m.creados()
    m.estados[enc["id"]] = "terminado"
    m.entregas[enc["id"]] = {"texto": "Revisé la consulta y no encontré la causa; no abrí PR.", "archivos": []}
    m.en_sentry(7000000077, T0 - 2 * 86400, 0)
    m.en_sentry(7000000078, T0 - 2 * 86400, 0)
    m.issues = []
    m.t = T0 + 3600
    sa.pasada(m)
    assert [c[0] for c in m.cerrados] == [iss["number"]]
    # 3 h después del cierre sigue GH, no GX
    m.t = T0 + 4 * 3600
    m.en_sentry(7000000078, m.t - 60, 51)
    m.issues = [issue_sentry("CONVERSATIONS-API-GH", 7000000078, "conversations-api", count=51, titulo=t3024,
                             ultimo=m.t - 60)]
    sa.pasada(m)
    assert m.reabiertos == [], sa._salida
    gx = item_reg(sa, "CONVERSATIONS-API-GX")
    assert gx.get("otros_shorts", []) == [] and gx["estado"] == "encargo"
    assert "CONVERSATIONS-API-GH" in reg(sa)["fuera_de_rafaga"]
    assert len(m.creados()) == 2 and "CONVERSATIONS-API-GH" in m.creados()[1]["title"] + m.creados()[1]["body"]
