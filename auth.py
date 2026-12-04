import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import bcrypt
import jwt
import pyotp
from fastapi import HTTPException, Request, Response
from pydantic import BaseModel, Field


COOKIE_NAME = "rag_session"
REFRESH_COOKIE_NAME = "rag_refresh"
CSRF_COOKIE_NAME = "rag_csrf"


class LoginRequest(BaseModel):
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=8, max_length=128)
    role: str = Field(default="employee", pattern="^(employee|manager|hr)$")


class SignupRequest(LoginRequest):
    role: str = Field(default="employee", pattern="^(employee|manager|hr)$")
    email: str = Field(min_length=5, max_length=254)
    password_confirmation: str = Field(min_length=8, max_length=128)


class ForgotPasswordRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)


class ResetPasswordRequest(BaseModel):
    token: str = Field(min_length=32, max_length=128)
    password: str = Field(min_length=8, max_length=128)


class AdminLoginRequest(LoginRequest):
    mfa_code: str | None = Field(default=None, min_length=6, max_length=6)


class AuthStore:
    def __init__(self, configured_users: dict, users_file: Path):
        self.users_file = users_file
        self.db_path = users_file.with_suffix(".db")
        self._connect()
        self._create_schema()
        self.users: dict[str, dict[str, str]] = self._load_legacy_users()
        for username, data in configured_users.items():
            clean = username.strip()
            if clean:
                password = str(data.get("password", ""))
                role = str(data.get("role", "guest")).lower()
                if role not in {"guest", "employee", "manager", "hr", "admin", "super_admin"}:
                    role = "guest"
                existing = self.get_user(clean)
                if existing:
                    if role != existing["role"]:
                        with self._connect() as db:
                            db.execute("UPDATE users SET role=?,updated_at=? WHERE id=?", (role, datetime.now(timezone.utc).isoformat(), existing["id"]))
                    password_matches = False
                    if str(existing["password_hash"]).startswith("$2"):
                        try:
                            password_matches = bcrypt.checkpw(password.encode("utf-8"), str(existing["password_hash"]).encode("utf-8"))
                        except ValueError:
                            password_matches = False
                    else:
                        password_matches = hmac.compare_digest(str(existing["password_hash"]), password)
                    if password and not password_matches:
                        with self._connect() as db:
                            db.execute("UPDATE users SET password_hash=?,updated_at=? WHERE id=?", (self._hash_password(password), datetime.now(timezone.utc).isoformat(), existing["id"]))
                else:
                    self._create_user(clean, None, password, role, False)

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.db_path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def _create_schema(self) -> None:
        with self._connect() as db:
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id TEXT PRIMARY KEY,
                    username TEXT NOT NULL,
                    normalized_username TEXT NOT NULL UNIQUE,
                    email TEXT,
                    normalized_email TEXT UNIQUE,
                    password_hash TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'active',
                    mfa_enabled INTEGER NOT NULL DEFAULT 0,
                    mfa_secret TEXT,
                    role TEXT NOT NULL,
                    approval_status TEXT NOT NULL DEFAULT 'approved',
                    email_verified INTEGER NOT NULL DEFAULT 0,
                    email_verification_token TEXT,
                    last_login_at TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS refresh_sessions (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    token_hash TEXT NOT NULL UNIQUE,
                    expires_at TEXT NOT NULL,
                    revoked_at TEXT,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS password_reset_tokens (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    token_hash TEXT NOT NULL UNIQUE,
                    expires_at TEXT NOT NULL,
                    used_at TEXT,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS audit_logs (
                    id TEXT PRIMARY KEY,
                    actor_user_id TEXT,
                    action TEXT NOT NULL,
                    target TEXT,
                    metadata TEXT,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS login_attempts (
                    id TEXT PRIMARY KEY,
                    identifier TEXT NOT NULL,
                    failed_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_refresh_user ON refresh_sessions(user_id);
                CREATE INDEX IF NOT EXISTS idx_reset_user ON password_reset_tokens(user_id);
                """
            )
            columns = {row["name"] for row in db.execute("PRAGMA table_info(users)").fetchall()}
            if "mfa_secret" not in columns:
                db.execute("ALTER TABLE users ADD COLUMN mfa_secret TEXT")
            if "approval_status" not in columns:
                db.execute("ALTER TABLE users ADD COLUMN approval_status TEXT NOT NULL DEFAULT 'approved'")
            if "email_verified" not in columns:
                db.execute("ALTER TABLE users ADD COLUMN email_verified INTEGER NOT NULL DEFAULT 0")
            if "email_verification_token" not in columns:
                db.execute("ALTER TABLE users ADD COLUMN email_verification_token TEXT")

    def _load_legacy_users(self) -> dict[str, dict[str, str]]:
        legacy: dict[str, dict[str, str]] = {}
        if self.users_file.exists():
            try:
                loaded = json.loads(self.users_file.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    legacy = loaded
            except (json.JSONDecodeError, OSError):
                pass
        for username, data in legacy.items():
            if not isinstance(data, dict):
                continue
            if not self.get_user(username):
                self._create_user(
                    username,
                    None,
                    str(data.get("password", "")),
                    str(data.get("role", "guest")).lower(),
                    False,
                )
        return legacy

    def _load_file(self) -> dict[str, dict[str, str]]:
        if not self.users_file.exists():
            return {}
        try:
            data = json.loads(self.users_file.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (json.JSONDecodeError, OSError):
            return {}

    def _save(self) -> None:
        return

    @staticmethod
    def _hash_password(password: str) -> str:
        return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")

    def verify_password(self, username: str, password: str) -> bool:
        user = self.get_user(username)
        if not user or user["status"] != "active" or user["approval_status"] != "approved":
            return False
        stored = str(user["password_hash"])
        verified = bcrypt.checkpw(password.encode("utf-8"), stored.encode("utf-8")) if stored.startswith("$2") else hmac.compare_digest(stored, password)
        if verified:
            now = datetime.now(timezone.utc).isoformat()
            with self._connect() as db:
                db.execute("UPDATE users SET last_login_at=?, updated_at=? WHERE id=?", (now, now, user["id"]))
            self.audit(user["id"], "login.success", username)
        return verified

    def signup(self, username: str, password: str, role: str, email: str) -> bool:
        username = username.strip()
        email = email.strip().lower()
        normalized = username.casefold()
        normalized_email = email.casefold()
        if not username or not email or role not in {"employee", "manager", "hr"}:
            return False
        if self.get_user(normalized) or self.get_user(normalized_email):
            return False
        approval = "approved" if role == "employee" else "pending"
        user_id = str(uuid.uuid4())
        now = datetime.now(timezone.utc).isoformat()
        verification_token = secrets.token_urlsafe(32)
        try:
            with self._connect() as db:
                db.execute(
                    "INSERT INTO users(id, username, normalized_username, email, normalized_email, password_hash, status, approval_status, email_verification_token, role, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                    (user_id, username, normalized, email, normalized_email, self._hash_password(password), "active", approval, verification_token, role, now, now),
                )
            self.audit(user_id, "user.registration_requested", username, {"role": role, "approval_status": approval})
            return True
        except sqlite3.IntegrityError:
            return False

    def _create_user(self, username: str, email: str | None, password: str, role: str, is_plain_password: bool) -> str | None:
        user_id = str(uuid.uuid4())
        now = datetime.now(timezone.utc).isoformat()
        normalized = username.strip().casefold()
        password_hash = self._hash_password(password) if is_plain_password or not str(password).startswith("$2") else str(password)
        try:
            with self._connect() as db:
                db.execute(
                    "INSERT INTO users(id, username, normalized_username, email, normalized_email, password_hash, status, role, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (user_id, username.strip(), normalized, email, email.casefold() if email else None, password_hash, "active", role, now, now),
                )
            self.audit(user_id, "user.created", username)
            return user_id
        except sqlite3.IntegrityError:
            return None

    def get_user(self, username: str) -> dict | None:
        normalized = username.strip().casefold()
        with self._connect() as db:
            row = db.execute(
                "SELECT * FROM users WHERE normalized_username=? OR normalized_email=?",
                (normalized, normalized),
            ).fetchone()
        return dict(row) if row else None

    def role_for(self, username: str) -> str:
        user = self.get_user(username)
        if not user or user["status"] != "active" or user["approval_status"] != "approved":
            return "guest"
        role = str(user["role"]).strip().lower()
        return role if role in {"guest", "employee", "manager", "hr", "admin", "super_admin"} else "guest"

    def set_status(self, username: str, status: str, actor_id: str | None = None) -> bool:
        if status not in {"active", "suspended", "disabled"}:
            return False
        user = self.get_user(username)
        if not user:
            return False
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as db:
            db.execute("UPDATE users SET status=?, updated_at=? WHERE id=?", (status, now, user["id"]))
            if status != "active":
                db.execute("UPDATE refresh_sessions SET revoked_at=? WHERE user_id=? AND revoked_at IS NULL", (now, user["id"]))
        self.audit(actor_id, "user.status_changed", username, {"status": status})
        return True

    def set_role(self, username: str, role: str, actor_id: str | None = None) -> bool:
        if role not in {"guest", "employee", "manager", "hr", "admin", "super_admin"}:
            return False
        user = self.get_user(username)
        if not user:
            return False
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as db:
            db.execute("UPDATE users SET role=?,updated_at=? WHERE id=?", (role, now, user["id"]))
            db.execute("UPDATE refresh_sessions SET revoked_at=? WHERE user_id=? AND revoked_at IS NULL", (now, user["id"]))
        self.audit(actor_id, "user.role_changed", username, {"role": role})
        return True

    def approve_registration(self, username: str, actor_id: str | None = None) -> bool:
        user = self.get_user(username)
        if not user or user["role"] not in {"manager", "hr"}:
            return False
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as db:
            db.execute("UPDATE users SET approval_status='approved',updated_at=? WHERE id=?", (now, user["id"]))
        self.audit(actor_id, "registration.approved", username)
        return True

    def reject_registration(self, username: str, actor_id: str | None = None) -> bool:
        user = self.get_user(username)
        if not user:
            return False
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as db:
            db.execute("UPDATE users SET approval_status='rejected', status='disabled',updated_at=? WHERE id=?", (now, user["id"]))
        self.audit(actor_id, "registration.rejected", username)
        return True

    def login_allowed(self, identifier: str, limit: int = 5, window_seconds: int = 300) -> bool:
        cutoff = (datetime.now(timezone.utc) - timedelta(seconds=window_seconds)).isoformat()
        normalized = identifier.strip().casefold()
        with self._connect() as db:
            db.execute("DELETE FROM login_attempts WHERE failed_at < ?", (cutoff,))
            count = db.execute("SELECT COUNT(*) FROM login_attempts WHERE identifier=?", (normalized,)).fetchone()[0]
        return count < limit

    def record_failed_login(self, identifier: str) -> None:
        normalized = identifier.strip().casefold()
        with self._connect() as db:
            db.execute(
                "INSERT INTO login_attempts(id,identifier,failed_at) VALUES(?,?,?)",
                (str(uuid.uuid4()), normalized, datetime.now(timezone.utc).isoformat()),
            )

    def audit(self, actor_id: str | None, action: str, target: str | None = None, metadata: dict | None = None) -> None:
        with self._connect() as db:
            db.execute(
                "INSERT INTO audit_logs(id, actor_user_id, action, target, metadata, created_at) VALUES(?,?,?,?,?,?)",
                (str(uuid.uuid4()), actor_id, action, target, json.dumps(metadata or {}, sort_keys=True), datetime.now(timezone.utc).isoformat()),
            )

    def list_audit(self, limit: int = 100) -> list[dict]:
        with self._connect() as db:
            rows = db.execute("SELECT * FROM audit_logs ORDER BY created_at DESC LIMIT ?", (max(1, min(limit, 500)),)).fetchall()
        return [dict(row) for row in rows]

    def create_refresh_session(self, username: str, days: int = 7) -> str | None:
        user = self.get_user(username)
        if not user or user["status"] != "active":
            return None
        raw = secrets.token_urlsafe(48)
        token_hash = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        now = datetime.now(timezone.utc)
        with self._connect() as db:
            db.execute(
                "INSERT INTO refresh_sessions(id,user_id,token_hash,expires_at,created_at) VALUES(?,?,?,?,?)",
                (str(uuid.uuid4()), user["id"], token_hash, (now + timedelta(days=days)).isoformat(), now.isoformat()),
            )
        self.audit(user["id"], "refresh_session.created", username)
        return raw

    def rotate_refresh_session(self, raw: str) -> dict | None:
        token_hash = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        now = datetime.now(timezone.utc)
        with self._connect() as db:
            row = db.execute(
                """
                SELECT r.id,r.user_id,r.expires_at,r.revoked_at,u.username,u.role,u.status
                FROM refresh_sessions r JOIN users u ON u.id=r.user_id
                WHERE r.token_hash=? 
                """,
                (token_hash,),
            ).fetchone()
            if not row:
                return None
            if row["revoked_at"] or row["status"] != "active":
                return None
            if datetime.fromisoformat(row["expires_at"]) <= now:
                db.execute("UPDATE refresh_sessions SET revoked_at=? WHERE id=?", (now.isoformat(), row["id"]))
                return None
            db.execute("UPDATE refresh_sessions SET revoked_at=? WHERE id=?", (now.isoformat(), row["id"]))
        replacement = self.create_refresh_session(row["username"], days=7)
        if not replacement:
            return None
        return {"username": row["username"], "role": row["role"], "refresh_token": replacement}

    def revoke_refresh_sessions(self, username: str) -> None:
        user = self.get_user(username)
        if not user:
            return
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as db:
            db.execute("UPDATE refresh_sessions SET revoked_at=? WHERE user_id=? AND revoked_at IS NULL", (now, user["id"]))
        self.audit(user["id"], "refresh_sessions.revoked", username)

    def create_password_reset(self, username: str) -> str | None:
        user = self.get_user(username)
        if not user or user["status"] != "active":
            return None
        raw = secrets.token_urlsafe(32)
        token_hash = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        now = datetime.now(timezone.utc)
        with self._connect() as db:
            db.execute(
                "INSERT INTO password_reset_tokens(id,user_id,token_hash,expires_at,created_at) VALUES(?,?,?,?,?)",
                (str(uuid.uuid4()), user["id"], token_hash, (now + timedelta(minutes=30)).isoformat(), now.isoformat()),
            )
        self.audit(user["id"], "password_reset.requested", username)
        return raw

    def consume_password_reset(self, raw: str, new_password: str) -> bool:
        token_hash = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        now = datetime.now(timezone.utc)
        with self._connect() as db:
            row = db.execute(
                "SELECT id,user_id,expires_at,used_at FROM password_reset_tokens WHERE token_hash=?",
                (token_hash,),
            ).fetchone()
            if not row or row["used_at"] or datetime.fromisoformat(row["expires_at"]) <= now:
                return False
            db.execute("UPDATE password_reset_tokens SET used_at=? WHERE id=?", (now.isoformat(), row["id"]))
            db.execute("UPDATE users SET password_hash=?, updated_at=? WHERE id=?", (self._hash_password(new_password), now.isoformat(), row["user_id"]))
            db.execute("UPDATE refresh_sessions SET revoked_at=? WHERE user_id=? AND revoked_at IS NULL", (now.isoformat(), row["user_id"]))
        self.audit(row["user_id"], "password_reset.completed")
        return True

    def provision_mfa(self, username: str) -> str | None:
        user = self.get_user(username)
        if not user:
            return None
        secret = pyotp.random_base32()
        with self._connect() as db:
            db.execute("UPDATE users SET mfa_secret=? WHERE id=?", (secret, user["id"]))
        self.audit(user["id"], "mfa.provisioned", username)
        return secret

    def verify_mfa(self, username: str, code: str) -> bool:
        user = self.get_user(username)
        secret = str(user.get("mfa_secret") or "") if user else ""
        if not secret:
            return False
        return pyotp.TOTP(secret).verify(code, valid_window=1)

    def enable_mfa(self, username: str, code: str) -> bool:
        if not self.verify_mfa(username, code):
            return False
        user = self.get_user(username)
        if not user:
            return False
        with self._connect() as db:
            db.execute("UPDATE users SET mfa_enabled=1,updated_at=? WHERE id=?", (datetime.now(timezone.utc).isoformat(), user["id"]))
        self.audit(user["id"], "mfa.enabled", username)
        return True


class AuthService:
    def __init__(self, secret: str, minutes: int = 15, secure_cookie: bool = False):
        self.secret = secret
        self.minutes = minutes
        self.secure_cookie = secure_cookie

    def encode(self, username: str, role: str) -> str:
        now = datetime.now(timezone.utc)
        payload = {
            "sub": username,
            "role": role,
            "iat": now,
            "exp": now + timedelta(minutes=self.minutes),
            "jti": secrets.token_urlsafe(24),
        }
        key = hashlib.sha256(self.secret.encode("utf-8")).digest()
        return jwt.encode(payload, key, algorithm="HS256")

    def decode(self, token: str) -> dict:
        try:
            key = hashlib.sha256(self.secret.encode("utf-8")).digest()
            return jwt.decode(token, key, algorithms=["HS256"], options={"require": ["sub", "role", "exp", "iat"]})
        except jwt.PyJWTError:
            raise HTTPException(status_code=401, detail="Invalid or expired session") from None

    def set_cookie(self, response: Response, token: str) -> None:
        response.set_cookie(
            COOKIE_NAME,
            token,
            httponly=True,
            secure=self.secure_cookie,
            samesite="lax",
            max_age=self.minutes * 60,
        )

    def clear_cookie(self, response: Response) -> None:
        response.delete_cookie(COOKIE_NAME, httponly=True, secure=self.secure_cookie, samesite="lax")
        response.delete_cookie(REFRESH_COOKIE_NAME, httponly=True, secure=self.secure_cookie, samesite="lax")

    def set_refresh_cookie(self, response: Response, token: str) -> None:
        response.set_cookie(
            REFRESH_COOKIE_NAME,
            token,
            httponly=True,
            secure=self.secure_cookie,
            samesite="lax",
            max_age=7 * 24 * 60 * 60,
        )

    def set_csrf_cookie(self, response: Response) -> str:
        token = secrets.token_urlsafe(32)
        response.set_cookie(
            CSRF_COOKIE_NAME,
            token,
            httponly=False,
            secure=self.secure_cookie,
            samesite="lax",
            max_age=24 * 60 * 60,
        )
        return token


def password_strength(password: str) -> bool:
    return len(password) >= 8 and any(c.islower() for c in password) and any(c.isupper() for c in password) and any(c.isdigit() for c in password)


def auth_dependency(auth_service: AuthService):
    async def dependency(request: Request) -> str | None:
        token = request.cookies.get(COOKIE_NAME)
        if not token:
            return None
        try:
            payload = auth_service.decode(token)
            return str(payload["sub"])
        except HTTPException:
            return None

    return dependency
