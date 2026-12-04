import math
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.main import app


client = TestClient(app)


def test_combined_features_export_and_persist_without_claiming_analytical_checks(
    tmp_path: Path, monkeypatch
) -> None:
    import app.main as main

    monkeypatch.setattr(main, "MODELS_DIR", tmp_path)
    payload = {
        "part_type": "features",
        "parameters": {"features": [
            {"kind": "cylinder", "operation": "add", "origin_mm": [0, 0, 0], "axis": "x", "diameter_mm": 20, "length_mm": 30},
            {"kind": "box", "operation": "add", "origin_mm": [5, -5, 0], "size_mm": [10, 10, 20]},
            {"kind": "cylinder", "operation": "cut", "origin_mm": [0, 0, 0], "axis": "x", "diameter_mm": 8, "length_mm": 30},
        ]},
    }
    response = client.post("/api/models", json=payload)
    assert response.status_code == 201, response.text
    result = response.json()
    assert result["bounding_box_mm"] == pytest.approx((30, 20, 30))
    assert client.get(result["detail_url"]).json()["build_request"] == payload
    report = client.get(result["validation_url"]).json()
    assert "parameter_dimensions_and_volume" not in {check["check_id"] for check in report["checks"]}
    assert any("not independently checked" in limitation for limitation in report["limitations"])
    assert client.get(result["step_url"]).content.startswith(b"ISO-10303-21;")
    assert len(client.get(result["stl_url"]).content) > 84


@pytest.mark.parametrize(
    "features",
    [
        [{"kind": "cylinder", "operation": "cut", "origin_mm": [0, 0, 0], "axis": "x", "diameter_mm": 2, "length_mm": 10}],
        [{"kind": "cylinder", "operation": "add", "origin_mm": [0, 0, 0], "axis": "q", "diameter_mm": 2, "length_mm": 10}],
        [
            {"kind": "box", "operation": "add", "origin_mm": [0, 0, 0], "size_mm": [10, 10, 10]},
            {"kind": "cylinder", "operation": "cut", "origin_mm": [50, 50, 0], "axis": "z", "diameter_mm": 2, "length_mm": 10},
        ],
        [
            {"kind": "box", "operation": "add", "origin_mm": [0, 0, 0], "size_mm": [10, 10, 10]},
            {"kind": "box", "operation": "add", "origin_mm": [50, 50, 0], "size_mm": [2, 2, 2]},
        ],
    ],
)
def test_combined_features_reject_invalid_or_ineffective_operations(
    features, tmp_path: Path, monkeypatch
) -> None:
    import app.main as main

    monkeypatch.setattr(main, "MODELS_DIR", tmp_path)
    response = client.post("/api/models", json={"part_type": "features", "parameters": {"features": features}})
    assert response.status_code == 422, response.text
    assert not list(tmp_path.glob("*.step"))


@pytest.mark.parametrize(
    ("payload", "expected_part_type", "expected_dimensions", "expected_volume"),
    [
        (
            {
                "part_type": "flange",
                "parameters": {
                    "outer_diameter_mm": 60,
                    "thickness_mm": 8,
                    "center_hole_diameter_mm": 10,
                    "bolt_hole_diameter_mm": 6,
                    "bolt_circle_diameter_mm": 40,
                    "hole_count": 4,
                },
            },
            "flange",
            (60, 60, 8),
            math.pi * (30**2 - 5**2 - 4 * 3**2) * 8,
        ),
        (
            {
                "part_type": "stepped_shaft",
                "parameters": {
                    "segments": [
                        {"diameter_mm": 20, "length_mm": 10},
                        {"diameter_mm": 10, "length_mm": 5},
                    ]
                },
            },
            "stepped_shaft",
            (20, 20, 15),
            math.pi * (10**2 * 10 + 5**2 * 5),
        ),
        (
            {
                "part_type": "plate",
                "parameters": {
                    "outline_mm": [[0, 0], [40, 0], [40, 30], [0, 30]],
                    "thickness_mm": 4,
                    "holes": [{"x_mm": 20, "y_mm": 15, "diameter_mm": 8}],
                },
            },
            "plate",
            (40, 30, 4),
            (40 * 30 - math.pi * 4**2) * 4,
        ),
    ],
)
def test_build_model_exports_round_trip_valid_step(
    payload, expected_part_type, expected_dimensions, expected_volume,
    tmp_path: Path, monkeypatch
) -> None:
    import app.main as main

    monkeypatch.setattr(main, "MODELS_DIR", tmp_path)
    response = client.post("/api/models", json=payload)

    assert response.status_code == 201, response.text
    result = response.json()
    assert result["part_type"] == expected_part_type
    assert result["version"] == 1
    assert result["validation_status"] == "passed"
    assert result["bounding_box_mm"] == pytest.approx(expected_dimensions, abs=1e-5)
    assert result["volume_mm3"] == pytest.approx(expected_volume, rel=1e-6)

    detail = client.get(result["detail_url"])
    assert detail.status_code == 200
    assert detail.json()["version"] == 1

    validation = client.get(result["validation_url"])
    assert validation.status_code == 200
    assert validation.json()["status"] == "passed"
    assert all(check["passed"] for check in validation.json()["checks"])
    check_ids = {check["check_id"] for check in validation.json()["checks"]}
    assert "parameter_dimensions_and_volume" in check_ids
    assert "through_hole_positions" in check_ids

    step_response = client.get(result["step_url"])
    assert step_response.status_code == 200
    assert step_response.headers["content-type"].startswith("application/step")
    assert step_response.content.startswith(b"ISO-10303-21;")

    stl_response = client.get(result["stl_url"])
    assert stl_response.status_code == 200
    assert stl_response.headers["content-type"].startswith("model/stl")
    assert len(stl_response.content) > 84


