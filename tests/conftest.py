import os
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from dotenv import dotenv_values
from fastapi.testclient import TestClient

env = dotenv_values(Path(".env"))
password = env.get("POSTGRES_PASSWORD", "")
os.environ["DATABASE_URL"] = os.environ.get(
    "TEST_DATABASE_URL",
    f"postgresql+psycopg://afina:{password}@127.0.0.1:55432/afina_test",
)
if not os.environ["DATABASE_URL"].endswith("/afina_test"):
    raise RuntimeError("Требуется отдельная БД afina_test")
os.environ["JWT_SECRET"] = "test-only-" * 5
os.environ["GIGACHAT_CREDENTIALS"] = ""
os.environ["SECURE_COOKIE"] = "false"


@pytest.fixture(scope="session", autouse=True)
def schema():
    command.upgrade(Config("alembic.ini"), "head")


@pytest.fixture
def client():
    from app.main import app

    with TestClient(app) as c:
        yield c
