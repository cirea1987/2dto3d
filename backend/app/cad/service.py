import math
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import List, Tuple
from uuid import UUID

import cadquery as cq

from app.cad.builders import build_shape
from app.cad.validation import expected_geometry, through_holes_match_parameters
from app.schemas.model import BuildPartRequest, FeatureBuildRequest, ValidationCheck


class CADBuildError(Exception):
    pass


@dataclass(frozen=True)
class CADBuildArtifact:
    bounding_box_mm: Tuple[float, float, float]
    volume_mm3: float
    checks: List[ValidationCheck]


def build_and_export(
    request: BuildPartRequest,
    models_dir: Path,
    model_id: UUID,
) -> CADBuildArtifact:
    models_dir.mkdir(parents=True, exist_ok=True)
    step_path = models_dir / f"{model_id}.step"
    stl_path = models_dir / f"{model_id}.stl"
    temporary_step_path = models_dir / f"{model_id}.tmp.step"
    temporary_stl_path = models_dir / f"{model_id}.tmp.stl"
    if step_path.exists() or stl_path.exists():
        raise CADBuildError("The model ID already has exported files.")
    step_published = False
    stl_published = False
    checks = [
        ValidationCheck(
            check_id="brep_valid",
            passed=True,
            details="The generated B-Rep shape is valid.",
        ),
        ValidationCheck(
            check_id="single_solid",
            passed=True,
            details="The generated model contains exactly one solid.",
        ),
    ]

    try:
        try:
            shape = build_shape(request)
        except ValueError as error:
            raise CADBuildError(str(error)) from error
        bounding_box, volume = validate_shape(shape)
        if not isinstance(request, FeatureBuildRequest):
            expected_box, expected_volume = expected_geometry(request)
            parameter_tolerance = max(1e-5, max(expected_box) * 1e-6)
            volume_tolerance = max(1e-5, expected_volume * 1e-6)
            if any(
                abs(actual - expected) > parameter_tolerance
                for actual, expected in zip(bounding_box, expected_box)
            ):
                raise CADBuildError(
                    "Generated model dimensions do not match the confirmed parameters."
                )
            if abs(volume - expected_volume) > volume_tolerance:
                raise CADBuildError(
                    "Generated model volume does not match the confirmed parameters."
                )
            checks.append(
                ValidationCheck(
                    check_id="parameter_dimensions_and_volume",
                    passed=True,
                    details=(
                        "Generated bounding box and analytical volume match the "
                        f"parameters within {parameter_tolerance:g} mm and "
                        f"{volume_tolerance:g} mm³."
                    ),
                )
            )
            holes_match, hole_details = through_holes_match_parameters(
                shape,
                request,
                parameter_tolerance,
            )
            if not holes_match:
                raise CADBuildError(
                    f"Generated through-hole geometry does not match the parameters: {hole_details}"
                )
            checks.append(
                ValidationCheck(
                    check_id="through_hole_positions",
                    passed=True,
                    details=hole_details,
                )
            )

        cq.exporters.export(shape, str(temporary_step_path), exportType="STEP")
        if not temporary_step_path.is_file() or temporary_step_path.stat().st_size == 0:
            raise CADBuildError("CAD kernel produced an empty STEP file.")

        with temporary_step_path.open("r", encoding="ascii", errors="ignore") as step_file:
            if "ISO-10303-21;" not in step_file.read(128):
                raise CADBuildError("CAD kernel produced an invalid STEP header.")

        checks.append(
            ValidationCheck(
                check_id="step_header",
                passed=True,
                details="The exported file contains a valid STEP exchange header.",
            )
        )
        imported_shape = cq.importers.importStep(str(temporary_step_path)).val()
        imported_box, imported_volume = validate_shape(imported_shape)
        tolerance = max(1e-5, max(bounding_box) * 1e-7)
        if any(
            abs(actual - imported) > tolerance
            for actual, imported in zip(bounding_box, imported_box)
        ):
            raise CADBuildError("STEP round-trip changed the model bounding box.")
        checks.append(
            ValidationCheck(
                check_id="step_round_trip_dimensions",
                passed=True,
                details=f"STEP bounding box matches the source within {tolerance:g} mm.",
            )
        )
        if abs(volume - imported_volume) > max(1e-5, volume * 1e-7):
            raise CADBuildError("STEP round-trip changed the model volume.")
        checks.append(
            ValidationCheck(
                check_id="step_round_trip_volume",
                passed=True,
                details="STEP round-trip volume matches the source within tolerance.",
            )
        )

        cq.exporters.export(
            shape,
            str(temporary_stl_path),
            exportType="STL",
            tolerance=0.1,
            angularTolerance=0.1,
        )
        if not temporary_stl_path.is_file():
            raise CADBuildError("CAD kernel produced an empty or invalid STL preview.")
        with temporary_stl_path.open("rb") as stl_file:
            stl_header = stl_file.read(84)
        if len(stl_header) != 84:
            raise CADBuildError("CAD kernel produced an incomplete STL preview.")
        triangle_count = struct.unpack("<I", stl_header[80:84])[0]
        if (
            triangle_count == 0
            or temporary_stl_path.stat().st_size != 84 + 50 * triangle_count
        ):
            raise CADBuildError("CAD kernel produced an invalid STL triangle mesh.")
        checks.append(
            ValidationCheck(
                check_id="stl_preview",
                passed=True,
                details=f"STL preview contains {triangle_count} triangles.",
            )
        )

        temporary_step_path.replace(step_path)
        step_published = True
        temporary_stl_path.replace(stl_path)
        stl_published = True
        return CADBuildArtifact(
            bounding_box_mm=bounding_box,
            volume_mm3=volume,
            checks=checks,
        )
    finally:
        temporary_step_path.unlink(missing_ok=True)
        temporary_stl_path.unlink(missing_ok=True)
        if not (step_published and stl_published):
            if step_published:
                step_path.unlink(missing_ok=True)
            if stl_published:
                stl_path.unlink(missing_ok=True)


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
