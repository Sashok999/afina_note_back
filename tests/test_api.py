from io import BytesIO
from uuid import uuid4

import pytest
from docx import Document
from pptx import Presentation
from reportlab.pdfgen.canvas import Canvas
from sqlalchemy import select

from app import giga, jobs
from app.db import Chunk, Session, Source, Task, User
from tests.fixtures_ai import completion

base = "/api/projects"
lesson = "Фотосинтез. Хлорофилл поглощает свет."
upload = {"files": ("book.txt", lesson.encode(), "text/plain")}


def register(client):
    data = {"email": f"student{uuid4().hex}@example.com", "password": "exam-12345"}
    res = client.post("/api/auth/register", json=data)
    assert res.status_code == 201, res.text
    return data


def create(client):
    register(client)
    res = client.post(base, files=upload)
    assert res.status_code == 201, res.text
    return base + "/" + res.json()["id"]


def test_start_page_session(client):
    url = "/api/auth/session"
    guest = client.get(url)
    assert guest.status_code == 200
    assert guest.json() == {"authenticated": False}
    assert "no-store" in guest.headers["cache-control"]
    assert client.get(base).status_code == 401
    register(client)
    token = client.cookies["afina"]
    assert client.get(url).json() == {"authenticated": True}
    assert client.post("/api/auth/logout").status_code == 204
    for stale in (token, "invalid"):
        client.cookies.set("afina", stale, path="/api")
        assert client.get(url).json() == {"authenticated": False}
        assert client.get("/api/auth/me").status_code == 401
        assert client.get(base).status_code == 401


def test_auth(client):
    credentials = register(client)
    assert client.get("/api/auth/me").json() == {"email": credentials["email"]}
    assert (
        client.post(
            "/api/auth/register",
            json={**credentials, "email": credentials["email"].upper()},
        ).status_code
        == 409
    )
    with Session() as db:
        user = db.scalar(select(User).where(User.email == credentials["email"]))
        assert user.password_hash.startswith("$argon2id$")
    token = client.cookies["afina"]
    assert client.post("/api/auth/logout").status_code == 204
    client.cookies.set("afina", token)
    assert client.get(base).status_code == 401
    client.cookies.clear()
    assert (
        client.post(
            "/api/auth/login", json={**credentials, "password": "wrong-123"}
        ).status_code
        == 401
    )
    assert client.post("/api/auth/login", json=credentials).status_code == 200
    assert (
        client.post(base, headers={"Origin": "https://external.example"}).status_code
        == 403
    )


def test_ownership(client):
    path = create(client)
    register(client)
    assert client.get(base).json() == []
    for route in ["", "/chat", "/test", "/audio"]:
        assert client.get(path + route).status_code == 404
    assert client.delete(path).status_code == 404
    assert client.patch(path, json={"name": "Test"}).status_code == 404
    for route in ["/analyze", "/test/submit", "/materials/notes", "/sources"]:
        assert client.post(path + route).status_code == 404


def test_documents(client):
    register(client)
    pdf = BytesIO()
    canvas = Canvas(pdf)
    canvas.drawString(40, 700, "Cell biology")
    canvas.save()
    doc = Document()
    doc.add_paragraph("Biology")
    doc.add_table(rows=1, cols=1).cell(0, 0).text = "Cell division"
    word = BytesIO()
    doc.save(word)
    deck = Presentation()
    deck.slides.add_slide(deck.slide_layouts[0]).shapes.title.text = "Mitosis"
    slides = BytesIO()
    deck.save(slides)
    files = [
        ("files", (name, stream.getvalue()))
        for name, stream in [("a.pdf", pdf), ("b.docx", word), ("c.pptx", slides)]
    ] + [("files", upload["files"])]
    response = client.post(base, files=files, data={"name": "Biology"})
    assert response.status_code == 201, response.text
    pid = response.json()["id"]
    with Session() as db:
        assert jobs.chunks(db, pid) == [
            "Cell biology",
            "Biology\nCell division",
            "Mitosis",
            lesson,
        ]
    assert (
        client.patch(base + "/" + pid, json={"name": "Botany"}).json()["name"]
        == "Botany"
    )
    assert client.delete(base + "/" + pid).status_code == 204
    with Session() as db:
        assert not db.scalar(select(Source).where(Source.project_id == pid))
        assert not db.scalar(select(Chunk).outerjoin(Source).where(Source.id.is_(None)))


