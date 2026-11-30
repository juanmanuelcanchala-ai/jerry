"""18-nov (Juan: «todos los que son de front deberían mandar una captura: si es un botón, una imagen con antes y después;
los que son un proceso, un video»): la evidencia visual del aviso de producción.

- encargo.py: REGLAS (cómo armarla en el entorno de pruebas), anotar_prs (la valida y la copia a la promesa) y
  `encargo.py antes-despues` (ffmpeg).
- dm_bandeja.py: _wa_avisos_evidencia (después del ✅, citándolo, de a un archivo por pasada, durable por archivo).

Sin red: el wacli falso de test_wa_bandeja.py / test_wa_grupos.py con «send file», el gh y el modelo falsos.

    python3 -m pytest -q test_evidencia_prod.py
"""
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

import dm_bandeja as db
from test_dm_bandeja import e, ctx, leer  # noqa: F401 (e es un fixture)
from test_wa_bandeja import w  # noqa: F401 (w es un fixture)
from test_wa_grupos import g, GT, GE, J_MAYRA, LAURA_LID, _promesas, _produccion, _avisos, _est  # noqa: F401 (g es un fixture)
from test_revision_encargos import en  # noqa: F401 (en es un fixture)

AQUI = Path(__file__).resolve().parent
PR = "https://github.com/Funnelchat20/Funnelchat/pull/950"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 300
JPG = b"\xff\xd8\xff\xe0\x00\x10JFIF" + b"\x00" * 300
MP4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 300
EID = "1118-100000-boton-guardar"
YO = "573000000102@s.whatsapp.net"


@pytest.fixture
def ev(g, monkeypatch):
    """`g` con «send file» en el wacli falso: anota cada envío ({to, file, as, caption, reply-to, …}) y deja el mensaje propio
    en el chat (con MediaType, MediaCaption y quoted_msg_id, como wacli). g.falla_archivo(opts) puede devolver otra cosa."""
    monkeypatch.setattr(db, "juan_por_discord", lambda: True)
    orig = db._wacli
    g.archivos, g.falla_archivo = [], None

    def run(args, escribe=False, timeout=60):
        a = [str(x) for x in args]
        if a[:2] == ["send", "file"]:
            g.llamadas.append((a, escribe))
            assert escribe, "un envío sin escribe=True"
            o = dict(x[2:].split("=", 1) for x in a if x.startswith("--") and "=" in x)
            if g.falla_archivo:
                r = g.falla_archivo(o)
                if r is not None:
                    return r
            g.archivos.append(o)
            m = g.msg(o["to"], o.get("caption", ""), de_mi=True, hace_s=0, media="video" if o.get("as") == "video" else "image",
                      MediaCaption=o.get("caption", ""), quoted_msg_id=o.get("reply-to", ""))
            return 0, {"success": True, "data": {"sent": True, "to": o["to"], "id": m["MsgID"]}}, ""
        return orig(args, escribe, timeout)
    monkeypatch.setattr(db, "_wacli", run)
    return g


def _carpeta(e, eid=EID):
    d = e.st.parent.parent / "encargos" / eid / "evidencia"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _evid(e, nombre, datos=PNG, eid=EID):
    f = _carpeta(e, eid) / nombre
    f.write_bytes(datos)
    return str(f)


def _avisado(w, k="Funnelchat#950", jid=GT, evidencia=(), hace_s=60, **extra):
    """Una promesa que ya tuvo su ✅ (avisado_msg «WAOK», en el chat) con su evidencia."""
    ok = w.msg(jid, "✅ Listo, Laura: ya queda azul el botón. Ya está en producción.", de_mi=True, hace_s=hace_s, chat=jid)
    ent = {"jid": jid, "quien": "Laura", "nombre": "Laura", "reply_to": "WAREP", "estado": "avisado",
           "prometido_at": "2026-11-17T01:09Z", "avisado_at": time.strftime("%Y-%m-%dT%H:%MZ", time.gmtime(time.time() - hace_s)),
           "avisado_msg": ok["MsgID"], "avisado_como": "produccion", "pr_monorepo": PR, "evidencia_de_encargo": EID,
           "evidencia": list(evidencia), **extra}
    av = _avisos(w) if (w.e.st.parent.parent / "whatsapp-jerry" / "avisar-en-prod.json").exists() else {}
    _promesas(w, {**{x: y for x, y in av.items() if x != "_nota"}, k: ent})
    return ok["MsgID"]


# ---------------------------------------------------------------- de punta a punta: encargo → promesa → ✅ → evidencia

