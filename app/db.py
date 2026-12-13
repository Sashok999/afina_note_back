from datetime import datetime
from uuid import uuid4

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import JSON, DateTime, ForeignKey, UniqueConstraint, create_engine, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    jwt_secret: str = Field(min_length=32)
    postgres_password: str = ""
    database_url: str = ""
    origins: str = "http://localhost:3000,http://localhost:8000,http://127.0.0.1:8000"
    secure_cookie: bool = False
    gigachat_credentials: str = ""
    gigachat_scope: str = "GIGACHAT_API_PERS"
    gigachat_model: str = "GigaChat-2"
    gigachat_ca: str = ""
    tts_enabled: bool = True


settings = Settings()
url = settings.database_url or (
    f"postgresql+psycopg://afina:{settings.postgres_password}@localhost:55432/afina"
)
if url.startswith(("postgresql://", "postgres://")):
    url = "postgresql+psycopg://" + url.split("://", 1)[1]
engine = create_engine(url, pool_pre_ping=True, hide_parameters=True)
Session = sessionmaker(engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def uid():
    return str(uuid4())


class User(Base):
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(primary_key=True, default=uid)
    email: Mapped[str] = mapped_column(unique=True)
    password_hash: Mapped[str]


class Login(Base):
    __tablename__ = "sessions"
    id: Mapped[str] = mapped_column(primary_key=True, default=uid)
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    expires: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Project(Base):
    __tablename__ = "projects"
    id: Mapped[str] = mapped_column(primary_key=True, default=uid)
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(default="")
    created: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    analysis: Mapped[dict | None] = mapped_column(JSON)
    context: Mapped[str | None]
    mode: Mapped[str] = mapped_column(default="sources")


def project_fk():
    return ForeignKey("projects.id", ondelete="CASCADE")


class Source(Base):
    __tablename__ = "sources"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[str] = mapped_column(project_fk(), index=True)
    name: Mapped[str]
    kind: Mapped[str]
    size: Mapped[int]
    data: Mapped[bytes] = mapped_column(deferred=True)


class Chunk(Base):
    __tablename__ = "document_chunks"
    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int] = mapped_column(
        ForeignKey("sources.id", ondelete="CASCADE"), index=True
    )
    text: Mapped[str]


# Один входной тест и одна попытка на проект. Вопросы и варианты упорядочены.
class Test(Base):
    __tablename__ = "tests"
    project_id: Mapped[str] = mapped_column(project_fk(), primary_key=True)
    questions: Mapped[list] = mapped_column(JSON)
    answers: Mapped[list] = mapped_column(JSON, default=lambda: [-1] * 5)
    step: Mapped[int] = mapped_column(default=0)
    result: Mapped[dict | None] = mapped_column(JSON)


class Task(Base):
    __tablename__ = "processing_tasks"
    project_id: Mapped[str] = mapped_column(project_fk(), primary_key=True)
    kind: Mapped[str] = mapped_column(primary_key=True)
    state: Mapped[str]
    error: Mapped[str | None]
    updated: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class Material(Base):
    __tablename__ = "study_materials"
    project_id: Mapped[str] = mapped_column(project_fk(), primary_key=True)
    kind: Mapped[str] = mapped_column(primary_key=True)
    content: Mapped[dict] = mapped_column(JSON)
    audio: Mapped[bytes | None] = mapped_column(deferred=True)


class Message(Base):
    __tablename__ = "chat_messages"
    __table_args__ = (UniqueConstraint("project_id", "request_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[str] = mapped_column(project_fk(), index=True)
    request_id: Mapped[str]
    question: Mapped[str]
    mode: Mapped[str]
    answer: Mapped[str | None]
