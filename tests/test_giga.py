import json
import time

import httpx
import pytest

from app import giga


def transport(monkeypatch, handler):
    client = httpx.Client
    monkeypatch.setattr(giga.settings, "gigachat_credentials", "test-only")
    monkeypatch.setattr(giga.time, "sleep", lambda _: None)
    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **kwargs: client(transport=httpx.MockTransport(handler), **kwargs),
    )
    return giga.GigaChat()


def test_oauth_refresh_cache(monkeypatch):
    tokens = []

    def handler(request):
        if str(request.url) == giga.OAUTH:
            assert request.headers["Authorization"] == "Basic test-only"
            assert request.headers["RqUID"] not in tokens
            tokens.append(request.headers["RqUID"])
            return httpx.Response(
                200,
                json={
                    "access_token": tokens[-1],
                    "expires_at": int(time.time() + 1800) * 1000,
                },
            )
        assert str(request.url) == giga.CHAT
        assert request.headers["Authorization"] == "Bearer " + tokens[-1]
        assert "test-only" not in request.content.decode()
        assert json.loads(request.content)["messages"][0]["role"] == "system"
        if len(tokens) == 1:
            return httpx.Response(401)
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    client = transport(monkeypatch, handler)
    assert (
        client.complete("a", {}, giga.Analysis)
        == client.complete("b", {}, giga.Analysis)
        == "ok"
    )
    assert len(tokens) == 2
    client.expires = time.time() + 10
    assert client.complete("c", {}, giga.Analysis) == "ok"
    assert len(tokens) == 3


def test_retries_limited(monkeypatch):
    attempts = []

    def handler(request):
        attempts.append(1)
        raise httpx.ReadTimeout("timeout")

    client = transport(monkeypatch, handler)
    with pytest.raises(giga.GigaError):
        client.complete("test", {}, giga.Analysis)
    assert len(attempts) == 3


def test_generation_schema():
    schema = giga.response_schema(giga.Quiz, {"topics": ["A", "B"]})
    questions = schema["properties"]["questions"]
    assert questions["minItems"] == questions["maxItems"] == 5
    fields = questions["items"]["properties"]
    assert fields["wrong"]["minItems"] == fields["wrong"]["maxItems"] == 3
    assert fields["topic"]["maximum"] == 1
    assert "answer" in fields and "correct" not in fields


@pytest.mark.parametrize("error", ["question", "topic", "correct", "option"])
def test_corrupt_quiz(monkeypatch, error):
    from tests.fixtures_ai import completion

    obj = json.loads(completion("ровно 5", {}))
    q1, q2 = obj["questions"][:2]
    if error == "question":
        q2["q"] = q1["q"].upper()
    elif error == "option":
        q2["wrong"][1] = q2["wrong"][0]
    elif error == "topic":
        q2["topic"] = 5
    else:
        q2["answer"] = q2["wrong"][0]
    monkeypatch.setattr(giga.client, "complete", lambda *_: json.dumps(obj))
    with pytest.raises(giga.GigaError):
        giga.quiz("text", {"topics": ["A", "B"]})


def test_reject_placeholder(monkeypatch):
    monkeypatch.setattr(
        giga.client, "complete", lambda *_: '{"sources":"[...]","extra":""}'
    )
    with pytest.raises(giga.GigaError):
        giga.chat(["text"], [], "question", "sources")
