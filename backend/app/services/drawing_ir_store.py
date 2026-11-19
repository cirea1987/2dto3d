import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Optional
from uuid import UUID

from app.schemas.recognition import DrawingIR


def ir_path(drawings_dir: Path, drawing_id: UUID) -> Path:
    return drawings_dir / f"{drawing_id}.ir.json"


def load_ir(drawings_dir: Path, drawing_id: UUID) -> Optional[DrawingIR]:
    path = ir_path(drawings_dir, drawing_id)
    if not path.is_file():
        return None
    return DrawingIR.parse_file(path)


def save_ir(drawings_dir: Path, ir: DrawingIR) -> None:
    destination = ir_path(drawings_dir, UUID(ir.drawing_id))
    temporary = destination.with_suffix(".tmp")
    try:
        temporary.write_text(ir.json(indent=2), encoding="utf-8")
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)


def append_audit_event(drawings_dir: Path, event: Dict[str, object]) -> None:
    record = dict(event)
    record["timestamp"] = datetime.now(timezone.utc).isoformat()
    with (drawings_dir / "audit.jsonl").open("a", encoding="utf-8") as audit_file:
        audit_file.write(json.dumps(record, ensure_ascii=False) + "\n")
