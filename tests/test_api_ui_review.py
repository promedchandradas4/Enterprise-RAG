"""Offline regressions for API authentication and the Gradio callback boundary."""

import runpy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from fastapi import HTTPException

import api.main as api_main
import rag.answer
import rag.config
from auth import AuthService, AuthStore
from rag.models import AnswerResult, Citation, RetrievedChunk


@pytest.fixture
def api_client(settings, monkeypatch):
    settings.api_keys = {"": "admin", "staff-key": "employee"}
    settings.dev_mode = False
    monkeypatch.setattr(api_main, "settings", settings)
    monkeypatch.setattr(api_main, "_hits", {})
    fake_engine = SimpleNamespace(answer=Mock(return_value=AnswerResult(answer="ok")))
    monkeypatch.setattr(api_main, "_engine", fake_engine)
    with TestClient(api_main.app) as client:
        yield client, fake_engine


@pytest.mark.parametrize("endpoint", ["/query", "/ingest?rebuild=true"])
@pytest.mark.parametrize("key", [None, "", "   "])
def test_blank_key_never_authenticates(api_client, endpoint, key):
    client, engine = api_client
    headers = {} if key is None else {"X-API-Key": key}
    response = client.post(endpoint, json={"question": "hello"}, headers=headers)
    assert response.status_code == 401
    engine.answer.assert_not_called()


def test_authenticated_key_controls_role(api_client):
    client, engine = api_client
    response = client.post(
        "/query", json={"question": "hello", "role": "admin"}, headers={"X-API-Key": "staff-key"}
    )
    assert response.status_code == 200
    assert engine.answer.call_args.kwargs["role"] == "employee"


@pytest.mark.parametrize("request_id", ["line\nforged", "x" * 65, "../invalid"])
def test_untrusted_request_ids_are_replaced(api_client, request_id):
    client, _ = api_client
    response = client.get("/health", headers={"X-Request-ID": request_id})
    assert response.status_code == 200
    assert api_main._REQUEST_ID.fullmatch(response.headers["x-request-id"])
    assert response.headers["x-request-id"] != request_id


def test_forwarded_header_does_not_bypass_dev_rate_limit(api_client, settings):
    client, _ = api_client
    settings.api_keys = {}
    settings.dev_mode = True
    settings.rate_limit_per_min = 1
    responses = [
        client.post("/query", json={"question": "hello"}, headers={"X-Forwarded-For": ip})
        for ip in ("192.0.2.1", "192.0.2.2")
    ]
    assert [response.status_code for response in responses] == [200, 429]


@pytest.fixture
def ui_module(settings, tmp_path, monkeypatch):
    # Import the real UI and theme without opening storage or contacting a provider.
    monkeypatch.setenv("GRADIO_ANALYTICS_ENABLED", "False")
    settings.ui_users = {"alice": {"password": "test-password", "role": "employee"}}
    settings.dev_mode = False
    settings.auth_users_file = tmp_path / "auth_users.json"
    settings.jwt_secret = "offline-test-secret"
    monkeypatch.setattr(rag.config, "get_settings", lambda: settings)
    fake_engine = SimpleNamespace(answer=Mock(return_value=AnswerResult(answer="ok")))
    monkeypatch.setattr(rag.answer, "RAGEngine", lambda _: fake_engine)
    namespace = runpy.run_path(str(Path(__file__).resolve().parents[1] / "app.py"))
    yield SimpleNamespace(**namespace)
    namespace["ui"].close()


def test_ui_login_and_role_ignore_client_picker(ui_module):
    assert ui_module.login("alice", "test-password")
    assert not ui_module.login("alice", "wrong-password")
    assert not ui_module.login("unknown", "")
    assert ui_module.role_of(SimpleNamespace(username="alice"), "admin") == "employee"
    assert ui_module.role_of(SimpleNamespace(username="unknown"), "admin") == "guest"


def test_ui_rejects_long_question_before_queueing(ui_module):
    with pytest.raises(ui_module.gr.Error, match="4,000"):
        ui_module.add_question("x" * 4001, [])
    ui_module.engine.answer.assert_not_called()


@pytest.mark.parametrize("question", ["x" * 4001, "   ", [{"text": None}]])
def test_direct_ui_answer_rejects_invalid_question(ui_module, question):
    history, _, button, textbox = ui_module.answer(
        [{"role": "user", "content": question}], "admin", SimpleNamespace(username="alice")
    )
    ui_module.engine.answer.assert_not_called()
    assert "4,000" in history[-1]["content"]
    assert button["interactive"] and textbox["interactive"]


def test_ui_accepts_valid_gradio_text_parts(ui_module):
    question = [{"type": "text", "text": "hello"}, {"text": None}, {"type": "text", "text": "there"}]
    history, _, _, _ = ui_module.answer(
        [{"role": "user", "content": question}], "admin", SimpleNamespace(username="alice")
    )
    assert history[-1]["content"] == "ok"
    assert ui_module.engine.answer.call_args.args == ("hello there",)
    assert ui_module.engine.answer.call_args.kwargs["role"] == "employee"


