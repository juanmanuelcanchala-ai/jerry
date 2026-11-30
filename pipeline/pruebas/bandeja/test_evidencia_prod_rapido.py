"""27-nov (Juan: «apenas se despliega, que dé el aviso de que ya salió a prod y luego mandarle el video, así el aviso llega
más rápido y se paraleliza todo»): el camino rápido de pasada-prs.py lanza, con el deploy en verde, un encargo de
verificación «de Juan» (clave verificacion-prod-…). Su ENTREGA.json trae "evidencia_prod"; encargo.anotar_evidencia_prod la
valida y la pone en las promesas de ese PR (pendientes o ya avisadas) y la bandeja la manda citando el ✅.

    python3 -m pytest -q test_evidencia_prod_rapido.py
"""
import json
from pathlib import Path

import dm_bandeja as db
from test_dm_bandeja import e  # noqa: F401 (fixture)
from test_wa_bandeja import w  # noqa: F401 (fixture)
from test_wa_grupos import g, GT, _avisos, _promesas  # noqa: F401 (g es un fixture)
from test_revision_encargos import en  # noqa: F401 (fixture)
from test_evidencia_prod import ev, _evid, _avisado, PR, MP4, YO  # noqa: F401 (ev es un fixture)

VID = "1127-180000-en-produccion-conversations"
JUAN = "573000000101@s.whatsapp.net"


def _verificacion(en, evidencia, pr=PR, eid=VID):
    d = en.BASE / eid
    d.mkdir(parents=True, exist_ok=True)
    (d / "ENTREGA.json").write_text(json.dumps({"texto": "salió bien", "evidencia_prod": [{"pr": pr, "evidencia": evidencia}]}))
    return d


def _st(eid=VID, **extra):
    return {"id": eid, "de_juan": True, "clave": "verificacion-prod-conversations-abc123", "para": f"wa:{JUAN}", **extra}


def _avisos_en(ev, en):
    en.AVISOS = ev.e.st.parent.parent / "whatsapp-jerry" / "avisar-en-prod.json"


def test_el_video_llega_despues_del_aviso_y_lo_cita(ev, en):
    _avisos_en(ev, en)
    ok_id = _avisado(ev)                                  # el ✅ ya salió, sin evidencia (el aviso no la espera)
    vid = _evid(ev.e, "pr950.mp4", MP4, eid=VID)
    d = _verificacion(en, [{"archivo": vid, "tipo": "video", "que_muestra": "el guardado ya funciona"}])
    hechos = en.anotar_evidencia_prod(d, _st())
    assert len(hechos) == 1 and "pr950.mp4" in hechos[0]
    p = _avisos(ev)["Funnelchat#950"]
    assert p["evidencia"] == [{"archivo": str(Path(vid).resolve()), "tipo": "video", "que_muestra": "el guardado ya funciona"}]
    assert p["evidencia_de_encargo"] == VID and p["estado"] == "avisado"
    db.bandeja([])
    [a] = ev.archivos
    assert a["as"] == "video" and a["reply-to"] == ok_id and a["to"] == GT and a["reply-to-sender"] == YO


def test_la_promesa_todavia_pendiente_la_recibe_y_sale_despues_del_aviso(ev, en):
    _avisos_en(ev, en)
    _promesas(ev, {"Funnelchat#950": {"jid": GT, "quien": "Laura", "reply_to": "WAREP", "estado": "pendiente",
                                      "prometido_at": "2026-11-27T10:00Z", "pr_monorepo": PR + "/"}})
    vid = _evid(ev.e, "pr950.mp4", MP4, eid=VID)
    en.anotar_evidencia_prod(_verificacion(en, [{"archivo": vid, "tipo": "video", "que_muestra": "x"}]), _st())
    assert _avisos(ev)["Funnelchat#950"]["evidencia"][0]["archivo"] == str(Path(vid).resolve())
    db.bandeja([])
    assert not ev.archivos                                # sin ✅ todavía, nada


def test_no_pisa_evidencia_que_ya_tiene_o_que_ya_salio(ev, en):
    _avisos_en(ev, en)
    viejo = _evid(ev.e, "viejo.png")
    _avisado(ev, evidencia=[{"archivo": viejo, "tipo": "captura", "que_muestra": "x"}])
    vid = _evid(ev.e, "pr950.mp4", MP4, eid=VID)
    assert en.anotar_evidencia_prod(_verificacion(en, [{"archivo": vid, "tipo": "video", "que_muestra": "x"}]), _st()) == []
    assert _avisos(ev)["Funnelchat#950"]["evidencia"][0]["archivo"] == viejo


def test_solo_el_encargo_de_verificacion_de_juan(ev, en):
    _avisos_en(ev, en)
    _avisado(ev)
    vid = _evid(ev.e, "pr950.mp4", MP4, eid=VID)
    d = _verificacion(en, [{"archivo": vid, "tipo": "video", "que_muestra": "x"}])
    assert en.anotar_evidencia_prod(d, _st(de_juan=False)) == []
    assert en.anotar_evidencia_prod(d, _st(clave="otra-cosa")) == []
    assert _avisos(ev)["Funnelchat#950"]["evidencia"] == []


def test_nunca_crea_promesas_ni_toca_las_de_otro_pr(ev, en):
    _avisos_en(ev, en)
    _avisado(ev)
    vid = _evid(ev.e, "pr951.mp4", MP4, eid=VID)
    otro = "https://github.com/Funnelchat20/Funnelchat/pull/951"
    assert en.anotar_evidencia_prod(_verificacion(en, [{"archivo": vid, "tipo": "video", "que_muestra": "x"}], pr=otro),
                                    _st()) == []
    av = _avisos(ev)
    assert set(k for k in av if not k.startswith("_")) == {"Funnelchat#950"} and av["Funnelchat#950"]["evidencia"] == []


def test_un_archivo_fuera_de_la_carpeta_no_se_anota(ev, en, tmp_path):
    _avisos_en(ev, en)
    _avisado(ev)
    afuera = tmp_path / "afuera.mp4"
    afuera.write_bytes(MP4)
    hechos = en.anotar_evidencia_prod(_verificacion(en, [{"archivo": str(afuera), "tipo": "video", "que_muestra": "x"}]),
                                      _st())
    assert hechos and "descartada" in hechos[0] and _avisos(ev)["Funnelchat#950"]["evidencia"] == []
