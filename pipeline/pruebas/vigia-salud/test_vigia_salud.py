"""23-nov (alarmas): vigia-salud.py, el vigía de las fotos de los VPS y de los vigilantes que fallan en silencio.
Todo en una carpeta temporal: los avisos van a una lista (nada sale a Discord)."""
import importlib.util
import json
import os
import time
from pathlib import Path

import pytest

AQUI = Path(__file__).resolve().parent
AHORA = 1795460000.0   # 23-11-2026 ~18:53 UTC
H = 3600


def _iso(t):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(t))


@pytest.fixture
def vs(tmp_path, monkeypatch):
    sp = importlib.util.spec_from_file_location("vigia_salud_prueba", AQUI / "vigia-salud.py")
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    m._rutas(tmp_path)
    m.FLOTA_D.mkdir(parents=True)
    (m.PIPE / "logs").mkdir()
    m.SECO = False
    m.VIGILANTES = []   # cada prueba arma su tabla
    m.enviados = []

    def avisar(texto, mencion=True):
        if getattr(m, "falla_discord", False):
            return False
        m.enviados.append((texto, mencion))
        return True
    monkeypatch.setattr(m, "avisar", avisar)
    monkeypatch.setattr(m.time, "time", lambda: m.ahora)
    m.ahora = AHORA
    m.REPARTO_F.write_text(json.dumps({"principal": "jerry-2", "repos": {"accounts": "jerry-3", "conversations": "jerry-4"},
                                       "resto": "jerry-2"}))
    return m


def foto(m, host, edad, campo="ts"):
    d = {"vps": host, "host": host, campo: int(m.ahora - edad)}
    (m.FLOTA_D / f"{host}.json").write_text(json.dumps(d))


def pasada(m, frescas=None):
    """Una corrida de main(). frescas=(hosts…): antes, deja la foto de esos VPS al día (las pruebas que adelantan el reloj)."""
    for h in frescas or ():
        foto(m, h, 10)
    m.main()
    return json.loads(m.EST_F.read_text())


TRES = ("jerry-2", "jerry-3", "jerry-4")


# ───────────────────────────── (a) fotos ─────────────────────────────

def test_fotos_frescas_no_avisan(vs):
    for h in ("jerry-2", "jerry-3", "jerry-4"):
        foto(vs, h, 40)
    est = pasada(vs)
    assert vs.enviados == []
    assert est["fotos"] == {}


def test_foto_vieja_un_p1_por_incidente_y_volvio(vs):
    foto(vs, "jerry-2", 30)
    foto(vs, "jerry-3", 30, campo="recibido")   # los satélites traen «recibido» de hermes
    foto(vs, "jerry-4", 11 * 60)
    pasada(vs)
    assert len(vs.enviados) == 1
    txt, mencion = vs.enviados[0]
    assert mencion is True and "vps3 (jerry-4)" in txt and "11 min" in txt and "ssh vps3" in txt
    assert "jerry-3" not in txt and "todos a la vez" not in txt
    vs.ahora += 5 * 60    # sigue caído: no repite
    pasada(vs, ("jerry-2", "jerry-3"))
    vs.ahora += 38 * H
    pasada(vs, ("jerry-2", "jerry-3"))
    assert len(vs.enviados) == 1
    foto(vs, "jerry-4", 20)   # volvió
    est = pasada(vs, ("jerry-2", "jerry-3"))
    assert len(vs.enviados) == 2
    txt, mencion = vs.enviados[1]
    assert mencion is False and "Volvió la foto de vps3 (jerry-4)" in txt and "38 h 16 min" in txt
    assert est["fotos"] == {}
    foto(vs, "jerry-4", 12 * 60)   # incidente nuevo: aviso nuevo
    pasada(vs, ("jerry-2", "jerry-3"))
    assert len(vs.enviados) == 3 and vs.enviados[2][1] is True


def test_foto_de_10_min_justos_no_avisa(vs):
    for h in ("jerry-2", "jerry-3"):
        foto(vs, h, 10)
    foto(vs, "jerry-4", 10 * 60)
    pasada(vs)
    assert vs.enviados == []


