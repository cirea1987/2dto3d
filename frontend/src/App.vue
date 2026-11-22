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

type PartType = 'flange' | 'stepped_shaft' | 'plate'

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
  value: number | null
  unit: string
  source_type: string
  status: 'needs_review' | 'confirmed' | 'ignored'
}

interface DrawingIR {
  drawing_id: string
  source_sha256: string
  units: string
  part_type_candidate: PartType | null
  model_request: ModelRequest | null
  dimensions: DimensionReview[]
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
const selectedPart = ref<PartType>('flange')
const buildParameters = ref('')
const modelResult = ref<ModelBuildResult | null>(null)
const modelError = ref('')
const isBuilding = ref(false)
const recognition = ref<RecognitionResponse | null>(null)
const recognitionError = ref('')
const isRecognizing = ref(false)
const isConfirming = ref(false)
const reviewAcknowledged = ref(false)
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
}

function updateParameterTemplate() {
  buildParameters.value = JSON.stringify(parameterTemplates[selectedPart.value], null, 2)
  modelResult.value = null
  modelError.value = ''
  reviewAcknowledged.value = false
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
    } else if (result.value.format !== 'dxf') {
      buildParameters.value = JSON.stringify({
        part_type: selectedPart.value,
        parameters: {},
      }, null, 2)
    } else {
      updateParameterTemplate()
    }
  } catch (error) {
    recognitionError.value = error instanceof Error ? error.message : '识别失败。'
  } finally {
    isRecognizing.value = false
  }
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
        return item.msg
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
        <p class="subtitle">上传 DXF 或图片，审核图纸并生成三维模型。</p>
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
        <div class="review-meta">
          <span>单位：<strong>{{ recognition.ir.units }}</strong></span>
          <span>IR 状态：<strong>{{ recognition.ir.status === 'confirmed' ? '已确认' : '待审核' }}</strong></span>
          <span>AI：<strong>{{ recognition.ai_enabled ? '已配置' : result.format === 'dxf' ? '未配置（仅规则提取）' : '图片未自动识别' }}</strong></span>
          <span v-if="recognition.ir.part_type_candidate">
            零件候选：<strong>{{ recognition.ir.part_type_candidate }}</strong>
          </span>
        </div>
        <div v-if="recognition.ir.dimensions.length" class="dimension-table-wrap">
          <table class="dimension-table">
            <thead>
              <tr>
                <th>实体句柄</th>
                <th>标注文本</th>
                <th>解析值</th>
                <th>单位</th>
                <th>来源 / 状态</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="dimension in recognition.ir.dimensions" :key="dimension.entity_handle">
                <td>{{ dimension.entity_handle }}</td>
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
        <label v-if="recognition.ir.status === 'needs_review'" class="review-acknowledgement">
          <input v-model="reviewAcknowledged" type="checkbox" />
          <span>我已核对原图上的全部尺寸（包括无法解析或未知单位的情况）及下方完整建模参数，并确认这组参数可用于生成审核用模型。</span>
        </label>
      </div>
    </section>

    <section class="model-builder">
      <div class="builder-heading">
        <div>
          <p class="eyebrow">PARAMETRIC CAD</p>
          <h2>参数化建模</h2>
          <p>使用明确的 mm 尺寸生成并校验 STEP；切换零件时显示的模板只是示例，必须核对。</p>
          <p v-if="result && result.format !== 'dxf'">图片不会自动解析；当前法兰模型不支持凸台、倒角或其他未列出的细节。</p>
        </div>
        <label class="part-selector">
          <span>零件类型</span>
          <select
            v-model="selectedPart"
            :disabled="recognition?.ir.status === 'confirmed'"
            @change="updateParameterTemplate"
          >
            <option value="flange">法兰</option>
            <option value="stepped_shaft">台阶轴</option>
            <option value="plate">板件</option>
          </select>
        </label>
      </div>
      <label class="json-editor">
        <span>建模参数 JSON</span>
        <textarea
          v-model="buildParameters"
          :disabled="recognition?.ir.status === 'confirmed'"
          spellcheck="false"
          rows="14"
        ></textarea>
      </label>
      <div class="builder-footer">
        <p v-if="modelError" class="error-message" role="alert">{{ modelError }}</p>
        <button
          v-if="recognition?.ir.status === 'needs_review'"
          :disabled="isConfirming || !reviewAcknowledged"
          @click="confirmDrawingReview"
        >
          {{ isConfirming ? '保存确认中…' : '确认图纸与建模参数' }}
        </button>
        <button
          v-else
          :disabled="isBuilding || Boolean(result && !recognition)"
          @click="buildModel"
        >
          {{ isBuilding ? '建模与校验中…' : recognition ? '按已确认图纸生成 STEP' : '生成 STEP' }}
        </button>
      </div>
      <div v-if="modelResult" class="model-success">
        <div>
          <strong>模型版本 v{{ modelResult.version }} 已生成并通过校验</strong>
          <p>包围盒 {{ boundingBoxText }} mm · 体积 {{ modelResult.volume_mm3.toFixed(2) }} mm³</p>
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
