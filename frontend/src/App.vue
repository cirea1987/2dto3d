<script setup lang="ts">
import { computed, defineAsyncComponent, ref } from 'vue'

interface DrawingResult {
  drawing_id: string
  filename: string
  format: 'dxf' | 'png' | 'jpeg'
  entity_count: number
  entity_types: Record<string, number>
  layers: string[]
  preview_url: string
}

interface ModelBuildResult {
  model_id: string
  part_type: string
  version: number
  source_drawing_id: string | null
  source_sha256: string | null
  bounding_box_mm: [number, number, number]
  volume_mm3: number
  validation_status: 'passed'
  created_at: string
  detail_url: string
  validation_url: string
  step_url: string
  stl_url: string
}

type PartType = 'flange' | 'stepped_shaft' | 'plate' | 'features'

const ModelViewer3D = defineAsyncComponent(
  () => import('./components/ModelViewer3D.vue'),
)

interface ModelRequest {
  part_type: PartType
  parameters: Record<string, unknown>
}

interface DimensionReview {
  entity_handle: string
  text: string
  rendered_text: string | null
  dimension_type: number | null
  value: number | null
  unit: string
  source_type: string
  status: 'needs_review' | 'confirmed' | 'ignored'
}

interface ProfileCandidate {
  entity_handle: string
  layer: string
  kind: 'circle' | 'polygon'
  center_mm: [number, number] | null
  diameter_mm: number | null
  outline_mm: [number, number][] | null
}

interface DrawingIR {
  drawing_id: string
  source_sha256: string
  units: string
  part_type_candidate: PartType | null
  model_request: ModelRequest | null
  dimensions: DimensionReview[]
  profiles: ProfileCandidate[]
  concentric_circles: {
    outer_handle: string
    inner_handle: string
    center_mm: [number, number]
    outer_diameter_mm: number
    inner_diameter_mm: number
  }[]
  missing_dimensions: string[]
  warnings: string[]
  status: 'needs_review' | 'confirmed'
}

interface RecognitionResponse {
  ir: DrawingIR
  ai_enabled: boolean
}

interface PrecheckResult {
  units: string
  status: 'needs_information' | 'needs_review'
  issues: {
    code: string
    severity: 'required' | 'review'
    message: string
    entity_handles: string[]
    entity_count: number | null
  }[]
}

const apiBase = import.meta.env.VITE_API_BASE_URL ?? 'http://localhost:8000'
const selectedFile = ref<File | null>(null)
const result = ref<DrawingResult | null>(null)
const errorMessage = ref('')
const isUploading = ref(false)
const selectedPart = ref<PartType | ''>('flange')
const buildParameters = ref('')
const modelResult = ref<ModelBuildResult | null>(null)
const modelError = ref('')
const isBuilding = ref(false)
const recognition = ref<RecognitionResponse | null>(null)
const recognitionError = ref('')
const isRecognizing = ref(false)
const isConfirming = ref(false)
const reviewAcknowledged = ref(false)
const selectedProfile = ref('')
const profileThickness = ref<number | null>(null)
const featureKind = ref<'cylinder' | 'box'>('cylinder')
const featureOperation = ref<'add' | 'cut'>('add')
const featureAxis = ref<'x' | 'y' | 'z'>('z')
const featureOrigin = ref<[number, number, number]>([0, 0, 0])
const featureDiameter = ref<number | null>(null)
const featureLength = ref<number | null>(null)
const featureSize = ref<[number | null, number | null, number | null]>([null, null, null])
const featureError = ref('')
const precheck = ref<PrecheckResult | null>(null)
const precheckError = ref('')
const isPrechecking = ref(false)
const previewUrl = computed(() =>
  result.value ? `${apiBase}${result.value.preview_url}` : '',
)
const stepUrl = computed(() =>
  modelResult.value ? `${apiBase}${modelResult.value.step_url}` : '',
)
const stlUrl = computed(() =>
  modelResult.value ? `${apiBase}${modelResult.value.stl_url}` : '',
)
const validationUrl = computed(() =>
  modelResult.value ? `${apiBase}${modelResult.value.validation_url}` : '',
)
const boundingBoxText = computed(() =>
  modelResult.value
    ? modelResult.value.bounding_box_mm.map((value) => value.toFixed(2)).join(' × ')
    : '',
)

