"""29-nov (Juan, decisión 1: «Segundo revisor»): lo que el revisor frena sin ser crítico ya no le llega a Juan de una. Tres
casos van primero a un segundo revisor independiente (revisar-pr.py --segundo: Claude Opus, de otra familia que el primero):
  a) el revisor dice que el PR «pide aprobación» y nadie está nombrado ni hace falta un paso fuera del PR;
  b) el revisor dio «cambios» y ya hubo 2 correcciones automáticas;
  c) el CI sigue en rojo después de la corrección automática (o la corrección terminó sin cambiar el PR).
Si aprueba, el PR sale por el camino rápido (en c, solo después de volver a correr el CI una vez y verlo en verde). Si pide
cambios, hay una 3.ª corrección; si tampoco alcanza, o si dice que es de Juan, recién ahí le llega a Juan. Lo crítico por la
política no pasa nunca por acá. Interruptor: state/segundo-revisor-off. Usa los dobles de test_camino_rapido.py.
    ~/pipeline/pruebas/correr.sh [<pasada-prs.py>] -- -q test_segundo_revisor.py
"""
import json

import pytest

from test_camino_rapido import _pr, cr, estado, fase, rap, veredicto  # noqa: F401  (cr es el fixture)

HALLAZGO = [{"gravedad": "alta", "archivo": "a.php", "que": "falta el where del workspace", "arreglo": "filtrar"}]


@pytest.fixture(autouse=True)
def _segundo_doble(cr, monkeypatch):
    """El segundo revisor (revisar-pr.py --segundo) y el «gh run rerun» son dobles. Sin revisar-pr.py instalado el camino
    rápido funciona como antes (así las demás pruebas del camino rápido no cambian)."""
    (cr.PIPE / "revisar-pr.py").write_text("# doble\n")
    cr.SEGUNDOS, cr.RERUNS = [], []

    def lanzar_segundo(n, motivo):
        cr.SEGUNDOS.append((n, motivo))
        pid = 20000 + len(cr.SEGUNDOS)
        cr.VIVOS_PID.add(pid)
        return pid

    monkeypatch.setattr(cr, "lanzar_segundo", lanzar_segundo)
    monkeypatch.setattr(cr, "rerun_fallidos", lambda pr: (cr.RERUNS.append(pr["number"]), 1)[1])


def segundo(m, n, oid=None, v="aprobado", **extra):
    m.VER.mkdir(parents=True, exist_ok=True)
    oid = oid or f"{n:040x}"
    (m.VER / f"segundo-pr-{n}-{oid[:12]}.json").write_text(json.dumps({
        "veredicto": v, "resumen": extra.pop("resumen", "lo miré"), "modelo": "claude-opus",
        "hallazgos": extra.pop("hallazgos", []), "solo_juan": extra.pop("solo_juan", None), "ci": extra.pop("ci", None),
        "sha": oid, **extra}))
    m.VIVOS_PID.difference_update({p for p in m.VIVOS_PID if p >= 20000})   # el segundo revisor terminó


def e_de(m, n):
    return (rap(m).get("prs") or {}).get(str(n)) or {}


def _dos_rondas(cr, n=10):
    """Lleva el PR a su 3.er «cambios» del revisor con 2 correcciones hechas. Devuelve el head actual."""
    oids = iter(["a" * 40, "b" * 40, "c" * 40])
    oid = next(oids)
    cr.PRS = [_pr(n, oid=oid)]
    for _ in (1, 2):
        cr.una_vuelta()
        veredicto(cr, n, oid=oid, v="cambios")
        cr.una_vuelta()
        estado(cr, cr.ENCARGOS[-1]["id"], "terminado")
        oid = next(oids)                                              # la corrección empujó
        cr.PRS = [_pr(n, oid=oid)]
    cr.una_vuelta()
    veredicto(cr, n, oid=oid, v="cambios", hallazgos=HALLAZGO)
    cr.una_vuelta()
    return oid


# ---------------------------------------------------------------- b) «cambios» con 2 correcciones

