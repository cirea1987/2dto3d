import math
from typing import Tuple

from app.schemas.model import (
    BuildPartRequest,
    FlangeBuildRequest,
    PlateBuildRequest,
    SteppedShaftBuildRequest,
)


def expected_geometry(
    request: BuildPartRequest,
) -> Tuple[Tuple[float, float, float], float]:
    if isinstance(request, FlangeBuildRequest):
        parameters = request.parameters
        radius = parameters.outer_diameter_mm / 2
        center_hole_radius = parameters.center_hole_diameter_mm / 2
        expected_volume = math.pi * (
            radius * radius
            - center_hole_radius * center_hole_radius
            - parameters.hole_count * (parameters.bolt_hole_diameter_mm or 0) ** 2 / 4
        ) * parameters.thickness_mm
        diameter = parameters.outer_diameter_mm
        return (
            (diameter, diameter, parameters.thickness_mm),
            expected_volume,
        )

    if isinstance(request, SteppedShaftBuildRequest):
        segments = request.parameters.segments
        total_length = sum(segment.length_mm for segment in segments)
        max_diameter = max(segment.diameter_mm for segment in segments)
        expected_volume = sum(
            math.pi * (segment.diameter_mm / 2) ** 2 * segment.length_mm
            for segment in segments
        )
        return (
            (max_diameter, max_diameter, total_length),
            expected_volume,
        )

    if isinstance(request, PlateBuildRequest):
        parameters = request.parameters
        outline = parameters.outline_mm
        area_twice = sum(
            point[0] * outline[(index + 1) % len(outline)][1]
            - outline[(index + 1) % len(outline)][0] * point[1]
            for index, point in enumerate(outline)
        )
        area = abs(area_twice) / 2
        removed_area = sum(
            math.pi * (hole.diameter_mm / 2) ** 2
            for hole in parameters.holes
        )
        expected_volume = (area - removed_area) * parameters.thickness_mm
        x_values = [point[0] for point in outline]
        y_values = [point[1] for point in outline]
        return (
            (
                max(x_values) - min(x_values),
                max(y_values) - min(y_values),
                parameters.thickness_mm,
            ),
            expected_volume,
        )

    raise ValueError("Unsupported part type.")


def through_holes_match_parameters(shape, request, tolerance: float) -> Tuple[bool, str]:
    expected = []
    outer_cylinder_radius = None

    if isinstance(request, FlangeBuildRequest):
        parameters = request.parameters
        outer_cylinder_radius = parameters.outer_diameter_mm / 2
        if parameters.center_hole_diameter_mm > 0:
            expected.append(
                (0.0, 0.0, parameters.center_hole_diameter_mm / 2, parameters.thickness_mm)
            )
        if parameters.hole_count > 0:
            pattern_radius = parameters.bolt_circle_diameter_mm / 2
            for index in range(parameters.hole_count):
                angle = 2 * math.pi * index / parameters.hole_count
                expected.append(
                    (
                        pattern_radius * math.cos(angle),
                        pattern_radius * math.sin(angle),
                        parameters.bolt_hole_diameter_mm / 2,
                        parameters.thickness_mm,
                    )
                )
    elif isinstance(request, PlateBuildRequest):
        expected = [
            (hole.x_mm, hole.y_mm, hole.diameter_mm / 2, request.parameters.thickness_mm)
            for hole in request.parameters.holes
        ]
    else:
        return True, "This part type has no parameterized through-holes."

    actual = []
    for face in shape.Faces():
        if face.geomType() != "CYLINDER":
            continue
        cylinder = face._geomAdaptor().Cylinder()
        direction = cylinder.Axis().Direction()
        if (
            abs(direction.X()) > 1e-7
            or abs(direction.Y()) > 1e-7
            or abs(abs(direction.Z()) - 1) > 1e-7
        ):
            continue

        location = cylinder.Location()
        x = location.X()
        y = location.Y()
        radius = cylinder.Radius()
        if (
            outer_cylinder_radius is not None
            and abs(x) <= tolerance
            and abs(y) <= tolerance
            and abs(radius - outer_cylinder_radius) <= tolerance
        ):
            continue
        axial_length = face.Area() / (2 * math.pi * radius)
        actual.append((x, y, radius, axial_length))

    if len(actual) != len(expected):
        return (
            False,
            f"Expected {len(expected)} through-holes but found {len(actual)} cylindrical cuts.",
        )

    unmatched = list(actual)
    for expected_x, expected_y, expected_radius, expected_length in expected:
        match_index = next(
            (
                index
                for index, (x, y, radius, length) in enumerate(unmatched)
                if math.hypot(x - expected_x, y - expected_y) <= tolerance
                and abs(radius - expected_radius) <= tolerance
                and abs(length - expected_length) <= tolerance
            ),
            None,
        )
        if match_index is None:
            return (
                False,
                "A through-hole axis, diameter, or depth does not match the parameters.",
            )
        unmatched.pop(match_index)

    return True, f"Validated {len(expected)} through-hole axes, diameters, and depths."
