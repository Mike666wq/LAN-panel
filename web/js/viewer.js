import * as THREE from "../vendor/three/three.module.js";
import { OrbitControls } from "../vendor/three/controls/OrbitControls.js";
import { RoomEnvironment } from "../vendor/three/environments/RoomEnvironment.js";
import { el, clear } from "./dom.js";
import {
  resolveModelKey,
  getVisualSpec,
  loadModelManifest,
  loadNormalizedGlb,
  buildProxyModel,
  getModelPngPath,
  hasModelGlb,
} from "./models.js";
import { deviceStateInfo } from "./format.js";

const VIEW_PRESETS = Object.freeze({
  threeQuarter: { label: "斜视 3/4", dir: [0.62, 0.44, 0.72] },
  front: { label: "正面", dir: [0.0, 0.14, 1.0] },
  back: { label: "背面", dir: [0.0, 0.14, -1.0] },
  side: { label: "侧面", dir: [1.0, 0.18, 0.05] },
  top: { label: "俯视", dir: [0.0, 0.98, 0.22] },
});

function canCreateWebGL() {
  const params = new URLSearchParams(window.location.search);
  if (params.get("nowebgl") === "1" || params.get("renderer") === "svg") return false;
  try {
    const c = document.createElement("canvas");
    return Boolean(c.getContext("webgl2") || c.getContext("webgl"));
  } catch {
    return false;
  }
}

export class ProductViewerController {
  constructor(modalEl, { onOpenServices, onClose } = {}) {
    this.modalEl = modalEl;
    this.onOpenServices = onOpenServices;
    this.onClose = onClose;

    this.backdropEl = document.getElementById("viewer-backdrop");
    this.titleEl = document.getElementById("viewer-title");
    this.metaEl = document.getElementById("viewer-meta");
    this.stageEl = document.getElementById("viewer-stage");
    this.presetGroupEl = document.getElementById("viewer-presets");
    this.bgToggleBtn = document.getElementById("viewer-bg-btn");
    this.closeBtn = document.getElementById("viewer-close-btn");
    this.servicesBtn = document.getElementById("viewer-services-btn");
    this.statusEl = document.getElementById("viewer-status");

    this.device = null;
    this.modelKey = null;
    this.activePreset = "threeQuarter";
    this.bgMode = "light"; // light | dark
    this.isOpen = false;
    this.triggerEl = null;

    // Single lazily-created WebGL renderer reused across ALL devices (zero context leak!)
    this.renderer = null;
    this.scene = null;
    this.camera = null;
    this.controls = null;
    this.pmrem = null;
    this.envTex = null;
    this.modelSlot = null;
    this.currentModelObj = null;
    this.modelBox = new THREE.Box3();
    this.rafId = 0;
    this.needsRender = false;
    this.webglReady = false;
    this.loadSeq = 0;
    this._ro = null;

    this._bindEvents();
  }

  _bindEvents() {
    this.closeBtn?.addEventListener("click", () => this.close());
    this.backdropEl?.addEventListener("click", () => this.close());
    this.bgToggleBtn?.addEventListener("click", () => {
      this.bgMode = this.bgMode === "light" ? "dark" : "light";
      this._applyBackdrop();
    });
    this.servicesBtn?.addEventListener("click", () => {
      const dev = this.device;
      this.close({ restoreFocus: false });
      if (dev && this.onOpenServices) this.onOpenServices(dev.id);
    });
    if (this.presetGroupEl) {
      for (const btn of this.presetGroupEl.querySelectorAll("[data-viewer-preset]")) {
        btn.addEventListener("click", () => {
          const p = btn.dataset.viewerPreset;
          this.setPreset(p);
        });
      }
    }
  }