def test_cambios_tras_2_correcciones_va_al_segundo_revisor_y_si_aprueba_sale(cr):
    oid = _dos_rondas(cr)
    assert fase(cr, 10) == "segundo" and cr.A_JUAN == [] and cr.ETIQUETAS == [] and len(cr.ENCARGOS) == 2
    cr.una_vuelta()
    (s,) = cr.SEGUNDOS
    assert s[0] == 10 and "2 correcciones automáticas" in s[1]
    cr.una_vuelta()
    assert len(cr.SEGUNDOS) == 1                                      # mientras corre, nada más
    segundo(cr, 10, oid=oid)
    cr.una_vuelta()
    assert cr.MERGES == [10] and cr.A_JUAN == []
    lineas = [json.loads(x) for x in (cr.STATE / "segundo-revisor.jsonl").read_text().splitlines()]
    assert [x["evento"] for x in lineas][:2] == ["pedido", "lanzado"] and lineas[-1]["evento"] == "veredicto"
    assert lineas[-1]["veredicto"] == "aprobado" and lineas[-1]["pr"] == 10


def test_si_el_segundo_pide_cambios_hay_una_tercera_correccion_y_despues_juan(cr):
    oid = _dos_rondas(cr)
    cr.una_vuelta()
    segundo(cr, 10, oid=oid, v="cambios", hallazgos=[{"gravedad": "media", "archivo": "b.php", "que": "sin prueba del 422",
                                                      "arreglo": "agregar la prueba"}])
    cr.una_vuelta()
    assert len(cr.ENCARGOS) == 3 and fase(cr, 10) == "corrigiendo" and cr.A_JUAN == []
    c = cr.ENCARGOS[-1]
    assert "Ronda 3 de 3" in c["texto"] and "sin prueba del 422" in c["texto"] and "segundo revisor" in c["texto"]
    assert c["titulo"].startswith("Corregir el PR #10")
    cr.PRS = [_pr(10, oid="d" * 40)]                                   # la 3.ª corrección empujó
    cr.una_vuelta()
    veredicto(cr, 10, oid="d" * 40, v="cambios", hallazgos=HALLAZGO)
    cr.una_vuelta()
    assert fase(cr, 10) == "segundo" and cr.A_JUAN == []               # en el head nuevo, el segundo vuelve a decidir
    cr.una_vuelta()
    segundo(cr, 10, oid="d" * 40, v="cambios", resumen="sigue sin filtrar por workspace")
    cr.una_vuelta()
    assert fase(cr, 10) == "para_juan" and len(cr.ENCARGOS) == 3 and cr.ETIQUETAS == [10]
    assert "segundo revisor" in cr.A_JUAN[0] and "tampoco lo aprobó" in cr.A_JUAN[0] and "sigue sin filtrar" in cr.A_JUAN[0]


def test_tercera_correccion_que_no_cambia_el_pr_va_a_juan(cr):
    oid = _dos_rondas(cr)
    cr.una_vuelta()
    segundo(cr, 10, oid=oid, v="cambios", hallazgos=HALLAZGO)
    cr.una_vuelta()
    estado(cr, cr.ENCARGOS[-1]["id"], "terminado")                    # terminó sin push
    cr.una_vuelta()
    assert fase(cr, 10) == "para_juan" and len(cr.A_JUAN) == 1 and "terminó sin cambiar el PR" in cr.A_JUAN[0]


def test_bloqueo_del_primer_revisor_no_pasa_por_el_segundo(cr):
    oids = iter(["a" * 40, "b" * 40, "c" * 40])
    oid = next(oids)
    cr.PRS = [_pr(10, oid=oid)]
    for _ in (1, 2):
        cr.una_vuelta()
        veredicto(cr, 10, oid=oid, v="cambios")
        cr.una_vuelta()
        oid = next(oids)
        cr.PRS = [_pr(10, oid=oid)]
    cr.una_vuelta()
    veredicto(cr, 10, oid=oid, v="bloqueo")
    cr.una_vuelta()
    assert fase(cr, 10) == "para_juan" and cr.SEGUNDOS == [] and "2 correcciones automáticas" in cr.A_JUAN[0]


def test_lo_que_dice_que_es_de_juan_va_a_juan_y_su_ok_lo_destraba(cr):
    oid = _dos_rondas(cr)
    cr.una_vuelta()
    segundo(cr, 10, oid=oid, v="aprobado", solo_juan="necesita el índice FULLTEXT en messages.text (migración)")
    cr.una_vuelta()
    assert fase(cr, 10) == "para_juan" and cr.MERGES == [] and "FULLTEXT" in cr.A_JUAN[0]
    assert e_de(cr, 10).get("revisable") is True


