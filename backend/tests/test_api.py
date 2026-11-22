import io
import hashlib
from pathlib import Path

import ezdxf
import pytest
from fastapi.testclient import TestClient
from PIL import Image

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


@pytest.mark.parametrize(("filename", "image_format", "media_type"), [
    ("drawing.png", "PNG", "image/png"),
    ("drawing.jpg", "JPEG", "image/jpeg"),
])
def test_image_drawing_can_be_reviewed_and_built(
    filename, image_format, media_type, tmp_path: Path, monkeypatch
) -> None:
    import app.main as main

    monkeypatch.setattr(main, "DRAWINGS_DIR", tmp_path / "drawings")
    monkeypatch.setattr(main, "MODELS_DIR", tmp_path / "models")
    image = io.BytesIO()
    Image.new("RGB", (20, 20), "white").save(image, format=image_format)
    content = image.getvalue()
    upload = client.post(
        "/api/drawings",
        files={"file": (filename, content, media_type)},
    )
    assert upload.status_code == 200, upload.text
    result = upload.json()
    assert result["format"] == image_format.lower()
    preview = client.get(result["preview_url"])
    assert preview.status_code == 200
    assert preview.headers["content-type"] == media_type
    assert preview.content == content

    drawing_id = result["drawing_id"]
    assert client.post(f"/api/drawings/{drawing_id}/build").status_code == 404
    recognition = client.post(f"/api/drawings/{drawing_id}/recognize")
    assert recognition.status_code == 200
    ir = recognition.json()["ir"]
    assert ir["status"] == "needs_review"
    assert ir["units"] == "unknown"
    assert ir["dimensions"] == []
    assert "not extracted automatically" in ir["warnings"][0]
    assert client.post(f"/api/drawings/{drawing_id}/build").status_code == 409
    confirmation = client.post(
        f"/api/drawings/{drawing_id}/confirm",
        json={
            "model_request": {
                "part_type": "flange",
                "parameters": {
                    "outer_diameter_mm": 80,
                    "thickness_mm": 10,
                    "center_hole_diameter_mm": 20,
                },
            },
            "reviewed_dimension_ids": [],
            "user_confirmed": True,
        },
    )
    assert confirmation.status_code == 200, confirmation.text
    build = client.post(f"/api/drawings/{drawing_id}/build")
    assert build.status_code == 201, build.text
    assert build.json()["source_drawing_id"] == drawing_id
    assert build.json()["source_sha256"] == ir["source_sha256"]
    assert client.get(build.json()["stl_url"]).status_code == 200
    versions = client.get(f"/api/drawings/{drawing_id}/models")
    assert versions.status_code == 200
    assert len(versions.json()) == 1

    source = tmp_path / "drawings" / f"{drawing_id}.{image_format.lower()}"
    source.write_bytes(b"modified")
    assert client.post(f"/api/drawings/{drawing_id}/build").status_code == 409


def test_reject_invalid_or_mismatched_images(tmp_path: Path, monkeypatch) -> None:
    import app.main as main

    monkeypatch.setattr(main, "DRAWINGS_DIR", tmp_path)
    image = io.BytesIO()
    Image.new("RGB", (1, 1)).save(image, format="JPEG")
    for data in (b"not an image", image.getvalue()):
        response = client.post(
            "/api/drawings", files={"file": ("bad.png", data, "image/png")}
        )
        assert response.status_code == 422
    assert not list(tmp_path.iterdir())


def test_reject_oversized_image_dimensions(tmp_path: Path, monkeypatch) -> None:
    import app.main as main

    monkeypatch.setattr(main, "DRAWINGS_DIR", tmp_path)
    monkeypatch.setattr(main, "MAX_IMAGE_PIXELS", 3)
    image = io.BytesIO()
    Image.new("RGB", (2, 2)).save(image, format="PNG")
    response = client.post(
        "/api/drawings", files={"file": ("large.png", image.getvalue(), "image/png")}
    )
    assert response.status_code == 422
    assert "megapixel" in response.json()["detail"]
    assert not list(tmp_path.iterdir())


def test_precheck_reports_missing_geometry_dimensions_and_units(tmp_path: Path, monkeypatch) -> None:
    import app.main as main

    monkeypatch.setattr(main, "DRAWINGS_DIR", tmp_path)
    drawing_id = "00000000-0000-0000-0000-000000000001"
    source = tmp_path / f"{drawing_id}.dxf"
    document = ezdxf.new("R2010")
    document.header["$INSUNITS"] = 0
    document.saveas(source)

    response = client.get(f"/api/drawings/{drawing_id}/precheck")
    assert response.status_code == 200
    report = response.json()
    assert report["status"] == "needs_information"
    assert report["source_sha256"] == hashlib.sha256(source.read_bytes()).hexdigest()
    assert {issue["code"] for issue in report["issues"]} == {
        "missing_geometry", "missing_dimensions", "unknown_units",
        "views_and_features_unverified",
    }


def test_precheck_flags_overridden_and_hidden_dimension_text(tmp_path: Path, monkeypatch) -> None:
    import app.main as main

    monkeypatch.setattr(main, "DRAWINGS_DIR", tmp_path)
    drawing_id = "00000000-0000-0000-0000-000000000002"
    document = ezdxf.new("R2010")
    document.header["$INSUNITS"] = 4
    msp = document.modelspace()
    msp.add_line((0, 0), (20, 0))
    for text in ("28", " ", "<>"):
        dim = msp.add_linear_dim(base=(0, 5), p1=(0, 0), p2=(20, 0), text=text)
        dim.render()
    document.saveas(tmp_path / f"{drawing_id}.dxf")
    response = client.get(f"/api/drawings/{drawing_id}/precheck")
    assert response.status_code == 200
    report = response.json()
    assert report["units"] == "mm"
    assert report["status"] == "needs_review"
    issue = next(item for item in report["issues"] if item["code"] == "dimension_text_override")
    assert issue["entity_count"] == 2
    assert len(issue["entity_handles"]) == 2
    assert not any(item["severity"] == "required" for item in report["issues"])


def test_image_precheck_requires_dimensions_and_unknown_drawing_is_404(
    tmp_path: Path, monkeypatch
) -> None:
    import app.main as main

    monkeypatch.setattr(main, "DRAWINGS_DIR", tmp_path)
    drawing_id = "00000000-0000-0000-0000-000000000003"
    assert client.get(f"/api/drawings/{drawing_id}/precheck").status_code == 404
    (tmp_path / f"{drawing_id}.png").write_bytes(b"image")
    report = client.get(f"/api/drawings/{drawing_id}/precheck").json()
    assert report["status"] == "needs_information"
    assert {"image_not_vector", "unknown_units"} <= {
        issue["code"] for issue in report["issues"]
    }


def test_precheck_warns_about_non_mm_units_and_blocks(tmp_path: Path, monkeypatch) -> None:
    import app.main as main

    monkeypatch.setattr(main, "DRAWINGS_DIR", tmp_path)
    drawing_id = "00000000-0000-0000-0000-000000000004"
    document = ezdxf.new("R2010")
    document.header["$INSUNITS"] = 1
    block = document.blocks.new(name="part")
    block.add_circle((0, 0), 1)
    document.modelspace().add_blockref("part", (0, 0))
    document.saveas(tmp_path / f"{drawing_id}.dxf")
    report = client.get(f"/api/drawings/{drawing_id}/precheck").json()
    assert report["units"] == "inch"
    issues = {issue["code"]: issue for issue in report["issues"]}
    assert "non_mm_units" in issues
    assert "missing_geometry" in issues
    assert issues["block_references"]["entity_count"] == 1
