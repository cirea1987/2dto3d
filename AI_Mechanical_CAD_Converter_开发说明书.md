# AI Mechanical CAD Converter
## DWG/DXF 机械工程图自动转换为参数化 3D CAD：开发说明书

> 目标：开发一个 Web 应用，用户上传 DWG/DXF 机械零件图，系统解析 CAD 几何与尺寸，辅助识别零件特征，生成参数化三维实体，校验后导出 STEP。
>
> **加工安全边界：** AI 识别结果不能直接视为加工依据。关键尺寸缺失、冲突、单位不明或无法从图纸唯一推导时，必须要求人工确认。只有来源明确、校验通过且用户确认的模型，才可进入加工审核流程。

# 1. 项目目标

核心流程：

1. 上传 DWG/DXF。
2. DWG 通过独立转换器转为 DXF。
3. 解析 CAD 实体、图层、文字、尺寸、块和单位。
4. 识别视图区域及主视图、俯视图、侧视图关系。
5. 提取尺寸和机械特征，形成结构化中间表示（IR）。
6. 对不确定或缺失信息生成待确认问题。
7. 根据已确认 IR 调用参数化 CAD 建模器。
8. 生成 STEP 主模型，可选生成 STL 预览。
9. 执行实体有效性、尺寸、孔位、包围盒及投影检查。
10. 网页并排显示原图与 3D 模型，允许修改参数、重新生成和下载。

## 1.1 MVP 支持范围

第一版优先支持单个零件、一张图纸一个零件，DXF 优先。

首批零件：
- 轴类：圆柱段、台阶轴、同轴孔、端面孔、简单键槽。
- 法兰：圆盘/圆柱基体、中心孔、均布螺栓孔、简单沉孔。
- 板件/支架：封闭二维轮廓拉伸、简单通孔和切槽。
- 简单块体：长方体基体、孔、槽、台阶。

首批操作：拉伸、旋转、切除、孔、简单阵列；倒角和圆角仅在边选择与尺寸明确时支持。

第一版暂不承诺自动处理复杂自由曲面、复杂铸件、复杂螺纹牙型、齿轮齿形、弹簧、复杂钣金、多零件装配图自动拆件、扫描件直接达到加工级精度，以及仅凭单视图恢复任意三维形状。

# 2. 推荐技术栈

| 层次 | 技术 | 职责 |
|---|---|---|
| 前端 | Vue 3、TypeScript、Vite | 页面、上传、任务状态、参数编辑 |
| UI | Element Plus 或 Naive UI | 表单、表格、对话框 |
| 2D 预览 | SVG / Canvas | DXF 几何预览、图层开关、尺寸标注 |
| 3D 预览 | Three.js | 网格模型预览、旋转缩放 |
| API | Python、FastAPI、Pydantic | REST API、参数校验 |
| DXF 解析 | ezdxf | 实体、图层、块、文字、尺寸解析 |
| DWG 转换 | ODA File Converter（可选） | DWG 与 DXF 转换，需确认授权 |
| 图像辅助 | OpenCV | 栅格图线条/文字辅助识别 |
| CAD 建模 | CadQuery + OpenCascade | 参数化 B-Rep 建模、STEP 导出 |
| CAD 自动化 | FreeCAD Python API（可选） | 需要 FreeCAD 文档/工作台能力时使用 |
| 任务队列 | Redis + Celery | 长任务异步执行 |
| 数据库 | PostgreSQL | 图纸、任务、IR、模型版本、校验结果 |
| 文件存储 | 本地目录（MVP）/ MinIO | 原图和生成文件 |
| 部署 | Docker Compose | API、Worker、Redis、PostgreSQL |

技术约束：
- DXF 作为第一版核心输入，DWG 通过适配器接入。
- 锁定 CadQuery/OpenCascade 兼容版本。
- CAD Worker 与 Web API 分离，避免 CAD 内核异常影响 API。
- 不执行 AI 生成的任意 Python 代码。AI 只能输出经 Pydantic 校验的 IR 和建模操作。

# 3. 系统架构

