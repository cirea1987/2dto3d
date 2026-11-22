from typing import Dict, List, Literal

from pydantic import BaseModel


class DrawingUploadResult(BaseModel):
    drawing_id: str
    filename: str
    format: Literal["dxf", "png", "jpeg"] = "dxf"
    entity_count: int
    entity_types: Dict[str, int]
    layers: List[str]
    preview_url: str