@pytest.mark.parametrize(
    "name,data,status",
    [
        ("t.pdf", b"abc", 422),
        ("t.jpeg", b"123", 415),
        ("t.txt", b"", 413),
        ("t.txt", b"x" * (10 * 1024**2 + 1), 413),
        ("t.txt", b"\x00bad", 422),
    ],
)
def test_bad_files(client, name, data, status):
    register(client)
    assert client.post(base, files={"files": (name, data)}).status_code == status
    assert client.get(base).json() == []


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/",
        "http://[::1]/",
        "http://2130706433/",
        "http://169.254.169.254/",
        "file:///tmp/a",
        "https://user:pass@example.org/",
        "http://localhost:55432",
    ],
)
def test_blocked_links(client, url):
    register(client)
    assert client.post(base, data={"links": url}).status_code == 422


def test_workflow(client, monkeypatch):
    monkeypatch.setattr(giga.client, "complete", completion)
    path = create(client)
    assert client.post(path + "/analyze").status_code == 202
    p = client.get(path + "/test").json()
    assert p["name"] == "Фотосинтез" and len(p["questions"]) == 5
    assert "correct" not in str(p) and "why" not in str(p)
    assert client.post(path + "/test/submit").status_code == 422
    assert client.post(path + "/materials/notes").status_code == 409
    for i, choice in enumerate(
        ["Хлорофилл", "Азот", "Хлоропласт", "Углекислый газ", "Глюкоза"]
    ):
        answer = p["questions"][i]["options"].index(choice)
        assert (
            client.put(path + "/test", json={"step": i, "answer": answer}).status_code
            == 200
        )
        saved = client.get(path).json()
        assert saved["answers"][i] == answer and saved["step"] == i
    result = client.post(path + "/test/submit").json()["result"]
    assert (
        result["score"] == 4
        and result["weak"] == ["Газообмен"]
        and len(result["review"]) == 5
    )
    assert client.put(path + "/test", json={"step": 0, "answer": 2}).status_code == 409
    for kind in ["notes", "slides", "audio", "notes"]:
        assert client.post(path + "/materials/" + kind).status_code == 202
        p = client.get(path).json()
        assert p["tasks"][kind]["state"] == "ready" and kind in p["materials"]
    for mode in ["sources", "extended"]:
        payload = {
            "question": "Что поглощает свет?",
            "mode": mode,
            "requestId": str(uuid4()),
        }
        assert client.post(path + "/chat", json=payload).status_code == 202
        assert client.post(path + "/chat", json=payload).status_code == 202
        history = client.get(path + "/chat").json()
        assert ("Дополнение ИИ" in history[-1]["answer"]) == (mode == "extended")
    assert len(history) == 2


def test_unavailable_and_retry(client, monkeypatch):
    path = create(client)
    client.post(path + "/analyze")
    obj = client.get(path).json()
    assert obj["analysis"] is None and obj["tasks"]["analysis"]["state"] == "error"
    monkeypatch.setattr(giga.client, "complete", completion)
    client.post(path + "/analyze")
    assert client.get(path).json()["tasks"]["analysis"]["state"] == "ready"
    with Session.begin() as db:
        db.add(Task(project_id=obj["id"], kind="chat", state="processing"))
    jobs.interrupted()
    assert client.get(path).json()["tasks"]["chat"]["state"] == "error"


def test_reject_invalid_quiz(monkeypatch):
    monkeypatch.setattr(giga.client, "complete", lambda *_: '{"questions":[]}')
    with pytest.raises(giga.GigaError):
        giga.quiz(lesson, {"topics": ["Хлорофилл"]})


def test_large_text(monkeypatch):
    monkeypatch.setattr(giga.client, "complete", completion)
    chunks = ["x" * 4000] * 12 + ["фотосинтез"]
    assert len(giga.compact(chunks)) < 20000
    assert giga.relevant(chunks, "Фотосинтез")[0] == "фотосинтез"