def test_de_punta_a_punta_imagen_y_video_citando_el_aviso(ev, en):
    en.AVISOS = ev.e.st.parent.parent / "whatsapp-jerry" / "avisar-en-prod.json"
    _promesas(ev, {})
    img, vid = _evid(ev.e, "antes-despues.png"), _evid(ev.e, "flujo.mp4", MP4)
    d = en.BASE / EID
    (d / "ENTREGA.json").write_text(json.dumps({"texto": "listo", "prs": [{
        "clave": "Funnelchat#950", "pr": PR, "al_terminar": "el botón Guardar ya queda azul al guardar",
        "evidencia": [{"archivo": img, "tipo": "antes_despues", "que_muestra": "el botón Guardar antes gris y ahora azul"},
                      {"archivo": "evidencia/flujo.mp4", "tipo": "video", "que_muestra": "el guardado completo, paso a paso"}]}]}))
    st = {"id": EID, "para": f"wa:{GT}", "quien": "Laura", "cita": "WAREP", "cita_de": LAURA_LID, "titulo": "Botón Guardar",
          "creado_at": int(time.time()) - 60}
    hechos = en.anotar_prs(d, st)
    assert hechos[0] == f"Funnelchat#950 → {PR}" and "antes-despues.png" in hechos[1] and "flujo.mp4" in hechos[1]
    p = _avisos(ev)["Funnelchat#950"]
    assert p["evidencia"] == [{"archivo": str(Path(img).resolve()), "tipo": "antes_despues",
                               "que_muestra": "el botón Guardar antes gris y ahora azul"},
                              {"archivo": str(Path(vid).resolve()), "tipo": "video", "que_muestra": "el guardado completo, paso a paso"}]
    assert p["evidencia_de_encargo"] == EID and p["estado"] == "pendiente"
    db.bandeja([])
    assert not ev.envios and not ev.archivos   # sin deploy no sale nada
    _produccion(ev, titulo="[Funnelchat#950] Botón Guardar", issues=["Funnelchat#950"], pr=PR)
    out = []
    db.bandeja(out)
    [aviso] = ev.envios
    assert aviso["texto"].startswith("✅ Listo, Laura: el botón Guardar ya queda azul al guardar") and aviso["cita"] == "WAREP"
    ok_id = _avisos(ev)["Funnelchat#950"]["avisado_msg"]
    assert ok_id
    [a1] = ev.archivos   # un archivo por pasada (en las pruebas no hay espera entre envíos)
    assert a1 == {"to": GT, "file": str(Path(img).resolve()), "as": "image", "filename": "antes-despues.png",
                  "caption": "Así se ve (antes y después): el botón Guardar antes gris y ahora azul.",
                  "reply-to": ok_id, "reply-to-sender": YO}
    assert any("mandé la evidencia «antes-despues.png» citando el ✅" in x for x in out)
    db.bandeja([])
    a2 = ev.archivos[1]
    assert a2["as"] == "video" and a2["file"] == str(Path(vid).resolve()) and a2["reply-to"] == ok_id
    assert a2["caption"] == "🎥 Así se ve: el guardado completo, paso a paso." and a2["reply-to-sender"] == YO
    db.bandeja([])
    db.bandeja([])
    assert len(ev.archivos) == 2 and len(ev.envios) == 1   # nunca se repite
    p = _avisos(ev)["Funnelchat#950"]
    assert p["evidencia_enviada"] == [str(Path(img).resolve()), str(Path(vid).resolve())] and not p.get("evidencia_omitida")
    est = _est(ev)
    claves = [k for k in est["envios_hechos"] if k.startswith(f"evid:{GT}:")]   # revisión R1: por chat y archivo
    assert len(claves) == 2 and not [k for k in est.get("envios_intento") or {} if k.startswith("evid:")]
    assert len(est["envios"][GT]) == 3   # el ✅ y los dos archivos cuentan para los topes del grupo
    assert {m["MsgID"] for m in ev.msgs if m.get("MediaType")} <= set(est["propios"])   # no son «respuestas a mano»


def test_sin_evidencia_el_aviso_sale_igual_y_nada_mas(ev, en):
    en.AVISOS = ev.e.st.parent.parent / "whatsapp-jerry" / "avisar-en-prod.json"
    _promesas(ev, {})
    d = en.BASE / EID
    d.mkdir(parents=True)
    (d / "ENTREGA.json").write_text(json.dumps({"texto": "listo", "prs": [{"clave": "Funnelchat#950", "pr": PR,
                                                                          "evidencia": []}]}))   # solo backend
    en.anotar_prs(d, {"id": EID, "para": f"wa:{GT}", "quien": "Laura", "cita": "WAREP", "creado_at": int(time.time()) - 60})
    assert "evidencia" not in _avisos(ev)["Funnelchat#950"]
    _produccion(ev, titulo="[Funnelchat#950] Cambio de backend", issues=["Funnelchat#950"], pr=PR)
    for _ in range(3):
        db.bandeja([])
    assert len(ev.envios) == 1 and ev.envios[0]["texto"].startswith("✅") and not ev.archivos


def test_aviso_1a1_cita_el_aviso_y_cuenta_para_la_persona(ev):
    img = _evid(ev.e, "despues.jpg", JPG)
    ok = _avisado(ev, "super-agents#622", jid=J_MAYRA, evidencia=[{"archivo": img, "tipo": "captura", "que_muestra": "la lista"}])
    db.bandeja([])
    [a] = ev.archivos
    assert a["to"] == J_MAYRA and a["reply-to"] == ok and a["reply-to-sender"] == YO and a["as"] == "image"
    assert a["caption"] == "Así se ve: la lista."
    assert len(leer(ev.e, "dm-bandeja")["enviados"][f"wa:{J_MAYRA}"]) == 1   # tope por hora de esa persona
    assert a["file"] in _avisos(ev)["super-agents#622"]["evidencia_enviada"]


