from pathlib import Path

from fastapi.testclient import TestClient

from hermes_cortex.config import CortexSettings
from hermes_cortex.server import create_app


def test_rest_auth_and_crud_flow(tmp_path: Path):
    settings = CortexSettings(
        data_dir=tmp_path,
        vault_dir=tmp_path / "vault",
        index_path=tmp_path / "index.sqlite",
        auth_token="test-secret-token-123456",
        git_enabled=False,
    )
    app = create_app(settings)
    with TestClient(app) as client:
        # Health and Web UI stay accessible
        assert client.get("/health").status_code == 200
        assert client.get("/").status_code == 200

        # API rejects missing/invalid token
        assert client.get("/api/v1/stats").status_code == 401
        assert client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize"}).status_code == 401

        headers = {"Authorization": "Bearer test-secret-token-123456"}
        r = client.post(
            "/api/v1/memories",
            headers=headers,
            json={
                "title": "Default Model Decision",
                "content": "Default profile runs example-model-a with medium reasoning.",
                "kind": "decision",
                "project": "example-app",
                "source": "hermes:default",
            },
        )
        assert r.status_code == 201
        mem_id = r.json()["memory"]["id"]

        sr = client.get("/api/v1/search", headers=headers, params={"q": "example-model-a medium"})
        assert sr.status_code == 200
        assert sr.json()["count"] == 1
        assert sr.json()["hits"][0]["memory"]["id"] == mem_id

        # Streamable HTTP MCP initialize works with valid Bearer token
        mcp_r = client.post(
            "/mcp",
            headers={**headers, "Accept": "application/json, text/event-stream"},
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "pytest", "version": "1.0"},
                },
            },
        )
        assert mcp_r.status_code == 200
        assert "hermes-cortex" in mcp_r.text
