import asyncio
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("TMS_BASE_URL", "http://fake-tms")
os.environ.setdefault("EVAL_API_ENABLED", "true")
os.environ.setdefault("CONSOLE_PASSWORD", "test-pass")
os.environ.setdefault("DB_PATH", ":memory:")
os.environ.setdefault("POLL_ENABLED", "false")
os.environ.setdefault("BEDROCK_MODEL_ID", "")

from app.agent import llm  # noqa: E402
from app.config import settings  # noqa: E402
from app.db import DB  # noqa: E402
from app.tms import client as tms_client  # noqa: E402
from tests.fake_tms import FakeTMS  # noqa: E402

settings.tms_base_url = "http://fake-tms"
settings.eval_api_enabled = True
settings.console_password = "test-pass"


async def _nosleep(_s: float) -> None:
    await asyncio.sleep(0)


@pytest.fixture
def tms():
    fake = FakeTMS()
    tms_client.reset_registry()
    tms_client.set_transport(fake.transport(), sleep=_nosleep)
    llm.set_override(None)
    yield fake
    tms_client.set_transport(None)
    llm.set_override(None)


@pytest.fixture
def app_client(tms):
    from fastapi.testclient import TestClient

    from app.main import create_app
    app = create_app(DB(":memory:"), background=False)
    with TestClient(app) as c:
        c.fake = tms
        c.app_ref = app
        yield c