# ---------------------------------------------------------------- espera, topes y horario

def test_respeta_la_espera_entre_envios(ev, monkeypatch):
    monkeypatch.setattr(db, "WG_ENVIO_S", (90, 130))
    _avisado(ev, evidencia=[{"archivo": _evid(ev.e, "a.png"), "tipo": "antes_despues", "que_muestra": "x"}])
    est = _est(ev)
    est["ultimo_envio_at"], est["gap_s"] = int(time.time()) - 30, 100   # otro envío hace 30 s
    (ev.e.st / "wa-grupos-estado.json").write_text(json.dumps(est))
    db.bandeja([])
    assert not ev.archivos
    est = _est(ev)
    est["ultimo_envio_at"] = int(time.time()) - 200
    (ev.e.st / "wa-grupos-estado.json").write_text(json.dumps(est))
    db.bandeja([])
    assert len(ev.archivos) == 1


def test_respeta_el_tope_del_grupo_y_el_horario(ev, monkeypatch):
    _avisado(ev, evidencia=[{"archivo": _evid(ev.e, "a.png"), "tipo": "antes_despues", "que_muestra": "x"}])
    est = _est(ev)
    est.setdefault("envios", {})[GT] = [int(time.time()) - 60] * db.WG_TOPE_HORA
    (ev.e.st / "wa-grupos-estado.json").write_text(json.dumps(est))
    db.bandeja([])
    assert not ev.archivos and "evidencia_enviada" not in _avisos(ev)["Funnelchat#950"]
    est = _est(ev)
    est["envios"][GT] = []
    (ev.e.st / "wa-grupos-estado.json").write_text(json.dumps(est))
    monkeypatch.setattr(db, "AVISOS_HORAS_UTC", range(0))   # de noche: solo frena con state/avisos-con-horario (27-nov)
    (ev.e.st / "avisos-con-horario").write_text("")
    db.bandeja([])
    assert not ev.archivos
    (ev.e.st / "avisos-con-horario").unlink()
    (ev.e.st / "wa-avisos-prod-off").write_text("")
    db.bandeja([])
    assert not ev.archivos
    (ev.e.st / "wa-avisos-prod-off").unlink()
    db.bandeja([])
    assert len(ev.archivos) == 1


def test_un_aviso_de_hace_mas_de_dos_dias_no_manda_la_evidencia(ev):
    img = _evid(ev.e, "a.png")
    _avisado(ev, evidencia=[{"archivo": img, "tipo": "antes_despues", "que_muestra": "x"}], hace_s=3 * 86400)
    out = []
    db.bandeja(out)
    assert not ev.archivos
    assert _avisos(ev)["Funnelchat#950"]["evidencia_omitida"] == [{"archivo": img, "motivo": "el ✅ salió hace más de 2 días (o no sé cuándo)"}]
    assert any("no mando la evidencia «a.png»" in x and "operador" in x for x in out)


def test_grupo_fuera_de_la_lista_no_recibe_evidencia(ev):
    otro = "120363999999999999@g.us"
    _avisado(ev, jid=otro, evidencia=[{"archivo": _evid(ev.e, "a.png"), "tipo": "antes_despues", "que_muestra": "x"}])
    out = []
    db.bandeja(out)
    db.bandeja(out)
    assert not ev.archivos and sum("hay evidencia para un grupo que no está" in x for x in out) == 1


# ---------------------------------------------------------------- rutas y archivos inválidos (se vuelven a mirar al mandar)

def test_archivos_invalidos_se_saltan_con_nota_y_el_bueno_sale(ev, tmp_path, monkeypatch):
    afuera = tmp_path / "afuera.png"
    afuera.write_bytes(PNG)
    enlace = _carpeta(ev.e) / "enlace.png"
    enlace.symlink_to(afuera)
    otro_encargo = _evid(ev.e, "de-otro.png", eid="1118-090000-otro")
    grande = _carpeta(ev.e) / "grande.png"
    with grande.open("wb") as fh:
        fh.write(PNG)
        fh.truncate(5 * 1024 * 1024 + 1)
    falsa = _evid(ev.e, "falsa.png", b"#!/bin/sh\necho hola\n")
    pdf = _evid(ev.e, "informe.pdf", b"%PDF-1.4")
    oculto = _evid(ev.e, ".oculto.png")
    bueno = _evid(ev.e, "bueno.png")
    malos = [str(afuera), str(enlace), otro_encargo, str(grande), falsa, pdf, oculto, str(_carpeta(ev.e) / "no-existe.png"),
             "evidencia/relativa.png", str(_carpeta(ev.e)) + "/../evidencia/bueno.png"]
    _avisado(ev, evidencia=[{"archivo": a, "tipo": "captura", "que_muestra": "x"} for a in malos] + [
        {"archivo": bueno, "tipo": "captura", "que_muestra": "lo bueno"}])
    monkeypatch.setattr(db, "WG_EVID_MAX", 20)   # que entren todos los casos en una sola promesa
    out = []
    db.bandeja(out)
    assert [a["file"] for a in ev.archivos] == [bueno]
    om = {x["archivo"]: x["motivo"] for x in _avisos(ev)["Funnelchat#950"]["evidencia_omitida"]}
    assert om[str(afuera)] == "está fuera de la carpeta del encargo"
    assert om[str(enlace)] == "no es un archivo común (enlace simbólico o carpeta)"
    assert om[otro_encargo] == "está fuera de la carpeta del encargo"
    assert om[str(grande)].startswith("pesa 5.0 MB (tope 5 MB)")
    assert om[falsa] == "el contenido no es una imagen o un video mp4"
    assert om[pdf] == "tipo no permitido (.pdf)"
    assert om[oculto] == "es un archivo oculto"
    assert om[str(_carpeta(ev.e) / "no-existe.png")] == "no existe"
    assert om["evidencia/relativa.png"] == "la ruta no es absoluta"
    # «..» lleva al mismo archivo bueno, pero encargo.py anota la ruta real: no sale dos veces
    assert om[str(_carpeta(ev.e)) + "/../evidencia/bueno.png"] == "la ruta trae «..» o partes de más"
    assert sum("no mando la evidencia" in x for x in out) == len(malos)
    db.bandeja([])
    assert len(ev.archivos) == 1