const parameterTemplates: Record<PartType, Record<string, unknown>> = {
  flange: {
    part_type: 'flange',
    parameters: {
      outer_diameter_mm: 80,
      thickness_mm: 10,
      center_hole_diameter_mm: 20,
      bolt_hole_diameter_mm: 8,
      bolt_circle_diameter_mm: 56,
      hole_count: 4,
    },
  },
  stepped_shaft: {
    part_type: 'stepped_shaft',
    parameters: {
      segments: [
        { diameter_mm: 30, length_mm: 10 },
        { diameter_mm: 20, length_mm: 20 },
        { diameter_mm: 12, length_mm: 10 },
      ],
    },
  },
  plate: {
    part_type: 'plate',
    parameters: {
      outline_mm: [[0, 0], [80, 0], [80, 50], [0, 50]],
      thickness_mm: 5,
      holes: [
        { x_mm: 20, y_mm: 25, diameter_mm: 8 },
        { x_mm: 60, y_mm: 25, diameter_mm: 8 },
      ],
    },
  },
  features: {
    part_type: 'features',
    parameters: { features: [
      { kind: 'cylinder', operation: 'add', origin_mm: [0, 0, 0], axis: 'x', diameter_mm: 20, length_mm: 30 },
      { kind: 'box', operation: 'add', origin_mm: [5, -5, 0], size_mm: [10, 10, 20] },
      { kind: 'cylinder', operation: 'cut', origin_mm: [0, 0, 0], axis: 'x', diameter_mm: 8, length_mm: 30 },
    ] },
  },
}

const drawingParameters: Record<PartType, Record<string, unknown>> = {
  flange: { outer_diameter_mm: null, thickness_mm: null },
  stepped_shaft: { segments: [{ diameter_mm: null, length_mm: null }] },
  plate: { outline_mm: [], thickness_mm: null },
  features: { features: [] },
}

const parameterIssue = computed(() => {
  if (!selectedPart.value) return '请选择可表达原图形状的零件类型；如果没有合适的类型，请勿确认。'
  let payload: unknown
  try {
    payload = JSON.parse(buildParameters.value)
  } catch {
    return '参数 JSON 格式无效，请检查括号、逗号和双引号。'
  }
  if (typeof payload !== 'object' || payload === null || !('part_type' in payload) || payload.part_type !== selectedPart.value) {
    return '参数 JSON 的 part_type 必须与所选零件类型一致。'
  }
  if (!('parameters' in payload) || typeof payload.parameters !== 'object' || payload.parameters === null || Array.isArray(payload.parameters)) {
    return '请填写 parameters 对象。'
  }
  const params = payload.parameters
  if (selectedPart.value === 'flange') {
    if (!('outer_diameter_mm' in params) || params.outer_diameter_mm == null) return '请填写外径 outer_diameter_mm（毫米）。'
    if (!('thickness_mm' in params) || params.thickness_mm == null) return '请填写厚度 thickness_mm（毫米）。'
  } else if (selectedPart.value === 'stepped_shaft') {
    if (!('segments' in params) || !Array.isArray(params.segments) || params.segments.length === 0) return '请填写至少一个轴段 segments。'
    if (params.segments.some((segment: unknown) =>
      typeof segment !== 'object' || segment === null
      || !('diameter_mm' in segment) || segment.diameter_mm == null
      || !('length_mm' in segment) || segment.length_mm == null
    )) return '请填写每个轴段的直径 diameter_mm 和长度 length_mm（毫米）。'
  } else if (selectedPart.value === 'plate') {
    if (!('outline_mm' in params) || !Array.isArray(params.outline_mm) || params.outline_mm.length < 3) return '请填写至少三个轮廓点 outline_mm。'
    if (!('thickness_mm' in params) || params.thickness_mm == null) return '请填写厚度 thickness_mm（毫米）。'
  } else {
    if (!('features' in params) || !Array.isArray(params.features) || params.features.length === 0) return '请至少添加一个实体特征。'
  }
  return ''
})

function updateParameterTemplate() {
  const parameters = selectedPart.value
    ? result.value
      ? { part_type: selectedPart.value, parameters: drawingParameters[selectedPart.value] }
      : parameterTemplates[selectedPart.value]
    : { part_type: '', parameters: {} }
  buildParameters.value = JSON.stringify(parameters, null, 2)
  modelResult.value = null
  modelError.value = ''
  reviewAcknowledged.value = false
  featureError.value = ''
}

