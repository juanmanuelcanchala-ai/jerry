"""18-nov (Juan: «cuando a Jerry le manden un caso por el grupo de WhatsApp, que cree el issue también en Notion para que
las de soporte puedan ver el estado; apenas se despliegue, mandemos el aviso y notifiquemos en el grupo»).
Sin red: la API de Notion es falsa (db._notion_rw parcheado).

    ~/pipeline/pruebas/correr.sh -- -k notion
"""
import json
import time

import pytest

import dm_bandeja as db
from test_dm_bandeja import e, ctx, leer  # noqa: F401 (e es un fixture)
from test_wa_bandeja import w  # noqa: F401 (w es un fixture)
from test_wa_grupos import g, GT, LAURA_LID, REPORTE, _ciclo, _avisos, _promesas, _produccion, _enviados_grupo  # noqa: F401

DS = "ds-bugs-soporte"


class Notion:
    def __init__(self):
        self.llamadas, self.filas, self.falla = [], [], None

    def __call__(self, method, path, body=None):
        self.llamadas.append((method, path, body))
        if self.falla:
            raise RuntimeError(self.falla)
        if path == f"/data_sources/{DS}/query":
            urls = [x["url"]["equals"] for x in body["filter"]["or"]]
            hit = [f for f in self.filas if f["url_issue"] in urls]
            return {"results": [{"id": hit[0]["id"], "url": "https://notion.so/x"}] if hit else []}
        if method == "POST" and path == "/pages":
            assert body["parent"] == {"type": "data_source_id", "data_source_id": DS}
            f = {"id": f"pag-{len(self.filas) + 1}", "url_issue": body["properties"]["GitHub Issue"]["url"], "props": body["properties"]}
            self.filas.append(f)
            return {"id": f["id"], "url": f"https://notion.so/{f['id']}"}
        if method == "PATCH":
            return {"id": path.split("/")[-1]}
        raise AssertionError(f"llamada inesperada {method} {path}")

    def creadas(self):
        return [c for c in self.llamadas if c[0] == "POST" and c[1] == "/pages"]


@pytest.fixture
def nt(monkeypatch):
    n = Notion()
    monkeypatch.setattr(db, "_notion_rw", n)
    monkeypatch.setattr(db, "_notion_ds", lambda: DS)
    return n


def _texto(p, k):
    return "".join(x["text"]["content"] for x in p[k].get("rich_text") or p[k].get("title") or [])


def test_un_caso_del_grupo_queda_en_notion_con_el_formato_de_jerry_1(g, nt):
    g.msg(LAURA_LID, "En la web no se marcan como leídos los chats", chat=GT, nombre="Laura Alba", hace_s=400)
    g.mod.defecto = {**REPORTE, "repo": "conversations", "titulo": "Los chats no se marcan como leídos en la web"}
    out = _ciclo()
    [(_, _, body)] = nt.creadas()
    p = body["properties"]
    assert _texto(p, "Bug") == "Los chats no se marcan como leídos en la web"   # sin el prefijo [app]
    assert p["Estado"]["select"]["name"] == "Reportado" and p["Tipo"]["select"]["name"] == "Bug"
    assert p["Criticidad"]["select"]["name"] == "Medio" and p["Repo"]["select"]["name"] == "conversations"
    assert p["GitHub Issue"]["url"] == "https://github.com/Funnelchat20/Funnelchat/issues/86"
    assert _texto(p, "Reportado por Angie") == "Soporte:Laura Alba"
    desc = _texto(p, "Descripcion")
    assert REPORTE["cuerpo"]["que_pasa"] in desc and "grupo de WhatsApp «Chat Funnelchat (temporal)»" in desc
    assert len(p["Fecha reporte"]["date"]["start"]) == 10
    a = _avisos(g)["Funnelchat#86"]
    assert a["notion_page"]["id"] == "pag-1" and a["notion_page"]["nuestra"] is True
    assert any("quedó en Notion" in x for x in out)
    db.bandeja([])
    assert len(nt.creadas()) == 1   # una sola vez


def test_si_ya_hay_fila_con_ese_link_no_se_duplica(g, nt):
    _promesas(g, {"Funnelchat#538": {"jid": GT, "grupo": "Chat Funnelchat (temporal)", "quien": "Laura (Chat)", "estado": "pendiente",
                                     "url": "https://github.com/Funnelchat20/Funnelchat/issues/538", "titulo": "[conversations] Error",
                                     "prometido_at": "2026-11-18T13:12Z"}})
    nt.filas.append({"id": "de-jerry-1", "url_issue": "https://github.com/Funnelchat20/funnelchat/issues/538"})   # minúscula
    db.bandeja([])
    assert not nt.creadas() and _avisos(g)["Funnelchat#538"]["notion_page"] == {"id": "de-jerry-1", "url": "https://notion.so/x",
                                                                                 "nuestra": False}


