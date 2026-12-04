import os
import io
import warnings
from pathlib import Path
from datetime import datetime, timezone
from typing import Dict, List, Optional
from uuid import UUID, uuid4

import ezdxf
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from PIL import Image, UnidentifiedImageError

from app.cad.service import CADBuildArtifact, CADBuildError, build_and_export
from app.schemas.drawing import DrawingUploadResult
from app.schemas.model import (
    BuildPartRequest,
    FeatureBuildRequest,
    ModelBuildResult,
    ModelValidationReport,
    ModelVersionRecord,
)
from app.schemas.recognition import (
    ConfirmDrawingRequest,
    DrawingIR,
    RecognitionResponse,
)
from app.services.drawing_ir_store import append_audit_event, load_ir, save_ir
from app.services.drawing_precheck import DrawingPrecheck, precheck_drawing
from app.services.dxf_service import parse_dxf
from app.services.model_registry import get_model, list_drawing_models, register_model
from app.services.recognition_service import (
    RecognitionError,
    recognize_drawing,
    sha256_file,
)


MAX_UPLOAD_BYTES = 10 * 1024 * 1024
MAX_IMAGE_PIXELS = 25_000_000
IMAGE_SUFFIXES = {".png": ("png", "PNG"), ".jpg": ("jpeg", "JPEG"), ".jpeg": ("jpeg", "JPEG")}
DATA_DIR = Path(os.getenv("DATA_DIR", Path(__file__).resolve().parents[1] / "data"))
DRAWINGS_DIR = DATA_DIR / "drawings"
MODELS_DIR = DATA_DIR / "models"

app = FastAPI(title="AI Mechanical CAD Converter", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


@app.get("/api/health")
def health() -> Dict[str, str]:
    return {"status": "ok"}


@app.post("/api/drawings", response_model=DrawingUploadResult)
async def upload_drawing(file: UploadFile = File(...)) -> DrawingUploadResult:
    suffix = Path(file.filename or "").suffix.lower()
    if suffix != ".dxf" and suffix not in IMAGE_SUFFIXES:
        raise HTTPException(status_code=415, detail="Only DXF, PNG and JPEG files are supported.")

    content = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="Drawing exceeds the 10 MB upload limit.")
    if not content:
        raise HTTPException(status_code=422, detail="The uploaded drawing is empty.")

    if suffix in IMAGE_SUFFIXES:
        image_format, expected_format = IMAGE_SUFFIXES[suffix]
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", Image.DecompressionBombWarning)
                with Image.open(io.BytesIO(content)) as image:
                    if image.format != expected_format:
                        raise ValueError("File content does not match its extension.")
                    if image.width * image.height > MAX_IMAGE_PIXELS:
                        raise ValueError("Image exceeds the 25 megapixel limit.")
                    image.verify()
        except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombWarning, Image.DecompressionBombError) as error:
            raise HTTPException(status_code=422, detail=f"Invalid image: {error}") from error
        drawing_id = uuid4()
        DRAWINGS_DIR.mkdir(parents=True, exist_ok=True)
        (DRAWINGS_DIR / f"{drawing_id}.{image_format}").write_bytes(content)
        return DrawingUploadResult(
            drawing_id=str(drawing_id),
            filename=Path(file.filename or "drawing").name,
            format=image_format,
            entity_count=0,
            entity_types={},
            layers=[],
            preview_url=f"/api/drawings/{drawing_id}/preview",
        )

    drawing_id = uuid4()
    DRAWINGS_DIR.mkdir(parents=True, exist_ok=True)
    dxf_path = DRAWINGS_DIR / f"{drawing_id}.dxf"
    svg_path = DRAWINGS_DIR / f"{drawing_id}.svg"
    dxf_path.write_bytes(content)

    try:
        entity_types, layers, svg = parse_dxf(dxf_path)
    except (ezdxf.DXFError, OSError, UnicodeError, ValueError) as error:
        dxf_path.unlink(missing_ok=True)
        raise HTTPException(status_code=422, detail=f"Unable to parse DXF: {error}") from error

    svg_path.write_text(svg, encoding="utf-8")
    return DrawingUploadResult(
        drawing_id=str(drawing_id),
        filename=Path(file.filename or "drawing.dxf").name,
        entity_count=sum(entity_types.values()),
        entity_types=entity_types,
        layers=layers,
        preview_url=f"/api/drawings/{drawing_id}/preview",
    )


@app.get("/api/drawings/{drawing_id}/preview")
def get_drawing_preview(drawing_id: UUID) -> Response:
    svg_path = DRAWINGS_DIR / f"{drawing_id}.svg"
    if svg_path.is_file():
        return Response(content=svg_path.read_text(encoding="utf-8"), media_type="image/svg+xml")
    for extension, media_type in (("png", "image/png"), ("jpeg", "image/jpeg")):
        image_path = DRAWINGS_DIR / f"{drawing_id}.{extension}"
        if image_path.is_file():
            return FileResponse(image_path, media_type=media_type)
    raise HTTPException(status_code=404, detail="Drawing preview was not found.")


