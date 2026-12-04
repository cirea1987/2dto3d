import math
from datetime import datetime
from typing import List, Literal, Optional, Tuple, Union

from pydantic import BaseModel, Field, confloat, conint, conlist, root_validator


Dimension = confloat(gt=0, le=10000, allow_inf_nan=False)
NonNegativeDimension = confloat(ge=0, le=10000, allow_inf_nan=False)
Coordinate = confloat(ge=-10000, le=10000, allow_inf_nan=False)
Point2D = Tuple[Coordinate, Coordinate]
Point3D = Tuple[Coordinate, Coordinate, Coordinate]


class StrictModel(BaseModel):
    class Config:
        extra = "forbid"


class FlangeParameters(StrictModel):
    outer_diameter_mm: Dimension
    thickness_mm: Dimension
    center_hole_diameter_mm: NonNegativeDimension = 0
    bolt_hole_diameter_mm: Optional[Dimension] = None
    bolt_circle_diameter_mm: Optional[Dimension] = None
    hole_count: conint(ge=0, le=64) = 0

    @root_validator(skip_on_failure=True)
    def validate_hole_pattern(cls, values):
        outer_diameter = values["outer_diameter_mm"]
        center_hole = values["center_hole_diameter_mm"]
        hole_count = values["hole_count"]
        bolt_hole = values["bolt_hole_diameter_mm"]
        bolt_circle = values["bolt_circle_diameter_mm"]

        if center_hole >= outer_diameter:
            raise ValueError("Center hole must be smaller than the outer diameter.")
        if hole_count == 0:
            if bolt_hole is not None or bolt_circle is not None:
                raise ValueError("Bolt-hole dimensions require a positive hole_count.")
            return values
        if bolt_hole is None or bolt_circle is None:
            raise ValueError(
                "bolt_hole_diameter_mm and bolt_circle_diameter_mm are required "
                "when hole_count is positive."
            )

        outer_radius = outer_diameter / 2
        center_radius = center_hole / 2
        hole_radius = bolt_hole / 2
        pattern_radius = bolt_circle / 2
        if pattern_radius + hole_radius >= outer_radius:
            raise ValueError("Bolt holes must remain inside the flange outer edge.")
        if pattern_radius - hole_radius <= center_radius:
            raise ValueError("Bolt holes must not intersect the center hole.")
        if hole_count > 1:
            adjacent_spacing = 2 * pattern_radius * math.sin(math.pi / hole_count)
            if adjacent_spacing <= bolt_hole:
                raise ValueError("Bolt holes must not overlap each other.")
        return values


class FlangeBuildRequest(StrictModel):
    part_type: Literal["flange"]
    parameters: FlangeParameters


class ShaftSegment(StrictModel):
    diameter_mm: Dimension
    length_mm: Dimension


class SteppedShaftParameters(StrictModel):
    segments: conlist(ShaftSegment, min_items=1, max_items=64)

    @root_validator(skip_on_failure=True)
    def validate_total_length(cls, values):
        segments = values["segments"]
        if sum(segment.length_mm for segment in segments) > 10000:
            raise ValueError("Total shaft length must not exceed 10000 mm.")
        return values


class SteppedShaftBuildRequest(StrictModel):
    part_type: Literal["stepped_shaft"]
    parameters: SteppedShaftParameters


class PlateHole(StrictModel):
    x_mm: Coordinate
    y_mm: Coordinate
    diameter_mm: Dimension


class PlateParameters(StrictModel):
    outline_mm: conlist(Point2D, min_items=3, max_items=1000)
    thickness_mm: Dimension
    holes: conlist(PlateHole, max_items=128) = Field(default_factory=list)

    @root_validator(skip_on_failure=True)
    def validate_outline_and_holes(cls, values):
        outline = values["outline_mm"]
        holes = values["holes"]
        epsilon = 1e-9

        for index, point in enumerate(outline):
            next_point = outline[(index + 1) % len(outline)]
            if math.dist(point, next_point) <= epsilon:
                raise ValueError("Plate outline must not contain zero-length edges.")

        area_twice = sum(
            point[0] * outline[(index + 1) % len(outline)][1]
            - outline[(index + 1) % len(outline)][0] * point[1]
            for index, point in enumerate(outline)
        )
        if abs(area_twice) <= epsilon:
            raise ValueError("Plate outline must enclose a non-zero area.")

        edge_count = len(outline)
        for first in range(edge_count):
            first_start = outline[first]
            first_end = outline[(first + 1) % edge_count]
            for second in range(first + 1, edge_count):
                if second == first + 1 or (first == 0 and second == edge_count - 1):
                    continue
                second_start = outline[second]
                second_end = outline[(second + 1) % edge_count]
                if _segments_intersect(first_start, first_end, second_start, second_end):
                    raise ValueError("Plate outline must not self-intersect.")

        for index, hole in enumerate(holes):
            center = (hole.x_mm, hole.y_mm)
            radius = hole.diameter_mm / 2
            if not _point_inside_polygon(center, outline):
                raise ValueError("Every plate hole must be inside the outline.")
            for edge_index, edge_start in enumerate(outline):
                edge_end = outline[(edge_index + 1) % edge_count]
                if _distance_to_segment(center, edge_start, edge_end) <= radius + epsilon:
                    raise ValueError("Plate holes must not intersect the outline.")
            for other in holes[:index]:
                other_center = (other.x_mm, other.y_mm)
                other_radius = other.diameter_mm / 2
                if math.dist(center, other_center) <= radius + other_radius + epsilon:
                    raise ValueError("Plate holes must not overlap each other.")
        return values


