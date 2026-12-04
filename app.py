"""Gradio chat UI for the enterprise RAG engine.

    python app.py

Roles come from the login (UI_USERS in .env). Only with DEV_MODE=true and no UI_USERS does the
UI show a role picker - that mode lets anyone read restricted documents, so never expose it.
"""

import html
import logging
from pathlib import Path
import secrets

import gradio as gr
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import ValidationError
import uvicorn

from ui_theme import CSS, THEME, header

from auth import (
    AuthService,
    AuthStore,
    LoginRequest,
    SignupRequest,
    auth_dependency,
    password_strength,
    CSRF_COOKIE_NAME,
    REFRESH_COOKIE_NAME,
    ForgotPasswordRequest,
    ResetPasswordRequest,
    AdminLoginRequest,
)
from rag.access import ROLES, AccessLevel
from rag.answer import RAGEngine
from rag.config import get_settings
from rag.logging_conf import setup_logging

setup_logging()
log = logging.getLogger("ui")
settings = get_settings()
if not settings.ui_users and not settings.dev_mode:
    raise SystemExit("Set UI_USERS in .env (or DEV_MODE=true for local testing).")
DEV_PICKER = settings.dev_mode and not settings.ui_users
MAX_QUESTION_CHARS = 4000
engine = RAGEngine(settings)
AUTH_STORE = AuthStore(settings.ui_users, settings.auth_users_file)


def _jwt_secret() -> str:
    if settings.jwt_secret:
        return settings.jwt_secret
    secret_file = settings.auth_users_file.parent / ".jwt_secret"
    secret_file.parent.mkdir(parents=True, exist_ok=True)
    try:
        existing = secret_file.read_text(encoding="utf-8").strip()
        if existing:
            return existing
    except OSError:
        pass
    value = secrets.token_urlsafe(48)
    secret_file.write_text(value, encoding="utf-8")
    try:
        secret_file.chmod(0o600)
    except OSError:
        pass
    return value


AUTH_SERVICE = AuthService(_jwt_secret(), settings.jwt_minutes, settings.jwt_secure_cookie)

BADGE = {
    AccessLevel.PUBLIC: ("Public", "badge-public"),
    AccessLevel.INTERNAL: ("Internal", "badge-internal"),
    AccessLevel.CONFIDENTIAL: ("Confidential", "badge-confidential"),
    AccessLevel.RESTRICTED: ("Restricted", "badge-restricted"),
}
EXAMPLES = [
    "Who founded the company, and when?",
    "Which products do we sell?",
    "What does the Roadway contract cover?",
    "What is Alex Chen's job title?",
]
EMPTY_SOURCES = (
    "<div class='sources-empty'><p><b>No sources yet.</b></p>"
    "<p>Ask a question and the documents used for the answer will appear here.</p></div>"
)


def login(username: str, password: str) -> bool:
    return AUTH_STORE.verify_password(username, password)


def role_of(request: gr.Request, picked: str | None) -> str:
    if DEV_PICKER:
        return picked or "guest"
    username = getattr(request, "username", None) or ""
    return AUTH_STORE.role_for(username)


def render_sources(result) -> str:
    if not result.chunks:
        return EMPTY_SOURCES
    cited = {c.number for c in result.citations}
    out = ["<h2 class='sources-title'>Sources</h2>"]
    if result.rewritten_query:
        out.append(f"<p class='sources-query'>Searched for: <q>{html.escape(result.rewritten_query)}</q></p>")
    for i, chunk in enumerate(result.chunks, start=1):
        label, css = BADGE[AccessLevel(min(chunk.access_level, 3))]
        star = " <span class='cited'>Cited</span>" if i in cited else ""
        out.append(
            f"<details class='source'{' open' if i in cited else ''}><summary><b>[{i}]</b> "
            f"{html.escape(chunk.source)} <span class='badge {css}'>{label}</span>{star}</summary>"
            f"<pre>{html.escape(chunk.text)}</pre></details>"
        )
    return "\n".join(out)


