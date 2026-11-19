from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app


client = TestClient(app)


@pytest.mark.parametrize(
    ("payload", "expected_part_type", "expected_dimensions"),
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
        ),
    ],
)
def test_build_model_exports_round_trip_valid_step(
    payload, expected_part_type, expected_dimensions, tmp_path: Path, monkeypatch
) -> None:
    import app.main as main

    monkeypatch.setattr(main, "MODELS_DIR", tmp_path)
    response = client.post("/api/models", json=payload)

    assert response.status_code == 201, response.text
    result = response.json()
    assert result["part_type"] == expected_part_type
    assert result["bounding_box_mm"] == pytest.approx(expected_dimensions, abs=1e-5)
    assert result["volume_mm3"] > 0

    step_response = client.get(result["step_url"])
    assert step_response.status_code == 200
    assert step_response.headers["content-type"].startswith("application/step")
    assert step_response.content.startswith(b"ISO-10303-21;")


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