```text
Vue 3 Web
  ├─ 文件上传 / 2D预览 / AI识别结果 / 尺寸确认 / 3D预览
  │
FastAPI
  ├─ 用户、文件、任务、权限、结果 API
  │
Redis + Celery
  ├─ DWG转换 Worker（ODA 适配器）
  ├─ DXF解析 Worker（ezdxf）
  ├─ AI识别 Worker（LLM/VLM）
  ├─ CAD Worker（CadQuery/OCCT）
  └─ 校验 Worker（尺寸、实体、投影）
  │
PostgreSQL + 文件存储
  ├─ 源图纸
  ├─ 解析结果和 Drawing IR
  ├─ 用户确认记录
  ├─ STEP/STL 模型版本
  └─ 校验报告和审计日志
```

## 3.1 后端目录

```text
backend/
  app/
    main.py
    core/
      config.py
      logging.py
      security.py
    api/routes/
      drawings.py
      jobs.py
      recognition.py
      models.py
      exports.py
    schemas/
      drawing.py
      recognition.py
      feature_ir.py
      validation.py
    services/
      drawing_service.py
      job_service.py
      recognition_service.py
      model_service.py
    adapters/
      dwg/oda_converter.py
      dxf/ezdxf_parser.py
      ai/llm_client.py
    geometry/
      units.py
      tolerance.py
      view_detection.py
      dimension_parser.py
      feature_recognition.py
      projection.py
    cad/
      builder.py
      operations/
        extrude.py
        revolve.py
        hole.py
        pocket.py
        pattern.py
        chamfer.py
        fillet.py
      exporters.py
    validators/
      shape_validator.py
      dimension_validator.py
      projection_validator.py
    workers/
      celery_app.py
      tasks.py
  tests/
  migrations/
```

## 3.2 前端目录

```text
frontend/src/
  api/
  components/
    FileUploader.vue
    DrawingViewer2D.vue
    LayerPanel.vue
    RecognitionPanel.vue
    DimensionReviewTable.vue
    FeatureTree.vue
    ModelViewer3D.vue
    ValidationReport.vue
  pages/
    DashboardPage.vue
    DrawingDetailPage.vue
    JobDetailPage.vue
  stores/
  types/
```

# 4. Drawing IR：统一中间表示

所有解析和 AI 识别结果必须汇总到统一结构。CAD Builder 只读取 IR，不直接读取大模型自然语言输出。

每个关键尺寸必须记录：
- `value`：数值。
- `unit`：单位。
- `source_type`：`cad_dimension`、`measured_geometry`、`inferred`、`ai_estimate`、`user_confirmed`。
- `source_entity_ids`：关联 DXF 实体句柄。
- `tolerance`：图纸公差（如有）。
- `confidence`：辅助判断值，不替代工程验证。
- `status`：`confirmed`、`needs_review`、`unknown`。

## 4.1 IR 示例

```json
{
  "schema_version": "1.0",
  "units": "mm",
  "views": [
    {
      "view_id": "view_front",
      "view_type": "front",
      "bbox": [0, 0, 120, 50],
      "entity_handles": ["A1", "A2", "A3"]
    }
  ],
  "part": {
    "part_type": "flange",
    "features": [
      {
        "feature_id": "base",
        "type": "extruded_profile",
        "parameters": {
          "outer_diameter": {
            "value": 100,
            "unit": "mm",
            "source_type": "cad_dimension",
            "source_entity_ids": ["D12"],
            "status": "confirmed"
          },
          "thickness": {
            "value": 12,
            "unit": "mm",
            "source_type": "cad_dimension",
            "source_entity_ids": ["D13"],
            "status": "confirmed"
          }
        }
      }
    ]
  },
  "missing_dimensions": [],
  "warnings": []
}
```

以上数值仅为示例，实际参数必须来自图纸解析、可靠推导或用户确认。

建议特征枚举：
`cylinder`、`extruded_profile`、`revolved_profile`、`through_hole`、`blind_hole`、`counterbore`、`countersink`、`slot`、`keyway`、`pocket`、`boss`、`rib`、`chamfer`、`fillet`、`circular_pattern`、`linear_pattern`、`thread_annotation`。