def test_vps_del_reparto_sin_archivo_es_p1(vs):
    foto(vs, "jerry-2", 10)
    foto(vs, "jerry-3", 10)
    pasada(vs)
    (txt, mencion), = vs.enviados
    assert mencion and "no hay foto" in txt and "state/flota/jerry-4.json" in txt


def test_todas_viejas_apunta_a_hermes(vs):
    for h in ("jerry-2", "jerry-3", "jerry-4"):
        foto(vs, h, 20 * 60)
    pasada(vs)
    (txt, _), = vs.enviados
    assert "todos a la vez" in txt and txt.count("sin foto hace") == 3


def test_foto_ilegible_usa_la_hora_del_archivo(vs):
    foto(vs, "jerry-2", 10)
    foto(vs, "jerry-3", 10)
    f = vs.FLOTA_D / "jerry-4.json"
    f.write_text("{cortado")
    os.utime(f, (vs.ahora - 30, vs.ahora - 30))
    pasada(vs)
    assert vs.enviados == []
    os.utime(f, (vs.ahora - 3600, vs.ahora - 3600))
    pasada(vs)
    assert len(vs.enviados) == 1 and "vps3" in vs.enviados[0][0]


def test_aviso_que_no_sale_se_reintenta(vs):
    foto(vs, "jerry-2", 10)
    foto(vs, "jerry-3", 10)
    foto(vs, "jerry-4", 30 * 60)
    vs.falla_discord = True
    est = pasada(vs)
    assert vs.enviados == [] and not est["fotos"]["jerry-4"].get("avisado")
    vs.falla_discord = False
    vs.ahora += 300
    est = pasada(vs, ("jerry-2", "jerry-3"))
    assert len(vs.enviados) == 1 and est["fotos"]["jerry-4"]["avisado"]


def test_flota_ignorar_y_host_nuevo(vs):
    for h in ("jerry-2", "jerry-3", "jerry-4"):
        foto(vs, h, 10)
    foto(vs, "jerry-5", 5 * H)   # un VPS con foto aunque no esté en el reparto también se mira
    pasada(vs)
    assert len(vs.enviados) == 1 and "jerry-5" in vs.enviados[0][0]
    vs.TABLA_F.write_text(json.dumps({"flota_ignorar": ["jerry-5"]}))
    est = pasada(vs)
    assert "jerry-5" not in est["fotos"] and len(vs.enviados) == 1


# ───────────────────────────── (b) vigilantes ─────────────────────────────

def vig_estado(m, desde, n=1285):
    m.VIGILANTES = [{"nombre": "salud-mensajeria", "que": "mensajería", "estado": "state/salud-mensajeria.json",
                     "fallas": ["_falla", "_zapi_falla"], "log": "logs/salud-mensajeria.log"}]
    est = {"senales": {}, "_ultima": "x"}
    if desde is not None:
        est["_falla"] = {"desde": time.strftime("%Y-%m-%dT%H:%M+00:00", time.gmtime(desde)), "n": n}
    (m.ST / "salud-mensajeria.json").write_text(json.dumps(est))
    (m.PIPE / "logs" / "salud-mensajeria.log").write_text(
        f"{_iso(m.ahora - 60)} no pude leer insights: HTTP 401 en https://x/api?token=SECRETO123: No autenticado\n")


def fotos_ok(m):
    for h in ("jerry-2", "jerry-3", "jerry-4"):
        foto(m, h, 10)


def test_estado_con_falla_de_mas_de_24h_avisa_una_vez_por_dia(vs):
    fotos_ok(vs)
    vig_estado(vs, vs.ahora - 26 * 24 * H)
    pasada(vs)
    (txt, mencion), = vs.enviados
    assert mencion is False and "salud-mensajeria" in txt and "1.285 corridas" in txt and "26 días" in txt
    assert "HTTP 401" in txt and "SECRETO123" not in txt and "token=***" in txt
    vs.ahora += 23 * H
    pasada(vs, TRES)
    assert len(vs.enviados) == 1
    vs.ahora += 1 * H
    pasada(vs, TRES)
    assert len(vs.enviados) == 2 and "salud-mensajeria" in vs.enviados[1][0]