  _ensureThree() {
    if (this.webglReady) return true;
    if (!canCreateWebGL()) return false;
    try {
      this.scene = new THREE.Scene();
      this.camera = new THREE.PerspectiveCamera(34, 16 / 10, 0.05, 40);
      this.renderer = new THREE.WebGLRenderer({
        antialias: true,
        alpha: false,
        powerPreference: "high-performance",
      });
      this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
      this.renderer.outputColorSpace = THREE.SRGBColorSpace;
      this.renderer.toneMapping = THREE.NeutralToneMapping;
      this.renderer.toneMappingExposure = 0.94;
      this.renderer.shadowMap.enabled = true;
      this.renderer.shadowMap.type = THREE.PCFSoftShadowMap;
      this.renderer.domElement.className = "viewer-canvas";
      this.renderer.domElement.setAttribute("role", "img");
      this.renderer.domElement.setAttribute("aria-label", "3D 设备近看旋转检查");

      this.pmrem = new THREE.PMREMGenerator(this.renderer);
      this.envTex = this.pmrem.fromScene(new RoomEnvironment(), 0.04).texture;
      this.scene.environment = this.envTex;

      // Balanced studio lights keep both bright white shells and dark plastics legible without clipping
      this.hemi = new THREE.HemisphereLight(0xfffdf9, 0x8b99ab, 0.58);
      this.key = new THREE.DirectionalLight(0xfffaf2, 1.55);
      this.key.position.set(4.5, 6.2, 5.2);
      this.key.castShadow = true;
      this.key.shadow.mapSize.set(1024, 1024);
      this.key.shadow.camera.near = 0.5;
      this.key.shadow.camera.far = 20;
      const sc = 2.2;
      this.key.shadow.camera.left = -sc;
      this.key.shadow.camera.right = sc;
      this.key.shadow.camera.top = sc;
      this.key.shadow.camera.bottom = -sc;
      this.key.shadow.bias = -0.0004;
      this.key.shadow.normalBias = 0.015;
      this.key.shadow.radius = 2.4;

      this.fill = new THREE.DirectionalLight(0xeef5ff, 0.62);
      this.fill.position.set(-4.8, 3.0, 4.2);

      this.rim = new THREE.DirectionalLight(0xcfe0f7, 0.80);
      this.rim.position.set(-3.2, 3.8, -5.0);

      this.scene.add(this.hemi, this.key, this.fill, this.rim);

      // Subtle grounded turntable disc + contact shadow receiver
      this.shadowFloor = new THREE.Mesh(
        new THREE.CircleGeometry(2.6, 48),
        new THREE.ShadowMaterial({ opacity: 0.22 }),
      );
      this.shadowFloor.rotation.x = -Math.PI / 2;
      this.shadowFloor.position.y = 0;
      this.shadowFloor.receiveShadow = true;
      this.scene.add(this.shadowFloor);

      this.plinthRing = new THREE.Mesh(
        new THREE.RingGeometry(0.92, 0.945, 64),
        new THREE.MeshBasicMaterial({ color: 0x94a3b8, transparent: true, opacity: 0.26, side: THREE.DoubleSide }),
      );
      this.plinthRing.rotation.x = -Math.PI / 2;
      this.plinthRing.position.y = 0.002;
      this.scene.add(this.plinthRing);

      this.modelSlot = new THREE.Group();
      this.scene.add(this.modelSlot);

      this.controls = new OrbitControls(this.camera, this.renderer.domElement);
      this.controls.enableDamping = true;
      this.controls.dampingFactor = 0.09;
      this.controls.enablePan = false;
      this.controls.minDistance = 0.65;
      this.controls.maxDistance = 6.0;
      this.controls.maxPolarAngle = Math.PI * 0.53;
      this.controls.addEventListener("start", () => {
        if (this.presetGroupEl) {
          for (const btn of this.presetGroupEl.querySelectorAll("[data-viewer-preset]")) {
            btn.classList.remove("is-active");
            btn.setAttribute("aria-pressed", "false");
          }
        }
      });
      this.controls.addEventListener("change", () => { this.needsRender = true; });

      this._ro = new ResizeObserver(() => this._resize());
      this._ro.observe(this.stageEl);

      this.webglReady = true;
      return true;
    } catch {
      this.webglReady = false;
      return false;
    }
  }

  _applyBackdrop() {
    const dark = this.bgMode === "dark";
    this.modalEl.classList.toggle("is-viewer-dark", dark);
    if (this.bgToggleBtn) this.bgToggleBtn.textContent = dark ? "浅底" : "深底";
    if (this.scene) {
      this.scene.background = new THREE.Color(dark ? 0x121924 : 0xe9edf2);
      this.scene.environmentIntensity = dark ? 0.92 : 0.68;
      this.shadowFloor.material.opacity = dark ? 0.42 : 0.20;
      this.plinthRing.material.opacity = dark ? 0.22 : 0.30;
      this.needsRender = true;
    }
  }

