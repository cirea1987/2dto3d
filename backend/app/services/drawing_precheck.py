from pathlib import Path
from typing import List, Literal, Optional

import ezdxf
from pydantic import BaseModel, Field

from app.services.recognition_service import _unit_name, sha256_file


class PrecheckIssue(BaseModel):
    code: str
    severity: Literal["required", "review"]
    message: str
    entity_handles: List[str] = Field(default_factory=list)
    entity_count: Optional[int] = None


class DrawingPrecheck(BaseModel):
    drawing_id: str
    source_sha256: str
    units: str
    status: Literal["needs_information", "needs_review"]
    issues: List[PrecheckIssue]


def precheck_drawing(path: Path, drawing_id: str) -> DrawingPrecheck:
    issues: List[PrecheckIssue] = []
    units = "unknown"
    if path.suffix != ".dxf":
        issues.append(PrecheckIssue(
            code="image_not_vector",
            severity="required",
            message="图片不能提供可直接解析的 CAD 几何和尺寸；请提供原始 DXF，或人工补充和核对全部尺寸。",
        ))
    else:
        document = ezdxf.readfile(str(path))
        units = _unit_name(document.header.get("$INSUNITS", 0))
        modelspace = document.modelspace()
        types = {"LINE", "CIRCLE", "ARC", "ELLIPSE", "LWPOLYLINE", "POLYLINE", "SPLINE"}
        geometry_count = sum(1 for entity in modelspace if entity.dxftype() in types)
        dimensions = list(modelspace.query("DIMENSION"))
        if not geometry_count:
            issues.append(PrecheckIssue(
                code="missing_geometry",
                severity="required",
                message="模型空间未发现可检查的线、圆或轮廓；请提供包含零件几何的 DXF。",
            ))
        if not dimensions:
            issues.append(PrecheckIssue(
                code="missing_dimensions",
                severity="required",
                message="模型空间未发现 CAD 尺寸标注；请补充关键尺寸，或根据原图人工填写。",
            ))
        overridden = [
            dimension.dxf.handle for dimension in dimensions
            if dimension.dxf.get("text", "") not in ("", "<>")
        ]
        if overridden:
            issues.append(PrecheckIssue(
                code="dimension_text_override",
                severity="review",
                message="部分尺寸使用了自定义显示文本，可能与几何测量值不同；请核对标注、比例及公差。",
                entity_handles=overridden[:10],
                entity_count=len(overridden),
            ))
        inserts = [entity.dxf.handle for entity in modelspace.query("INSERT")]
        if inserts:
            issues.append(PrecheckIssue(
                code="block_references",
                severity="review",
                message="存在块引用，块内几何和变换未完成预检；请核对或提供展开后的副本。",
                entity_handles=inserts[:10],
                entity_count=len(inserts),
            ))

    if units == "unknown":
        issues.append(PrecheckIssue(
            code="unknown_units",
            severity="required",
            message="图纸单位不明；请确认原图单位和比例后，以毫米填写建模参数。",
        ))
    elif units != "mm":
        issues.append(PrecheckIssue(
            code="non_mm_units",
            severity="review",
            message=f"图纸声明单位为 {units}，并非毫米；请核对并换算为毫米后再填写建模参数。",
        ))
    issues.append(PrecheckIssue(
        code="views_and_features_unverified",
        severity="review",
        message="尚不能自动确认视图数量、对应关系、关键尺寸完整性或特征是否受支持；请人工核对三视图、剖视图、孔深及厚度。",
    ))
    return DrawingPrecheck(
        drawing_id=drawing_id,
        source_sha256=sha256_file(path),
        units=units,
        status="needs_information" if any(issue.severity == "required" for issue in issues) else "needs_review",
        issues=issues,
    )
