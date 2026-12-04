"""API tests with the LLM call stubbed out."""

from fastapi.testclient import TestClient

import api.main as api_main
from rag.answer import RAGEngine
from rag.ingest import ingest


def _client(settings, store, monkeypatch, api_keys=None):
    ingest(settings, store)
    monkeypatch.setattr("rag.llm.chat", lambda messages, **_: "Acme was founded in 2015 [1].")
    settings.api_keys = api_keys or {}
    settings.dev_mode = not api_keys
    monkeypatch.setattr(api_main, "settings", settings)
    monkeypatch.setattr(api_main, "_engine", RAGEngine(settings, store))
    return TestClient(api_main.app)


def test_query_dev_mode(settings, store, monkeypatch):
    client = _client(settings, store, monkeypatch)
    r = client.post("/query", json={"question": "When was Acme founded?", "role": "employee"})
    assert r.status_code == 200
    body = r.json()
    assert "2015" in body["answer"]
    assert body["citations"][0]["number"] == 1


def test_api_key_required_and_roles(settings, store, monkeypatch):
    client = _client(settings, store, monkeypatch, api_keys={"k-admin": "admin", "k-guest": "guest"})
    assert client.post("/query", json={"question": "hi"}).status_code == 401
    assert client.post("/query", json={"question": "salary"}, headers={"X-API-Key": "k-guest"}).status_code == 200
    assert client.post("/ingest", headers={"X-API-Key": "k-guest"}).status_code == 403
    assert client.post("/ingest", headers={"X-API-Key": "k-admin"}).status_code == 200
