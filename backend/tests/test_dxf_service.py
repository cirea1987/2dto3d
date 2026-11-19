from pathlib import Path

from app.services.dxf_service import parse_dxf


FIXTURE_PATH = Path(__file__).parent / "fixtures" / "minimal.dxf"


def test_parse_dxf_returns_entity_stats_layers_and_svg() -> None:
    entity_types, layers, svg = parse_dxf(FIXTURE_PATH)

    assert entity_types == {"CIRCLE": 1, "LINE": 1}
    assert layers == ["HOLES", "OUTLINE"]
    assert "<svg" in svg
    assert "</svg>" in svg