def test_un_archivo_cambiado_por_un_enlace_despues_de_anotarlo_no_sale(ev, tmp_path):
    img = _evid(ev.e, "a.png")
    _avisado(ev, evidencia=[{"archivo": img, "tipo": "antes_despues", "que_muestra": "x"}])
    afuera = tmp_path / "secreto.png"
    afuera.write_bytes(PNG)
    os.unlink(img)
    os.symlink(afuera, img)
    db.bandeja([])
    assert not ev.archivos and _avisos(ev)["Funnelchat#950"]["evidencia_omitida"][0]["archivo"] == img


def test_carpeta_del_camino_cambiada_por_un_enlace(ev, tmp_path):
    img = _evid(ev.e, "a.png")
    _avisado(ev, evidencia=[{"archivo": img, "tipo": "antes_despues", "que_muestra": "x"}])
    carpeta = Path(img).parent
    real = tmp_path / "otra"
    shutil.move(str(carpeta), str(real))
    carpeta.symlink_to(real, target_is_directory=True)
    db.bandeja([])
    assert not ev.archivos
    assert _avisos(ev)["Funnelchat#950"]["evidencia_omitida"][0]["motivo"] == "la ruta pasa por un enlace simbólico"


# ---------------------------------------------------------------- idempotencia y fallas

def test_corte_despues_de_mandar_no_se_repite(ev, monkeypatch):
    img = _evid(ev.e, "a.png")
    _avisado(ev, evidencia=[{"archivo": img, "tipo": "antes_despues", "que_muestra": "el botón"}])
    real = db.wa_enviar_archivo

    def cortado(*a, **k):
        real(*a, **k)
        raise SystemExit("proceso cortado después de mandar")
    monkeypatch.setattr(db, "wa_enviar_archivo", cortado)
    with pytest.raises(SystemExit):
        db.bandeja([])
    assert len(ev.archivos) == 1 and [k for k in _est(ev)["envios_intento"] if k.startswith("evid:")]
    monkeypatch.setattr(db, "wa_enviar_archivo", real)
    out = []
    db.bandeja(out)
    db.bandeja(out)
    assert len(ev.archivos) == 1   # estaba en el chat: se anota, no se manda otra vez
    assert _avisos(ev)["Funnelchat#950"]["evidencia_enviada"] == [img]
    assert any("ya había salido" in x for x in out)


def test_intento_a_medias_que_no_esta_en_el_chat_no_se_repite(ev):
    img = _evid(ev.e, "a.png")
    _avisado(ev, evidencia=[{"archivo": img, "tipo": "antes_despues", "que_muestra": "el botón"}])
    est = _est(ev)
    est.setdefault("envios_intento", {})[db._wg_evid_clave(GT, img)] = int(time.time()) - 300
    (ev.e.st / "wa-grupos-estado.json").write_text(json.dumps(est))
    db.bandeja([])
    db.bandeja([])
    assert not ev.archivos
    [om] = _avisos(ev)["Funnelchat#950"]["evidencia_omitida"]
    assert "quedó a medias" in om["motivo"] and not _est(ev)["envios_intento"]


def test_envio_que_vence_no_se_repite(ev):
    img = _evid(ev.e, "a.png")
    _avisado(ev, evidencia=[{"archivo": img, "tipo": "antes_despues", "que_muestra": "el botón"}])
    llamadas = []
    ev.falla_archivo = lambda o: (llamadas.append(o), (124, {}, "timeout"))[1]
    out = []
    db.bandeja(out)
    assert any("venció" in x for x in out) and [k for k in _est(ev)["envios_intento"] if k.startswith("evid:")]
    for _ in range(3):
        db.bandeja(out)
    assert len(llamadas) == 1, "un envío que venció pudo haber salido: no se repite"
    assert "quedó a medias" in _avisos(ev)["Funnelchat#950"]["evidencia_omitida"][0]["motivo"]