def to_text(content) -> str:
    """Gradio 6 delivers message content as a list of parts: [{'type': 'text', 'text': ...}]."""
    if isinstance(content, list):
        return " ".join(p["text"] for p in content if isinstance(p, dict) and isinstance(p.get("text"), str))
    return content if isinstance(content, str) else ""


def add_question(message: str, history: list):
    """Step 1 (instant): show the question, clear and lock the input."""
    question = to_text(message).strip()
    if not question:
        return gr.update(), history, gr.update(), gr.update()
    if len(question) > MAX_QUESTION_CHARS:
        raise gr.Error("Questions must be 4,000 characters or fewer.")
    history = history + [{"role": "user", "content": question}]
    loading = "<p class='sources-loading'>Finding relevant documents…</p>"
    return gr.update(value="", interactive=False), history, gr.update(interactive=False, value="Searching…"), loading


def answer(history: list, picked_role: str | None, request: gr.Request):
    """Step 2 (slow): answer the last user message."""
    unlocked = gr.update(interactive=True, value="Ask"), gr.update(interactive=True)
    if not history or history[-1]["role"] != "user":
        return history, gr.update(), *unlocked
    question = to_text(history[-1]["content"])
    # Textbox.max_length is a browser constraint; callbacks can also be called directly.
    if not question.strip() or len(question) > MAX_QUESTION_CHARS:
        reply = "Please enter a question between 1 and 4,000 characters."
        return history + [{"role": "assistant", "content": reply}], EMPTY_SOURCES, *unlocked
    prior = history[:-1]  # engine.answer() cleans and flattens history itself
    try:
        result = engine.answer(question, role=role_of(request, picked_role), history=prior)
        reply, sources = result.answer, render_sources(result)
    except Exception:
        log.exception("answer failed")  # details go to the log, not to the user
        reply = "Sorry, I couldn't reach the answer service. Please try again in a moment."
        sources = EMPTY_SOURCES
    return history + [{"role": "assistant", "content": reply}], sources, *unlocked


def whoami(request: gr.Request) -> str:
    if DEV_PICKER:
        return "<p class='whoami warn'>Dev mode: anyone can pick any role. Don't expose this UI.</p>"
    name = html.escape(getattr(request, "username", "") or "")
    access = html.escape(role_of(request, None))
    return (
        f"<p class='whoami'>Signed in as <b>{name}</b> · access: <b>{access}</b>"
        f' · <a class=\"logout-link\" href=\"/logout\">Logout</a></p>'
    )


with gr.Blocks(title=f"{settings.company_name} Knowledge Assistant", fill_width=True) as ui:
    gr.HTML(header(
        f"{settings.company_name} Knowledge Assistant",
        "Ask about our company, products, contracts and people. Every answer cites the documents it came from.",
        ["Cited answers", "Only shows what your role may see"],
    ))
    with gr.Row(equal_height=False):
        with gr.Column(scale=3, min_width=320):
            identity = gr.HTML()
            role = gr.Dropdown(ROLES, value="employee", label="Role (dev mode only)", visible=DEV_PICKER)
            chatbot = gr.Chatbot(
                height="min(62vh, 560px)",
                label="Conversation",
                placeholder="**Ask anything about the company.**\nTry one of the examples below.",
                elem_id="chat",
            )
            with gr.Row(elem_classes="composer"):
                message = gr.Textbox(
                    placeholder="Ask about the company, products, contracts, people…",
                    label="Your question",
                    show_label=False,
                    lines=1,
                    max_lines=6,
                    max_length=MAX_QUESTION_CHARS,
                    scale=5,
                )
                send = gr.Button("Ask", variant="primary", scale=1, min_width=96)
            gr.Examples(EXAMPLES, inputs=message, label="Examples")
            clear = gr.Button("New conversation", variant="secondary", size="sm", elem_classes="new-chat")
        with gr.Column(scale=2, min_width=300, elem_classes="sources-panel"):
            sources = gr.HTML(EMPTY_SOURCES)

    ui.load(whoami, None, identity)
    for trigger in (send.click, message.submit):
        trigger(add_question, [message, chatbot], [message, chatbot, send, sources], queue=False).then(
            answer, [chatbot, role], [chatbot, sources, send, message]
        )
    clear.click(lambda: ([], EMPTY_SOURCES), None, [chatbot, sources], queue=False)