def test_relleno_de_las_promesas_viejas_y_solo_las_de_grupo(g, nt):
    viejas = {f"Funnelchat#{n}": {"jid": GT, "grupo": "Chat Funnelchat (temporal)", "quien": "Laura Alba (Chat Funnelchat (temporal))",
                                  "nombre": "Laura", "estado": "pendiente", "url": f"https://github.com/Funnelchat20/Funnelchat/issues/{n}",
                                  "titulo": f"Caso {n}", "resumen": f"Resumen {n}", "prometido_at": "2026-11-17T18:37Z"}
              for n in (497, 504, 505, 506)}
    viejas["super-agents#622"] = {"jid": "549362@s.whatsapp.net", "quien": "Mayra", "estado": "pendiente",
                                  "url": "https://github.com/Funnelchat20/super-agents/issues/622", "prometido_at": "2026-11-16T23:00Z"}
    viejas["Funnelchat#1"] = {"jid": GT, "grupo": "Chat", "estado": "avisado", "url": "https://github.com/Funnelchat20/Funnelchat/issues/1"}
    _promesas(g, viejas)
    db.bandeja([])
    assert len(nt.creadas()) == db.NOTION_POR_PASADA   # tope por pasada
    db.bandeja([])
    creadas = [b["properties"]["GitHub Issue"]["url"] for _, _, b in nt.creadas()]
    assert len(creadas) == 4 and not any("super-agents" in u or u.endswith("/1") for u in creadas)
    p = nt.creadas()[0][2]["properties"]
    assert _texto(p, "Reportado por Angie") == "WhatsApp:Laura" and "Resumen" in _texto(p, "Descripcion")
    assert p["Fecha reporte"]["date"]["start"] == "2026-11-17" and "Repo" not in p   # sin app conocida, sin Repo


def test_apenas_se_despliega_aviso_en_el_grupo_y_resuelto_en_notion(g, nt):
    _promesas(g, {"Funnelchat#12": {"jid": GT, "grupo": "Chat Funnelchat (temporal)", "quien": "Laura", "nombre": "Laura",
                                    "reply_to": "R12", "prometido_at": "2026-11-17T01:09Z", "estado": "pendiente",
                                    "url": "https://github.com/Funnelchat20/Funnelchat/issues/12", "titulo": "[conversations] Leído",
                                    "al_terminar": "lo que abres en la app ya se marca como leído en la web"}})
    db.bandeja([])
    assert _avisos(g)["Funnelchat#12"]["notion_page"]["id"] == "pag-1"
    _produccion(g, titulo="[Funnelchat#12] Leído", issues=["Funnelchat#12"])
    out = []
    db.bandeja(out)
    assert _enviados_grupo(g)[-1]["texto"].startswith("✅ Listo, Laura")
    [(m, path, body)] = [c for c in nt.llamadas if c[0] == "PATCH"]
    assert path == "/pages/pag-1" and body["properties"]["Estado"]["select"]["name"] == "Resuelto"
    assert "En producción desde el" in _texto(body["properties"], "Resolucion")
    assert _avisos(g)["Funnelchat#12"]["notion_page"]["cerrada"] and any("quedó en «Resuelto»" in x for x in out)
    db.bandeja([])
    assert len([c for c in nt.llamadas if c[0] == "PATCH"]) == 1   # una sola vez


def test_una_fila_que_no_es_nuestra_no_se_toca_al_desplegar(g, nt):
    _promesas(g, {"Funnelchat#12": {"jid": GT, "grupo": "Chat", "estado": "avisado", "avisado_como": "produccion",
                                    "url": "https://github.com/Funnelchat20/Funnelchat/issues/12",
                                    "notion_page": {"id": "de-jerry-1", "nuestra": False}}})
    db.bandeja([])
    assert not [c for c in nt.llamadas if c[0] == "PATCH"]   # la de Jerry 1.0 la mueve GitHub Sync


def test_fallas_se_reintentan_y_tienen_tope(g, nt):
    _promesas(g, {"Funnelchat#9": {"jid": GT, "grupo": "Chat", "estado": "pendiente", "titulo": "X",
                                   "url": "https://github.com/Funnelchat20/Funnelchat/issues/9"}})
    nt.falla = "HTTP Error 502"
    for _ in range(db.NOTION_INTENTOS + 2):
        db.bandeja([])
    assert _avisos(g)["Funnelchat#9"]["notion_fallas"] == db.NOTION_INTENTOS
    assert len(nt.llamadas) == db.NOTION_INTENTOS   # después del tope no se insiste
    assert not _avisos(g)["Funnelchat#9"].get("notion_page")


def test_interruptor_y_en_seco(g, nt, capsys):
    _promesas(g, {"Funnelchat#9": {"jid": GT, "grupo": "Chat", "estado": "pendiente", "titulo": "X",
                                   "url": "https://github.com/Funnelchat20/Funnelchat/issues/9"}})
    (g.e.st / "wa-notion-off").write_text("")
    db.bandeja([])
    assert not nt.llamadas
    (g.e.st / "wa-notion-off").unlink()
    c = db.Ctx([], seco=True)
    db.wa_notion(c)
    assert not nt.llamadas and any("crear en Notion" in x for x in c.out)


def test_notion_rw_solo_permite_lo_suyo(monkeypatch):
    monkeypatch.setattr(db, "_notion_ds", lambda: DS)
    for m, p, b in (("POST", "/pages", {"parent": {"data_source_id": "otra-base"}}), ("DELETE", "/pages/abc", None),
                    ("PATCH", "/databases/x", {}), ("POST", "/data_sources/otra/query", {}), ("GET", "/users", None),
                    ("PATCH", "/pages/../users", {})):
        with pytest.raises(RuntimeError, match="no permitida"):
            db._notion_rw(m, p, b)
