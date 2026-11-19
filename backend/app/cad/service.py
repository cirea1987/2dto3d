import math
from pathlib import Path
from typing import Tuple
from uuid import UUID

import cadquery as cq

from app.cad.builders import build_shape
from app.schemas.model import BuildPartRequest


class CADBuildError(Exception):
    pass


def build_and_export(
    request: BuildPartRequest,
    models_dir: Path,
    model_id: UUID,
) -> Tuple[Tuple[float, float, float], float]:
    models_dir.mkdir(parents=True, exist_ok=True)
    step_path = models_dir / f"{model_id}.step"
    temporary_path = models_dir / f"{model_id}.tmp.step"

    try:
        shape = build_shape(request)
        bounding_box, volume = validate_shape(shape)
        cq.exporters.export(shape, str(temporary_path), exportType="STEP")
        if not temporary_path.is_file() or temporary_path.stat().st_size == 0:
            raise CADBuildError("CAD kernel produced an empty STEP file.")

        with temporary_path.open("r", encoding="ascii", errors="ignore") as step_file:
            if "ISO-10303-21;" not in step_file.read(128):
                raise CADBuildError("CAD kernel produced an invalid STEP header.")

        imported_shape = cq.importers.importStep(str(temporary_path)).val()
        imported_box, imported_volume = validate_shape(imported_shape)
        tolerance = max(1e-5, max(bounding_box) * 1e-7)
        if any(abs(actual - imported) > tolerance for actual, imported in zip(bounding_box, imported_box)):
            raise CADBuildError("STEP round-trip changed the model bounding box.")
        if abs(volume - imported_volume) > max(1e-5, volume * 1e-7):
            raise CADBuildError("STEP round-trip changed the model volume.")

        temporary_path.replace(step_path)
        return bounding_box, volume
    finally:
        temporary_path.unlink(missing_ok=True)


def validate_shape(shape) -> Tuple[Tuple[float, float, float], float]:
    if not shape.isValid():
        raise CADBuildError("Generated B-Rep shape is invalid.")
    if len(shape.Solids()) != 1:
        raise CADBuildError("Generated model must contain exactly one solid.")

    bounding_box = shape.BoundingBox()
    dimensions = (bounding_box.xlen, bounding_box.ylen, bounding_box.zlen)
    volume = shape.Volume()
    if not all(math.isfinite(value) and value > 0 for value in dimensions):
        raise CADBuildError("Generated model has invalid dimensions.")
    if not math.isfinite(volume) or volume <= 0:
        raise CADBuildError("Generated model has invalid volume.")
    return dimensions, volume