updateParameterTemplate()

function selectFile(event: Event) {
  const input = event.target as HTMLInputElement
  selectedFile.value = input.files?.[0] ?? null
  result.value = null
  errorMessage.value = ''
  recognition.value = null
  recognitionError.value = ''
  modelResult.value = null
  precheck.value = null
  precheckError.value = ''
  isPrechecking.value = false
  reviewAcknowledged.value = false
  selectedProfile.value = ''
  profileThickness.value = null
}

async function loadPrecheck(drawingId: string) {
  isPrechecking.value = true
  precheck.value = null
  precheckError.value = ''
  try {
    const response = await fetch(`${apiBase}/api/drawings/${drawingId}/precheck`)
    const body = await response.json()
    if (!response.ok) {
      throw new Error(apiError(body.detail, `预检失败 (${response.status})`))
    }
    if (result.value?.drawing_id === drawingId) precheck.value = body as PrecheckResult
  } catch (error) {
    if (result.value?.drawing_id === drawingId) {
      precheckError.value = error instanceof Error ? error.message : '预检失败。'
    }
  } finally {
    if (result.value?.drawing_id === drawingId) isPrechecking.value = false
  }
}

async function uploadDrawing() {
  if (!selectedFile.value || isUploading.value) return

  isUploading.value = true
  errorMessage.value = ''
  result.value = null
  precheck.value = null
  precheckError.value = ''

  try {
    const formData = new FormData()
    formData.append('file', selectedFile.value)
    const response = await fetch(`${apiBase}/api/drawings`, {
      method: 'POST',
      body: formData,
    })
    const body = await response.json()
    if (!response.ok) {
      throw new Error(body.detail ?? `Upload failed (${response.status})`)
    }
    result.value = body as DrawingResult
    recognition.value = null
    recognitionError.value = ''
    selectedPart.value = ''
    updateParameterTemplate()
    await loadPrecheck(body.drawing_id)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : 'Upload failed.'
  } finally {
    isUploading.value = false
  }
}

async function recognizeDrawing() {
  if (!result.value || isRecognizing.value) return

  isRecognizing.value = true
  recognitionError.value = ''
  recognition.value = null
  modelResult.value = null
  reviewAcknowledged.value = false
  selectedProfile.value = ''
  profileThickness.value = null

  try {
    const response = await fetch(
      `${apiBase}/api/drawings/${result.value.drawing_id}/recognize`,
      { method: 'POST' },
    )
    const body = await response.json()
    if (!response.ok) {
      throw new Error(body.detail ?? `Recognition failed (${response.status})`)
    }

    recognition.value = body as RecognitionResponse
    const candidate = recognition.value.ir.model_request
    if (candidate) {
      selectedPart.value = candidate.part_type
      buildParameters.value = JSON.stringify(candidate, null, 2)
    } else {
      selectedPart.value = ''
      updateParameterTemplate()
    }
  } catch (error) {
    recognitionError.value = error instanceof Error ? error.message : '识别失败。'
  } finally {
    isRecognizing.value = false
  }
}

function useProfileCandidate() {
  const profile = recognition.value?.ir.profiles.find(
    (candidate) => candidate.entity_handle === selectedProfile.value,
  )
  const thickness = profileThickness.value
  if (!profile || typeof thickness !== 'number' || !Number.isFinite(thickness) || thickness <= 0 || thickness > 10000) return
  if (profile.kind === 'circle' && profile.diameter_mm !== null) {
    selectedPart.value = 'flange'
    buildParameters.value = JSON.stringify({
      part_type: 'flange',
      parameters: { outer_diameter_mm: profile.diameter_mm, thickness_mm: thickness },
    }, null, 2)
  } else if (profile.kind === 'polygon' && profile.outline_mm) {
    selectedPart.value = 'plate'
    buildParameters.value = JSON.stringify({
      part_type: 'plate',
      parameters: { outline_mm: profile.outline_mm, thickness_mm: thickness },
    }, null, 2)
  } else {
    modelError.value = '轮廓数据不完整，请重新识别图纸。'
    return
  }
  modelResult.value = null
  modelError.value = ''
  reviewAcknowledged.value = false
}