def test_build_rejects_shape_that_does_not_match_confirmed_parameters(
    tmp_path: Path, monkeypatch
) -> None:
    import app.cad.service as cad_service
    import app.main as main
    import cadquery as cq

    monkeypatch.setattr(main, "MODELS_DIR", tmp_path)
    monkeypatch.setattr(
        cad_service,
        "build_shape",
        lambda request: cq.Workplane("XY").circle(12).extrude(8).val(),
    )
    response = client.post(
        "/api/models",
        json={
            "part_type": "flange",
            "parameters": {
                "outer_diameter_mm": 60,
                "thickness_mm": 8,
            },
        },
    )

    assert response.status_code == 422
    assert "dimensions do not match" in response.json()["detail"]
    assert not list(tmp_path.glob("*.step"))


def test_build_rejects_holes_with_wrong_centers_even_when_volume_matches(
    tmp_path: Path, monkeypatch
) -> None:
    import app.cad.service as cad_service
    import app.main as main
    from app.schemas.model import FlangeBuildRequest

    monkeypatch.setattr(main, "MODELS_DIR", tmp_path)
    original_build_shape = cad_service.build_shape
    wrong_pattern = FlangeBuildRequest.parse_obj(
        {
            "part_type": "flange",
            "parameters": {
                "outer_diameter_mm": 60,
                "thickness_mm": 8,
                "center_hole_diameter_mm": 10,
                "bolt_hole_diameter_mm": 6,
                "bolt_circle_diameter_mm": 42,
                "hole_count": 4,
            },
        }
    )
    monkeypatch.setattr(
        cad_service,
        "build_shape",
        lambda request: original_build_shape(wrong_pattern),
    )
    response = client.post(
        "/api/models",
        json={
            "part_type": "flange",
            "parameters": {
                "outer_diameter_mm": 60,
                "thickness_mm": 8,
                "center_hole_diameter_mm": 10,
                "bolt_hole_diameter_mm": 6,
                "bolt_circle_diameter_mm": 40,
                "hole_count": 4,
            },
        },
    )

    assert response.status_code == 422
    assert "through-hole geometry" in response.json()["detail"]
    assert not list(tmp_path.glob("*.step"))


def test_export_failure_does_not_leave_partial_step_model(
    tmp_path: Path, monkeypatch
) -> None:
    import app.cad.service as cad_service

    original_replace = Path.replace

    def fail_stl_publication(path, target):
        if path.name.endswith(".tmp.stl"):
            raise OSError("simulated STL publication failure")
        return original_replace(path, target)

    monkeypatch.setattr(Path, "replace", fail_stl_publication)
    request = {
        "part_type": "flange",
        "parameters": {
            "outer_diameter_mm": 40,
            "thickness_mm": 5,
        },
    }

    from app.schemas.model import FlangeBuildRequest

    with pytest.raises(OSError, match="simulated STL publication failure"):
        cad_service.build_and_export(
            FlangeBuildRequest.parse_obj(request),
            tmp_path,
            uuid4(),
        )

    assert not list(tmp_path.glob("*.step"))
    assert not list(tmp_path.glob("*.stl"))
    assert not list(tmp_path.glob("*.tmp.*"))


def test_standalone_builds_create_sequential_immutable_versions(
    tmp_path: Path, monkeypatch
) -> None:
    import app.main as main

    monkeypatch.setattr(main, "MODELS_DIR", tmp_path)
    payload = {
        "part_type": "flange",
        "parameters": {
            "outer_diameter_mm": 40,
            "thickness_mm": 5,
        },
    }

    first = client.post("/api/models", json=payload)
    second = client.post("/api/models", json=payload)

    assert first.status_code == 201
    assert second.status_code == 201
    assert first.json()["version"] == 1
    assert second.json()["version"] == 2
    assert first.json()["model_id"] != second.json()["model_id"]
    assert (tmp_path / f"{first.json()['model_id']}.step").is_file()
    assert (tmp_path / f"{second.json()['model_id']}.step").is_file()


def test_registry_failure_removes_unregistered_model_exports(
    tmp_path: Path, monkeypatch
) -> None:
    import app.main as main

    monkeypatch.setattr(main, "MODELS_DIR", tmp_path)

    def fail_registration(*args, **kwargs):
        raise RuntimeError("simulated registry failure")

    monkeypatch.setattr(main, "register_model", fail_registration)
    with pytest.raises(RuntimeError, match="simulated registry failure"):
        client.post(
            "/api/models",
            json={
                "part_type": "flange",
                "parameters": {
                    "outer_diameter_mm": 40,
                    "thickness_mm": 5,
                },
            },
        )

    assert not list(tmp_path.glob("*.step"))
    assert not list(tmp_path.glob("*.stl"))
    assert not list(tmp_path.glob("*.tmp.*"))


def test_build_rejects_self_intersecting_plate_outline() -> None:
    response = client.post(
        "/api/models",
        json={
            "part_type": "plate",
            "parameters": {
                "outline_mm": [[0, 0], [20, 20], [0, 20], [20, 0]],
                "thickness_mm": 4,
            },
        },
    )

    assert response.status_code == 422