def _drawing_source(drawing_id: UUID) -> Optional[Path]:
    for extension in ("dxf", "png", "jpeg"):
        path = DRAWINGS_DIR / f"{drawing_id}.{extension}"
        if path.is_file():
            return path
    return None


@app.get("/api/drawings/{drawing_id}/precheck", response_model=DrawingPrecheck)
def get_drawing_precheck(drawing_id: UUID) -> DrawingPrecheck:
    source_path = _drawing_source(drawing_id)
    if source_path is None:
        raise HTTPException(status_code=404, detail="Drawing was not found.")
    try:
        return precheck_drawing(source_path, str(drawing_id))
    except (ezdxf.DXFError, OSError, UnicodeError, ValueError) as error:
        raise HTTPException(status_code=422, detail=f"Unable to precheck drawing: {error}") from error


@app.post(
    "/api/drawings/{drawing_id}/recognize",
    response_model=RecognitionResponse,
)
def recognize_uploaded_drawing(drawing_id: UUID) -> RecognitionResponse:
    source_path = _drawing_source(drawing_id)
    if source_path is None:
        raise HTTPException(status_code=404, detail="Drawing was not found.")

    try:
        if source_path.suffix == ".dxf":
            ir, ai_enabled = recognize_drawing(source_path, str(drawing_id))
        else:
            ir = DrawingIR(
                drawing_id=str(drawing_id),
                source_sha256=sha256_file(source_path),
                units="unknown",
                warnings=[
                    "Image dimensions and features are not extracted automatically. "
                    "Check the original image, resolve conflicts and enter all model parameters in mm.",
                    "Only the supported part shapes can be modeled; unsupported details must not be assumed.",
                ],
            )
            ai_enabled = False
    except RecognitionError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error
    except (ezdxf.DXFError, OSError, UnicodeError, ValueError) as error:
        raise HTTPException(status_code=422, detail=f"Unable to recognize drawing: {error}") from error

    save_ir(DRAWINGS_DIR, ir)
    append_audit_event(
        DRAWINGS_DIR,
        {
            "drawing_id": str(drawing_id),
            "action": "recognition_created",
            "status": ir.status,
            "ai_enabled": ai_enabled,
            "source_sha256": ir.source_sha256,
        },
    )
    return RecognitionResponse(ir=ir, ai_enabled=ai_enabled)


@app.get("/api/drawings/{drawing_id}/ir", response_model=DrawingIR)
def get_drawing_ir(drawing_id: UUID) -> DrawingIR:
    ir = load_ir(DRAWINGS_DIR, drawing_id)
    if ir is None:
        raise HTTPException(status_code=404, detail="Drawing IR was not found.")
    return ir


@app.post("/api/drawings/{drawing_id}/confirm", response_model=DrawingIR)
def confirm_drawing_ir(
    drawing_id: UUID,
    confirmation: ConfirmDrawingRequest,
) -> DrawingIR:
    source_path = _drawing_source(drawing_id)
    ir = load_ir(DRAWINGS_DIR, drawing_id)
    if ir is None or source_path is None:
        raise HTTPException(status_code=404, detail="Recognized drawing was not found.")
    if sha256_file(source_path) != ir.source_sha256:
        raise HTTPException(status_code=409, detail="Source drawing changed after recognition.")

    required_ids = {dimension.entity_handle for dimension in ir.dimensions}
    reviewed_ids = set(confirmation.reviewed_dimension_ids)
    if reviewed_ids != required_ids:
        raise HTTPException(
            status_code=422,
            detail="Review every extracted dimension exactly once before confirming.",
        )

    previous_request = ir.model_request.dict() if ir.model_request is not None else None
    confirmed_ir = ir.copy(
        update={
            "part_type_candidate": confirmation.model_request.part_type,
            "model_request": confirmation.model_request,
            "dimensions": [
                dimension.copy(update={"status": "confirmed"})
                for dimension in ir.dimensions
            ],
            "reviewed_dimension_ids": confirmation.reviewed_dimension_ids,
            "status": "confirmed",
            "confirmed_at": datetime.now(timezone.utc),
        }
    )
    save_ir(DRAWINGS_DIR, confirmed_ir)
    append_audit_event(
        DRAWINGS_DIR,
        {
            "drawing_id": str(drawing_id),
            "action": "ir_confirmed",
            "status": confirmed_ir.status,
            "previous_model_request": previous_request,
            "confirmed_model_request": confirmation.model_request.dict(),
            "reviewed_dimension_ids": confirmation.reviewed_dimension_ids,
        },
    )
    return confirmed_ir


