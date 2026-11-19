import hashlib
import json
import math
import os
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import ezdxf
from pydantic import ValidationError

from app.schemas.recognition import (
    DimensionEvidence,
    DrawingIR,
    RecognitionCandidate,
)


MAX_SUMMARY_ENTITIES = 500
MAX_DRAWING_DIMENSIONS = 2000


class RecognitionError(Exception):
    pass


def recognize_drawing(path: Path, drawing_id: str) -> Tuple[DrawingIR, bool]:
    document = ezdxf.readfile(str(path))
    units = _unit_name(document.header.get("$INSUNITS", 0))
    entity_summary = []
    dimensions: List[DimensionEvidence] = []
    entity_counts: Dict[str, int] = {}
    warnings = []

    modelspace = document.modelspace()
    for entity in modelspace:
        entity_type = entity.dxftype()
        entity_counts[entity_type] = entity_counts.get(entity_type, 0) + 1

        if entity_type == "DIMENSION":
            if len(dimensions) >= MAX_DRAWING_DIMENSIONS:
                raise RecognitionError(
                    "This drawing contains too many dimensions for one review."
                )
            text = entity.dxf.get("text", "")
            try:
                measured_value = float(entity.get_measurement())
                if not math.isfinite(measured_value):
                    measured_value = None
            except (AttributeError, TypeError, ValueError, ezdxf.DXFError):
                measured_value = None
                warnings.append(
                    f"Dimension {entity.dxf.handle} could not be measured automatically."
                )
            dimensions.append(
                DimensionEvidence(
                    entity_handle=entity.dxf.handle,
                    text=text,
                    value=measured_value,
                    unit=units,
                    source_type="cad_dimension",
                )
            )

        if len(entity_summary) < MAX_SUMMARY_ENTITIES:
            entity_summary.append(_summarize_entity(entity))

        if entity_type == "INSERT":
            warnings.append(
                "Block references are present; their transformed geometry may need review."
            )

    if sum(entity_counts.values()) > MAX_SUMMARY_ENTITIES:
        warnings.append(
            f"AI geometry summary includes only the first {MAX_SUMMARY_ENTITIES} entities."
        )
    if units == "unknown":
        warnings.append("Drawing units are unknown; confirm units before building a model.")
    if not dimensions:
        warnings.append("No DXF DIMENSION entities were found.")

    candidate, ai_enabled = _request_ai_candidate(
        {
            "units": units,
            "entity_counts": entity_counts,
            "entities": entity_summary,
            "dimensions": [
                dimension.dict() for dimension in dimensions
            ],
        }
    )
    if candidate is None:
        warnings.append(
            "AI provider is not configured; review the extracted drawing data manually."
        )
        return (
            DrawingIR(
                drawing_id=drawing_id,
                source_sha256=sha256_file(path),
                units=units,
                dimensions=dimensions,
                warnings=_unique(warnings),
            ),
            ai_enabled,
        )

    return (
        DrawingIR(
            drawing_id=drawing_id,
            source_sha256=sha256_file(path),
            units=units,
            part_type_candidate=candidate.part_type_candidate,
            model_request=candidate.model_request,
            dimensions=dimensions,
            missing_dimensions=candidate.missing_dimensions,
            warnings=_unique(warnings + candidate.warnings),
        ),
        ai_enabled,
    )