不支持的特征必须标记为 `unsupported` 或 `needs_review`，不得静默忽略。

# 5. DWG/DXF 解析要求

## 5.1 文件导入
- 校验扩展名、文件大小和文件头。
- 文件名安全化，避免路径穿越。
- 原始文件只读保存，转换文件另存。
- 记录 SHA-256，支持重复文件检测。
- 转换器设置超时和资源限制。
- 转换失败保留日志并向用户显示可理解的错误。

## 5.2 DXF 实体
第一版至少支持：
- LINE
- CIRCLE
- ARC
- ELLIPSE
- LWPOLYLINE
- POLYLINE
- SPLINE（先提取，不保证自动建模）
- TEXT
- MTEXT
- DIMENSION
- INSERT / BLOCK
- POINT
- HATCH（可记录，暂不作为主要建模依据）

保留 entity handle、实体类型、layer、color、linetype、坐标、块引用和原始属性。

## 5.3 单位与坐标
- 读取 `$INSUNITS`、布局和块单位信息。
- 区分模型空间与纸空间，优先解析模型空间几何。
- 处理 INSERT 平移、旋转、缩放矩阵。
- 处理 OCS/WCS 坐标转换。
- 单位不明确时不得默认假定为 mm。
- 对比例异常的图纸要求用户确认单位和缩放比例。
- 尺寸标注显示值与几何测量值不一致时生成警告。

## 5.4 轮廓重建
- 在配置容差内连接线段端点。
- 区分闭合轮廓与开放轮廓。
- 处理重复线、零长度线、重叠线。
- 保留圆弧方向、bulge 和曲线信息。
- 轮廓自交或存在多种解释时，不自动进入加工模型生成流程。
- 容差必须与单位关联，不能用过大容差强行修复图纸。

# 6. AI 识别设计

## 6.1 AI 输入
不要只给模型一张截图。应提供：
1. DXF 实体摘要。
2. 文字与尺寸列表。
3. 图层统计。
4. 各视图栅格化图片。
5. 视图候选区域及几何边界。
6. 已知单位和图纸元数据。

## 6.2 AI 输出
AI 只输出符合 JSON Schema 的：
- 零件类型候选。
- 视图类型候选。
- 特征候选。
- 尺寸与实体关联候选。
- 缺失尺寸列表。
- 歧义和风险说明。
- 需要用户确认的问题。

输出必须经过 Pydantic 严格校验。拒绝额外代码、shell 命令或任意执行指令。

## 6.3 识别顺序
1. 先用 CAD 实体和尺寸标注做确定性提取。
2. 用规则算法识别圆、同心圆、平行线、闭合轮廓和重复孔。
3. 用多模态模型辅助判断视图关系与机械特征。
4. 合并不同来源，并保留冲突信息。
5. 冲突尺寸进入人工审核，不让模型自行挑选一个值。

## 6.4 人工确认界面
展示零件类型、关键尺寸、尺寸来源、原图关联位置、识别置信度、未确定特征和缺失尺寸。用户可以确认、修改或标记不适用。所有修改需留痕。

# 7. CAD 参数化建模

## 7.1 原则
- 使用 CadQuery/OpenCascade 生成真实 B-Rep 实体。
- 内部统一使用 mm，输入必须先正确换算。
- 所有建模操作使用白名单。
- 所有尺寸显式参数化。
- 每个特征记录父子关系和参数。
- 保存 IR、建模日志和模型版本。
- 优先使用稳定基准面和轴线，不依赖脆弱的面序号选择。
- 布尔运算失败时返回可诊断错误，不擅自篡改尺寸。

## 7.2 建模器接口示例

```python
class PartBuilder:
    def build(self, part_ir):
        """Return a CAD shape and build report."""
        raise NotImplementedError

    def validate_parameters(self, part_ir):
        """Validate units, required parameters and constraints."""
        raise NotImplementedError

    def export_step(self, shape, output_path):
        """Export B-Rep shape to STEP."""
        raise NotImplementedError
```

