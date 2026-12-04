from datetime import datetime
from typing import List, Literal, Optional, Tuple, Union

from pydantic import BaseModel, Field, StrictBool, conlist, confloat, root_validator

from app.schemas.model import (
    FlangeBuildRequest,
    FeatureBuildRequest,
    PlateBuildRequest,
    SteppedShaftBuildRequest,
)


SupportedPartType = Literal["flange", "stepped_shaft", "plate", "features"]
DimensionStatus = Literal["needs_review", "confirmed", "ignored"]
DimensionSource = Literal[
    "cad_dimension",
    "measured_geometry",
    "inferred",
    "ai_estimate",
    "user_confirmed",
]
ModelRequest = Union[
    FlangeBuildRequest,
    SteppedShaftBuildRequest,
    PlateBuildRequest,
    FeatureBuildRequest,
]


class StrictModel(BaseModel):
    class Config:
        extra = "forbid"


class DimensionEvidence(StrictModel):
    entity_handle: str
    text: str
    rendered_text: Optional[str] = None
    dimension_type: Optional[int] = None
    value: Optional[confloat(allow_inf_nan=False)] = None
    unit: str
    source_type: DimensionSource
    confidence: Optional[confloat(ge=0, le=1, allow_inf_nan=False)] = None
    status: DimensionStatus = "needs_review"


class RecognitionCandidate(StrictModel):
    part_type_candidate: Optional[SupportedPartType] = None
    model_request: Optional[ModelRequest] = None
    missing_dimensions: List[str] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)

    @root_validator(skip_on_failure=True)
    def candidate_matches_model_request(cls, values):
        part_type = values.get("part_type_candidate")
        model_request = values.get("model_request")
        if model_request is not None and part_type != model_request.part_type:
            raise ValueError("part_type_candidate must match model_request.part_type.")
        return values


class ProfileCandidate(StrictModel):
    entity_handle: str
    layer: str
    kind: Literal["circle", "polygon"]
    center_mm: Optional[Tuple[float, float]] = None
    diameter_mm: Optional[float] = None
    outline_mm: Optional[List[Tuple[float, float]]] = None


class ConcentricCircleCandidate(StrictModel):
    outer_handle: str
    inner_handle: str
    center_mm: Tuple[float, float]
    outer_diameter_mm: float
    inner_diameter_mm: float


class DrawingIR(StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    drawing_id: str
    source_sha256: str
    units: str
    part_type_candidate: Optional[SupportedPartType] = None
    model_request: Optional[ModelRequest] = None
    dimensions: List[DimensionEvidence] = Field(default_factory=list)
    profiles: List[ProfileCandidate] = Field(default_factory=list)
    concentric_circles: List[ConcentricCircleCandidate] = Field(default_factory=list)
    missing_dimensions: List[str] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)
    status: Literal["needs_review", "confirmed"] = "needs_review"
    reviewed_dimension_ids: List[str] = Field(default_factory=list)
    confirmed_at: Optional[datetime] = None


class ConfirmDrawingRequest(StrictModel):
    model_request: ModelRequest
    reviewed_dimension_ids: conlist(str, max_items=2000)
    user_confirmed: StrictBool

    @root_validator(skip_on_failure=True)
    def require_explicit_confirmation(cls, values):
        if values["user_confirmed"] is not True:
            raise ValueError("Explicit user confirmation is required.")
        dimension_ids = values["reviewed_dimension_ids"]
        if len(set(dimension_ids)) != len(dimension_ids):
            raise ValueError("reviewed_dimension_ids must not contain duplicates.")
        return values


class RecognitionResponse(StrictModel):
    ir: DrawingIR
    ai_enabled: bool
