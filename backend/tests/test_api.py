from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app


client = TestClient(app)
FIXTURE_PATH = Path(__file__).parent / "fixtures" / "minimal.dxf"


def test_upload_dxf_returns_stats_and_preview(tmp_path: Path, monkeypatch) -> None:
    import app.main as main

    monkeypatch.setattr(main, "DRAWINGS_DIR", tmp_path)

    response = client.post(
        "/api/drawings",
        files={"file": ("sample.dxf", FIXTURE_PATH.read_bytes(), "application/dxf")},
    )

    assert response.status_code == 200
    result = response.json()
    assert result["entity_count"] == 2
    assert result["entity_types"] == {"CIRCLE": 1, "LINE": 1}
    assert result["layers"] == ["HOLES", "OUTLINE"]

    preview = client.get(result["preview_url"])
    assert preview.status_code == 200
    assert preview.headers["content-type"].startswith("image/svg+xml")
    assert "<svg" in preview.text


def test_upload_rejects_non_dxf() -> None:
    response = client.post(
        "/api/drawings",
        files={"file": ("sample.txt", b"not a drawing", "text/plain")},
    )

    assert response.status_code == 415


def test_upload_rejects_invalid_dxf(tmp_path: Path, monkeypatch) -> None:
    import app.main as main

    monkeypatch.setattr(main, "DRAWINGS_DIR", tmp_path)
    response = client.post(
        "/api/drawings",
        files={"file": ("broken.dxf", b"not a DXF document", "application/dxf")},
    )

    assert response.status_code == 422