## 7.3 法兰建模示例

以下仅用于验证 CadQuery 建模链路。生产代码必须使用经过审核的 IR 参数。

```python
import cadquery as cq
import math

def build_flange(
    outer_diameter: float,
    thickness: float,
    center_hole: float,
    bolt_diameter: float,
    bolt_circle_diameter: float,
    hole_count: int,
):
    if outer_diameter <= 0 or thickness <= 0:
        raise ValueError("外径和厚度必须大于 0")
    if center_hole < 0 or center_hole >= outer_diameter:
        raise ValueError("中心孔尺寸无效")
    if hole_count < 0:
        raise ValueError("孔数量无效")

    part = cq.Workplane("XY").circle(outer_diameter / 2).extrude(thickness)

    if center_hole > 0:
        part = part.faces(">Z").workplane().hole(center_hole)

    if hole_count > 0:
        if bolt_diameter <= 0 or bolt_circle_diameter <= 0:
            raise ValueError("螺栓孔参数无效")
        points = []
        for i in range(hole_count):
            angle = 2 * math.pi * i / hole_count
            radius = bolt_circle_diameter / 2
            points.append((radius * math.cos(angle), radius * math.sin(angle)))
        part = part.faces(">Z").workplane().pushPoints(points).hole(bolt_diameter)

    return part

shape = build_flange(100, 12, 30, 10, 70, 4)
shape.val().exportStep("flange.step")
```

生产环境还要验证孔是否落在实体范围内、孔之间是否相交、中心孔与螺栓孔是否干涉、模型是否为有效实体。

## 7.4 轴类零件
优先通过轴向剖面旋转生成：
- 解析轴线和轮廓。
- 识别台阶直径、段长和端部结构。
- 闭合轮廓并验证。
- 绕轴线旋转 360°。
- 再处理横向孔、键槽等附加特征。

## 7.5 支架/板件
优先通过封闭轮廓拉伸：
- 识别主轮廓。
- 识别内轮廓和孔。
- 确认板厚。
- 拉伸生成实体。
- 按明确尺寸执行切孔和切槽。

# 8. 校验与质量门禁

模型通过校验前不能标记为审核通过。

## 8.1 几何校验
- B-Rep shape 是否有效。
- 是否为封闭实体。
- 是否存在意外多个 solid。
- 是否存在零体积或异常薄片。
- 是否有自交、无效拓扑。
- 布尔运算是否成功。

## 8.2 尺寸校验
- 外接包围盒尺寸。
- 总长、总宽、总高。
- 孔径、孔深。
- 孔中心坐标。
- 孔距和分布圆直径。
- 轴段直径和长度。
- 关键尺寸公差。

## 8.3 投影校验
将 3D 模型按识别出的视图方向投影，与原始 2D 几何比较轮廓、孔中心和关键边界。必须先完成坐标系配准；不能把线宽、标注线和中心线当作零件轮廓，也不能只比较截图像素。

## 8.4 状态机

```text
uploaded
 -> parsing
 -> parsed
 -> recognizing
 -> needs_review
 -> confirmed
 -> building
 -> validating
 -> passed / failed
 -> exported
```

关键尺寸缺失、推断或冲突时必须保持 `needs_review`。只有 `passed` 且用户完成必要确认后，才允许标记为“审核通过”。

# 9. 数据库设计

建议包含：

## drawings
- id UUID PRIMARY KEY
- filename
- original_path
- normalized_path
- file_format
- sha256
- unit
- status
- created_at

## jobs
- id UUID PRIMARY KEY
- drawing_id
- job_type
- status
- progress
- error_code
- error_message
- started_at
- finished_at

## recognition_results
- id UUID PRIMARY KEY
- drawing_id
- schema_version
- result_json JSONB
- model_name
- created_at

## features
- id UUID PRIMARY KEY
- drawing_id
- feature_key
- feature_type
- parameters_json JSONB
- source_entities JSONB
- review_status

## model_versions
- id UUID PRIMARY KEY
- drawing_id
- version
- ir_json JSONB
- step_path
- stl_path
- validation_status
- validation_report JSONB
- created_at

