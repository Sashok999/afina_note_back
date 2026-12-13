import logging
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi import BackgroundTasks, HTTPException
from sqlalchemy import select, update

from . import giga
from .db import Chunk, Material, Message, Project, Session, Source, Task, Test, settings

active = ("queued", "processing")
logger = logging.getLogger(__name__)


def interrupted():
    with Session.begin() as db:
        db.execute(
            update(Task)
            .where(Task.state.in_(active))
            .values(
                state="error",
                error="Обработка прервана при перезапуске сервера. Повторите попытку.",
            )
        )


def chunks(db, pid):
    return list(
        db.scalars(
            select(Chunk.text)
            .join(Source)
            .where(Source.project_id == pid)
            .order_by(Chunk.id)
        )
    )


def speech(script):
    if not settings.tts_enabled or not shutil.which("espeak-ng"):
        return None
    try:
        with TemporaryDirectory() as folder:
            wav = Path(folder) / "lecture.wav"
            text = "\n".join(script)
            if len(text) > 6500:
                return None
            subprocess.run(
                ["espeak-ng", "-v", "ru", "-s", "153", "-w", str(wav), "--stdin"],
                input=text.encode(),
                check=True,
                timeout=35,
                capture_output=True,
            )
            data = wav.read_bytes()
            if data.startswith(b"RIFF") and len(data) > 44:
                return data
    except (OSError, subprocess.SubprocessError):
        logger.warning("Не удалось создать WAV")
    return None


def schedule(db, project, kind, bg: BackgroundTasks, message_id=None):
    task = db.get(Task, (project.id, kind))
    if task and task.state in active:
        raise HTTPException(409, "Эта операция уже выполняется.")
    if not task:
        task = Task(project_id=project.id, kind=kind)
        db.add(task)
    task.state = "queued"
    task.error = None
    project.updated = datetime.now(UTC)
    db.commit()
    bg.add_task(process, project.id, kind, message_id)


def process(pid, kind, message_id):
    try:
        with Session.begin() as db:
            task = db.get(Task, (pid, kind))
            if not task or task.state != "queued":
                return
            task.state = "processing"
            p = db.get(Project, pid)
            docs = chunks(db, pid) if kind in ("analysis", "chat") else []
            test = db.get(Test, pid)
            if kind == "chat":
                msg = db.get(Message, message_id)
                previous = db.scalars(
                    select(Message)
                    .where(Message.project_id == pid, Message.answer.is_not(None))
                    .order_by(Message.id.desc())
                    .limit(4)
                )
                history = [
                    {"question": m.question, "answer": m.answer[:1200]}
                    for m in previous
                ][::-1]
        # Пока модель отвечает, не удерживаем соединение с базой.
        if kind == "analysis":
            context = giga.compact(docs)
            analysis = giga.analyze(context)
            questions = giga.quiz(context, analysis)
        elif kind == "chat":
            answer = giga.chat(docs, history, msg.question, msg.mode)
        else:
            content = giga.study(kind, p.context, p.analysis, test.result, test.answers)
            audio = speech(content["script"]) if kind == "audio" else None
            if audio:
                content["audioUrl"] = f"/api/projects/{pid}/audio"
        with Session.begin() as db:
            p = db.get(Project, pid, with_for_update=True)
            if not p:
                return
            if kind == "analysis":
                p.analysis = analysis
                p.context = context
                p.name = p.name or analysis["title"]
                db.add(Test(project_id=pid, questions=questions))
            elif kind == "chat":
                db.get(Message, message_id).answer = answer
            else:
                db.merge(
                    Material(project_id=pid, kind=kind, content=content, audio=audio)
                )
            db.get(Task, (pid, kind)).state = "ready"
            p.updated = datetime.now(UTC)
    except Exception as exc:  # noqa: BLE001 — сохраняем сбой любой фоновой задачи
        error = "Ошибка обработки. Повторите попытку."
        if isinstance(exc, giga.GigaError):
            error = str(exc)
        else:
            logger.error("Задача %s: %s", kind, type(exc).__name__)
        with Session.begin() as db:
            task = db.get(Task, (pid, kind))
            if task:
                task.state = "error"
                task.error = error