def auth_page(error: str = "", signup: bool = False) -> HTMLResponse:
    active = "signup" if signup else "login"
    message = html.escape(error)
    login_active = "active" if active == "login" else ""
    signup_active = "active" if active == "signup" else ""
    login_panel = "block" if active == "login" else "none"
    signup_panel = "block" if active == "signup" else "none"
    page = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(settings.company_name)} Knowledge Assistant</title>
<style>
:root{{font-family:Inter,system-ui,-apple-system,\"Segoe UI\",sans-serif;color:#0f172a;background:#f4f6f8}}
*{{box-sizing:border-box}}body{{margin:0;min-height:100vh;display:grid;place-items:center;padding:24px}}
.card{{width:min(420px,100%);background:#fff;border:1px solid #dde3ea;border-radius:14px;box-shadow:0 18px 50px rgba(15,23,42,.12);overflow:hidden}}
.brand{{background:#1f4e79;color:#fff;padding:20px 24px;font-weight:700;font-size:1.15rem}}
.body{{padding:24px}}.tabs{{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-bottom:18px}}
.tab{{border:1px solid #c5ced8;border-radius:8px;background:white;padding:9px;cursor:pointer;font-weight:700;color:#475569}}
.tab.active{{background:#e8eff7;border-color:#1f4e79;color:#1f4e79}}form{{display:grid;gap:12px}}
label{{display:grid;gap:6px;font-size:.86rem;font-weight:700;color:#334155}}
input,select{{width:100%;height:42px;border:1px solid #c5ced8;border-radius:8px;padding:0 12px;font:inherit}}
button.submit{{height:44px;border:0;border-radius:8px;background:#1f4e79;color:white;font-weight:700;cursor:pointer}}
.guest{{width:100%;height:42px;border:1px solid #c5ced8;border-radius:8px;background:#fff;color:#334155;font-weight:700;cursor:pointer;margin-top:10px}}
.forgot{{display:block;margin-top:8px;text-align:right;color:#1f4e79;font-size:.82rem;text-decoration:none}}
.error{{min-height:20px;color:#991b1b;font-size:.86rem}}[hidden]{{display:none}}
</style></head><body><main class="card"><div class="brand">{html.escape(settings.company_name)} Knowledge Assistant</div>
<div class="body"><div class="tabs"><button class="tab {login_active}" type="button" data-tab="login">Login</button><button class="tab {signup_active}" type="button" data-tab="signup">Sign up</button></div>
<div class="error">{message}</div>
<form id="login" style="display:{login_panel}" data-auth-form>
<label>Username<input name="username" autocomplete="username" minlength="3" maxlength="64" required></label>
<label>Password<input name="password" type="password" autocomplete="current-password" minlength="8" maxlength="128" required></label>
<label>Role<select name="role"><option value="employee">Employee</option><option value="manager">Manager</option><option value="hr">HR</option></select></label>
<button class="submit" type="submit">Login</button><a class="forgot" href="/forgot">Forgot password?</a></form>
<button class="guest" type="button" onclick="window.location.assign('/guest')">Continue as Guest</button>
<form id="signup" style="display:{signup_panel}" data-auth-form>
<label>Username<input name="username" autocomplete="username" minlength="3" maxlength="64" required></label>
<label>Email<input name="email" type="email" autocomplete="email" maxlength="254" required></label>
<label>Password<input name="password" type="password" autocomplete="new-password" minlength="8" maxlength="128" required></label>
<label>Confirm password<input name="password_confirmation" type="password" autocomplete="new-password" minlength="8" maxlength="128" required></label>
<label>Role<select name="role"><option value="employee">Employee</option><option value="manager">Manager</option><option value="hr">HR</option></select></label>
<button class="submit" type="submit">Create account</button></form></div></main>
<script>
const tabs=document.querySelectorAll('[data-tab]');
function show(name){{document.querySelectorAll('[data-auth-form]').forEach(form=>form.style.display=form.id===name?'grid':'none');tabs.forEach(t=>t.classList.toggle('active',t.dataset.tab===name));}}
tabs.forEach(t=>t.addEventListener('click',()=>show(t.dataset.tab)));
document.querySelectorAll('[data-auth-form]').forEach(form=>form.addEventListener('submit',async event=>{{
event.preventDefault();const data=Object.fromEntries(new FormData(form));
const response=await fetch(form.id==='signup'?'/auth/signup':'/auth/login',{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify(data),credentials:'same-origin'}});
if(response.status===202){{document.querySelector('.error').textContent='Registration submitted for administrator approval.';return;}}
if(response.ok){{window.location.assign('/dashboard');return;}}
const body=await response.json().catch(()=>({{}}));document.querySelector('.error').textContent=body.detail||'Authentication failed';
}}));
</script></body></html>"""
    return HTMLResponse(page)


def create_frontend_app() -> FastAPI:
    app = FastAPI(title=f"{settings.company_name} Knowledge Assistant")

    def require_csrf(request: Request) -> None:
        cookie = request.cookies.get(CSRF_COOKIE_NAME)
        header = request.headers.get("x-csrf-token")
        if not cookie or not header or not secrets.compare_digest(cookie, header):
            raise HTTPException(status_code=403, detail="CSRF validation failed")

    @app.get("/")
    async def root(request: Request):
        token = request.cookies.get("rag_session")
        if token:
            try:
                AUTH_SERVICE.decode(token)
                return RedirectResponse("/chat")
            except HTTPException:
                pass
        return RedirectResponse("/login")

    @app.get("/login")
    async def login_page():
        return auth_page()

    @app.get("/signup")
    async def signup_page():
        return auth_page(signup=True)

    @app.get("/forgot")
    async def forgot_page():
        page = f"""<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Forgot password</title><style>body{{font-family:system-ui;margin:0;min-height:100vh;display:grid;place-items:center;background:#f4f6f8}}main{{width:min(420px,100%);background:#fff;border:1px solid #dde3ea;border-radius:14px;padding:24px}}form{{display:grid;gap:12px}}input,button{{height:44px;border-radius:8px;padding:0 12px}}button{{border:0;background:#1f4e79;color:#fff;font-weight:700}}.message{{min-height:20px;color:#475569}}</style></head>
<body><main><h1>Forgot password</h1><p>Enter your username or email.</p><form id="reset"><input name="email" autocomplete="email" required><button>Request reset</button></form><p class="message"></p><a href="/login">Back to login</a></main>
<script>document.querySelector('#reset').addEventListener('submit',async e=>{{e.preventDefault();const data=Object.fromEntries(new FormData(e.target));await fetch('/auth/forgot',{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify(data)}});document.querySelector('.message').textContent='If the account exists, password reset instructions have been sent.';}});</script></body></html>"""
        return HTMLResponse(page)

    @app.get("/guest")
    async def guest():
        response = RedirectResponse("/dashboard", status_code=302)
        token = AUTH_SERVICE.encode("guest", "guest")
        AUTH_SERVICE.set_cookie(response, token)
        AUTH_SERVICE.set_csrf_cookie(response)
        return response

    @app.post("/auth/login")
    async def auth_login(payload: LoginRequest):
        if not AUTH_STORE.login_allowed(payload.username):
            raise HTTPException(status_code=429, detail="Too many login attempts. Try again later.")
        if not AUTH_STORE.verify_password(payload.username, payload.password):
            AUTH_STORE.record_failed_login(payload.username)
            raise HTTPException(status_code=401, detail="Invalid username or password")
        user = AUTH_STORE.get_user(payload.username)
        if not user or user["role"] != payload.role:
            AUTH_STORE.record_failed_login(payload.username)
            raise HTTPException(status_code=401, detail="Invalid username, password, or role")
        role = AUTH_STORE.role_for(payload.username)
        token = AUTH_SERVICE.encode(payload.username, role)
        response = RedirectResponse("/dashboard", status_code=302)
        AUTH_SERVICE.set_cookie(response, token)
        refresh = AUTH_STORE.create_refresh_session(payload.username)
        if refresh:
            AUTH_SERVICE.set_refresh_cookie(response, refresh)
        AUTH_SERVICE.set_csrf_cookie(response)
        return response

    @app.post("/auth/signup")
    async def auth_signup(payload: SignupRequest):
        if not password_strength(payload.password):
            raise HTTPException(status_code=400, detail="Password needs 8 characters, uppercase, lowercase and a number")
        if payload.password != payload.password_confirmation:
            raise HTTPException(status_code=400, detail="Password confirmation does not match")
        if not AUTH_STORE.signup(payload.username, payload.password, payload.role, payload.email):
            raise HTTPException(status_code=409, detail="Username is already registered")
        if payload.role != "employee":
            return HTMLResponse(
                "<p>Registration submitted for administrator approval.</p><a href='/login'>Return to login</a>",
                status_code=202,
            )
        token = AUTH_SERVICE.encode(payload.username, payload.role)
        response = RedirectResponse("/dashboard", status_code=302)
        AUTH_SERVICE.set_cookie(response, token)
        refresh = AUTH_STORE.create_refresh_session(payload.username)
        if refresh:
            AUTH_SERVICE.set_refresh_cookie(response, refresh)
        AUTH_SERVICE.set_csrf_cookie(response)
        return response

    @app.get("/auth/me")
    async def auth_me(request: Request):
        token = request.cookies.get("rag_session")
        if not token:
            raise HTTPException(status_code=401, detail="Not authenticated")
        payload = AUTH_SERVICE.decode(token)
        username = str(payload["sub"])
        role = "guest" if username == "guest" else AUTH_STORE.role_for(username)
        if username != "guest" and not AUTH_STORE.get_user(username):
            raise HTTPException(status_code=401, detail="Invalid or expired session")
        return {"username": username, "role": role}

    @app.post("/auth/refresh")
    async def auth_refresh(request: Request):
        raw = request.cookies.get(REFRESH_COOKIE_NAME)
        if not raw:
            raise HTTPException(status_code=401, detail="Refresh session missing")
        rotated = AUTH_STORE.rotate_refresh_session(raw)
        if not rotated:
            raise HTTPException(status_code=401, detail="Refresh session invalid or revoked")
        token = AUTH_SERVICE.encode(rotated["username"], rotated["role"])
        response = RedirectResponse("/chat", status_code=302)
        AUTH_SERVICE.set_cookie(response, token)
        AUTH_SERVICE.set_refresh_cookie(response, rotated["refresh_token"])
        AUTH_SERVICE.set_csrf_cookie(response)
        return response

    @app.post("/auth/forgot")
    async def auth_forgot(payload: ForgotPasswordRequest):
        # Deliberately return the same response whether or not the account exists.
        _ = AUTH_STORE.create_password_reset(payload.email)
        return {"detail": "If the account exists, password reset instructions have been sent."}

    @app.post("/auth/reset")
    async def auth_reset(payload: ResetPasswordRequest):
        if not password_strength(payload.password):
            raise HTTPException(status_code=400, detail="Password needs 8 characters, uppercase, lowercase and a number")
        if not AUTH_STORE.consume_password_reset(payload.token, payload.password):
            raise HTTPException(status_code=400, detail="Reset link is invalid or expired")
        return {"detail": "Password reset successfully"}

    def admin_principal(request: Request) -> dict:
        token = request.cookies.get("rag_session")
        if not token:
            raise HTTPException(status_code=401, detail="Administration login required")
        payload = AUTH_SERVICE.decode(token)
        username = str(payload["sub"])
        user = AUTH_STORE.get_user(username)
        if not user or user["status"] != "active" or user["role"] not in {"admin", "super_admin"}:
            raise HTTPException(status_code=403, detail="Administrator privileges required")
        return {"username": username, "role": user["role"], "id": user["id"]}

    @app.get("/admin/login")
    async def admin_login_page():
        page = f"""<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Administration login</title>
<style>body{{font-family:system-ui;margin:0;min-height:100vh;display:grid;place-items:center;background:#0f172a}}main{{width:min(420px,100%);background:#fff;border-radius:14px;padding:24px}}form{{display:grid;gap:12px}}input,button{{height:44px;border-radius:8px;padding:0 12px}}input{{border:1px solid #c5ced8}}button{{border:0;background:#1f4e79;color:#fff;font-weight:700}}.error{{color:#991b1b}}</style></head>
<body><main><h1>Administration</h1><p>Authorized Administrator or Super Admin access only.</p><form id="admin-auth"><input name="username" autocomplete="username" placeholder="Username" required><input name="password" type="password" autocomplete="current-password" placeholder="Password" required><input name="mfa_code" inputmode="numeric" pattern="[0-9]{6}" placeholder="MFA code (if enabled)"><button>Secure login</button></form><p class="error"></p></main>
<script>document.querySelector('#admin-auth').addEventListener('submit',async e=>{{e.preventDefault();const data=Object.fromEntries(new FormData(e.target));const r=await fetch('/admin/auth/login',{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify(data)}});if(r.ok)window.location.assign('/admin');else document.querySelector('.error').textContent=(await r.json()).detail||'Login failed';}});</script></body></html>"""
        return HTMLResponse(page)

    @app.post("/admin/auth/login")
    async def admin_login(payload: AdminLoginRequest):
        if not AUTH_STORE.verify_password(payload.username, payload.password):
            raise HTTPException(status_code=401, detail="Invalid username or password")
        user = AUTH_STORE.get_user(payload.username)
        if not user or user["status"] != "active" or user["role"] not in {"admin", "super_admin"}:
            raise HTTPException(status_code=403, detail="Administrator privileges required")
        if bool(user["mfa_enabled"]):
            if not payload.mfa_code or not AUTH_STORE.verify_mfa(payload.username, payload.mfa_code):
                raise HTTPException(status_code=401, detail="A valid MFA code is required")
        role = str(user["role"])
        response = RedirectResponse("/admin", status_code=302)
        AUTH_SERVICE.set_cookie(response, AUTH_SERVICE.encode(payload.username, role))
        refresh = AUTH_STORE.create_refresh_session(payload.username)
        if refresh:
            AUTH_SERVICE.set_refresh_cookie(response, refresh)
        AUTH_STORE.audit(user["id"], "admin.login", payload.username)
        return response

    @app.get("/admin")
    async def admin_page(request: Request):
        principal = admin_principal(request)
        page = f"""<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Administration</title>
<style>:root{{font-family:system-ui;color:#0f172a}}body{{margin:0;background:#f4f6f8}}header{{background:#1f4e79;color:#fff;padding:18px 24px;display:flex;justify-content:space-between}}main{{max-width:1100px;margin:auto;padding:24px}}.tabs{{display:grid;grid-template-columns:repeat(5,1fr);gap:8px}}.tab{{background:#fff;border:1px solid #dde3ea;border-radius:8px;padding:12px}}.status{{padding:12px;border-radius:8px;background:#fff;border:1px solid #dde3ea;margin-top:16px}}a{{color:#fff}}</style></head>
<body><header><strong>Administration</strong><span>{html.escape(principal['username'])} · {html.escape(principal['role'])} · <a href="/logout">Logout</a></span></header><main><h1>Administration Dashboard</h1>
<div class="tabs"><div class="tab">Overview</div><div class="tab">Data Management</div><div class="tab">Duplicate & Ranking</div><div class="tab">Delete Management</div><div class="tab">Version History</div><div class="tab">User Management</div><div class="tab">Permissions</div><div class="tab">Audit Logs</div><div class="tab">Synchronization</div><div class="tab">Security</div></div>
<div class="status">No destructive or automatic deletion actions are enabled.</div></main></body></html>"""
        return HTMLResponse(page)

    @app.get("/admin/audit")
    async def admin_audit(request: Request):
        principal = admin_principal(request)
        return {"events": AUTH_STORE.list_audit(), "actor": principal}

    def super_principal(request: Request) -> dict:
        token = request.cookies.get("rag_session")
        if not token:
            raise HTTPException(status_code=401, detail="Super Admin login required")
        payload = AUTH_SERVICE.decode(token)
        user = AUTH_STORE.get_user(str(payload["sub"]))
        if not user or user["status"] != "active" or user["role"] != "super_admin":
            raise HTTPException(status_code=403, detail="Super Admin privileges required")
        return {"username": user["username"], "role": "super_admin", "id": user["id"]}

    @app.get("/super-admin/login")
    async def super_admin_login_page():
        page = f"""<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Super Administration</title>
<style>body{{font-family:system-ui;margin:0;min-height:100vh;display:grid;place-items:center;background:#111827;color:#0f172a}}main{{width:min(420px,100%);background:#fff;border-radius:14px;padding:24px}}form{{display:grid;gap:12px}}input,button{{height:44px;border-radius:8px;padding:0 12px}}button{{border:0;background:#312e81;color:#fff;font-weight:700}}.error{{color:#991b1b}}</style></head>
<body><main><h1>Super Administration</h1><p>Highest privileged access. MFA is required.</p><form id="super-auth"><input name="username" autocomplete="username" placeholder="Super Admin username" required><input name="password" type="password" autocomplete="current-password" placeholder="Password" required><input name="mfa_code" inputmode="numeric" pattern="[0-9]{6}" placeholder="6-digit MFA code" required><button>Secure login</button></form><p class="error"></p></main>
<script>document.querySelector('#super-auth').addEventListener('submit',async e=>{{e.preventDefault();const data=Object.fromEntries(new FormData(e.target));const r=await fetch('/super-admin/auth/login',{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify(data)}});if(r.ok)window.location.assign('/super-admin');else document.querySelector('.error').textContent=(await r.json()).detail||'Login failed';}});</script></body></html>"""
        return HTMLResponse(page)

    @app.post("/super-admin/auth/login")
    async def super_admin_login(payload: AdminLoginRequest):
        if not AUTH_STORE.login_allowed(payload.username):
            raise HTTPException(status_code=429, detail="Too many login attempts")
        if not AUTH_STORE.verify_password(payload.username, payload.password):
            AUTH_STORE.record_failed_login(payload.username)
            raise HTTPException(status_code=401, detail="Invalid credentials")
        user = AUTH_STORE.get_user(payload.username)
        if not user or user["role"] != "super_admin" or user["status"] != "active":
            raise HTTPException(status_code=403, detail="Super Admin privileges required")
        if not payload.mfa_code or not AUTH_STORE.verify_mfa(payload.username, payload.mfa_code):
            raise HTTPException(status_code=401, detail="A valid MFA code is required")
        response = RedirectResponse("/super-admin", status_code=302)
        AUTH_STORE.audit(user["id"], "super_admin.login", payload.username)
        AUTH_SERVICE.set_cookie(response, AUTH_SERVICE.encode(payload.username, "super_admin"))
        return response

    @app.get("/super-admin")
    async def super_admin_page(request: Request):
        principal = super_principal(request)
        page = f"""<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Super Administration</title>
<style>body{{font-family:system-ui;margin:0;background:#f4f6f8}}header{{background:#312e81;color:#fff;padding:18px 24px;display:flex;justify-content:space-between}}header a{{color:#fff}}main{{max-width:1100px;margin:auto;padding:24px}}.tabs{{display:grid;grid-template-columns:repeat(5,1fr);gap:8px}}.tab{{background:#fff;border:1px solid #dde3ea;border-radius:8px;padding:12px}}</style></head>
<body><header><strong>Super Administration</strong><span>{html.escape(principal['username'])} · Super Admin · <a href="/logout">Logout</a></span></header><main><h1>System-wide controls</h1>
<div class="tabs"><div class="tab">Admin Accounts</div><div class="tab">Global Roles</div><div class="tab">Access Policies</div><div class="tab">Security Monitoring</div><div class="tab">Audit History</div><div class="tab">System Configuration</div><div class="tab">Sensitive Approval</div><div class="tab">Permission Review</div><div class="tab">Suspension</div><div class="tab">Administrative Activity</div></div></main></body></html>"""
        return HTMLResponse(page)

    @app.get("/dashboard")
    async def role_dashboard(request: Request):
        token = request.cookies.get("rag_session")
        if not token:
            return RedirectResponse("/login")
        try:
            payload = AUTH_SERVICE.decode(token)
        except HTTPException:
            return RedirectResponse("/login")
        username = str(payload["sub"])
        role = "guest" if username == "guest" else AUTH_STORE.role_for(username)
        if role in {"admin", "super_admin"}:
            return RedirectResponse("/super-admin" if role == "super_admin" else "/admin")
        labels = {"guest": "Guest / Public Access", "employee": "Employee", "manager": "Manager", "hr": "HR"}
        page = f"""<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{labels.get(role, 'Guest')} Dashboard</title>
<style>body{{font-family:system-ui;margin:0;background:#f4f6f8}}header{{background:#1f4e79;color:#fff;padding:18px 24px;display:flex;justify-content:space-between}}header a{{color:#fff}}main{{max-width:900px;margin:auto;padding:24px}}.card{{background:#fff;border:1px solid #dde3ea;border-radius:12px;padding:18px}}</style></head>
<body><header><strong>{labels.get(role, 'Guest')} Dashboard</strong><span>{html.escape(username)} · {labels.get(role, 'Guest')} · <a href="/chat">Open chat</a> · <a href="/logout">Logout</a></span></header>
<main><div class="card"><h1>{labels.get(role, 'Guest')} workspace</h1><p>Authorized information and tools are displayed for this verified role only.</p></div></main></body></html>"""
        return HTMLResponse(page)

    @app.get("/logout")
    async def logout(request: Request):
        token = request.cookies.get("rag_session")
        if token:
            try:
                payload = AUTH_SERVICE.decode(token)
                username = str(payload["sub"])
                if username != "guest":
                    AUTH_STORE.revoke_refresh_sessions(username)
                    user = AUTH_STORE.get_user(username)
                    if user:
                        AUTH_STORE.audit(user["id"], "logout", username)
            except HTTPException:
                pass
        response = RedirectResponse("/login", status_code=302)
        AUTH_SERVICE.clear_cookie(response)
        return response

    return gr.mount_gradio_app(
        app,
        ui.queue(default_concurrency_limit=8),
        path="/chat",
        server_name="0.0.0.0",
        server_port=7860,
        auth_dependency=auth_dependency(AUTH_SERVICE),
        theme=THEME,
        css=CSS,
        footer_links=[],
    )


if __name__ == "__main__":
    frontend_app = create_frontend_app()
    uvicorn.run(frontend_app, host="0.0.0.0", port=7860)