class PlateBuildRequest(StrictModel):
    part_type: Literal["plate"]
    parameters: PlateParameters


class CylinderFeature(StrictModel):
    kind: Literal["cylinder"]
    operation: Literal["add", "cut"]
    origin_mm: Point3D
    axis: Literal["x", "y", "z"]
    diameter_mm: Dimension
    length_mm: Dimension


class BoxFeature(StrictModel):
    kind: Literal["box"]
    operation: Literal["add", "cut"]
    origin_mm: Point3D
    size_mm: Tuple[Dimension, Dimension, Dimension]


class FeatureParameters(StrictModel):
    features: conlist(Union[CylinderFeature, BoxFeature], min_items=1, max_items=20)

    @root_validator(skip_on_failure=True)
    def require_initial_solid(cls, values):
        if values["features"][0].operation != "add":
            raise ValueError("The first feature must add material.")
        return values


class FeatureBuildRequest(StrictModel):
    part_type: Literal["features"]
    parameters: FeatureParameters


BuildPartRequest = Union[
    FlangeBuildRequest,
    SteppedShaftBuildRequest,
    PlateBuildRequest,
    FeatureBuildRequest,
]


class ModelBuildResult(StrictModel):
    model_id: str
    part_type: Literal["flange", "stepped_shaft", "plate", "features"]
    version: int
    source_drawing_id: Optional[str] = None
    source_sha256: Optional[str] = None
    bounding_box_mm: Tuple[float, float, float]
    volume_mm3: float
    validation_status: Literal["passed"]
    created_at: datetime
    detail_url: str
    validation_url: str
    step_url: str
    stl_url: str


class ValidationCheck(StrictModel):
    check_id: str
    passed: bool
    details: str


class ModelValidationReport(StrictModel):
    model_id: str
    status: Literal["passed"]
    checks: List[ValidationCheck]
    limitations: List[str]


class ModelVersionRecord(StrictModel):
    model_id: str
    version: int
    source_drawing_id: Optional[str] = None
    source_sha256: Optional[str] = None
    part_type: Literal["flange", "stepped_shaft", "plate", "features"]
    build_request: BuildPartRequest
    created_at: datetime
    bounding_box_mm: Tuple[float, float, float]
    volume_mm3: float
    validation_report: ModelValidationReport


def _orientation(start, end, point):
    return (
        (end[0] - start[0]) * (point[1] - start[1])
        - (end[1] - start[1]) * (point[0] - start[0])
    )


def _on_segment(start, end, point, epsilon=1e-9):
    return (
        min(start[0], end[0]) - epsilon <= point[0] <= max(start[0], end[0]) + epsilon
        and min(start[1], end[1]) - epsilon <= point[1] <= max(start[1], end[1]) + epsilon
    )


def _segments_intersect(first_start, first_end, second_start, second_end):
    first_a = _orientation(first_start, first_end, second_start)
    first_b = _orientation(first_start, first_end, second_end)
    second_a = _orientation(second_start, second_end, first_start)
    second_b = _orientation(second_start, second_end, first_end)

    if first_a * first_b < 0 and second_a * second_b < 0:
        return True
    epsilon = 1e-9
    return (
        (abs(first_a) <= epsilon and _on_segment(first_start, first_end, second_start))
        or (abs(first_b) <= epsilon and _on_segment(first_start, first_end, second_end))
        or (abs(second_a) <= epsilon and _on_segment(second_start, second_end, first_start))
        or (abs(second_b) <= epsilon and _on_segment(second_start, second_end, first_end))
    )


def _point_inside_polygon(point, polygon):
    x, y = point
    inside = False
    previous = polygon[-1]
    for current in polygon:
        if (current[1] > y) != (previous[1] > y):
            crossing_x = (
                (previous[0] - current[0]) * (y - current[1])
                / (previous[1] - current[1])
                + current[0]
            )
            if x < crossing_x:
                inside = not inside
        previous = current
    return inside


def _distance_to_segment(point, start, end):
    delta_x = end[0] - start[0]
    delta_y = end[1] - start[1]
    length_squared = delta_x * delta_x + delta_y * delta_y
    projection = (
        (point[0] - start[0]) * delta_x + (point[1] - start[1]) * delta_y
    ) / length_squared
    projection = max(0.0, min(1.0, projection))
    closest = (start[0] + projection * delta_x, start[1] + projection * delta_y)
    return math.dist(point, closest)