def test_falla_de_menos_de_24h_no_avisa_pero_sale_en_el_reporte(vs):
    fotos_ok(vs)
    vig_estado(vs, vs.ahora - 5 * H)
    est = pasada(vs)
    assert vs.enviados == [] and "salud-mensajeria" in est["vigilantes"]
    r = vs.seccion_reporte(vs.ahora)
    assert r["fallando"] == [] and any("salud-mensajeria: hace 5 h" in l for l in r["lineas"])


def test_volvio_a_funcionar(vs):
    fotos_ok(vs)
    vig_estado(vs, vs.ahora - 30 * H)
    pasada(vs)
    vig_estado(vs, None)   # salud-mensajeria sacó su _falla
    vs.ahora += 300
    est = pasada(vs, TRES)
    assert len(vs.enviados) == 2
    txt, mencion = vs.enviados[1]
    assert "Volvió a funcionar: salud-mensajeria" in txt and mencion is False
    assert est["vigilantes"] == {}


def test_volvio_sin_haber_avisado_no_dice_nada(vs):
    fotos_ok(vs)
    vig_estado(vs, vs.ahora - 2 * H)
    pasada(vs)
    vig_estado(vs, None)
    est = pasada(vs)
    assert vs.enviados == [] and est["vigilantes"] == {}


def log(m, nombre, lineas):
    (m.PIPE / "logs" / f"{nombre}.log").write_text("\n".join(lineas) + "\n")


def test_log_con_ok_va_desde_la_primera_falla_despues_del_ultimo_ok(vs):
    fotos_ok(vs)
    vs.VIGILANTES = [{"nombre": "agenda-jerry", "log": "logs/agenda-jerry.log", "falla": r"todavía no hay sesión",
                      "ok": r"calendario leído:"}]
    t0 = vs.ahora - 6 * 24 * H
    log(vs, "agenda-jerry", [f"{_iso(t0 - 600)} calendario leído: 1 calendario(s)"]
        + [f"{_iso(t0 + i * 600)} todavía no hay sesión de Jerry: no hago nada" for i in range(6 * 144)])
    pasada(vs)
    (txt, _), = vs.enviados
    assert "agenda-jerry" in txt and "6 días" in txt and "864 líneas de falla" in txt
    log(vs, "agenda-jerry", [f"{_iso(t0)} todavía no hay sesión de Jerry", f"{_iso(vs.ahora - 60)} calendario leído: 2"])
    vs.ahora += 300
    est = pasada(vs, TRES)
    assert est["vigilantes"] == {} and "Volvió a funcionar: agenda-jerry" in vs.enviados[-1][0]


def test_log_sin_ok_racha_sin_huecos(vs):
    fotos_ok(vs)
    vs.VIGILANTES = [{"nombre": "sentry-activo", "log": "logs/sentry-activo.log", "falla": r"no pude relanzar su encargo \("}]
    t0 = vs.ahora - 30 * H
    lineas = []
    for i in range(61):   # una corrida cada 30 min, con líneas buenas en el medio
        t = t0 + i * 1800
        lineas += [f"{_iso(t)} X-1: el encargo espera turno", f"{_iso(t)} X-1: no pude relanzar su encargo (TypeError: y); sigo"]
    log(vs, "sentry-activo", lineas)
    pasada(vs)
    assert len(vs.enviados) == 1 and "falla hace 30 h" in vs.enviados[0][0].lower()


def test_log_sin_ok_con_hueco_o_falla_vieja_no_cuenta(vs):
    fotos_ok(vs)
    vs.VIGILANTES = [{"nombre": "prod-mono", "log": "logs/prod-mono.log", "falla": r"no pude leer los deploys"}]
    viejas = [f"{_iso(vs.ahora - 40 * H + i * 600)} #1: no pude leer los deploys de nova: HTTP 404" for i in range(60)]
    nuevas = [f"{_iso(vs.ahora - 5 * H + i * 600)} #1: no pude leer los deploys de nova: HTTP 404" for i in range(30)]
    log(vs, "prod-mono", viejas + nuevas)   # hueco de ~25 h: la racha actual es de 5 h
    est = pasada(vs)
    assert vs.enviados == [] and vs.ahora - est["vigilantes"]["prod-mono"]["desde"] == 5 * H
    log(vs, "prod-mono", viejas)   # la última falla es de hace 30 h: ya no falla
    est = pasada(vs)
    assert est["vigilantes"] == {}


