from uuid import uuid4

from app import giga
from tests.fixtures_ai import completion
from tests.test_api import base, register, upload


def test_append_and_failure_recovery(client, monkeypatch):
    register(client)
    project = client.post(base, data={"name": "Биология"}).json()
    path = base + "/" + project["id"]
    assert client.post(path + "/analyze").status_code == 422
    assert client.post(path + "/sources", files=upload).status_code == 200
    monkeypatch.setattr(giga.client, "complete", completion)
    assert client.post(path + "/analyze").json()["processing"]
    p = client.get(path).json()
    assert p["name"] == "Биология" and not p["processing"]
    assert client.post(path + "/sources", files=upload).status_code == 409
    payload = {
        "requestId": str(uuid4()),
        "question": "Что такое фотосинтез?",
        "mode": "sources",
    }

    def unavailable(*_):
        raise giga.GigaError("Нет доступа")

    monkeypatch.setattr(giga.client, "complete", unavailable)
    client.post(path + "/chat", json=payload)
    assert client.get(path).json()["tasks"]["chat"]["state"] == "error"
    monkeypatch.setattr(giga.client, "complete", completion)
    client.post(path + "/chat", json=payload)
    messages = client.get(path + "/chat").json()
    assert len(messages) == 1 and messages[0]["answer"]
    assert (
        client.post(
            path + "/chat", json={**payload, "question": "Другой вопрос"}
        ).status_code
        == 409
    )