def test_sin_conexion_se_reintenta_y_despues_se_deja(ev):
    img, img2 = _evid(ev.e, "a.png"), _evid(ev.e, "b.png")
    _avisado(ev, evidencia=[{"archivo": img, "tipo": "antes_despues", "que_muestra": "uno"},
                            {"archivo": img2, "tipo": "captura", "que_muestra": "dos"}])
    llamadas = []
    ev.falla_archivo = lambda o: (llamadas.append(o), (1, {"success": False, "error": "not connected"}, ""))[1]
    for _ in range(db.WG_EVID_INTENTOS):
        db.bandeja([])
    assert len(llamadas) == db.WG_EVID_INTENTOS and not ev.archivos
    p = _avisos(ev)["Funnelchat#950"]
    assert p["evidencia_fallas"][img] == db.WG_EVID_INTENTOS and p["evidencia_omitida"][0]["archivo"] == img
    ev.falla_archivo = None
    db.bandeja([])
    assert [a["file"] for a in ev.archivos] == [img2]   # el siguiente sale


def test_rechazo_con_cita_se_manda_sin_cita_y_si_no_se_deja(ev):
    img, img2 = _evid(ev.e, "a.png"), _evid(ev.e, "b.png")
    _avisado(ev, evidencia=[{"archivo": img, "tipo": "antes_despues", "que_muestra": "uno"},
                            {"archivo": img2, "tipo": "captura", "que_muestra": "dos"}])
    ev.falla_archivo = lambda o: (1, {"success": False, "error": "quoted message not found"}, "") if o.get("reply-to") else None
    out = []
    db.bandeja(out)   # revisión R7: sin la cita, en la próxima pasada (otra subida podría pasarse del tiempo de esta)
    assert not ev.archivos and _avisos(ev)["Funnelchat#950"]["evidencia_sin_cita"] == [img]
    assert any("la mando sin la cita en la próxima pasada" in x for x in out)
    assert not [k for k in _est(ev).get("envios_intento") or {} if k.startswith("evid:")]
    db.bandeja([])
    [a] = ev.archivos
    assert a["file"] == img and "reply-to" not in a and "reply-to-sender" not in a
    ev.falla_archivo = lambda o: (1, {"success": False, "error": "media rejected"}, "")
    out = []
    db.bandeja(out)
    db.bandeja(out)
    assert len(ev.archivos) == 1
    om = _avisos(ev)["Funnelchat#950"]["evidencia_omitida"]
    assert om[0]["archivo"] == img2 and "WhatsApp no lo aceptó" in om[0]["motivo"]


def test_servicio_caido_no_intenta(ev):
    _avisado(ev, evidencia=[{"archivo": _evid(ev.e, "a.png"), "tipo": "antes_despues", "que_muestra": "x"}])
    ev.svc.kill()
    ev.svc.wait()
    for _ in range(db.WG_EVID_INTENTOS + 1):
        db.bandeja([])
    assert not ev.archivos and not [k for k in (_est(ev).get("envios_intento") or {}) if k.startswith("evid:")]
    p = _avisos(ev)["Funnelchat#950"]   # el servicio caído no gasta intentos: sigue pendiente
    assert "evidencia_fallas" not in p and "evidencia_omitida" not in p and "evidencia_enviada" not in p


def test_en_seco_solo_dice_lo_que_haria(ev, monkeypatch, capsys):
    import fischer_discord as fd
    for n in ("api", "leer", "estado", "actualizar", "actualizar_spec", "post_file", "registrar_dm"):
        monkeypatch.setattr(fd, n, getattr(fd, n))
    _avisado(ev, evidencia=[{"archivo": _evid(ev.e, "a.png"), "tipo": "antes_despues", "que_muestra": "el botón"}])
    antes = {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in ev.e.st.parent.parent.rglob("*") if p.is_file() and not p.is_symlink()}
    monkeypatch.setattr(sys, "argv", ["dm_bandeja.py", "--en-seco", "--sin-modelo"])
    db.main()
    salida = capsys.readouterr().out
    assert {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in ev.e.st.parent.parent.rglob("*")
            if p.is_file() and not p.is_symlink()} == antes
    assert not ev.archivos and "[seco] haría: WhatsApp (imagen) al grupo 120363000000000307@g.us citando" in salida
    assert "a.png «Así se ve (antes y después): el botón.»" in salida


# ---------------------------------------------------------------- encargo.py: anotar_prs, REGLAS y antes-despues

def _entrega(en, evidencia, eid=EID, clave="Funnelchat#950", pr=PR):
    d = en.BASE / eid
    d.mkdir(parents=True, exist_ok=True)
    (d / "ENTREGA.json").write_text(json.dumps({"texto": "listo", "prs": [{"clave": clave, "pr": pr, "evidencia": evidencia}]}))
    return d


def _st(eid=EID):
    return {"id": eid, "para": f"wa:{GT}", "quien": "Laura", "cita": "WAREP", "creado_at": int(time.time()) - 60}


