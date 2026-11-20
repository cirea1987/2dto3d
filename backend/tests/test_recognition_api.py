import json
from pathlib import Path
from uuid import UUID

import ezdxf
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services.recognition_service import _unit_name


client = TestClient(app)


def create_drawing_with_dimension(path: Path) -> bytes:
    document = ezdxf.new("R2010")
    document.header["$INSUNITS"] = 4
    modelspace = document.modelspace()
    modelspace.add_line((0, 0), (20, 0), dxfattribs={"layer": "OUTLINE"})
    modelspace.add_text("Part title", dxfattribs={"layer": "NOTES"})
    modelspace.add_mtext("Drawing note", dxfattribs={"layer": "NOTES"})
    modelspace.add_linear_dim(
        base=(0, 5),
        p1=(0, 0),
        p2=(20, 0),
        angle=0,
    ).render()
    document.saveas(path)
    return path.read_bytes()


def upload_drawing(directory: Path, monkeypatch) -> str:
    import app.main as main

    monkeypatch.setattr(main, "DRAWINGS_DIR", directory)
    response = client.post(
        "/api/drawings",
        files={
            "file": (
                "dimensioned.dxf",
                create_drawing_with_dimension(directory / "source.dxf"),
                "application/dxf",
            )
        },
    )
    assert response.status_code == 200, response.text
    return response.json()["drawing_id"]


def valid_model_request() -> dict:
    return {
        "part_type": "flange",
        "parameters": {
            "outer_diameter_mm": 60,
            "thickness_mm": 8,
            "center_hole_diameter_mm": 10,
            "bolt_hole_diameter_mm": 6,
            "bolt_circle_diameter_mm": 40,
            "hole_count": 4,
        },
    }


def test_drawing_build_is_blocked_until_ir_confirmed(tmp_path: Path, monkeypatch) -> None:
    import app.main as main

    monkeypatch.delenv("AI_API_BASE_URL", raising=False)
    monkeypatch.delenv("AI_MODEL", raising=False)
    monkeypatch.delenv("AI_API_KEY", raising=False)
    drawing_id = upload_drawing(tmp_path, monkeypatch)
    monkeypatch.setattr(main, "MODELS_DIR", tmp_path / "models")

    recognition = client.post(f"/api/drawings/{drawing_id}/recognize")
    assert recognition.status_code == 200, recognition.text
    payload = recognition.json()
    assert payload["ai_enabled"] is False
    assert payload["ir"]["status"] == "needs_review"
    assert payload["ir"]["units"] == "mm"
    assert len(payload["ir"]["dimensions"]) == 1
    dimension = payload["ir"]["dimensions"][0]
    assert dimension["value"] == pytest.approx(20)
    assert dimension["status"] == "needs_review"

    blocked_build = client.post(f"/api/drawings/{drawing_id}/build")
    assert blocked_build.status_code == 409

    wrong_confirmation = client.post(
        f"/api/drawings/{drawing_id}/confirm",
        json={
            "model_request": valid_model_request(),
            "reviewed_dimension_ids": [],
            "user_confirmed": True,
        },
    )
    assert wrong_confirmation.status_code == 422

    confirmation = client.post(
        f"/api/drawings/{drawing_id}/confirm",
        json={
            "model_request": valid_model_request(),
            "reviewed_dimension_ids": [dimension["entity_handle"]],
            "user_confirmed": True,
        },
    )
    assert confirmation.status_code == 200, confirmation.text
    assert confirmation.json()["status"] == "confirmed"
    assert confirmation.json()["dimensions"][0]["status"] == "confirmed"

    build = client.post(f"/api/drawings/{drawing_id}/build")
    assert build.status_code == 201, build.text
    model_id = UUID(build.json()["model_id"])
    assert (tmp_path / "models" / f"{model_id}.step").is_file()
    assert build.json()["source_drawing_id"] == drawing_id
    assert build.json()["version"] == 1
    assert len(build.json()["source_sha256"]) == 64

    versions = client.get(f"/api/drawings/{drawing_id}/models")
    assert versions.status_code == 200
    assert [version["model_id"] for version in versions.json()] == [str(model_id)]

    validation = client.get(build.json()["validation_url"])
    assert validation.status_code == 200
    assert validation.json()["status"] == "passed"

    second_build = client.post(f"/api/drawings/{drawing_id}/build")
    assert second_build.status_code == 201
    assert second_build.json()["version"] == 2
    assert second_build.json()["model_id"] != str(model_id)
    assert (tmp_path / "models" / f"{second_build.json()['model_id']}.step").is_file()

    versions = client.get(f"/api/drawings/{drawing_id}/models")
    assert [version["version"] for version in versions.json()] == [2, 1]

    audit = (tmp_path / "audit.jsonl").read_text(encoding="utf-8")
    assert '"action": "ir_confirmed"' in audit
    assert '"action": "confirmed_model_built"' in audit


def test_recognition_uses_configured_ai_provider_with_schema_validation(
    tmp_path: Path, monkeypatch
) -> None:
    import app.services.recognition_service as service

    source_path = tmp_path / "source.dxf"
    create_drawing_with_dimension(source_path)
    monkeypatch.setenv("AI_API_BASE_URL", "http://localhost:1234/v1")
    monkeypatch.setenv("AI_MODEL", "test-model")
    monkeypatch.setenv("AI_API_KEY", "test-token")

    candidate = {
        "part_type_candidate": "flange",
        "model_request": valid_model_request(),
        "missing_dimensions": ["flange thickness"],
        "warnings": ["Verify the hole pattern against the source view."],
    }

    class MockResponse:
        def __enter__(self):
            return self

        def __exit__(self, exception_type, exception, traceback):
            return False

        def read(self):
            return json.dumps(
                {"choices": [{"message": {"content": json.dumps(candidate)}}]}
            ).encode("utf-8")

    def mock_urlopen(request, timeout):
        assert request.full_url == "http://localhost:1234/v1/chat/completions"
        assert timeout == 30
        assert request.get_header("Authorization") == "Bearer test-token"
        request_body = json.loads(request.data.decode("utf-8"))
        summary = json.loads(request_body["messages"][1]["content"])
        assert "entities" in summary
        text_entities = [
            entity
            for entity in summary["entities"]
            if entity["type"] in {"TEXT", "MTEXT"}
        ]
        assert {entity["text"] for entity in text_entities} == {
            "Part title",
            "Drawing note",
        }
        assert all(
            "color" in entity and "linetype" in entity for entity in text_entities
        )
        dimension = next(
            entity for entity in summary["entities"] if entity["type"] == "DIMENSION"
        )
        assert dimension["measurement"] == pytest.approx(20)
        return MockResponse()

    monkeypatch.setattr(service, "urlopen", mock_urlopen)
    ir, ai_enabled = service.recognize_drawing(source_path, "test-drawing-id")

    assert ai_enabled is True
    assert ir.part_type_candidate == "flange"
    assert ir.model_request.part_type == "flange"
    assert ir.missing_dimensions == ["flange thickness"]


@pytest.mark.parametrize(
    ("unit_code", "expected"),
    [(1, "inch"), (4, "mm"), (5, "cm"), (6, "m"), (0, "unknown"), (999, "unknown")],
)
def test_insunits_maps_linear_units_without_assuming_unknown_units(
    unit_code: int, expected: str
) -> None:
    assert _unit_name(unit_code) == expected
