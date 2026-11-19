from collections import Counter
from pathlib import Path
from typing import Dict, List, Tuple

import ezdxf
from ezdxf.addons.drawing import Frontend, RenderContext
from ezdxf.addons.drawing import layout as drawing_layout
from ezdxf.addons.drawing.svg import SVGBackend


def parse_dxf(path: Path) -> Tuple[Dict[str, int], List[str], str]:
    """Return model-space entity counts, layer names, and an SVG preview."""
    document = ezdxf.readfile(str(path))
    modelspace = document.modelspace()
    entity_types = Counter(entity.dxftype() for entity in modelspace)
    layers = sorted({entity.dxf.layer for entity in modelspace})

    backend = SVGBackend()
    Frontend(RenderContext(document), backend).draw_layout(modelspace, finalize=True)
    page = drawing_layout.Page(
        200,
        140,
        drawing_layout.Units.mm,
        drawing_layout.Margins.all(5),
    )
    svg = backend.get_string(page, settings=drawing_layout.Settings())
    return dict(sorted(entity_types.items())), layers, svg
