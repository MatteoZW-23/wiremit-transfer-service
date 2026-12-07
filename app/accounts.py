import hashlib
import hmac
import os
import re
import secrets
from typing import Annotated

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from psycopg.rows import dict_row
from pydantic import BaseModel, StringConstraints, field_validator

router = APIRouter(prefix="/account")
SESSION_COOKIE = "wiremit_session"
SESSION_SECONDS = 8 * 60 * 60
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


def connect_database():
    return psycopg.connect(
        os.environ["DATABASE_URL"], row_factory=dict_row, connect_timeout=3
    )


def database():
    with connect_database() as connection:
        yield connection


DB = Annotated[psycopg.Connection, Depends(database, scope="function")]


class Credentials(BaseModel):
    email: Annotated[str, StringConstraints(strip_whitespace=True, max_length=254)]
    password: Annotated[str, StringConstraints(min_length=10, max_length=128)]

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value):
            raise ValueError("Enter a valid email address")
        return value.lower()


class Registration(Credentials):
    name: Name


class RecipientInput(BaseModel):
    name: Name


def password_digest(password: str, salt: bytes) -> str:
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1).hex()


def session_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def signed_in_customer(request: Request, db: DB):
    token = request.cookies.get(SESSION_COOKIE, "")
    if not token:
        raise HTTPException(401, "Sign in to continue")
    account = db.execute(
        """
        SELECT c.id, c.name, a.email
        FROM account_sessions AS s
        JOIN accounts AS a ON a.customer_id = s.customer_id
        JOIN customers AS c ON c.id = a.customer_id
        WHERE s.token_hash = %s AND s.expires_at > CURRENT_TIMESTAMP
        """,
        (session_hash(token),),
    ).fetchone()
    if account is None:
        raise HTTPException(401, "Your session expired. Sign in again")
    return account


SignedIn = Annotated[dict, Depends(signed_in_customer)]


def require_customer_access(db: psycopg.Connection, request: Request, customer_id: int):
    registered = db.execute(
        "SELECT 1 FROM accounts WHERE customer_id = %s", (customer_id,)
    ).fetchone()
    if registered and signed_in_customer(request, db)["id"] != customer_id:
        raise HTTPException(403, "This transfer belongs to another customer")


def start_session(db: psycopg.Connection, request: Request, response: Response, customer_id: int):
    previous = request.cookies.get(SESSION_COOKIE)
    if previous:
        db.execute("DELETE FROM account_sessions WHERE token_hash = %s", (session_hash(previous),))
    db.execute("DELETE FROM account_sessions WHERE expires_at <= CURRENT_TIMESTAMP")
    token = secrets.token_urlsafe(32)
    db.execute(
        "INSERT INTO account_sessions (token_hash, customer_id) VALUES (%s, %s)",
        (session_hash(token), customer_id),
    )
    response.set_cookie(
        SESSION_COOKIE, token, max_age=SESSION_SECONDS, httponly=True,
        secure=request.url.scheme == "https", samesite="strict",
    )


@router.post("/register", status_code=201)
def register(body: Registration, request: Request, response: Response, db: DB):
    salt = secrets.token_bytes(16)
    password_hash = salt.hex() + ":" + password_digest(body.password, salt)
    customer_id = db.execute(
        "INSERT INTO customers (name) VALUES (%s) RETURNING id", (body.name,)
    ).fetchone()["id"]
    result = db.execute(
        """
        INSERT INTO accounts (customer_id, email, password_hash) VALUES (%s, %s, %s)
        ON CONFLICT (email) DO NOTHING RETURNING customer_id
        """,
        (customer_id, body.email, password_hash),
    ).fetchone()
    if result is None:
        raise HTTPException(409, "An account already uses that email")
    start_session(db, request, response, customer_id)
    return {"id": customer_id, "name": body.name, "email": body.email}


@router.post("/login")
def login(body: Credentials, request: Request, response: Response, db: DB):
    account = db.execute(
        """
        SELECT c.id, c.name, a.email, a.password_hash
        FROM accounts AS a JOIN customers AS c ON c.id = a.customer_id
        WHERE a.email = %s
        """,
        (body.email,),
    ).fetchone()
    stored = account["password_hash"] if account else ("00" * 16 + ":" + "0" * 128)
    salt, expected = stored.split(":")
    verified = hmac.compare_digest(password_digest(body.password, bytes.fromhex(salt)), expected)
    if not account or not verified:
        raise HTTPException(401, "Email or password is incorrect")
    account.pop("password_hash")
    start_session(db, request, response, account["id"])
    return account


@router.post("/logout", status_code=204)
def logout(request: Request, response: Response, db: DB):
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        db.execute("DELETE FROM account_sessions WHERE token_hash = %s", (session_hash(token),))
    response.delete_cookie(SESSION_COOKIE)


@router.get("/me")
def me(account: SignedIn):
    return account


@router.get("/recipients")
def list_recipients(account: SignedIn, db: DB):
    return db.execute(
        "SELECT id, name FROM recipients WHERE customer_id = %s ORDER BY name, id",
        (account["id"],),
    ).fetchall()


@router.post("/recipients", status_code=201)
def add_recipient(body: RecipientInput, account: SignedIn, db: DB):
    return db.execute(
        "INSERT INTO recipients (customer_id, name) VALUES (%s, %s) RETURNING id, name",
        (account["id"], body.name),
    ).fetchone()
