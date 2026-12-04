import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional
from uuid import UUID

from app.schemas.model import (
    BuildPartRequest,
    FlangeBuildRequest,
    FeatureBuildRequest,
    ModelValidationReport,
    ModelVersionRecord,
    PlateBuildRequest,
    SteppedShaftBuildRequest,
)


DATABASE_FILENAME = "models.sqlite3"


def register_model(
    models_dir: Path,
    model_id: UUID,
    drawing_id: Optional[UUID],
    source_sha256: Optional[str],
    request: BuildPartRequest,
    bounding_box_mm,
    volume_mm3: float,
    validation_report: ModelValidationReport,
) -> ModelVersionRecord:
    models_dir.mkdir(parents=True, exist_ok=True)
    database_path = models_dir / DATABASE_FILENAME
    scope_id = str(drawing_id) if drawing_id else "standalone"
    created_at = datetime.now(timezone.utc)

    with sqlite3.connect(str(database_path), timeout=30) as connection:
        connection.execute("PRAGMA busy_timeout = 30000")
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS model_versions (
                model_id TEXT PRIMARY KEY,
                scope_id TEXT NOT NULL,
                drawing_id TEXT,
                source_sha256 TEXT,
                version INTEGER NOT NULL,
                part_type TEXT NOT NULL,
                build_request_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                bounding_box_json TEXT NOT NULL,
                volume_mm3 REAL NOT NULL,
                validation_json TEXT NOT NULL,
                UNIQUE(scope_id, version)
            )
            """
        )
        connection.execute("BEGIN IMMEDIATE")
        version = connection.execute(
            "SELECT COALESCE(MAX(version), 0) + 1 FROM model_versions WHERE scope_id = ?",
            (scope_id,),
        ).fetchone()[0]
        connection.execute(
            """
            INSERT INTO model_versions (
                model_id, scope_id, drawing_id, version, part_type,
                source_sha256, build_request_json, created_at, bounding_box_json,
                volume_mm3, validation_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(model_id),
                scope_id,
                str(drawing_id) if drawing_id else None,
                version,
                request.part_type,
                source_sha256,
                json.dumps(request.dict(), sort_keys=True),
                created_at.isoformat(),
                json.dumps(bounding_box_mm),
                volume_mm3,
                validation_report.json(),
            ),
        )

    return ModelVersionRecord(
        model_id=str(model_id),
        version=version,
        source_drawing_id=str(drawing_id) if drawing_id else None,
        source_sha256=source_sha256,
        part_type=request.part_type,
        build_request=request,
        created_at=created_at,
        bounding_box_mm=bounding_box_mm,
        volume_mm3=volume_mm3,
        validation_report=validation_report,
    )


def get_model(models_dir: Path, model_id: UUID) -> Optional[ModelVersionRecord]:
    database_path = models_dir / DATABASE_FILENAME
    if not database_path.is_file():
        return None

    with sqlite3.connect(str(database_path), timeout=30) as connection:
        connection.row_factory = sqlite3.Row
        row = connection.execute(
            "SELECT * FROM model_versions WHERE model_id = ?",
            (str(model_id),),
        ).fetchone()
    return _record_from_row(row) if row is not None else None


def list_drawing_models(
    models_dir: Path,
    drawing_id: UUID,
) -> List[ModelVersionRecord]:
    database_path = models_dir / DATABASE_FILENAME
    if not database_path.is_file():
        return []

    with sqlite3.connect(str(database_path), timeout=30) as connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute(
            """
            SELECT * FROM model_versions
            WHERE drawing_id = ?
            ORDER BY version DESC
            """,
            (str(drawing_id),),
        ).fetchall()
    return [_record_from_row(row) for row in rows]


def _record_from_row(row: sqlite3.Row) -> ModelVersionRecord:
    request_data = json.loads(row["build_request_json"])
    request_types = {
        "flange": FlangeBuildRequest,
        "stepped_shaft": SteppedShaftBuildRequest,
        "plate": PlateBuildRequest,
        "features": FeatureBuildRequest,
    }
    return ModelVersionRecord(
        model_id=row["model_id"],
        version=row["version"],
        source_drawing_id=row["drawing_id"],
        source_sha256=row["source_sha256"],
        part_type=row["part_type"],
        build_request=request_types[row["part_type"]].parse_obj(request_data),
        created_at=datetime.fromisoformat(row["created_at"]),
        bounding_box_mm=tuple(json.loads(row["bounding_box_json"])),
        volume_mm3=row["volume_mm3"],
        validation_report=ModelValidationReport.parse_raw(row["validation_json"]),
    )
