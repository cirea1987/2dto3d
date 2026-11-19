from typing import Dict, List

from pydantic import BaseModel


class DrawingUploadResult(BaseModel):
    drawing_id: str
    filename: str
    entity_count: int
    entity_types: Dict[str, int]
    layers: List[str]
    preview_url: str