## audit_logs
- id UUID PRIMARY KEY
- drawing_id
- action
- actor
- details JSONB
- created_at

所有模型版本必须可追溯到源图纸、识别结果、用户修改记录和建模器版本。

# 10. API 设计

| 方法 | 路径 | 用途 |
|---|---|---|
| POST | `/api/drawings` | 上传 DWG/DXF |
| GET | `/api/drawings` | 图纸列表 |
| GET | `/api/drawings/{id}` | 图纸详情 |
| GET | `/api/drawings/{id}/preview` | 获取 2D 预览 |
| POST | `/api/drawings/{id}/parse` | 启动解析 |
| POST | `/api/drawings/{id}/recognize` | 启动 AI 识别 |
| GET | `/api/jobs/{id}` | 查询任务进度 |
| GET | `/api/drawings/{id}/ir` | 获取识别 IR |
| PUT | `/api/drawings/{id}/ir` | 修改/确认 IR |
| POST | `/api/drawings/{id}/build` | 生成 3D |
| GET | `/api/models/{id}` | 模型详情 |
| GET | `/api/models/{id}/validation` | 校验报告 |
| GET | `/api/models/{id}/step` | 下载 STEP |
| GET | `/api/models/{id}/stl` | 下载 STL |

API 应提供统一错误格式、请求 ID、任务 ID 和分页。长任务通过轮询或 WebSocket 推送状态。

# 11. 前端页面

## 首页/项目列表
- 新建转换任务。
- 最近图纸。
- 任务状态。
- 搜索和筛选。

## 图纸详情页
- 左侧：2D 图纸预览、图层开关、缩放和平移。
- 右侧：识别结果、尺寸列表、待确认问题。
- 底部：解析日志和任务进度。

## 尺寸确认页
- 显示尺寸名称、值、单位和来源。
- 点击尺寸可在 2D 图纸中高亮关联实体。
- 用户可以修改数值。
- 修改后记录操作者及修改前后值。
- 推断尺寸显示警告。

## 3D 预览页
- Three.js 显示 STL/GLB 等网格预览。
- 支持旋转、缩放、平移和标准视图。
- 显示包围盒、关键尺寸和校验结果。
- 下载 STEP。
- 修改参数生成新版本，不覆盖旧版本。

Three.js 负责网格预览，不作为精确 CAD 建模内核。STEP 必须由 CAD 内核生成。

# 12. 测试与验收

建立带人工确认标准答案的测试图纸集。每张图纸应包含原始 DWG/DXF、单位、标准尺寸清单、关键特征清单、预期实体数量、预期包围盒和参考模型（如有）。

MVP 验收标准：
1. DXF 能上传、解析和预览。
2. 解析结果保留实体句柄和图层信息。
3. 单位不明确时阻止自动建模并要求确认。
4. 法兰、台阶轴、简单板件参数化建模测试通过。
5. STEP 能被 FreeCAD 打开。
6. STEP 几何有效，关键尺寸与输入参数一致。
7. AI 不确定时要求人工确认，不静默猜测。
8. 输入、IR、用户修改和模型版本可追溯。
9. CAD Worker 崩溃不导致 API 退出。
10. 非法文件、超大文件和异常几何不会导致服务无限运行。

建立基准测试后再统计解析成功率、单位识别准确率、尺寸提取准确率、特征识别准确率、自动建模成功率、关键尺寸校验通过率、人工介入率和处理时间。没有测试集前不要承诺识别准确率。

# 13. 安全与部署

- 所有上传文件按不可信文件处理。
- 限制文件大小、实体数量、转换时间和 Worker 内存。
- ODA、CAD 内核和外部转换器放在隔离容器或受限进程中。
- 不执行用户文件中嵌入的脚本、宏或任意命令。
- AI 输出必须通过 Schema 校验。
- 文件路径使用服务端 UUID，不信任上传文件名。
- 下载接口进行权限校验。
- 日志不记录敏感文件内容。
- 保留源文件，不覆盖原始图纸。
- 定期备份数据库和模型文件。
- 生产部署前核实 FreeCAD、CadQuery、OCCT、ODA 等组件的许可证和再分发条件。