def _request_ai_candidate(summary: dict) -> Tuple[Optional[RecognitionCandidate], bool]:
    base_url = os.getenv("AI_API_BASE_URL", "").strip()
    model = os.getenv("AI_MODEL", "").strip()
    api_key = os.getenv("AI_API_KEY", "").strip()

    if not base_url and not model:
        return None, False
    if not base_url or not model:
        raise RecognitionError(
            "AI_API_BASE_URL and AI_MODEL must both be configured to enable recognition."
        )

    system_prompt = (
        "You classify one mechanical drawing from a bounded DXF geometry summary. "
        "Return only a JSON object with keys part_type_candidate, model_request, "
        "missing_dimensions, and warnings. part_type_candidate must be flange, "
        "stepped_shaft, plate, or null. model_request must be null or a valid "
        "explicit parameter object for one supported part type. All model "
        "dimensions must be in millimeters. The supplied drawing-unit dimensions "
        "are evidence, not automatically millimeters. Never invent missing sizes; "
        "list them in missing_dimensions and explain uncertainty in warnings. "
        "Do not return code, markdown, or extra keys."
    )
    body = json.dumps(
        {
            "model": model,
            "temperature": 0,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {
                    "role": "user",
                    "content": json.dumps(summary, ensure_ascii=False),
                },
            ],
        },
        ensure_ascii=False,
    ).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    request = Request(
        f"{base_url.rstrip('/')}/chat/completions",
        data=body,
        headers=headers,
        method="POST",
    )

    try:
        with urlopen(request, timeout=30) as response:
            provider_response = json.loads(response.read().decode("utf-8"))
    except HTTPError as error:
        raise RecognitionError(
            f"AI provider returned HTTP {error.code}."
        ) from error
    except (URLError, TimeoutError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise RecognitionError(f"Unable to reach or parse the AI provider: {error}") from error

    try:
        content = provider_response["choices"][0]["message"]["content"]
        if not isinstance(content, str):
            raise TypeError("AI response content must be a JSON string.")
        candidate_json = json.loads(content)
        candidate = RecognitionCandidate.parse_obj(candidate_json)
    except (KeyError, IndexError, TypeError, json.JSONDecodeError, ValidationError) as error:
        raise RecognitionError(
            f"AI provider returned data that does not match the recognition schema: {error}"
        ) from error
    return candidate, True


def _summarize_entity(entity) -> dict:
    summary = {
        "handle": entity.dxf.handle,
        "type": entity.dxftype(),
        "layer": entity.dxf.layer,
        "color": entity.dxf.get("color", 256),
        "linetype": entity.dxf.get("linetype", "BYLAYER"),
    }
    entity_type = entity.dxftype()
    if entity_type in {"CIRCLE", "ARC"}:
        summary["center"] = _vector_components(entity.dxf.center)
        summary["radius"] = float(entity.dxf.radius)
        if entity_type == "ARC":
            summary["start_angle"] = float(entity.dxf.start_angle)
            summary["end_angle"] = float(entity.dxf.end_angle)
    elif entity_type == "LINE":
        start = _vector_components(entity.dxf.start)
        end = _vector_components(entity.dxf.end)
        summary["start"] = start
        summary["end"] = end
        summary["length"] = math.dist(start, end)
    elif entity_type == "ELLIPSE":
        summary["center"] = _vector_components(entity.dxf.center)
        summary["major_axis"] = _vector_components(entity.dxf.major_axis)
        summary["ratio"] = float(entity.dxf.ratio)
        summary["start_param"] = float(entity.dxf.start_param)
        summary["end_param"] = float(entity.dxf.end_param)
    elif entity_type == "LWPOLYLINE":
        summary["closed"] = bool(entity.closed)
        summary["vertices"] = [
            [float(point[0]), float(point[1]), float(point[2])]
            for point in entity.get_points("xyb")
        ][:256]
    elif entity_type == "POLYLINE":
        summary["closed"] = bool(entity.is_closed)
        summary["vertices"] = [
            {
                "location": _vector_components(vertex.dxf.location),
                "bulge": float(vertex.dxf.get("bulge", 0)),
            }
            for vertex in entity.vertices[:256]
        ]
    elif entity_type == "SPLINE":
        summary["degree"] = int(entity.dxf.degree)
        summary["control_points"] = [
            _vector_components(point) for point in entity.control_points[:256]
        ]
        summary["fit_points"] = [
            _vector_components(point) for point in entity.fit_points[:256]
        ]
    elif entity_type == "TEXT":
        summary["text"] = entity.dxf.text[:1024]
        summary["insert"] = _vector_components(entity.dxf.insert)
        summary["height"] = float(entity.dxf.height)
    elif entity_type == "MTEXT":
        summary["text"] = entity.plain_text()[:1024]
        summary["insert"] = _vector_components(entity.dxf.insert)
        summary["char_height"] = float(entity.dxf.char_height)
    elif entity_type == "DIMENSION":
        summary["text"] = entity.dxf.get("text", "")[:1024]
        try:
            measured_value = float(entity.get_measurement())
            summary["measurement"] = (
                measured_value if math.isfinite(measured_value) else None
            )
        except (AttributeError, TypeError, ValueError, ezdxf.DXFError):
            summary["measurement"] = None
    elif entity_type == "INSERT":
        summary["block_name"] = entity.dxf.name
        summary["insert"] = _vector_components(entity.dxf.insert)
        summary["rotation"] = float(entity.dxf.get("rotation", 0))
        summary["scale"] = [
            float(entity.dxf.get("xscale", 1)),
            float(entity.dxf.get("yscale", 1)),
            float(entity.dxf.get("zscale", 1)),
        ]
    elif entity_type == "POINT":
        summary["location"] = _vector_components(entity.dxf.location)
    elif entity_type == "HATCH":
        summary["pattern_name"] = entity.dxf.get("pattern_name", "SOLID")
        summary["solid_fill"] = bool(entity.dxf.get("solid_fill", 0))
    return summary


def _vector_components(vector) -> List[float]:
    return [float(component) for component in vector]


def _unit_name(unit_code: int) -> str:
    return {
        1: "inch",
        2: "foot",
        3: "mile",
        4: "mm",
        5: "cm",
        6: "m",
        7: "km",
        8: "microinch",
        9: "mil",
        10: "yard",
        11: "angstrom",
        12: "nm",
        13: "micron",
        14: "dm",
        15: "dam",
        16: "hm",
        17: "gm",
        18: "au",
        19: "light_year",
        20: "parsec",
        21: "us_survey_foot",
        22: "us_survey_inch",
        23: "us_survey_yard",
        24: "us_survey_mile",
    }.get(unit_code, "unknown")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _unique(messages: List[str]) -> List[str]:
    return list(dict.fromkeys(messages))