function useProfileDiameter() {
  const profile = recognition.value?.ir.profiles.find(
    (candidate) => candidate.entity_handle === selectedProfile.value,
  )
  if (!profile || profile.kind !== 'circle' || profile.diameter_mm === null) {
    featureError.value = '请选择圆轮廓后再采用测量直径。'
    return
  }
  featureKind.value = 'cylinder'
  featureDiameter.value = profile.diameter_mm
  featureError.value = ''
}

function appendFeature() {
  featureError.value = ''
  let payload: ModelRequest
  try {
    const parsed: unknown = JSON.parse(buildParameters.value)
    if (typeof parsed !== 'object' || parsed === null || !('part_type' in parsed)
      || parsed.part_type !== 'features' || !('parameters' in parsed)
      || typeof parsed.parameters !== 'object' || parsed.parameters === null
      || !('features' in parsed.parameters) || !Array.isArray(parsed.parameters.features)) {
      throw new Error('参数 JSON 不是有效的组合特征列表，请先修正。')
    }
    payload = { part_type: 'features', parameters: { ...parsed.parameters } }
  } catch (error) {
    featureError.value = error instanceof Error ? error.message : '参数 JSON 无效。'
    return
  }
  const features = payload.parameters.features
  if (!Array.isArray(features) || features.length >= 20) {
    featureError.value = '最多支持 20 个特征。'
    return
  }
  const validPositive = (value: unknown): value is number =>
    typeof value === 'number' && Number.isFinite(value) && value > 0 && value <= 10000
  if (!featureOrigin.value.every((v) => typeof v === 'number' && Number.isFinite(v) && Math.abs(v) <= 10000)) {
    featureError.value = '起点坐标必须是 -10000 到 10000 之间的数字。'
    return
  }
  if (features.length === 0 && featureOperation.value !== 'add') {
    featureError.value = '第一个特征必须是增加材料。'
    return
  }
  const common = { kind: featureKind.value, operation: featureOperation.value, origin_mm: [...featureOrigin.value] }
  if (featureKind.value === 'cylinder') {
    if (!validPositive(featureDiameter.value) || !validPositive(featureLength.value)) {
      featureError.value = '请填写大于零且不超过 10000 mm 的直径和长度。'
      return
    }
    features.push({ ...common, axis: featureAxis.value, diameter_mm: featureDiameter.value, length_mm: featureLength.value })
  } else {
    if (!featureSize.value.every(validPositive)) {
      featureError.value = '请填写大于零且不超过 10000 mm 的三个尺寸。'
      return
    }
    features.push({ ...common, size_mm: [...featureSize.value] })
  }
  buildParameters.value = JSON.stringify(payload, null, 2)
  reviewAcknowledged.value = false
  modelResult.value = null
}

function readModelParameters(): unknown {
  const payload: unknown = JSON.parse(buildParameters.value)
  if (
    typeof payload !== 'object'
    || payload === null
    || !('part_type' in payload)
    || payload.part_type !== selectedPart.value
  ) {
    throw new Error('参数 JSON 的 part_type 必须与所选零件类型一致。')
  }
  return payload
}

function apiError(detail: unknown, fallback: string): string {
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) {
    return detail.map((item) => {
      if (typeof item === 'object' && item !== null && 'msg' in item && typeof item.msg === 'string') {
        const location = 'loc' in item && Array.isArray(item.loc)
          ? item.loc.filter((part: unknown): part is string | number => typeof part === 'string' || typeof part === 'number').join('.')
          : ''
        return location ? `${location}: ${item.msg}` : item.msg
      }
      return fallback
    }).join('; ')
  }
  return fallback
}

async function confirmDrawingReview() {
  if (
    !result.value
    || !recognition.value
    || !reviewAcknowledged.value
    || Boolean(parameterIssue.value)
    || isConfirming.value
  ) return

  isConfirming.value = true
  modelError.value = ''
  modelResult.value = null
  try {
    const response = await fetch(
      `${apiBase}/api/drawings/${result.value.drawing_id}/confirm`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          model_request: readModelParameters(),
          reviewed_dimension_ids: recognition.value.ir.dimensions.map(
            (dimension) => dimension.entity_handle,
          ),
          user_confirmed: reviewAcknowledged.value,
        }),
      },
    )
    const body = await response.json()
    if (!response.ok) {
      throw new Error(apiError(body.detail, `Confirmation failed (${response.status})`))
    }
    recognition.value.ir = body as DrawingIR
  } catch (error) {
    modelError.value = error instanceof Error ? error.message : '确认失败。'
  } finally {
    isConfirming.value = false
  }
}