def test_anotar_prs_valida_la_evidencia(en, tmp_path):
    d = en.BASE / EID / "evidencia"
    d.mkdir(parents=True)
    for n, datos in (("a.png", PNG), ("b.webp", b"RIFF\x00\x00\x00\x00WEBP" + b"\x00" * 20), ("c.mp4", MP4), ("d.jpg", JPG),
                     ("e.png", PNG), ("x.pdf", b"%PDF")):
        (d / n).write_bytes(datos)
    afuera = tmp_path / "afuera.png"
    afuera.write_bytes(PNG)
    (d / "enlace.png").symlink_to(afuera)
    ev = [{"archivo": "evidencia/a.png", "tipo": "video", "que_muestra": "uno\n\x07con\tsaltos " + "x" * 300},
          {"archivo": str(d / "x.pdf"), "tipo": "captura"}, {"archivo": str(d / "enlace.png")}, {"archivo": str(afuera)},
          {"archivo": str(d / ".." / ".." / ".." / "afuera.png")}, {"archivo": str(d / "c.mp4"), "tipo": "captura"},
          {"archivo": str(d / "a.png")}, {"archivo": str(d / "b.webp"), "tipo": "antes_despues"}, {"archivo": str(d / "d.jpg")},
          {"archivo": str(d / "e.png")}, "no es un objeto"]
    _entrega(en, ev)
    hechos = en.anotar_prs(en.BASE / EID, _st())
    p = json.loads(en.AVISOS.read_text())["Funnelchat#950"]
    r = str((d).resolve())
    assert p["evidencia"] == [{"archivo": f"{r}/a.png", "tipo": "captura", "que_muestra": "uno con saltos " + "x" * 185},
                              {"archivo": f"{r}/c.mp4", "tipo": "video", "que_muestra": ""},
                              {"archivo": f"{r}/b.webp", "tipo": "antes_despues", "que_muestra": ""}]   # 3 como mucho
    assert p["evidencia_de_encargo"] == EID
    assert "evidencia descartada" in hechos[-1] and "x.pdf" in hechos[-1] and "enlace.png" in hechos[-1]


def test_anotar_prs_no_pisa_evidencia_ya_mandada_ni_la_de_otro_pr(en):
    img = en.BASE / EID / "evidencia" / "a.png"
    img.parent.mkdir(parents=True)
    img.write_bytes(PNG)
    en.AVISOS.write_text(json.dumps({
        "Funnelchat#950": {"jid": GT, "estado": "pendiente", "pr_monorepo": PR, "evidencia": [{"archivo": "/x/viejo.png"}],
                           "evidencia_enviada": ["/x/viejo.png"]},
        "Funnelchat#951": {"jid": GT, "estado": "pendiente", "pr_monorepo": "https://github.com/Funnelchat20/Funnelchat/pull/1"},
        "Funnelchat#952": {"jid": GT, "estado": "pendiente", "pr_monorepo": PR + "/"}}))
    for c in ("Funnelchat#950", "Funnelchat#951", "Funnelchat#952"):
        _entrega(en, [{"archivo": str(img), "tipo": "antes_despues", "que_muestra": "x"}], clave=c)
        en.anotar_prs(en.BASE / EID, _st())
    av = json.loads(en.AVISOS.read_text())
    assert av["Funnelchat#950"]["evidencia"] == [{"archivo": "/x/viejo.png"}]
    assert "evidencia" not in av["Funnelchat#951"]
    assert av["Funnelchat#952"]["evidencia"][0]["archivo"] == str(img.resolve())


def test_los_topes_de_encargo_y_de_la_bandeja_son_los_mismos(en):
    assert en.EVID_EXT == {ext: tope for ext, (_, tope) in db.WG_EVID_EXT.items()} and en.EVID_MAX == db.WG_EVID_MAX


def test_reglas_de_encargo_piden_la_evidencia_en_el_entorno_de_pruebas(en):
    r = " ".join(en.REGLAS.split())
    assert "Ármala SOLO en el entorno de pruebas (usuarios de prueba; nunca producción ni datos de clientes)" in r
    assert "~/pipeline/qa/qa-record.sh" in r and "python3 ~/pipeline/encargo.py antes-despues" in r
    assert "«ANTES (main)» y «DESPUÉS»" in r and "60 s como mucho" in r and "Solo backend (nada visible): sin evidencia" in r
    assert '"evidencia": [{"archivo": "<ruta absoluta dentro de esta carpeta>", "tipo": "antes_despues|video|captura"' in r
    assert "el aviso sale igual sin ella" in r


