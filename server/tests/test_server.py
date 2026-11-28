import os
from pathlib import Path
import sys

import pytest
from fastapi.testclient import TestClient

# Ensure server/ is importable
SERVER_ROOT = Path(__file__).resolve().parents[1]
if str(SERVER_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVER_ROOT))

from app.config import settings
from app.main import app
from app.agent import safe_calculate
import app.database as db_mod
import app.rag as rag_mod


@pytest.fixture()
def client(tmp_path: Path):
    settings.data_dir = tmp_path / "data"
    db_mod._engine = None
    db_mod._SessionLocal = None
    rag_mod._chroma_client = None
    with TestClient(app) as test_client:
        yield test_client


def test_health(client: TestClient):
    resp = client.get("/api/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["service"] == "NexusAI Server"


def test_auth_and_multi_user_isolation(client: TestClient):
    # Register user A (first user -> admin)
    r1 = client.post(
        "/api/auth/register",
        json={"username": "alice", "email": "alice@example.com", "password": "password123"},
    )
    assert r1.status_code == 201
    token_a = r1.json()["access_token"]
    assert r1.json()["user"]["is_admin"] is True

    # Register user B (second user -> non-admin)
    r2 = client.post(
        "/api/auth/register",
        json={"username": "bob", "email": "bob@example.com", "password": "password123"},
    )
    assert r2.status_code == 201
    token_b = r2.json()["access_token"]
    assert r2.json()["user"]["is_admin"] is False

    # Alice uploads a secret document
    upload = client.post(
        "/api/documents/upload",
        headers={"Authorization": f"Bearer {token_a}"},
        files={
            "file": (
                "roadmap.txt",
                b"Project NexusAI secret launch codename is Aurora-99.",
                "text/plain",
            )
        },
    )
    assert upload.status_code == 201
    doc_id = upload.json()["id"]
    assert upload.json()["chunk_count"] >= 1

    # Bob cannot see Alice's document
    bob_docs = client.get(
        "/api/documents", headers={"Authorization": f"Bearer {token_b}"}
    ).json()
    assert bob_docs == []

    # Bob cannot delete Alice's document
    del_resp = client.delete(
        f"/api/documents/{doc_id}", headers={"Authorization": f"Bearer {token_b}"}
    )
    assert del_resp.status_code == 404

    # Alice's hybrid search finds Aurora-99
    hits = rag_mod.hybrid_search(user_id=1, query="Aurora-99 codename", top_k=3)
    assert len(hits) >= 1
    assert "Aurora-99" in hits[0]["content"]

    # Bob's hybrid search finds nothing
    bob_hits = rag_mod.hybrid_search(user_id=2, query="Aurora-99 codename", top_k=3)
    assert bob_hits == []

    # Alice deletes her document
    del_ok = client.delete(
        f"/api/documents/{doc_id}", headers={"Authorization": f"Bearer {token_a}"}
    )
    assert del_ok.status_code == 204


def test_safe_calculate():
    assert safe_calculate("12 * (3 + 4)") == "84"
    assert safe_calculate("__import__('os').system('echo hi')") is None