def test_lineas_sin_hora_son_de_la_ultima_que_la_tuvo(vs):
    fotos_ok(vs)
    vs.VIGILANTES = [{"nombre": "x", "log": "logs/x.log", "falla": r"Traceback \(most recent call last\)"}]
    lineas = []
    for i in range(50):
        t = vs.ahora - 25 * H + i * 1800
        lineas += [f"{_iso(t)} empiezo", "Traceback (most recent call last):", '  File "x.py", line 1', "KeyError: 'a'"]
    log(vs, "x", ["Traceback (most recent call last):"] + lineas)   # la primera, sin hora previa: no cuenta
    pasada(vs)
    assert len(vs.enviados) == 1 and "falla hace 25 h" in vs.enviados[0][0].lower()


def test_hora_de_las_lineas(vs):
    assert vs.hora_linea("2026-11-23 18:42:29 x") == vs.hora_linea("2026-11-23T18:42:29+00:00 x") == 1795459349.0
    assert vs.hora_linea("2026-11-23T18:42:29 x") == 1795459349.0
    assert vs.hora_linea("2026-11-23T13:42:29-05:00 x") == 1795459349.0
    assert vs.hora_linea("[vigía] 0 commit(s)") is None and vs.hora_linea("") is None


def test_cola_de_un_log_grande_avisa_que_puede_venir_de_antes(vs):
    fotos_ok(vs)
    vs.COLA_BYTES = 4096   # ~100 líneas de las 200: unas 50 h de las 100
    vs.VIGILANTES = [{"nombre": "x", "log": "logs/x.log", "falla": "falla", "ok": "bien"}]
    log(vs, "x", [f"{_iso(vs.ahora - 100 * H + i * 1800)} falla número {i:04d}" for i in range(200)])
    pasada(vs)
    (txt, _), = vs.enviados
    assert "puede venir de antes" in txt and "Falla hace 2 días" in txt
    vs.COLA_BYTES = 1 << 20   # leído entero: la racha es exacta
    vs.ahora += 300
    est = pasada(vs, TRES)
    assert "puede venir de antes" not in est["vigilantes"]["x"]["motivo"]


def test_silencio_estado_que_no_cambia(vs):
    fotos_ok(vs)
    vs.VIGILANTES = [{"nombre": "vigia-prod", "estado": "state/vigia-prod.json", "silencio_h": 0.5}]
    f = vs.ST / "vigia-prod.json"
    f.write_text("{}")
    os.utime(f, (vs.ahora - 600, vs.ahora - 600))
    est = pasada(vs)
    assert est["vigilantes"] == {}
    os.utime(f, (vs.ahora - 25 * H, vs.ahora - 25 * H))
    pasada(vs)
    (txt, _), = vs.enviados
    assert "vigia-prod" in txt and "no corre" in txt


def test_silencio_archivo_que_no_existe(vs):
    fotos_ok(vs)
    vs.VIGILANTES = [{"nombre": "nuevo", "log": "logs/nuevo.log", "falla": "x", "silencio_h": 1}]
    est = pasada(vs)
    assert "no existe logs/nuevo.log" in est["vigilantes"]["nuevo"]["motivo"] and vs.enviados == []
    vs.ahora += 25 * H   # el «desde» queda el de la primera vez que lo vio
    pasada(vs, TRES)
    assert len(vs.enviados) == 1 and "nuevo" in vs.enviados[0][0]


def test_tabla_extra_suma_y_calla(vs):
    fotos_ok(vs)
    vig_estado(vs, vs.ahora - 30 * H)
    log(vs, "otro", [f"{_iso(vs.ahora - 26 * H + i * 600)} no pude" for i in range(156)])
    vs.TABLA_F.write_text(json.dumps({"vigilantes": [
        {"nombre": "salud-mensajeria", "callar_hasta": "2026-12-01"},
        {"nombre": "otro", "log": "logs/otro.log", "falla": "no pude"},
        {"sin": "nombre"}]}))
    pasada(vs)
    (txt, _), = vs.enviados
    assert "otro" in txt and "salud-mensajeria" not in txt
    r = vs.seccion_reporte(vs.ahora)
    assert any("salud-mensajeria" in l and "(callado)" in l for l in r["lineas"])
    assert set(r["fallando"]) == {"salud-mensajeria", "otro"}


