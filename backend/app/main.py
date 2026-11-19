import os
from pathlib import Path
from datetime import datetime, timezone
from typing import Dict
from uuid import UUID, uuid4

import ezdxf
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response

from app.cad.service import CADBuildError, build_and_export
from app.schemas.drawing import DrawingUploadResult
from app.schemas.model import BuildPartRequest, ModelBuildResult
from app.schemas.recognition import (
    ConfirmDrawingRequest,
    DrawingIR,
    RecognitionResponse,
)
from app.services.drawing_ir_store import append_audit_event, load_ir, save_ir
from app.services.dxf_service import parse_dxf
from app.services.recognition_service import (
    RecognitionError,
    recognize_drawing,
    sha256_file,
)


MAX_UPLOAD_BYTES = 10 * 1024 * 1024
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
    if Path(file.filename or "").suffix.lower() != ".dxf":
        raise HTTPException(status_code=415, detail="Only DXF files are supported in this MVP.")

    content = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="DXF file exceeds the 10 MB upload limit.")
    if not content:
        raise HTTPException(status_code=422, detail="The uploaded DXF file is empty.")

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
    if not svg_path.is_file():
        raise HTTPException(status_code=404, detail="Drawing preview was not found.")
    return Response(content=svg_path.read_text(encoding="utf-8"), media_type="image/svg+xml")


@app.post(
    "/api/drawings/{drawing_id}/recognize",
    response_model=RecognitionResponse,
)
def recognize_uploaded_drawing(drawing_id: UUID) -> RecognitionResponse:
    dxf_path = DRAWINGS_DIR / f"{drawing_id}.dxf"
    if not dxf_path.is_file():
        raise HTTPException(status_code=404, detail="Drawing was not found.")

    try:
        ir, ai_enabled = recognize_drawing(dxf_path, str(drawing_id))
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
    dxf_path = DRAWINGS_DIR / f"{drawing_id}.dxf"
    ir = load_ir(DRAWINGS_DIR, drawing_id)
    if ir is None or not dxf_path.is_file():
        raise HTTPException(status_code=404, detail="Recognized drawing was not found.")
    if sha256_file(dxf_path) != ir.source_sha256:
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
    dxf_path = DRAWINGS_DIR / f"{drawing_id}.dxf"
    ir = load_ir(DRAWINGS_DIR, drawing_id)
    if ir is None or not dxf_path.is_file():
        raise HTTPException(status_code=404, detail="Recognized drawing was not found.")
    if ir.status != "confirmed" or ir.model_request is None:
        raise HTTPException(
            status_code=409,
            detail="Confirm the drawing IR and model parameters before building.",
        )
    if sha256_file(dxf_path) != ir.source_sha256:
        raise HTTPException(status_code=409, detail="Source drawing changed after recognition.")

    model_id = uuid4()
    try:
        bounding_box, volume = build_and_export(ir.model_request, MODELS_DIR, model_id)
    except CADBuildError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error

    append_audit_event(
        DRAWINGS_DIR,
        {
            "drawing_id": str(drawing_id),
            "action": "confirmed_model_built",
            "model_id": str(model_id),
            "part_type": ir.model_request.part_type,
        },
    )
    return ModelBuildResult(
        model_id=str(model_id),
        part_type=ir.model_request.part_type,
        bounding_box_mm=bounding_box,
        volume_mm3=volume,
        step_url=f"/api/models/{model_id}/step",
    )


@app.post("/api/models", response_model=ModelBuildResult, status_code=201)
def create_model(request: BuildPartRequest) -> ModelBuildResult:
    model_id = uuid4()
    try:
        bounding_box, volume = build_and_export(request, MODELS_DIR, model_id)
    except CADBuildError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error

    return ModelBuildResult(
        model_id=str(model_id),
        part_type=request.part_type,
        bounding_box_mm=bounding_box,
        volume_mm3=volume,
        step_url=f"/api/models/{model_id}/step",
    )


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