async function buildModel() {
  if (isBuilding.value) return

  isBuilding.value = true
  modelResult.value = null
  modelError.value = ''

  try {
    let response: Response
    if (result.value && !recognition.value) {
      throw new Error('请先准备图纸审核并确认建模参数。')
    }
    if (recognition.value) {
      if (recognition.value.ir.status !== 'confirmed' || !result.value) {
        throw new Error('请先确认图纸识别结果和建模参数。')
      }
      response = await fetch(
        `${apiBase}/api/drawings/${result.value.drawing_id}/build`,
        { method: 'POST' },
      )
    } else {
      response = await fetch(`${apiBase}/api/models`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(readModelParameters()),
      })
    }
    const body = await response.json()
    if (!response.ok) {
      throw new Error(body.detail ?? `Build failed (${response.status})`)
    }
    modelResult.value = body as ModelBuildResult
  } catch (error) {
    modelError.value = error instanceof Error ? error.message : 'CAD 建模失败。'
  } finally {
    isBuilding.value = false
  }
}
</script>

<template>
  <main class="app-shell">
    <header class="page-header">
      <div>
        <p class="eyebrow">DRAWING · REVIEW · MODEL</p>
        <h1>机械图纸转换工作台</h1>
        <p class="subtitle">上传图纸并人工填写参数；暂不支持自动将三视图还原为三维模型。</p>
      </div>
      <span class="status-badge">MVP · DXF / 图片</span>
    </header>

    <section class="upload-card">
      <div class="upload-copy">
        <h2>导入图纸</h2>
        <p>支持不超过 10 MB 的 DXF、PNG 和 JPEG；图片尺寸需人工填写。</p>
      </div>
      <div class="upload-controls">
        <input type="file" accept=".dxf,.png,.jpg,.jpeg" @change="selectFile" />
        <button :disabled="!selectedFile || isUploading" @click="uploadDrawing">
          {{ isUploading ? '解析中…' : '上传并解析' }}
        </button>
      </div>
      <p v-if="selectedFile" class="selected-file">{{ selectedFile.name }}</p>
      <p v-if="errorMessage" class="error-message" role="alert">{{ errorMessage }}</p>
    </section>

    <section v-if="result" class="recognition-card">
      <p class="eyebrow">DRAWING PRECHECK</p>
      <h2>图纸预检</h2>
      <p v-if="isPrechecking" class="empty-note">正在检查图纸…</p>
      <div v-else-if="precheckError">
        <p class="error-message" role="alert">{{ precheckError }}</p>
        <button @click="loadPrecheck(result.drawing_id)">重试预检</button>
      </div>
      <div v-else-if="precheck">
        <p class="precheck-summary">
          {{ precheck.status === 'needs_information' ? '需要补充信息' : '需要人工核对' }}
          · 声明单位：{{ precheck.units }}
        </p>
        <ul class="review-list">
          <li v-for="issue in precheck.issues" :key="issue.code">
            <strong>{{ issue.severity === 'required' ? '需补充' : '需核对' }}：</strong>{{ issue.message }}
            <span v-if="issue.entity_handles.length">
              （实体 {{ issue.entity_handles.join(', ') }}<template v-if="issue.entity_count && issue.entity_count > issue.entity_handles.length"> 等共 {{ issue.entity_count }} 个</template>）
            </span>
          </li>
        </ul>
        <p class="precheck-note">预检不判断能否完整重建或用于加工；继续建模前仍需人工核对。</p>
      </div>
    </section>

    <section v-if="result" class="recognition-card">
      <div class="review-heading">
        <div>
          <p class="eyebrow">DRAWING IR</p>
          <h2>识别与人工审核</h2>
          <p>尺寸候选必须经人工核对；未知单位、缺失尺寸和模型参数不能自动视为已确认。</p>
        </div>
        <button :disabled="isRecognizing" @click="recognizeDrawing">
          {{ isRecognizing ? '准备中…' : result.format === 'dxf' ? '提取尺寸并识别' : '准备图片人工审核' }}
        </button>
      </div>
      <p v-if="recognitionError" class="error-message" role="alert">{{ recognitionError }}</p>
      <div v-if="recognition" class="review-content">
        <p v-if="!recognition.ir.model_request" class="precheck-summary" role="status">
          未生成完整零件的建模参数。可使用下方单轮廓候选生成局部，或根据原图填写支持的参数；尺寸提取不等于三维识别。
        </p>
        <div class="review-meta">
          <span>单位：<strong>{{ recognition.ir.units }}</strong></span>
          <span>IR 状态：<strong>{{ recognition.ir.status === 'confirmed' ? '已确认' : '待审核' }}</strong></span>
          <span>AI：<strong>{{ recognition.ai_enabled ? '已配置' : result.format === 'dxf' ? '未配置（仅规则提取）' : '图片未自动识别' }}</strong></span>
          <span v-if="recognition.ir.part_type_candidate && recognition.ir.status === 'needs_review'">
            零件候选：<strong>{{ recognition.ir.part_type_candidate }}</strong>
          </span>
          <span v-if="recognition.ir.status === 'confirmed'">
            已确认类型：<strong>{{ recognition.ir.part_type_candidate }}</strong>
          </span>
        </div>
        <div v-if="recognition.ir.dimensions.length" class="dimension-table-wrap">
          <table class="dimension-table">
            <thead>
              <tr>
                <th>实体句柄</th>
                <th>显示标注（图块内容，需核对）</th>
                <th>标注覆盖文本</th>
                <th>几何测量值（非确认标注值）</th>
                <th>单位</th>
                <th>来源 / 状态</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="dimension in recognition.ir.dimensions" :key="dimension.entity_handle">
                <td>{{ dimension.entity_handle }}</td>
                <td>{{ dimension.rendered_text || '无显示文本' }}</td>
                <td>{{ dimension.text || '—' }}</td>
                <td>{{ dimension.value ?? '无法解析' }}</td>
                <td>{{ dimension.unit }}</td>
                <td>{{ dimension.source_type }} / {{ dimension.status }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <p v-else class="empty-note">未自动提取尺寸；请根据原图人工补齐参数。</p>
        <ul v-if="recognition.ir.missing_dimensions.length" class="review-list">
          <li v-for="item in recognition.ir.missing_dimensions" :key="item">待补充：{{ item }}</li>
        </ul>
        <ul v-if="recognition.ir.warnings.length" class="review-list warning-list">
          <li v-for="warning in recognition.ir.warnings" :key="warning">{{ warning }}</li>
        </ul>
        <div v-if="recognition.ir.concentric_circles?.length">
          <h3>同心圆特征候选（待确认）</h3>
          <p class="precheck-note">仅根据二维圆心相同提出候选，可能是圆筒和孔，也可能属于其他视图或线型；尚未推断轴向、深度或实体关系，不能直接作为完整模型。</p>
          <ul class="review-list">
            <li v-for="pair in recognition.ir.concentric_circles" :key="`${pair.outer_handle}-${pair.inner_handle}`">
              外圆 {{ pair.outer_handle }}（直径 {{ pair.outer_diameter_mm.toFixed(3) }} mm）；
              内圆 {{ pair.inner_handle }}（直径 {{ pair.inner_diameter_mm.toFixed(3) }} mm）；
              圆心 {{ pair.center_mm.map(value => value.toFixed(3)).join(', ') }}
            </li>
          </ul>
        </div>
        <div v-if="recognition.ir.profiles?.length && recognition.ir.status === 'needs_review'">
          <h3>从单个轮廓生成拉伸候选</h3>
          <p class="precheck-note">仅提取毫米单位图纸中的圆或直线闭合多段线。选择的轮廓按实心截面沿 Z 轴拉伸，厚度需人工填写；不会识别孔、其他视图或特征关系，不能代表整张图的完整模型。</p>
          <label>
            轮廓
            <select v-model="selectedProfile" :disabled="isConfirming">
              <option value="">请选择轮廓</option>
              <option v-for="profile in recognition.ir.profiles" :key="profile.entity_handle" :value="profile.entity_handle">
                {{ profile.entity_handle }} · {{ profile.layer }} · {{ profile.kind === 'circle' ? `圆，直径 ${profile.diameter_mm} mm` : `闭合多段线，${profile.outline_mm?.length} 个点` }} · 图纸位置 {{ profile.center_mm?.join(', ') }}
              </option>
            </select>
          </label>
          <label>
            拉伸厚度（mm）
            <input v-model.number="profileThickness" type="number" min="0.001" max="10000" :disabled="isConfirming" />
          </label>
          <button :disabled="!selectedProfile || !profileThickness || profileThickness <= 0 || profileThickness > 10000 || isConfirming" @click="useProfileCandidate">填入轮廓参数</button>
          <button v-if="selectedPart === 'features'" :disabled="!selectedProfile || isConfirming" @click="useProfileDiameter">将圆的测量直径用于组合特征</button>
        </div>
        <p v-else-if="result.format === 'dxf' && recognition.ir.status === 'needs_review'" class="empty-note">
          未找到可用的毫米单位圆或直线闭合多段线；线段拼接、圆弧和多视图关系尚未自动识别。
        </p>
      </div>
    </section>

    <section class="model-builder">
      <div class="builder-heading">
        <div>
          <p class="eyebrow">PARAMETRIC CAD</p>
          <h2>参数化建模</h2>
          <p v-if="result">可组合圆柱和长方体，或使用现有简单零件参数；尺寸、位置及特征关系仍需人工确认。</p>
          <p v-else>独立参数建模：下方为示例参数，不来自图纸。</p>
          <p v-if="result && result.format !== 'dxf'">图片不会自动解析；当前法兰模型不支持凸台、倒角或其他未列出的细节。</p>
        </div>
        <label class="part-selector">
          <span>零件类型</span>
          <select
            v-model="selectedPart"
            :disabled="recognition?.ir.status === 'confirmed' || isConfirming"
            @change="updateParameterTemplate"
          >
            <option v-if="result" value="">请选择（不支持则不要选择）</option>
            <option value="flange">简单法兰（圆盘及轴向通孔）</option>
            <option value="stepped_shaft">台阶轴（同轴圆柱段）</option>
            <option value="plate">板件（平面轮廓拉伸及通孔）</option>
            <option value="features">组合特征（圆柱和长方体的加减）</option>
          </select>
        </label>
      </div>
      <div v-if="selectedPart === 'features' && recognition?.ir.status !== 'confirmed'" class="review-content">
        <p class="precheck-note">手动设置每个特征的位置和尺寸。圆柱起点为端面圆心，沿所选正轴延伸；长方体起点为最小坐标角点。单位均为 mm。特征按添加顺序执行；先增加材料，切除必须与实体相交，最终必须为单个实体。不会自动识别视图或判断孔的位置。</p>
        <label>特征
          <select v-model="featureKind" :disabled="isConfirming">
            <option value="cylinder">圆柱</option>
            <option value="box">长方体</option>
          </select>
        </label>
        <label>操作
          <select v-model="featureOperation" :disabled="isConfirming">
            <option value="add">增加材料</option>
            <option value="cut">切除材料</option>
          </select>
        </label>
        <label v-for="(_, index) in featureOrigin" :key="index">
          起点 {{ ['X', 'Y', 'Z'][index] }}
          <input v-model.number="featureOrigin[index]" type="number" step="any" :disabled="isConfirming" />
        </label>
        <template v-if="featureKind === 'cylinder'">
          <label>轴向
            <select v-model="featureAxis" :disabled="isConfirming">
              <option value="x">X</option><option value="y">Y</option><option value="z">Z</option>
            </select>
          </label>
          <label>直径 <input v-model.number="featureDiameter" type="number" min="0" step="any" :disabled="isConfirming" /></label>
          <label>长度 <input v-model.number="featureLength" type="number" min="0" step="any" :disabled="isConfirming" /></label>
        </template>
        <template v-else>
          <label v-for="(_, index) in featureSize" :key="index">
            {{ ['X', 'Y', 'Z'][index] }} 尺寸
            <input v-model.number="featureSize[index]" type="number" min="0" step="any" :disabled="isConfirming" />
          </label>
        </template>
        <button :disabled="isConfirming" @click="appendFeature">添加特征</button>
        <p v-if="featureError" class="error-message" role="alert">{{ featureError }}</p>
      </div>
      <label class="json-editor">
        <span>建模参数 JSON</span>
        <textarea
          v-model="buildParameters"
          :disabled="recognition?.ir.status === 'confirmed' || isConfirming"
          @input="reviewAcknowledged = false"
          spellcheck="false"
          rows="14"
        ></textarea>
      </label>
      <template v-if="recognition?.ir.status === 'needs_review'">
        <p v-if="parameterIssue" class="precheck-summary" role="status">{{ parameterIssue }}</p>
        <p class="precheck-note">未填写的可选孔参数会视为没有对应孔；无法表达的特征不能自动补齐。服务端还会检查参数约束。</p>
        <label class="review-acknowledgement">
          <input v-model="reviewAcknowledged" type="checkbox" :disabled="Boolean(parameterIssue) || isConfirming" />
          <span>我已根据原图核对所选形状和全部建模参数，理解该模型可能只是零件的局部，缺失的孔和其他特征不会自动生成。这只确认人工输入，不代表模型已与图纸比对或可用于加工。</span>
        </label>
      </template>
      <div class="builder-footer">
        <p v-if="modelError" class="error-message" role="alert">{{ modelError }}</p>
        <button
          v-if="recognition?.ir.status === 'needs_review'"
          :disabled="isConfirming || !reviewAcknowledged || Boolean(parameterIssue)"
          @click="confirmDrawingReview"
        >
          {{ isConfirming ? '保存中…' : '确认人工填写的建模参数' }}
        </button>
        <button
          v-else
          :disabled="isBuilding || Boolean((result && !recognition) || (selectedFile && !result))"
          @click="buildModel"
        >
          {{ isBuilding ? '建模与校验中…' : recognition ? '按已确认参数生成模型' : '按示例参数生成模型' }}
        </button>
      </div>
      <div v-if="modelResult" class="model-success">
        <div>
          <strong>模型版本 v{{ modelResult.version }} 已生成，实体及导出检查通过</strong>
          <p>包围盒 {{ boundingBoxText }} mm · 体积 {{ modelResult.volume_mm3.toFixed(2) }} mm³</p>
          <p>未验证模型与原图是否一致，不代表可用于加工。</p>
        </div>
        <div class="model-links">
          <a :href="validationUrl" target="_blank" rel="noopener noreferrer">校验报告</a>
          <a :href="stlUrl" download>下载 STL</a>
          <a :href="stepUrl" download>下载 STEP</a>
        </div>
      </div>
      <ModelViewer3D v-if="modelResult" :key="modelResult.model_id" :url="stlUrl" />
    </section>

    <section v-if="result" class="results-grid">
      <div class="panel preview-panel">
        <div class="panel-heading">
          <div>
            <p class="eyebrow">2D PREVIEW</p>
            <h2>{{ result.filename }}</h2>
          </div>
          <span v-if="result.format === 'dxf'" class="count-pill">{{ result.entity_count }} 个实体</span>
        </div>
        <div class="drawing-canvas">
          <img :src="previewUrl" alt="图纸预览" />
        </div>
      </div>

      <div v-if="result.format === 'dxf'" class="panel details-panel">
        <p class="eyebrow">PARSE RESULT</p>
        <h2>解析摘要</h2>
        <div class="stat-row">
          <span>实体总数</span>
          <strong>{{ result.entity_count }}</strong>
        </div>
        <div class="stat-row">
          <span>图层数</span>
          <strong>{{ result.layers.length }}</strong>
        </div>
        <h3>实体类型</h3>
        <div v-if="Object.keys(result.entity_types).length" class="tag-list">
          <span v-for="(count, type) in result.entity_types" :key="type" class="data-tag">
            {{ type }} <strong>{{ count }}</strong>
          </span>
        </div>
        <p v-else class="empty-note">模型空间中没有可统计的实体。</p>
        <h3>图层</h3>
        <div v-if="result.layers.length" class="tag-list">
          <span v-for="layer in result.layers" :key="layer" class="data-tag">
            {{ layer }}
          </span>
        </div>
        <p v-else class="empty-note">未发现模型空间图层。</p>
      </div>
    </section>

    <section v-else class="empty-state">
      <div class="empty-icon">图纸</div>
      <h2>等待图纸</h2>
      <p>解析结果和矢量预览将在这里显示。</p>
    </section>
  </main>
</template>