def test_critico_con_el_ok_de_juan_no_usa_el_segundo_revisor(cr):
    cr.NIVEL[10] = "critico"
    (cr.STATE / "ok-juan-prs.json").write_text(json.dumps({"prs": {"https://github.com/Funnelchat20/Funnelchat/pull/10": {
        "por": "Juan"}}}))
    _dos_rondas(cr)
    assert fase(cr, 10) == "para_juan" and cr.SEGUNDOS == [] and "2 correcciones automáticas" in cr.A_JUAN[0]


def test_con_segundo_revisor_off_queda_para_juan_como_antes(cr):
    (cr.STATE / "segundo-revisor-off").touch()
    _dos_rondas(cr)
    assert fase(cr, 10) == "para_juan" and cr.SEGUNDOS == [] and "2 correcciones automáticas" in cr.A_JUAN[0]


# ---------------------------------------------------------------- a) «pide aprobación» sin nombre

def test_revision_humana_sin_nombre_va_al_segundo_revisor(cr):
    cr.PRS = [_pr(10)]
    cr.una_vuelta()
    veredicto(cr, 10, requiere_aprobacion="Revisión humana del responsable del contrato API público: el PR dice «Human "
                                          "Review Required - Yes: public API contract (additive field on POST /contacts)»")
    cr.una_vuelta()
    assert fase(cr, 10) == "segundo" and cr.A_JUAN == [] and cr.MERGES == []
    cr.una_vuelta()
    assert cr.SEGUNDOS[0][0] == 10 and "pide aprobación" in cr.SEGUNDOS[0][1]
    segundo(cr, 10)
    cr.una_vuelta()
    assert cr.MERGES == [10] and cr.A_JUAN == []


def test_aprobacion_que_nombra_a_alguien_o_pide_un_paso_fuera_del_pr_sigue_a_juan(cr):
    cr.PRS = [_pr(10), _pr(11)]
    cr.una_vuelta()
    veredicto(cr, 10, requiere_aprobacion="la issue pide el ok de Horacio")
    veredicto(cr, 11, requiere_aprobacion="Requiere aprobación de un maintainer antes de aplicar el parche de CI fuera del "
                                          "PR: «Human Review Required — Yes: CI config (`.github/` patch to apply by hand)»")
    cr.una_vuelta()
    assert fase(cr, 10) == "para_juan" and fase(cr, 11) == "para_juan" and cr.SEGUNDOS == []
    assert "Horacio" in cr.A_JUAN[0] and ".github" in cr.A_JUAN[0]


def test_nombra_o_fuera(cr):
    assert cr.nombra_o_fuera("la issue pide el ok de Horacio")
    assert cr.nombra_o_fuera("No se despliega sin la aprobación de Juan Manuel")
    assert cr.nombra_o_fuera("hay que correr una migración antes")
    assert cr.nombra_o_fuera("aplicar el parche de .github a mano")
    for t in ("Revisión humana del responsable del contrato API público",
              "Del responsable humano de Nova/Soporte antes de mergear o desplegar: el PR dice «El cliente lee qué se miró»",
              "Revisión humana (el PR no especifica quién) porque declara: «Sí: contrato de la API pública (campos nuevos y "
              "códigos de error 422)»"):
        assert cr.nombra_o_fuera(t) is None, t


def test_el_segundo_que_pide_cambios_en_una_aprobacion_usa_una_ronda_normal(cr):
    cr.PRS = [_pr(10)]
    cr.una_vuelta()
    veredicto(cr, 10, requiere_aprobacion="Revisión humana: cambia el texto que lee el cliente")
    cr.una_vuelta()
    cr.una_vuelta()
    segundo(cr, 10, v="cambios", hallazgos=HALLAZGO)
    cr.una_vuelta()
    (c,) = cr.ENCARGOS
    assert fase(cr, 10) == "corrigiendo" and "Ronda 1 de 2" in c["texto"] and "falta el where" in c["texto"]


# ---------------------------------------------------------------- c) CI en rojo después de la corrección