@app.post(
    "/api/drawings/{drawing_id}/build",
    response_model=ModelBuildResult,
    status_code=201,
)
def build_confirmed_drawing(drawing_id: UUID) -> ModelBuildResult:
    source_path = _drawing_source(drawing_id)
    ir = load_ir(DRAWINGS_DIR, drawing_id)
    if ir is None or source_path is None:
        raise HTTPException(status_code=404, detail="Recognized drawing was not found.")
    if ir.status != "confirmed" or ir.model_request is None:
        raise HTTPException(
            status_code=409,
            detail="Confirm the drawing IR and model parameters before building.",
        )
    if sha256_file(source_path) != ir.source_sha256:
        raise HTTPException(status_code=409, detail="Source drawing changed after recognition.")

    model_id = uuid4()
    try:
        artifact = build_and_export(ir.model_request, MODELS_DIR, model_id)
    except CADBuildError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error

    validation_report = _validation_report(model_id, artifact.checks, ir.model_request)
    record = _register_model_or_cleanup(
        MODELS_DIR,
        model_id,
        drawing_id,
        ir.source_sha256,
        ir.model_request,
        artifact,
        validation_report,
    )
    append_audit_event(
        DRAWINGS_DIR,
        {
            "drawing_id": str(drawing_id),
            "action": "confirmed_model_built",
            "model_id": str(model_id),
            "version": record.version,
            "part_type": ir.model_request.part_type,
        },
    )
    return _build_result(record)


@app.post("/api/models", response_model=ModelBuildResult, status_code=201)
def create_model(request: BuildPartRequest) -> ModelBuildResult:
    model_id = uuid4()
    try:
        artifact = build_and_export(request, MODELS_DIR, model_id)
    except CADBuildError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error

    record = _register_model_or_cleanup(
        MODELS_DIR,
        model_id,
        None,
        None,
        request,
        artifact,
        _validation_report(model_id, artifact.checks, request),
    )
    return _build_result(record)


@app.get("/api/drawings/{drawing_id}/models", response_model=List[ModelVersionRecord])
def get_drawing_model_versions(drawing_id: UUID) -> List[ModelVersionRecord]:
    if _drawing_source(drawing_id) is None:
        raise HTTPException(status_code=404, detail="Drawing was not found.")
    return list_drawing_models(MODELS_DIR, drawing_id)


@app.get("/api/models/{model_id}", response_model=ModelVersionRecord)
def get_model_version(model_id: UUID) -> ModelVersionRecord:
    record = get_model(MODELS_DIR, model_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Model version was not found.")
    return record


@app.get(
    "/api/models/{model_id}/validation",
    response_model=ModelValidationReport,
)
def get_model_validation(model_id: UUID) -> ModelValidationReport:
    record = get_model(MODELS_DIR, model_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Model validation was not found.")
    return record.validation_report


@app.get("/api/models/{model_id}/step")
def download_model_step(model_id: UUID) -> FileResponse:
    step_path = MODELS_DIR / f"{model_id}.step"
    if not step_path.is_file():
        raise HTTPException(status_code=404, detail="STEP model was not found.")
    return FileResponse(
        path=step_path,
        media_type="application/step",
        filename=f"{model_id}.step",
    )


@app.get("/api/models/{model_id}/stl")
def download_model_stl(model_id: UUID) -> FileResponse:
    stl_path = MODELS_DIR / f"{model_id}.stl"
    if not stl_path.is_file():
        raise HTTPException(status_code=404, detail="STL preview was not found.")
    return FileResponse(
        path=stl_path,
        media_type="model/stl",
        filename=f"{model_id}.stl",
    )


def _validation_report(model_id, checks, request) -> ModelValidationReport:
    limitations = [
        "Geometry checks do not establish machining, material, tolerance, or safety suitability.",
        "Geometry checks do not compare the model to the source drawing.",
    ]
    if isinstance(request, FeatureBuildRequest):
        limitations.append(
            "Feature combinations are not independently checked against analytical dimensions, "
            "volume, or hole positions; review every feature and the source drawing."
        )
    return ModelValidationReport(
        model_id=str(model_id),
        status="passed",
        checks=checks,
        limitations=limitations,
    )


def _register_model_or_cleanup(
    models_dir: Path,
    model_id: UUID,
    drawing_id: Optional[UUID],
    source_sha256: Optional[str],
    request: BuildPartRequest,
    artifact: CADBuildArtifact,
    validation_report: ModelValidationReport,
) -> ModelVersionRecord:
    try:
        return register_model(
            models_dir,
            model_id,
            drawing_id,
            source_sha256,
            request,
            artifact.bounding_box_mm,
            artifact.volume_mm3,
            validation_report,
        )
    except Exception:
        (models_dir / f"{model_id}.step").unlink(missing_ok=True)
        (models_dir / f"{model_id}.stl").unlink(missing_ok=True)
        raise


def _build_result(record: ModelVersionRecord) -> ModelBuildResult:
    model_id = record.model_id
    return ModelBuildResult(
        model_id=model_id,
        part_type=record.part_type,
        version=record.version,
        source_drawing_id=record.source_drawing_id,
        source_sha256=record.source_sha256,
        bounding_box_mm=record.bounding_box_mm,
        volume_mm3=record.volume_mm3,
        validation_status=record.validation_report.status,
        created_at=record.created_at,
        detail_url=f"/api/models/{model_id}",
        validation_url=f"/api/models/{model_id}/validation",
        step_url=f"/api/models/{model_id}/step",
        stl_url=f"/api/models/{model_id}/stl",
    )
