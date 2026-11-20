<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import * as THREE from 'three'
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js'
import { STLLoader } from 'three/examples/jsm/loaders/STLLoader.js'

const props = defineProps<{ url: string }>()
const host = ref<HTMLDivElement | null>(null)
const loadError = ref('')

let renderer: THREE.WebGLRenderer | null = null
let scene: THREE.Scene | null = null
let camera: THREE.PerspectiveCamera | null = null
let controls: OrbitControls | null = null
let model: THREE.Mesh<THREE.BufferGeometry, THREE.MeshStandardMaterial> | null = null
let resizeObserver: ResizeObserver | null = null
let animationFrame = 0

function resize() {
  if (!host.value || !renderer || !camera) return
  const width = Math.max(host.value.clientWidth, 1)
  const height = Math.max(host.value.clientHeight, 1)
  renderer.setSize(width, height)
  camera.aspect = width / height
  camera.updateProjectionMatrix()
}

function loadModel(url: string) {
  if (!scene || !camera || !controls) return
  loadError.value = ''
  if (model) {
    scene.remove(model)
    model.geometry.dispose()
    model.material.dispose()
    model = null
  }

  new STLLoader().load(
    url,
    (geometry) => {
      if (!scene || !camera || !controls) {
        geometry.dispose()
        return
      }
      geometry.computeVertexNormals()
      geometry.center()
      geometry.computeBoundingBox()
      const bounds = geometry.boundingBox
      if (!bounds) {
        geometry.dispose()
        loadError.value = 'STL 预览不包含有效的几何范围。'
        return
      }
      const size = bounds.getSize(new THREE.Vector3())
      const maxDimension = Math.max(size.x, size.y, size.z, 1)
      const material = new THREE.MeshStandardMaterial({
        color: 0x729b82,
        metalness: 0.16,
        roughness: 0.48,
      })
      model = new THREE.Mesh(geometry, material)
      scene.add(model)

      camera.position.set(maxDimension * 1.5, maxDimension * 1.6, maxDimension * 1.8)
      camera.near = maxDimension / 1000
      camera.far = maxDimension * 20
      camera.updateProjectionMatrix()
      controls.target.set(0, 0, 0)
      controls.update()
    },
    undefined,
    () => {
      loadError.value = 'STL 预览加载失败，请检查模型文件或重新生成。'
    },
  )
}

onMounted(() => {
  if (!host.value) return

  scene = new THREE.Scene()
  scene.background = new THREE.Color(0xf8faf8)
  camera = new THREE.PerspectiveCamera(42, 1, 0.1, 100000)
  renderer = new THREE.WebGLRenderer({ antialias: true, alpha: false })
  renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2))
  renderer.outputColorSpace = THREE.SRGBColorSpace
  host.value.appendChild(renderer.domElement)

  scene.add(new THREE.HemisphereLight(0xffffff, 0x718078, 2.2))
  const keyLight = new THREE.DirectionalLight(0xffffff, 2.4)
  keyLight.position.set(1, 2, 3)
  scene.add(keyLight)

  controls = new OrbitControls(camera, renderer.domElement)
  controls.enableDamping = true
  resizeObserver = new ResizeObserver(resize)
  resizeObserver.observe(host.value)
  resize()
  loadModel(props.url)

  const animate = () => {
    animationFrame = window.requestAnimationFrame(animate)
    controls?.update()
    renderer?.render(scene!, camera!)
  }
  animate()
})

watch(() => props.url, loadModel)

onBeforeUnmount(() => {
  window.cancelAnimationFrame(animationFrame)
  resizeObserver?.disconnect()
  controls?.dispose()
  if (model) {
    model.geometry.dispose()
    model.material.dispose()
  }
  renderer?.dispose()
  renderer?.domElement.remove()
  controls = null
  scene = null
  camera = null
  renderer = null
})
</script>

<template>
  <div class="model-viewer-frame">
    <div ref="host" class="model-viewer-canvas"></div>
    <p v-if="loadError" class="model-viewer-error" role="alert">{{ loadError }}</p>
    <span v-else class="model-viewer-hint">拖动旋转 · 滚轮缩放</span>
  </div>
</template>