  _resize() {
    if (!this.webglReady || !this.renderer || !this.camera || !this.stageEl) return;
    const w = this.stageEl.clientWidth;
    const h = this.stageEl.clientHeight;
    if (!w || !h) return;
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
    this.renderer.setSize(w, h, false);
    this.needsRender = true;
  }

  _startLoop() {
    if (this.rafId) return;
    const tick = () => {
      if (!this.isOpen) {
        this.rafId = 0;
        return;
      }
      this.rafId = window.requestAnimationFrame(tick);
      if (this.controls && this.controls.update()) {
        this.needsRender = true;
      }
      if (this.needsRender && this.renderer && this.scene && this.camera) {
        this.renderer.render(this.scene, this.camera);
        this._syncOrbitAttrs();
        this.needsRender = false;
      }
    };
    this.rafId = window.requestAnimationFrame(tick);
  }

  _syncOrbitAttrs() {
    if (!this.renderer || !this.controls) return;
    const elNode = this.renderer.domElement;
    elNode.dataset.orbitAzimuth = (THREE.MathUtils.radToDeg(this.controls.getAzimuthalAngle())).toFixed(1);
    elNode.dataset.orbitPolar = (THREE.MathUtils.radToDeg(this.controls.getPolarAngle())).toFixed(1);
    elNode.dataset.orbitDistance = this.controls.getDistance().toFixed(2);
  }

  _clearModelSlot() {
    if (!this.modelSlot) return;
    while (this.modelSlot.children.length > 0) {
      const obj = this.modelSlot.children[0];
      this.modelSlot.remove(obj);
    }
    this.currentModelObj = null;
  }

  setPreset(presetKey) {
    const key = VIEW_PRESETS[presetKey] ? presetKey : "threeQuarter";
    this.activePreset = key;
    if (this.presetGroupEl) {
      for (const btn of this.presetGroupEl.querySelectorAll("[data-viewer-preset]")) {
        const active = btn.dataset.viewerPreset === key;
        btn.classList.toggle("is-active", active);
        btn.setAttribute("aria-pressed", active ? "true" : "false");
      }
    }
    if (!this.webglReady || !this.camera || !this.controls || this.modelBox.isEmpty()) return;

    const modelSpec = getVisualSpec(this.modelKey);
    const dirArr = key === "threeQuarter" && Array.isArray(modelSpec?.inspectDir)
      ? modelSpec.inspectDir
      : VIEW_PRESETS[key].dir;
    const center = new THREE.Vector3();
    const size = new THREE.Vector3();
    this.modelBox.getCenter(center);
    this.modelBox.getSize(size);
    const radius = Math.max(size.length() * 0.5, 0.35);
    const aspect = this.camera.aspect || 1;
    const vFov = THREE.MathUtils.degToRad(this.camera.fov);
    const hFov = 2 * Math.atan(Math.tan(vFov / 2) * aspect);
    const distV = radius / Math.sin(vFov / 2);
    const distH = radius / Math.sin(hFov / 2);
    const dist = Math.max(distV, distH) * 1.15;

    const dir = new THREE.Vector3(dirArr[0], dirArr[1], dirArr[2]).normalize();
    const prevDamp = this.controls.enableDamping;
    this.controls.enableDamping = false;
    this.controls.update(); // flush any residual drag/zoom inertia
    this.controls.target.copy(center);
    this.camera.position.copy(center).addScaledVector(dir, dist);
    this.controls.update();
    this.controls.enableDamping = prevDamp;
    this._syncOrbitAttrs();
    this.needsRender = true;
  }