def _ffmpeg(*args):
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", *args], check=True, capture_output=True, timeout=120)


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="sin ffmpeg")
def test_antes_despues_con_imagenes_y_con_videos(tmp_path):
    a, b = tmp_path / "antes.png", tmp_path / "despues.png"
    _ffmpeg("-f", "lavfi", "-i", "color=c=gray:s=683x384", "-frames:v", "1", str(a))
    _ffmpeg("-f", "lavfi", "-i", "color=c=blue:s=683x384", "-frames:v", "1", str(b))
    sal = tmp_path / "evidencia" / "antes-despues.png"
    r = subprocess.run([sys.executable, str(AQUI / "encargo.py"), "antes-despues", f"--antes={a}", f"--despues={b}",
                        f"--salida={sal}"], capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stderr
    cab = sal.read_bytes()[:24]
    ancho, alto = int.from_bytes(cab[16:20], "big"), int.from_bytes(cab[20:24], "big")
    assert cab[:8] == b"\x89PNG\r\n\x1a\n" and alto == 800 + 64 and ancho > 2 * 1400   # lado a lado, rotuladas
    assert 0 < sal.stat().st_size <= 5 * 1024 * 1024
    va, vb = tmp_path / "main.mp4", tmp_path / "rama.mp4"
    for v, c in ((va, "red"), (vb, "green")):
        _ffmpeg("-f", "lavfi", "-i", f"color=c={c}:s=640x360:d=2:r=15", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(v))
    salv = tmp_path / "evidencia" / "flujo.mp4"
    r = subprocess.run([sys.executable, str(AQUI / "encargo.py"), "antes-despues", f"--antes={va}", f"--despues={vb}",
                        f"--salida={salv}"], capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stderr
    assert salv.read_bytes()[4:8] == b"ftyp" and 0 < salv.stat().st_size <= 16 * 1024 * 1024
    d = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(salv)],
                       capture_output=True, text=True).stdout.strip()
    if d:
        assert 3.5 <= float(d) <= 61   # los dos seguidos (2 s + 2 s), nunca más de 60 s
    r = subprocess.run([sys.executable, str(AQUI / "encargo.py"), "antes-despues", f"--antes={a}", f"--despues={b}",
                        f"--salida={tmp_path / 'x.gif'}"], capture_output=True, text=True, timeout=60)
    assert r.returncode != 0 and ".png o .jpg" in r.stderr


# ---------------------------------------------------------------- revisión (18-nov): R1, R6, R7, R8 y R10

def test_r1_el_mismo_archivo_en_dos_promesas_del_mismo_aviso_sale_una_vez(ev):
    """Un PR que cierra dos reportes con el mismo ✅ y el agente repitió la evidencia en las dos entradas de «prs»."""
    img = _evid(ev.e, "antes-despues.png")
    x = [{"archivo": img, "tipo": "antes_despues", "que_muestra": "el botón"}]
    ok = _avisado(ev, "Funnelchat#950", evidencia=x)
    _avisado(ev, "Funnelchat#951", evidencia=x, avisado_msg=ok)
    for _ in range(4):
        db.bandeja([])
    [a] = ev.archivos
    assert a["file"] == img and a["reply-to"] == ok
    av = _avisos(ev)
    assert av["Funnelchat#950"]["evidencia_enviada"] == [img] and av["Funnelchat#951"]["evidencia_enviada"] == [img]
    assert not av["Funnelchat#950"].get("evidencia_omitida") and not av["Funnelchat#951"].get("evidencia_omitida")
    [reg] = [h for k, h in _est(ev)["envios_hechos"].items() if k.startswith("evid:")]
    assert reg["archivo"] == img and reg["jid"] == GT


def test_r1_el_mismo_archivo_en_dos_chats_sale_en_cada_uno(ev):
    img = _evid(ev.e, "a.png")
    x = [{"archivo": img, "tipo": "antes_despues", "que_muestra": "el botón"}]
    _avisado(ev, "Funnelchat#950", evidencia=x)
    _avisado(ev, "super-agents#622", jid=J_MAYRA, evidencia=x)
    for _ in range(3):
        db.bandeja([])
    assert sorted(a["to"] for a in ev.archivos) == sorted([GT, J_MAYRA])


def test_r6_en_el_grupo_del_equipo_la_evidencia_deja_un_mensaje_libre(ev):
    (ev.e.st / "wa-grupos.json").write_text(json.dumps({"grupos": {
        GT: {"nombre": "Chat Funnelchat (temporal)", "modo": "reportes"}, GE: {"nombre": "FUNNELCHAT - EQUIPO🎖️", "modo": "equipo"}}}))
    imgs = [_evid(ev.e, f"{n}.png") for n in "abc"]
    _avisado(ev, "Funnelchat#960", jid=GE, evidencia=[{"archivo": a, "tipo": "captura", "que_muestra": n} for a, n in zip(imgs, "abc")])
    est = _est(ev)
    est.setdefault("envios", {})[GE] = [int(time.time()) - 7200]   # el ✅ (uno de los WG_EQUIPO_DIA del día)
    (ev.e.st / "wa-grupos-estado.json").write_text(json.dumps(est))
    for _ in range(4):
        db.bandeja([])
    assert [a["file"] for a in ev.archivos] == imgs[:2]   # ✅ + 2 archivos = 3 de 4: el último queda libre
    assert len(_est(ev)["envios"][GE]) == db.WG_EQUIPO_DIA - db.WG_EVID_EQUIPO_LIBRES
    assert db._wg_puede_enviar(ctx(), GE) == (True, "")   # el ✅ de otra promesa todavía entra hoy
    p = _avisos(ev)["Funnelchat#960"]
    assert p["evidencia_enviada"] == imgs[:2] and not p.get("evidencia_omitida")   # el tercero espera (hasta 2 días)


