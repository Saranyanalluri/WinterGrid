from fastapi.testclient import TestClient
from wintergrid.api.http import app


def test_health_over_http():
    with TestClient(app) as client:
        for path in ("/api/health", "/api/v1/health"):
            response = client.get(path)
            assert response.status_code == 200
            assert response.headers["content-type"] == "application/json"
            assert response.json() == {"service": "wintergrid", "status": "ok"}
