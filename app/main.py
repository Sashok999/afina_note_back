from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

from fastapi import (
    BackgroundTasks,
    Depends,
    FastAPI,
    File,
    Form,
    HTTPException,
    Request,
    Response,
    UploadFile,
)
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, select, text

from . import jobs, sources
from .auth import DB, AccountSession, router
from .db import Chunk, Material, Message, Project, Source, Task, Test, settings
from .schemas import Ask, Card, ChatItem, Kind, Progress, Rename, Snapshot


@asynccontextmanager
async def lifespan(app):
    jobs.interrupted()
    yield


app = FastAPI(title="AfinaNote", version="1.0", lifespan=lifespan)
origins = [x.strip().rstrip("/") for x in settings.origins.split(",")]


@app.middleware("http")
async def limits(request: Request, call_next):
    if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        origin = request.headers.get("origin")
        if origin and origin not in origins:
            return JSONResponse({"detail": "Недопустимый источник запроса."}, 403)
        length = request.headers.get("content-length", "0")
        if (
            "transfer-encoding" in request.headers
            or not length.isdecimal()
            or int(length) > 26 * 1024**2
        ):
            return JSONResponse({"detail": "Размер запроса ограничен 26 МБ."}, 413)
    response = await call_next(request)
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "DELETE", "PUT"],
    allow_headers=["Content-Type"],
)
app.include_router(router)


@app.exception_handler(RequestValidationError)
async def validation(request, exc):
    return JSONResponse({"detail": "Проверьте заполненные поля и формат данных."}, 422)


@app.get("/health")
def health(db: DB):
    db.execute(text("SELECT 1 FROM projects LIMIT 1"))
    return {"status": "ok", "gigachatConfigured": bool(settings.gigachat_credentials)}


def owned(pid: str, db: DB, session: AccountSession, request: Request):
    stmt = select(Project).where(Project.id == pid, Project.user_id == session.user_id)
    stmt = stmt.with_for_update(read=request.method == "GET")
    p = db.scalar(stmt)
    if not p:
        raise HTTPException(404, "Проект не найден.")
    return p


Owned = Annotated[Project, Depends(owned)]
path = "/api/projects"


def card(db, p):
    task = db.get(Task, (p.id, "analysis"))
    test = db.get(Test, p.id)
    if not task:
        status = (
            "Материал добавлен"
            if db.scalar(select(Source.id).where(Source.project_id == p.id).limit(1))
            else "Нет источников"
        )
    elif task.state != "ready":
        status = {
            "error": "Ошибка анализа",
            "queued": "Ожидает обработки",
            "processing": "Анализируем материалы",
        }[task.state]
    elif test.result:
        status = "Тест пройден · " + str(test.result["score"]) + " из 5"
        if db.scalar(select(Material.kind).where(Material.project_id == p.id).limit(1)):
            status = "Материалы готовы"
    elif any(a >= 0 for a in test.answers):
        status = "Тест начат"
    else:
        status = "Анализ завершён"
    running = db.scalar(
        select(Task.kind)
        .where(Task.project_id == p.id, Task.state.in_(jobs.active))
        .limit(1)
    )
    if running and running != "analysis":
        status = "Готовим ответ" if running == "chat" else "Создаём материалы"
    return {
        "id": p.id,
        "processing": running is not None,
        "name": p.name or "Без названия",
        "created": int(p.created.timestamp() * 1000),
        "updated": int(p.updated.timestamp() * 1000),
        "status": status,
    }


def messages(db, p):
    return list(
        db.scalars(
            select(Message).where(Message.project_id == p.id).order_by(Message.id)
        )
    )


def snapshot(db, p):
    test = db.get(Test, p.id)
    return dict(
        **card(db, p),
        analysis=p.analysis,
        sources=list(
            db.scalars(
                select(Source.name).where(Source.project_id == p.id).order_by(Source.id)
            )
        ),
        questions=[{k: q[k] for k in ("topic", "options", "q")} for q in test.questions]
        if test
        else None,
        step=test.step if test else 0,
        answers=test.answers if test else [],
        result=test.result if test else None,
        materials={
            m.kind: m.content
            for m in db.scalars(select(Material).where(Material.project_id == p.id))
        },
        tasks={
            t.kind: t for t in db.scalars(select(Task).where(Task.project_id == p.id))
        },
        messages=messages(db, p),
        mode=p.mode,
    )


@app.get(path, response_model=list[Card])
def projects(db: DB, session: AccountSession):
    return [
        card(db, p)
        for p in db.scalars(
            select(Project)
            .where(Project.user_id == session.user_id)
            .order_by(Project.updated.desc())
        )
    ]


Files = Annotated[list[UploadFile] | None, File()]
Links = Annotated[list[str] | None, Form()]


def attach(db, p, files, links):
    task = db.get(Task, (p.id, "analysis"))
    if task and task.state != "error":
        raise HTTPException(409, "Набор источников для этого теста уже зафиксирован.")
    count = db.scalar(
        select(func.count()).select_from(Source).where(Source.project_id == p.id)
    )
    if count + len(files) + len(links) > 8:
        raise HTTPException(422, "Не более восьми источников на проект.")
    size = sum(map(len, jobs.chunks(db, p.id)))
    for item in [*files, *links]:
        name, kind, data, content = (
            sources.webpage(item) if isinstance(item, str) else sources.document(item)
        )
        size += len(content)
        if size > sources.MAX_TEXT:
            raise HTTPException(413, "Допустимо до 300 000 символов на проект.")
        source = Source(
            project_id=p.id, name=name, kind=kind, size=len(data), data=data
        )
        db.add(source)
        db.flush()
        db.add_all(
            Chunk(source_id=source.id, text=s) for s in sources.split_text(content)
        )
    p.updated = datetime.now(UTC)
    db.commit()
    return snapshot(db, p)


