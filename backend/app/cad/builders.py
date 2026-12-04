import math

import cadquery as cq

from app.schemas.model import (
    FlangeBuildRequest,
    FeatureBuildRequest,
    CylinderFeature,
    PlateBuildRequest,
    SteppedShaftBuildRequest,
)


def build_shape(request):
    if isinstance(request, FlangeBuildRequest):
        return _build_flange(request)
    if isinstance(request, SteppedShaftBuildRequest):
        return _build_stepped_shaft(request)
    if isinstance(request, PlateBuildRequest):
        return _build_plate(request)
    if isinstance(request, FeatureBuildRequest):
        return _build_features(request)
    raise ValueError("Unsupported part type.")


def _build_features(request: FeatureBuildRequest):
    directions = {"x": (1, 0, 0), "y": (0, 1, 0), "z": (0, 0, 1)}
    shape = None
    for index, feature in enumerate(request.parameters.features, start=1):
        origin = cq.Vector(*feature.origin_mm)
        if isinstance(feature, CylinderFeature):
            tool = cq.Solid.makeCylinder(
                feature.diameter_mm / 2,
                feature.length_mm,
                origin,
                cq.Vector(*directions[feature.axis]),
            )
        else:
            tool = cq.Solid.makeBox(*feature.size_mm, pnt=origin)
        if shape is None:
            shape = tool
            continue
        previous_volume = shape.Volume()
        shape = shape.fuse(tool) if feature.operation == "add" else shape.cut(tool)
        volume = shape.Volume()
        tolerance = max(1e-8, previous_volume * 1e-10)
        changed = volume - previous_volume
        if (feature.operation == "add" and changed <= tolerance) or (
            feature.operation == "cut" and changed >= -tolerance
        ):
            raise ValueError(f"Feature {index} did not change the solid volume.")
    return shape


def _build_flange(request: FlangeBuildRequest):
    parameters = request.parameters
    outer_radius = parameters.outer_diameter_mm / 2
    thickness = parameters.thickness_mm
    shape = cq.Workplane("XY").circle(outer_radius).extrude(thickness).val()

    if parameters.center_hole_diameter_mm > 0:
        cutter = _through_cylinder(
            0,
            0,
            parameters.center_hole_diameter_mm,
            thickness,
        )
        shape = shape.cut(cutter)

    if parameters.hole_count > 0:
        pattern_radius = parameters.bolt_circle_diameter_mm / 2
        for index in range(parameters.hole_count):
            angle = 2 * math.pi * index / parameters.hole_count
            cutter = _through_cylinder(
                pattern_radius * math.cos(angle),
                pattern_radius * math.sin(angle),
                parameters.bolt_hole_diameter_mm,
                thickness,
            )
            shape = shape.cut(cutter)
    return shape


def _build_stepped_shaft(request: SteppedShaftBuildRequest):
    offset = 0.0
    shape = None
    for segment in request.parameters.segments:
        step = cq.Solid.makeCylinder(
            segment.diameter_mm / 2,
            segment.length_mm,
            cq.Vector(0, 0, offset),
            cq.Vector(0, 0, 1),
        )
        shape = step if shape is None else shape.fuse(step)
        offset += segment.length_mm
    return shape


def _build_plate(request: PlateBuildRequest):
    parameters = request.parameters
    outline = [tuple(point) for point in parameters.outline_mm]
    shape = cq.Workplane("XY").polyline(outline).close().extrude(
        parameters.thickness_mm
    ).val()

    for hole in parameters.holes:
        cutter = _through_cylinder(
            hole.x_mm,
            hole.y_mm,
            hole.diameter_mm,
            parameters.thickness_mm,
        )
        shape = shape.cut(cutter)
    return shape


def _through_cylinder(x, y, diameter, thickness):
    return cq.Solid.makeCylinder(
        diameter / 2,
        thickness + 2,
        cq.Vector(x, y, -1),
        cq.Vector(0, 0, 1),
    )
