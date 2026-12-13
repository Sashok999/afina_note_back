from datetime import UTC, datetime, timedelta
from typing import Annotated

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastapi import APIRouter, Depends, HTTPException, Response, Security
from fastapi.security import APIKeyCookie
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session as DBSession

from .db import Login, Session, User, settings
from .schemas import Account, Credentials

router = APIRouter(prefix="/api/auth", tags=["Авторизация"])
hasher = PasswordHasher(memory_cost=32768, parallelism=2)
cookie = APIKeyCookie(name="afina", auto_error=False)
lifetime = 7 * 86400


def connection():
    with Session() as db:
        yield db


DB = Annotated[DBSession, Depends(connection)]


def optional_session(db: DB, token: Annotated[str | None, Security(cookie)]):
    if not token:
        return None
    try:
        data = jwt.decode(
            token,
            settings.jwt_secret,
            algorithms=["HS256"],
            options={"require": ["exp", "sub", "jti"]},
        )
    except jwt.InvalidTokenError:
        return None
    login = db.get(Login, data["jti"])
    if not login or login.user_id != data["sub"] or login.expires <= datetime.now(UTC):
        return None
    return login


OptionalSession = Annotated[Login | None, Depends(optional_session)]


@router.get("/session")
def session_status(session: OptionalSession) -> dict[str, bool]:
    return {"authenticated": session is not None}


def current(session: OptionalSession):
    if session is None:
        raise HTTPException(401, "Войдите в аккаунт.")
    return session


AccountSession = Annotated[Login, Depends(current)]


def sign_in(db, user, response):
    expires = datetime.now(UTC) + timedelta(seconds=lifetime)
    db.execute(delete(Login).where(Login.expires <= datetime.now(UTC)))
    session = Login(user_id=user.id, expires=expires)
    db.add(session)
    db.commit()
    token = jwt.encode(
        {"sub": user.id, "jti": session.id, "exp": expires},
        settings.jwt_secret,
        algorithm="HS256",
    )
    response.set_cookie(
        "afina",
        token,
        httponly=True,
        secure=settings.secure_cookie,
        samesite="lax",
        max_age=lifetime,
        path="/api",
    )
    return user


@router.post("/register", response_model=Account, status_code=201)
def register(data: Credentials, db: DB, response: Response):
    if len(data.password.strip()) < 8:
        raise HTTPException(422, "Введите не менее 8 символов пароля.")
    user = User(email=data.email.lower(), password_hash=hasher.hash(data.password))
    db.add(user)
    try:
        db.flush()
    except IntegrityError:
        raise HTTPException(409, "Эта почта уже зарегистрирована.")
    return sign_in(db, user, response)


@router.post("/login", response_model=Account)
def login(data: Credentials, db: DB, response: Response):
    user = db.scalar(select(User).where(User.email == data.email.lower()))
    try:
        if user and hasher.verify(user.password_hash, data.password):
            return sign_in(db, user, response)
    except VerificationError:
        pass
    raise HTTPException(401, "Неверная почта или пароль.")


@router.get("/me", response_model=Account)
def me(db: DB, session: AccountSession):
    return db.get(User, session.user_id)


@router.post("/logout", status_code=204)
def logout(db: DB, response: Response, session: AccountSession):
    db.delete(session)
    db.commit()
    response.delete_cookie("afina", path="/api")