  async open(device, { theme = "light", triggerEl = null } = {}) {
    if (!device) return;
    this.device = device;
    this.modelKey = resolveModelKey(device);
    this.bgMode = theme === "dark" ? "dark" : "light";
    this.triggerEl = triggerEl instanceof HTMLElement ? triggerEl : (document.activeElement instanceof HTMLElement ? document.activeElement : null);
    this.isOpen = true;
    const seq = ++this.loadSeq;

    const st = deviceStateInfo(device.state);
    this.titleEl.textContent = `${device.name} · 外观近看`;
    this.metaEl.textContent = `${device.model || device.kind || "未知型号"} · 模型键 ${this.modelKey} · ${st.label}`;
    this.servicesBtn.textContent = `查看全部服务 (${(device.services || []).length})`;

    this.backdropEl.hidden = false;
    this.modalEl.hidden = false;
    this._applyBackdrop();
    this.closeBtn?.focus({ preventScroll: true });

    await loadModelManifest();
    if (seq !== this.loadSeq || !this.isOpen) return;

    const spec = getVisualSpec(this.modelKey);
    const defaultPreset = spec.inspectPreset || "threeQuarter";

    clear(this.stageEl);
    if (this._ensureThree()) {
      this._applyBackdrop(); // ensure scene.background & envIntensity apply on very first open!
      if (this.presetGroupEl) this.presetGroupEl.hidden = false;
      if (this.bgToggleBtn) this.bgToggleBtn.hidden = false;
      this.stageEl.append(this.renderer.domElement);
      this._resize();
      this._clearModelSlot();
      this.statusEl.textContent = hasModelGlb(this.modelKey) ? "正在加载原创 3D 模型…" : "暂无 GLB · 显示示意体";

      let obj = null;
      if (hasModelGlb(this.modelKey)) {
        obj = await loadNormalizedGlb(this.modelKey);
      }
      if (seq !== this.loadSeq || !this.isOpen) return;

      if (!obj) {
        obj = buildProxyModel(this.modelKey, { dark: this.bgMode === "dark" });
        this.statusEl.textContent = "示意代理体 · 360° 拖拽环绕 / 滚轮或双指缩放";
      } else {
        this.statusEl.textContent = "原创 Blender 模型 · 360° 拖拽环绕 / 滚轮或双指缩放";
      }

      // Normalize to generous inspection size (~1.2m max dim) seated on y=0 turntable center
      const rawBox = new THREE.Box3().setFromObject(obj);
      const rawSize = new THREE.Vector3();
      const rawCenter = new THREE.Vector3();
      rawBox.getSize(rawSize);
      rawBox.getCenter(rawCenter);
      const maxDim = Math.max(rawSize.x, rawSize.y, rawSize.z, 0.001);
      const scale = 1.25 / maxDim;
      obj.scale.multiplyScalar(scale);
      obj.position.set(-rawCenter.x * scale, -rawBox.min.y * scale, -rawCenter.z * scale);

      this.modelSlot.add(obj);
      this.currentModelObj = obj;
      this.modelBox.setFromObject(this.modelSlot);

      // Show plinth ring sized neatly around footprint
      const footRadius = Math.max(0.55, Math.hypot(rawSize.x * scale, rawSize.z * scale) * 0.56);
      this.plinthRing.scale.setScalar(footRadius);

      this.setPreset(defaultPreset);
      this.needsRender = true;
      this._startLoop();
    } else {
      // No-WebGL fallback: show device's own local Blender PNG render cleanly
      if (this.presetGroupEl) this.presetGroupEl.hidden = true;
      if (this.bgToggleBtn) this.bgToggleBtn.hidden = true;
      const png = getModelPngPath(device);
      this.statusEl.textContent = "无 WebGL 环境 · 静态同源渲染图（不支持 360° 旋转）";
      if (png) {
        this.stageEl.append(
          el("div", { class: "viewer-png-fallback" }, [
            el("img", { src: png, alt: `${device.name} 3D 模型渲染图` }),
          ]),
        );
      } else {
        this.stageEl.append(
          el("div", { class: "viewer-png-fallback" }, [
            el("div", { class: "meta-row", text: "暂无可展示的模型图片" }),
          ]),
        );
      }
    }
  }

  close({ restoreFocus = true } = {}) {
    if (!this.isOpen) return;
    this.isOpen = false;
    this.loadSeq += 1;
    if (this.rafId) {
      window.cancelAnimationFrame(this.rafId);
      this.rafId = 0;
    }
    this.backdropEl.hidden = true;
    this.modalEl.hidden = true;
    this._clearModelSlot();
    if (restoreFocus && this.triggerEl && document.body.contains(this.triggerEl)) {
      this.triggerEl.focus({ preventScroll: true });
    }
    this.triggerEl = null;
    if (this.onClose) this.onClose();
  }
}