# 14. 开发里程碑

## M0：工程骨架
- 建立前后端项目。
- Docker Compose 启动 PostgreSQL、Redis、API、Worker。
- 健康检查和基础日志。

## M1：DXF 解析与预览
- 上传 DXF。
- ezdxf 解析实体。
- 生成标准化 JSON。
- 生成 SVG 预览。
- 展示图层和实体统计。

## M2：规则 CAD 建模
- 法兰建模器。
- 台阶轴建模器。
- 简单板件建模器。
- STEP/STL 导出。
- 参数测试。

## M3：AI 识别与人工审核
- 生成视图图片和几何摘要。
- 接入可配置的大模型接口。
- 输出结构化 IR。
- 展示尺寸来源和待确认项。
- 用户确认后才允许建模。

## M4：验证和版本管理
- 几何有效性检查。
- 关键尺寸检查。
- 3D 预览。
- 模型版本管理。
- 校验报告和审计记录。

## M5：DWG 和批量处理
- 接入 DWG 转换器。
- 增加任务队列和并发控制。
- 批量上传、失败重试和任务统计。

# 15. 给 AI 编程 Agent 的总开发指令

你是一名资深 CAD 软件工程师、机械设计自动化工程师和全栈开发工程师。请按照本说明书开发 AI Mechanical CAD Converter，实现 DWG/DXF 机械工程图到参数化 3D CAD 的自动化流程。

必须遵守：

1. 先阅读并拆解需求，输出实施计划和项目目录，再开始编码。
2. 采用模块化架构，前后端分离，CAD Worker 独立运行。
3. 优先完成 M0 和 M1，保证项目能启动、DXF 能上传解析并预览。
4. 然后完成 M2，用确定的参数 JSON 验证 CAD 建模和 STEP 导出链路。
5. 再接入 AI，AI 输出必须符合 Pydantic Schema。
6. 不允许 AI 生成任意 Python 代码并直接执行。
7. 不允许将 AI 推断尺寸冒充图纸标注尺寸。
8. 尺寸缺失、冲突、单位不明、视图关系不确定时，必须进入人工确认状态。
9. 所有 CAD 操作使用白名单和显式参数。
10. 每个阶段编写自动化测试，并实际运行测试。
11. 不要只生成空文件、伪代码或静态 UI；每个完成的功能必须可运行。
12. 每个阶段结束报告已完成内容、修改文件、启动命令、测试结果、已知问题和下一阶段计划。
13. 遇到依赖版本或 API 不确定时，先查官方文档，不要臆造函数。
14. 优先选择可维护、可测试、许可清晰的依赖。
15. 不要一次性实现所有复杂机械特征。先把简单法兰、台阶轴和板件做正确。

**第一轮任务：**
- 检查运行环境。
- 创建项目目录和基础配置。
- 建立 Docker Compose。
- 建立 FastAPI 服务和 Vue 3 前端。
- 实现 DXF 上传、解析、实体统计和 SVG 预览。
- 编写最小测试 DXF 和自动化测试。
- 提供 Windows 环境启动说明。
- 运行测试并修复问题。
- 完成第一轮后停止，提交阶段报告，不要未经验证就继续堆叠功能。

# 16. 官方项目与文档

- ezdxf 文档：https://ezdxf.readthedocs.io/
- ezdxf GitHub：https://github.com/mozman/ezdxf
- FreeCAD：https://www.freecad.org/
- FreeCAD GitHub：https://github.com/FreeCAD/FreeCAD
- CadQuery 文档：https://cadquery.readthedocs.io/
- CadQuery GitHub：https://github.com/CadQuery/cadquery
- OpenCascade：https://dev.opencascade.org/
- OpenCascade GitHub：https://github.com/Open-Cascade-SAS/OCCT
- OpenCV：https://opencv.org/
- Three.js：https://threejs.org/
- ODA File Converter：https://www.opendesign.com/guestfiles/oda_file_converter