def test_un_vigilante_roto_no_tapa_a_los_demas(vs):
    fotos_ok(vs)
    vig_estado(vs, vs.ahora - 30 * H)
    vs.VIGILANTES = [{"nombre": "malo", "log": "logs/x.log", "falla": "(sin cerrar"}] + vs.VIGILANTES
    (vs.PIPE / "logs" / "x.log").write_text("x\n")
    pasada(vs)
    assert len(vs.enviados) == 1 and "salud-mensajeria" in vs.enviados[0][0]


def test_vigilante_que_no_se_puede_revisar_no_volvio_y_el_que_sale_de_la_tabla_se_olvida(vs):
    fotos_ok(vs)
    vig_estado(vs, vs.ahora - 30 * H)
    pasada(vs)
    assert len(vs.enviados) == 1
    vs.TABLA_F.write_text(json.dumps({"vigilantes": [{"nombre": "salud-mensajeria", "falla": "(sin cerrar"}]}))
    vs.ahora += 300
    est = pasada(vs, TRES)
    assert len(vs.enviados) == 1 and est["vigilantes"]["salud-mensajeria"]["avisado"]
    vs.TABLA_F.write_text("{}")
    vs.VIGILANTES = []
    vs.ahora += 300
    est = pasada(vs, TRES)
    assert len(vs.enviados) == 1 and est["vigilantes"] == {}


def test_interruptor_off(vs):
    foto(vs, "jerry-4", 5 * H)
    vs.OFF_F.write_text("")
    vs.main()
    assert vs.enviados == [] and not vs.EST_F.exists()


def test_seco_no_guarda_ni_toma_candado(vs, capsys):
    foto(vs, "jerry-4", 5 * H)
    vs.SECO = True
    vs.main()
    assert not vs.EST_F.exists() and not (vs.ST / "vigia-salud.lock").exists()
    assert "fotos:" in capsys.readouterr().out


def test_avisar_real_en_seco_imprime(tmp_path, capsys):
    sp = importlib.util.spec_from_file_location("vigia_salud_avisar", AQUI / "vigia-salud.py")
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    m._rutas(tmp_path)
    m.SECO = True
    assert m.avisar("hola", mencion=True) is True
    assert "[seco, con mención] hola" in capsys.readouterr().out


def test_avisar_real_usa_infra_y_mencion(tmp_path, monkeypatch):
    import sys
    import types
    sp = importlib.util.spec_from_file_location("vigia_salud_avisar2", AQUI / "vigia-salud.py")
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    m._rutas(tmp_path)
    m.ST.mkdir(parents=True)
    (m.ST / "discord-channels.json").write_text(json.dumps({"infra": "C_INFRA"}))
    posts = []
    fd = types.SimpleNamespace(post=lambda ch, t, mention=None: posts.append((ch, t, mention)),
                               leer=lambda n: {"approver": "U_JUAN"} if n == "specs" else {})
    monkeypatch.setitem(sys.modules, "fischer_discord", fd)
    assert m.avisar("p1", mencion=True) and m.avisar("p2", mencion=False)
    assert posts == [("C_INFRA", "p1", "U_JUAN"), ("C_INFRA", "p2", None)]
    fd.post = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("sin red"))
    assert m.avisar("x") is False


def test_tabla_de_fabrica_es_valida():
    import re
    sp = importlib.util.spec_from_file_location("vigia_salud_tabla", AQUI / "vigia-salud.py")
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    nombres = [v["nombre"] for v in m.VIGILANTES]
    assert len(nombres) == len(set(nombres))
    for v in m.VIGILANTES:
        assert v.get("estado") or v.get("log")
        assert v.get("fallas") or v.get("falla") or v.get("silencio_h"), v["nombre"]
        for k in ("falla", "ok"):
            if v.get(k):
                re.compile(v[k])
        if v.get("falla"):
            assert v.get("log")
    assert {"salud-mensajeria", "agenda-jerry", "sentry-activo", "prod-mono", "verificar-prod"} <= set(nombres)