def test_r7_la_subida_no_pasa_el_tiempo_de_la_pasada(ev, monkeypatch):
    _avisado(ev, evidencia=[{"archivo": _evid(ev.e, "a.png"), "tipo": "antes_despues", "que_muestra": "x"}])
    monkeypatch.setattr(db, "WG_EVID_PASADA_S", 30)   # quedan menos de WG_EVID_MIN_S: no arranca
    db.bandeja([])
    assert not ev.archivos and not [k for k in _est(ev).get("envios_intento") or {} if k.startswith("evid:")]
    p = _avisos(ev)["Funnelchat#950"]
    assert "evidencia_omitida" not in p and "evidencia_fallas" not in p
    tiempos, orig = [], db._wacli

    def mide(args, escribe=False, timeout=60):
        if [str(x) for x in args[:2]] == ["send", "file"]:
            tiempos.append(timeout)
        return orig(args, escribe, timeout)
    monkeypatch.setattr(db, "_wacli", mide)
    monkeypatch.setattr(db, "WG_EVID_PASADA_S", 100)   # el timeout es lo que queda de la pasada (menos que WG_EVID_TIMEOUT)
    db.bandeja([])
    assert len(ev.archivos) == 1 and len(tiempos) == 1 and db.WG_EVID_MIN_S <= tiempos[0] <= 100 < db.WG_EVID_TIMEOUT


def test_r8_falla_de_conexion_que_si_llego_no_se_repite(ev):
    img = _evid(ev.e, "a.png")
    ok = _avisado(ev, evidencia=[{"archivo": img, "tipo": "antes_despues", "que_muestra": "el botón"}])
    llamadas = []
    ev.falla_archivo = lambda o: (llamadas.append(o), (1, {"success": False, "error": "websocket: connection closed"}, ""))[1]
    out = []
    db.bandeja(out)
    p = _avisos(ev)["Funnelchat#950"]
    assert p["evidencia_reintentar"] == [img] and p["evidencia_fallas"][img] == 1
    assert [k for k in _est(ev)["envios_intento"] if k.startswith("evid:")], "queda el intento: se busca antes de repetir"
    pie = llamadas[0]["caption"]   # WhatsApp sí lo recibió y aparece en el chat después del corte
    ev.msg(GT, pie, de_mi=True, hace_s=0, chat=GT, media="image", MediaCaption=pie, quoted_msg_id=ok)
    ev.falla_archivo = None
    db.bandeja(out)
    db.bandeja(out)
    assert len(llamadas) == 1 and not ev.archivos, "estaba en el chat: no se manda otra vez"
    p = _avisos(ev)["Funnelchat#950"]
    assert p["evidencia_enviada"] == [img] and "evidencia_reintentar" not in p and not p.get("evidencia_omitida")
    assert any("ya había salido" in x for x in out)


def test_r8_un_envio_que_vencio_sigue_sin_repetirse_aunque_antes_fallara_la_conexion(ev):
    img = _evid(ev.e, "a.png")
    _avisado(ev, evidencia=[{"archivo": img, "tipo": "antes_despues", "que_muestra": "el botón"}])
    fallas = iter([(1, {"success": False, "error": "not connected"}, ""), (124, {}, "timeout")])
    llamadas = []
    ev.falla_archivo = lambda o: (llamadas.append(o), next(fallas))[1]
    for _ in range(4):
        db.bandeja([])
    assert len(llamadas) == 2 and not ev.archivos   # conexión → se reintenta; venció → no se repite
    p = _avisos(ev)["Funnelchat#950"]
    assert "quedó a medias" in p["evidencia_omitida"][0]["motivo"] and "evidencia_reintentar" not in p


def test_r10_un_enlace_duro_no_sale(ev, en):
    media = ev.e.st.parent.parent / "whatsapp-jerry" / "media" / "de-otro-chat.png"
    media.parent.mkdir(parents=True, exist_ok=True)
    media.write_bytes(PNG)
    duro = _carpeta(ev.e) / "duro.png"
    os.link(media, duro)
    _avisado(ev, evidencia=[{"archivo": str(duro), "tipo": "captura", "que_muestra": "x"}])
    db.bandeja([])
    assert not ev.archivos
    assert _avisos(ev)["Funnelchat#950"]["evidencia_omitida"][0]["motivo"] == "es un enlace duro (el archivo tiene otro nombre fuera)"
    d = en.BASE / "1118-110000-duro"
    (d / "evidencia").mkdir(parents=True)
    os.link(media, d / "evidencia" / "duro.png")
    ok, fuera = en.evidencia_valida(d, [{"archivo": "evidencia/duro.png", "tipo": "captura"}])
    assert ok == [] and fuera == ["duro.png: es un enlace duro"]


def test_r10_reglas_piden_salidas_distintas_para_main_y_la_rama(en):
    r = " ".join(en.REGLAS.split())
    assert "Usa una <salida> distinta para cada lado (<esta carpeta>/evidencia/main y <esta carpeta>/evidencia/rama)" in r
    assert "qa-record.sh borra los .png y el demo.mp4 de su <salida>" in r
    assert "--antes <esta carpeta>/evidencia/main/demo.mp4 --despues <esta carpeta>/evidencia/rama/demo.mp4" in r