def test_ui_sources_escape_document_content(ui_module):
    payload = '<script>alert("document")</script>'
    result = AnswerResult(
        answer="ok [1]",
        rewritten_query=payload,
        chunks=[RetrievedChunk(id="1", text=payload, metadata={"source": payload, "access_level": 0})],
        citations=[Citation(number=1, source=payload, title="", snippet=payload)],
    )
    sources = ui_module.render_sources(result)
    assert "<script>" not in sources
    assert "&lt;script&gt;" in sources
    assert "Cited" in sources


def test_auth_store_signup_login_and_persistence(tmp_path):
    users_file = tmp_path / "auth_users.json"
    store = AuthStore({}, users_file)
    assert store.signup("new-user", "StrongPass1", "employee", "new-user@example.com")
    assert not store.signup("new-user", "AnotherPass1", "manager", "other@example.com")
    assert store.verify_password("new-user", "StrongPass1")
    assert not store.verify_password("new-user", "WrongPass1")
    reloaded = AuthStore({}, users_file)
    assert reloaded.verify_password("new-user", "StrongPass1")
    assert reloaded.role_for("new-user") == "employee"


def test_jwt_round_trip_and_logout_rejects_expired_token():
    service = AuthService("test-secret", minutes=1)
    token = service.encode("alice", "employee")
    payload = service.decode(token)
    assert payload["sub"] == "alice"
    assert payload["role"] == "employee"
    with pytest.raises(HTTPException) as error:
        service.decode("not-a-jwt")
    assert error.value.status_code == 401


def test_frontend_login_signup_logout_jwt(ui_module):
    app = ui_module.create_frontend_app()
    client = TestClient(app, follow_redirects=False)

    signup = client.post(
        "/auth/signup",
        json={
            "username": "new-user",
            "password": "StrongPass1",
            "password_confirmation": "StrongPass1",
            "email": "new-user@example.com",
            "role": "employee",
        },
    )
    assert signup.status_code == 302
    assert "rag_session" in signup.headers.get("set-cookie", "")

    login = client.post(
        "/auth/login",
        json={"username": "new-user", "password": "StrongPass1"},
    )
    assert login.status_code == 302
    cookie = login.headers["set-cookie"]
    token_cookie = cookie.split("rag_session=", 1)[1].split(";", 1)[0]
    me = client.get("/auth/me", cookies={"rag_session": token_cookie})
    assert me.status_code == 200
    assert me.json() == {"username": "new-user", "role": "employee"}

    logout = client.get("/logout", cookies={"rag_session": token_cookie})
    assert logout.status_code == 302
    assert "rag_session=" in logout.headers.get("set-cookie", "")


def test_auth_store_refresh_reset_status_and_mfa(tmp_path):
    users_file = tmp_path / "security.db.json"
    store = AuthStore({}, users_file)
    assert store.signup("secure-user", "StrongPass1", "employee", "secure-user@example.com")

    refresh = store.create_refresh_session("secure-user")
    assert refresh
    rotated = store.rotate_refresh_session(refresh)
    assert rotated and rotated["role"] == "employee"
    assert store.rotate_refresh_session(refresh) is None

    reset = store.create_password_reset("secure-user")
    assert reset
    assert store.consume_password_reset(reset, "NewStrongPass2")
    assert store.verify_password("secure-user", "NewStrongPass2")
    assert not store.consume_password_reset(reset, "AnotherStrong3")

    secret = store.provision_mfa("secure-user")
    assert secret
    assert not store.enable_mfa("secure-user", "000000")

    assert store.set_status("secure-user", "suspended")
    assert store.role_for("secure-user") == "guest"


def test_public_registration_rejects_privileged_roles(ui_module):
    app = ui_module.create_frontend_app()
    client = TestClient(app, follow_redirects=False)
    for role in ("admin", "super_admin"):
        response = client.post(
            "/auth/signup",
            json={
                "username": f"user-{role}",
                "password": "StrongPass1",
                "password_confirmation": "StrongPass1",
                "email": f"{role}@example.com",
                "role": role,
            },
        )
        assert response.status_code == 422


def test_manager_registration_requires_approval(ui_module):
    app = ui_module.create_frontend_app()
    client = TestClient(app, follow_redirects=False)
    response = client.post(
        "/auth/signup",
        json={
            "username": "pending-manager",
            "password": "StrongPass1",
            "password_confirmation": "StrongPass1",
            "email": "pending-manager@example.com",
            "role": "manager",
        },
    )
    assert response.status_code == 202
    login = client.post(
        "/auth/login",
        json={"username": "pending-manager", "password": "StrongPass1", "role": "manager"},
    )
    assert login.status_code == 401


def test_login_rejects_frontend_role_mismatch(ui_module):
    app = ui_module.create_frontend_app()
    client = TestClient(app, follow_redirects=False)
    response = client.post(
        "/auth/login",
        json={"username": "alice", "password": "test-password", "role": "manager"},
    )
    assert response.status_code == 401