@app.post(path, response_model=Snapshot, status_code=201)
def create(
    db: DB,
    session: AccountSession,
    name: Annotated[str, Form(max_length=90)] = "",
    files: Files = None,
    links: Links = None,
):
    if "\0" in name:
        raise HTTPException(422, "Недопустимое название.")
    p = Project(user_id=session.user_id, name=name.strip())
    db.add(p)
    db.flush()
    return attach(db, p, files or [], links or [])


@app.post(path + "/{pid}/sources", response_model=Snapshot)
def add_sources(p: Owned, db: DB, files: Files = None, links: Links = None):
    if not files and not links:
        raise HTTPException(422, "Добавьте источник.")
    return attach(db, p, files or [], links or [])


@app.get(path + "/{pid}", response_model=Snapshot)
def get_project(p: Owned, db: DB):
    return snapshot(db, p)


@app.patch(path + "/{pid}", response_model=Snapshot)
def rename(p: Owned, db: DB, data: Rename):
    p.name = data.name
    db.commit()
    return snapshot(db, p)


@app.delete(path + "/{pid}", status_code=204)
def remove(p: Owned, db: DB):
    db.delete(p)
    db.commit()


@app.post(path + "/{pid}/analyze", response_model=Snapshot, status_code=202)
def analyze(p: Owned, db: DB, bg: BackgroundTasks):
    if p.analysis:
        return snapshot(db, p)
    if not db.scalar(select(Source.id).where(Source.project_id == p.id).limit(1)):
        raise HTTPException(422, "Добавьте хотя бы один источник.")
    jobs.schedule(db, p, "analysis", bg)
    return snapshot(db, p)


def current_test(db, p):
    test = db.get(Test, p.id)
    if not test:
        raise HTTPException(409, "Сначала завершите анализ.")
    return test


@app.get(path + "/{pid}/test", response_model=Snapshot)
def get_test(p: Owned, db: DB):
    current_test(db, p)
    return snapshot(db, p)


@app.put(path + "/{pid}/test", response_model=Snapshot)
def answer(p: Owned, db: DB, data: Progress):
    test = current_test(db, p)
    if test.result:
        raise HTTPException(409, "Тест уже завершён.")
    test.step = data.step
    if data.answer is not None:
        answers = test.answers.copy()
        answers[data.step] = data.answer
        test.answers = answers
    p.updated = datetime.now(UTC)
    db.commit()
    return snapshot(db, p)


@app.post(path + "/{pid}/test/submit", response_model=Snapshot)
def submit(p: Owned, db: DB):
    test = current_test(db, p)
    if -1 in test.answers:
        raise HTTPException(422, "Ответьте на все вопросы.")
    wrong = [q for q, a in zip(test.questions, test.answers) if q["correct"] != a]
    weak = list(dict.fromkeys(p.analysis["topics"][q["topic"]] for q in wrong))
    test.result = {"score": 5 - len(wrong), "weak": weak, "review": test.questions}
    p.updated = datetime.now(UTC)
    db.commit()
    return snapshot(db, p)


@app.post(path + "/{pid}/materials/{kind}", response_model=Snapshot, status_code=202)
def generate(p: Owned, db: DB, kind: Kind, bg: BackgroundTasks):
    if not current_test(db, p).result:
        raise HTTPException(409, "Сначала пройдите тест.")
    jobs.schedule(db, p, kind, bg)
    return snapshot(db, p)


@app.get(path + "/{pid}/audio")
def audio(p: Owned, db: DB):
    material = db.get(Material, (p.id, "audio"))
    if not material or not material.audio:
        raise HTTPException(404, "Озвучки нет.")
    return Response(content=material.audio, media_type="audio/wav")


@app.get(path + "/{pid}/chat", response_model=list[ChatItem])
def history(p: Owned, db: DB):
    return messages(db, p)


@app.post(path + "/{pid}/chat", response_model=Snapshot, status_code=202)
def chat(p: Owned, db: DB, data: Ask, bg: BackgroundTasks):
    if not p.analysis:
        raise HTTPException(409, "Дождитесь завершения анализа.")
    msg = db.scalar(
        select(Message).where(
            Message.project_id == p.id, Message.request_id == str(data.requestId)
        )
    )
    if msg:
        if data.question != msg.question or data.mode != msg.mode:
            raise HTTPException(409, "Идентификатор сообщения уже занят.")
        if msg.answer:
            return snapshot(db, p)
    else:
        msg = Message(
            project_id=p.id,
            request_id=str(data.requestId),
            question=data.question,
            mode=data.mode,
        )
        db.add(msg)
        db.flush()
    p.mode = data.mode
    jobs.schedule(db, p, "chat", bg, msg.id)
    return snapshot(db, p)


if Path("web/index.html").is_file():
    app.mount("/", StaticFiles(directory="web", html=True), name="web")