def test_ci_rojo_tras_2_correcciones_el_segundo_dice_ajeno_se_recorre_una_vez_y_sale_en_verde(cr):
    cr.PRS = [_pr(10, ci="rojo")]
    cr.una_vuelta()
    veredicto(cr, 10)
    r = json.loads(cr.REG.read_text())
    r["rapido"]["prs"]["10"]["rondas"] = 2
    cr.REG.write_text(json.dumps(r))
    cr.una_vuelta()
    assert fase(cr, 10) == "segundo" and cr.A_JUAN == []
    cr.una_vuelta()
    segundo(cr, 10, ci="ajeno", resumen="falla PaymentTriggerRateLimitTest, que también falla en otras ramas")
    cr.una_vuelta()
    assert cr.RERUNS == [10] and cr.MERGES == [] and fase(cr, 10) == "esperando_ci"
    cr.una_vuelta()
    assert cr.RERUNS == [10] and cr.A_JUAN == []                      # recién re-corrido: espera, no lo da por rojo
    cr.PRS = [_pr(10, ci="verde")]
    cr.una_vuelta()
    assert cr.MERGES == [10] and cr.A_JUAN == []


def test_ci_que_sigue_en_rojo_despues_de_recorrerlo_va_a_juan(cr):
    cr.PRS = [_pr(10, ci="rojo")]
    cr.una_vuelta()
    veredicto(cr, 10)
    r = json.loads(cr.REG.read_text())
    r["rapido"]["prs"]["10"]["rondas"] = 2
    cr.REG.write_text(json.dumps(r))
    cr.una_vuelta()
    cr.una_vuelta()
    segundo(cr, 10, ci="ajeno")
    cr.una_vuelta()
    r = json.loads(cr.REG.read_text())
    r["rapido"]["prs"]["10"]["seg"]["rerun"] -= cr.SEG_RERUN_ESPERA_S + 1
    cr.REG.write_text(json.dumps(r))
    cr.una_vuelta()
    assert cr.MERGES == [] and fase(cr, 10) == "para_juan" and "volver a correrlo" in cr.A_JUAN[0]


def test_ci_del_pr_cuenta_como_cambios(cr):
    cr.PRS = [_pr(10, ci="rojo")]
    cr.una_vuelta()
    veredicto(cr, 10)
    r = json.loads(cr.REG.read_text())
    r["rapido"]["prs"]["10"]["rondas"] = 2
    cr.REG.write_text(json.dumps(r))
    cr.una_vuelta()
    cr.una_vuelta()
    segundo(cr, 10, v="aprobado", ci="del_pr", hallazgos=HALLAZGO)
    cr.una_vuelta()
    assert cr.RERUNS == [] and fase(cr, 10) == "corrigiendo" and "Ronda 3 de 3" in cr.ENCARGOS[-1]["texto"]


def test_la_correccion_que_termina_sin_push_va_al_segundo_revisor(cr):
    cr.PRS = [_pr(10, ci="rojo")]
    cr.una_vuelta()
    veredicto(cr, 10)
    cr.una_vuelta()
    (c,) = cr.ENCARGOS
    assert fase(cr, 10) == "corrigiendo"
    estado(cr, c["id"], "terminado")                                  # sin push
    cr.una_vuelta()
    assert fase(cr, 10) == "segundo" and cr.A_JUAN == []
    cr.una_vuelta()
    assert "terminó sin cambiar el PR" in cr.SEGUNDOS[0][1]


# ---------------------------------------------------------------- el trabajo de fondo

def test_tope_de_segundos_revisores_a_la_vez(cr):
    cr.PRS = [_pr(n) for n in range(10, 10 + cr.SEGUNDOS_MAX + 1)]
    cr.una_vuelta()
    for p in cr.PRS:
        veredicto(cr, p["number"], requiere_aprobacion="Revisión humana: contrato de la API pública")
    cr.una_vuelta()
    cr.una_vuelta()
    assert len(cr.SEGUNDOS) == cr.SEGUNDOS_MAX


