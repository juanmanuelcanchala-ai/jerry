"""27-nov (Juan: «sí, hazlos»): Yas reportó #1438 a las 8:54 y el encargo encontró que ya lo había arreglado #1386, desplegado
la noche anterior; no abrió PR y el ✅ nunca le llegó (la bandeja descarta, a propósito, un deploy de antes de la promesa).
Ahora el encargo lo dice en ENTREGA.json «ya_en_produccion»; encargo.anotar_ya_en_produccion lo pone en la promesa y la
bandeja acepta ese deploy. También: la URL del PR con otra mayúscula («Funnelchat20/funnelchat») se reconoce.

    python3 -m pytest -q test_ya_en_produccion.py
"""
import json
import time

import dm_bandeja as db
from test_dm_bandeja import e  # noqa: F401 (fixture)
from test_wa_bandeja import w  # noqa: F401 (fixture)
from test_wa_grupos import g, GT, _avisos, _promesas, _produccion, _enviados_grupo  # noqa: F401 (g es un fixture)
from test_revision_encargos import en  # noqa: F401 (fixture)

PR = "https://github.com/Funnelchat20/Funnelchat/pull/1386"
PR_MIN = "https://github.com/Funnelchat20/funnelchat/pull/1386"     # como lo anota merge-auto
EID = "1127-135538-issue-1438-de-super-agents-sup"


def _hace(s):
    return time.strftime("%Y-%m-%dT%H:%MZ", time.gmtime(time.time() - s))


def _promesa(g, **extra):
    _promesas(g, {"Funnelchat#1438": {"jid": GT, "quien": "Yas (ERRORES)", "nombre": "Yas", "reply_to": "R1438",
                                      "prometido_at": _hace(3600), "estado": "pendiente", "monorepo": True,
                                      "al_terminar": "los seguimientos de Martina ya no repiten el mismo mensaje", **extra}})


def _entrega(en, items, eid=EID):
    d = en.BASE / eid
    d.mkdir(parents=True, exist_ok=True)
    (d / "ENTREGA.json").write_text(json.dumps({"texto": "Juan, ya estaba arreglado con #1386.", "archivos": [],
                                                "ya_en_produccion": items}))
    return d


def _st(eid=EID):
    return {"id": eid, "para": "wa:573000000101@s.whatsapp.net", "quien": "Yas (reporte por WhatsApp; la entrega va a Juan)"}


def _en(g, en):
    en.AVISOS = g.e.st.parent.parent / "whatsapp-jerry" / "avisar-en-prod.json"


def test_lo_que_ya_estaba_en_produccion_le_llega_a_quien_lo_reporto(g, en):
    _en(g, en)
    _promesa(g)
    _produccion(g, titulo="[Funnelchat#1382] Seguimientos", issues=["Funnelchat#1382"], pr=PR_MIN, ts=int(time.time()) - 15 * 3600)
    db.bandeja([])
    assert _enviados_grupo(g) == []                                   # sin la marca, un deploy de antes no cuenta
    hechos = en.anotar_ya_en_produccion(_entrega(en, [{"clave": "funnelchat#1438", "pr": PR + "/"}]), _st())
    assert hechos == [f"Funnelchat#1438 → {PR} (ya estaba en producción)"]
    p = _avisos(g)["Funnelchat#1438"]
    assert p["pr_monorepo"] == PR and p["pr_de_encargo"] == EID and p["ya_en_produccion"]["encargo"] == EID
    db.bandeja([])
    assert _enviados_grupo(g) == [{"to": GT, "cita": "R1438", "texto": "✅ Listo, Yas: los seguimientos de Martina ya no "
                                   "repiten el mismo mensaje. Ya está en producción."}]
    assert _avisos(g)["Funnelchat#1438"]["estado"] == "avisado"
    db.bandeja([])
    assert len(_enviados_grupo(g)) == 1                               # una sola vez


def test_sin_evento_de_produccion_de_ese_pr_no_sale_nada(g, en):
    _en(g, en)
    _promesa(g)
    _produccion(g, titulo="[Funnelchat#1] otro", issues=["Funnelchat#1"], pr="https://github.com/Funnelchat20/Funnelchat/pull/1",
                ts=int(time.time()) - 15 * 3600)
    en.anotar_ya_en_produccion(_entrega(en, [{"clave": "Funnelchat#1438", "pr": PR}]), _st())
    db.bandeja([])
    assert _enviados_grupo(g) == [] and _avisos(g)["Funnelchat#1438"]["estado"] == "pendiente"


def test_el_verificador_que_dice_que_no_aparece_lo_frena(g, en):
    _en(g, en)
    _promesa(g)
    _produccion(g, titulo="x", issues=["Funnelchat#1382"], pr=PR_MIN, ts=int(time.time()) - 15 * 3600)
    with (g.e.st / "produccion.jsonl").open("a") as fh:
        fh.write(json.dumps({"ts": int(time.time()) - 15 * 3600 + 60, "evento": "verificado", "pr": PR_MIN,
                             "resultado": "no_aparece"}) + "\n")
    en.anotar_ya_en_produccion(_entrega(en, [{"clave": "Funnelchat#1438", "pr": PR}]), _st())
    db.bandeja([])
    assert _enviados_grupo(g) == []


def test_no_pisa_una_promesa_con_pr_ni_crea_promesas_ni_acepta_cualquier_url(g, en):
    _en(g, en)
    _promesa(g, pr_monorepo="https://github.com/Funnelchat20/Funnelchat/pull/1500")
    d = _entrega(en, [{"clave": "Funnelchat#1438", "pr": PR}, {"clave": "Funnelchat#9999", "pr": PR},
                      {"clave": "Funnelchat#1438", "pr": "https://github.com/otro/repo/pull/1"}, "basura"])
    assert en.anotar_ya_en_produccion(d, _st()) == []
    av = _avisos(g)
    assert "Funnelchat#9999" not in av and av["Funnelchat#1438"]["pr_monorepo"].endswith("/1500")
    assert "ya_en_produccion" not in av["Funnelchat#1438"]


def test_ya_avisada_no_se_toca(g, en):
    _en(g, en)
    _promesa(g, estado="avisado")
    assert en.anotar_ya_en_produccion(_entrega(en, [{"clave": "Funnelchat#1438", "pr": PR}]), _st()) == []


def test_sin_ya_en_produccion_en_la_entrega_no_hace_nada(g, en):
    _en(g, en)
    _promesa(g)
    d = en.BASE / EID
    d.mkdir(parents=True, exist_ok=True)
    (d / "ENTREGA.json").write_text(json.dumps({"texto": "x", "archivos": []}))
    assert en.anotar_ya_en_produccion(d, _st()) == []


def test_la_url_del_pr_con_otra_mayuscula_se_reconoce(g):
    # una promesa común: el encargo anotó «Funnelchat20/Funnelchat» y merge-auto escribió «Funnelchat20/funnelchat»
    _promesa(g, pr_monorepo=PR, prometido_at=_hace(4000))   # deploy después de la promesa
    _produccion(g, titulo="[super-agents] Seguimientos", issues=["Funnelchat#1382"], pr=PR_MIN, ts=int(time.time()) - 3700)
    db.bandeja([])
    assert len(_enviados_grupo(g)) == 1 and _avisos(g)["Funnelchat#1438"]["estado"] == "avisado"
