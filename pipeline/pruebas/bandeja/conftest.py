"""17-nov (mensajes a Juan por WhatsApp): las pruebas de antes de este cambio miran los DMs de Discord a Juan (el canal falso
C_JUAN y sus reacciones). Corren con el interruptor state/juan-por-discord puesto, que es exactamente el comportamiento de
antes: así siguen probando la vuelta a Discord y los avisos viejos de Discord. Las pruebas nuevas (test_juan_wa.py) corren
sin el interruptor: por defecto, a Juan se le escribe por WhatsApp."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dm_bandeja as db  # noqa: E402

DE_ANTES = {"test_revision_encargos", "test_encargos_dm", "test_dm_bandeja", "test_wa_bandeja", "test_wa_grupos", "test_wa_grupos_contexto", "test_wa_grupos_fix",
            "test_wa_grupos_hallazgos"}


def pytest_configure(config):
    config.addinivalue_line("markers", "sin_chat_de_juan: test_juan_wa sin el mensaje viejo de Juan a Jerry (_juan_chat_ok)")


@pytest.fixture(autouse=True)
def _juan_por_discord_en_las_pruebas_de_antes(request, monkeypatch):
    if request.module.__name__ in DE_ANTES:
        monkeypatch.setattr(db, "juan_por_discord", lambda: True)


@pytest.fixture(autouse=True)
def _notion_apagado_salvo_en_sus_pruebas(request, monkeypatch):
    """18-nov: el paso de Notion (wa_notion) corre en cada pasada; las pruebas de antes no lo esperan (y acá no hay
    notion_ro ni red). Solo test_wa_notion lo prende, con la API falsa."""
    if request.module.__name__ != "test_wa_notion":
        monkeypatch.setattr(db, "wa_notion_off", lambda: True)