def test_el_segundo_que_no_pudo_se_reintenta_y_al_tercer_intento_va_a_juan(cr):
    cr.PRS = [_pr(10)]
    cr.una_vuelta()
    veredicto(cr, 10, requiere_aprobacion="Revisión humana: contrato de la API pública")
    cr.una_vuelta()
    for i in range(cr.SEG_INTENTOS):
        cr.una_vuelta()
        assert len(cr.SEGUNDOS) == i + 1
        cr.VIVOS_PID.clear()                                          # terminó sin veredicto (sin cupo)
        cr.una_vuelta()
        r = json.loads(cr.REG.read_text())
        r["rapido"]["prs"]["10"]["segj"]["fin"] -= cr.REVISOR_REINTENTO_S
        cr.REG.write_text(json.dumps(r))
    cr.una_vuelta()
    assert fase(cr, 10) == "para_juan" and "no pudo revisarlo" in cr.A_JUAN[0] and len(cr.SEGUNDOS) == cr.SEG_INTENTOS


def test_en_seco_no_lanza_el_segundo(cr, monkeypatch):
    cr.PRS = [_pr(10)]
    cr.una_vuelta()
    veredicto(cr, 10, requiere_aprobacion="Revisión humana: contrato de la API pública")
    cr.una_vuelta()
    monkeypatch.setattr(cr, "SECO", True)
    cr.una_vuelta()
    assert cr.SEGUNDOS == []


# ---------------------------------------------------------------- lo que ya le había quedado a Juan

def _para_juan(m, n, motivo, rondas=0, nivel="bajo"):
    r = json.loads(m.REG.read_text()) if m.REG.exists() else {}
    r.setdefault("rapido", {}).setdefault("prs", {})[str(n)] = {
        "oid": f"{n:040x}", "rondas": rondas, "fase": "para_juan", "motivo": motivo, "avisado": True, "revisable": True,
        "puerta": {"app": "conversations", "wf": "conversations-deploy.yml", "comp": ["backend"], "nivel": nivel}}
    m.REG.write_text(json.dumps(r))


def test_encolar_segundo_lleva_al_segundo_revisor_solo_lo_que_corresponde(cr):
    _para_juan(cr, 1381, "el revisor dice que pide aprobación: Del responsable humano de Nova/Soporte antes de mergear")
    _para_juan(cr, 1599, "el revisor independiente dio «cambios», y ya hubo 2 correcciones automáticas", rondas=2)
    _para_juan(cr, 1106, "la corrección automática (1127-182114-x) terminó sin cambiar el PR; seguía: el CI está en rojo "
                         "(Back — integraciones sociales (Pest))", rondas=1)
    _para_juan(cr, 1491, "el revisor dice que pide aprobación: Requiere aprobación de un maintainer antes de aplicar el "
                         "parche de CI fuera del PR (`.github/` patch to apply by hand)")
    _para_juan(cr, 1547, "nivel crítico de la política de riesgo (pagos y facturación (back))", nivel="critico")
    _para_juan(cr, 1537, "el revisor dice que pide aprobación: Revisión humana", nivel="critico")
    res = cr.encolar_segundo([1381, 1599, 1106, 1491, 1547, 1537, 4242])
    assert {k for k, v in res.items() if v == "al segundo revisor"} == {1381, 1599, 1106}
    assert "crítico" in res[1537] and "crítico" in res[1547] and "Juan" in res[1491] and "no está" in res[4242]
    P = rap(cr)["prs"]
    assert P["1381"]["fase"] == "segundo" and P["1381"]["seg"]["tipo"] == "aprobacion" and P["1381"]["avisado"] is False
    assert P["1599"]["seg"]["tipo"] == "revisor" and P["1106"]["seg"]["tipo"] == "ci"
    assert P["1491"]["fase"] == P["1547"]["fase"] == P["1537"]["fase"] == "para_juan"
    cr.PRS = [_pr(1381), _pr(1599), _pr(1106, ci="rojo")]
    cr.una_vuelta()
    assert len(cr.SEGUNDOS) == cr.SEGUNDOS_MAX and {n for n, _ in cr.SEGUNDOS} <= {1381, 1599, 1106}


def test_sin_revisar_pr_instalado_es_como_apagado(cr):
    (cr.PIPE / "revisar-pr.py").unlink()
    _dos_rondas(cr)
    assert fase(cr, 10) == "para_juan" and cr.SEGUNDOS == []
