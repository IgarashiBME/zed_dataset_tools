"use strict";

const COLORS = ["#28df65", "#c77dff", "#ff8a3d", "#00c7d9", "#ffcf4a", "#ef5da8"];

const app = {
  groups: [], presets: [], offset: 0, total: 0, item: null, nextItem: null,
  image: null, canvasImages: {}, loadToken: 0, saving: false, dirty: false,
  classes: [], instances: [], selectedId: null, activeClassId: 0,
  draft: null, dragging: null, editingBundId: null, idCounter: 0,
  classVisibility: {}, hiddenInstanceIds: new Set(), showSelectedOnly: false,
  canvasModality: "left", lateralScale: "250",
  canvas: document.querySelector("#canvas"), ctx: null,

  async init() {
    this.ctx = this.canvas.getContext("2d");
    this.bindControls(); this.bindCanvas();
    await this.loadState(true);
  },

  query() {
    const query = new URLSearchParams({offset: String(this.offset), sort: document.querySelector("#sort").value, search: document.querySelector("#search").value});
    const scope = document.querySelector("#scope").value;
    const preset = this.presets.find(item => item.label === scope);
    (preset?.groups || []).forEach(group => query.append("groups", group));
    const status = document.querySelector("#status").value;
    if (status) query.append("statuses", status);
    return query;
  },

  async loadState(first = false) {
    this.showError("");
    try {
      const response = await fetch(`/api/state?${this.query()}`), data = await response.json();
      if (!response.ok) throw new Error(data.error || "状態を取得できません");
      if (first) {
        this.groups = data.groups; this.presets = data.presets; this.classes = data.classes;
        this.restoreClassVisibility();
        document.querySelector("#scope").innerHTML = this.presets.map(item => `<option value="${item.label}">${item.label}</option>`).join("");
        this.renderClassButtons(); this.renderVisibilityControls();
        return this.loadState(false);
      }
      if (!data.items.length && this.offset > 0 && data.filtered_total) { this.offset = data.filtered_total - 1; return this.loadState(); }
      this.total = data.filtered_total; this.item = data.items[0] || null; this.nextItem = data.items[1] || null;
      document.querySelector("#dataset-name").textContent = data.dataset_name;
      const done = data.counts.positive + data.counts.empty;
      document.querySelector("#summary").textContent = `対象 ${data.scope_total}枚 ｜ 完了 ${done} ｜ ラベルあり ${data.counts.positive} ｜ 全対象なし ${data.counts.empty} ｜ 未処理 ${data.counts.unannotated}`;
      document.querySelector("#readiness").innerHTML = data.readiness.map(value => `<span class="ready-chip ${value.ready ? "ready" : ""}">${value.label}: ${value.completed}/${value.total}${value.ready ? " ✓" : ""}</span>`).join("");
      await this.loadCurrent();
    } catch (error) { this.showError(String(error)); }
  },

  renderClassButtons() {
    document.querySelector("#class-buttons").innerHTML = this.classes.map((name, id) => `<button data-class-id="${id}" style="--class-color:${this.color(id)}">${this.classLabel(id)}</button>`).join("");
    document.querySelectorAll("[data-class-id]").forEach(button => button.addEventListener("click", () => this.setClass(Number(button.dataset.classId))));
    this.syncControls();
  },

  classLabel(id) {
    const known = {nakaaze: "中畦", person: "人", human: "人", obstacle: "障害物"};
    return known[this.classes[id]] || this.classes[id] || `class ${id}`;
  },
  color(id) { return COLORS[id % COLORS.length]; },

  restoreClassVisibility() {
    let stored = {};
    try { stored = JSON.parse(localStorage.getItem("zed-multiclass-class-visibility")) || {}; } catch (_) { /* ignore */ }
    this.classVisibility = Object.fromEntries(this.classes.map((_, id) => [id, stored[id] !== false]));
  },
  persistClassVisibility() { localStorage.setItem("zed-multiclass-class-visibility", JSON.stringify(this.classVisibility)); },
  renderVisibilityControls() {
    document.querySelector("#class-visibility").innerHTML = this.classes.map((_, id) => `<label style="flex-direction:row;align-items:center;margin:.3rem 0"><input type="checkbox" data-visible-class="${id}" ${this.classVisibility[id] !== false ? "checked" : ""}> ${this.classLabel(id)}</label>`).join("");
    document.querySelectorAll("[data-visible-class]").forEach(input => input.addEventListener("change", () => {
      this.classVisibility[Number(input.dataset.visibleClass)] = input.checked; this.persistClassVisibility(); this.draw();
    }));
    document.querySelector("#show-selected-only").classList.toggle("active", this.showSelectedOnly);
  },
  isInstanceVisible(instance) {
    if (!instance) return false;
    if (this.classVisibility[instance.class_id] === false || this.hiddenInstanceIds.has(instance.id)) return false;
    return !this.showSelectedOnly || instance.id === this.selectedId;
  },

  source(item, modality) {
    if (!item) return null;
    if (modality === "lateral") return item.assets.lateral ? `${item.assets.lateral}?scale=${this.lateralScale}` : null;
    return item.assets[modality] || null;
  },

  async loadCurrent() {
    const workspace = document.querySelector("#workspace"), empty = document.querySelector("#empty-state");
    if (!this.item) { workspace.classList.add("hidden"); empty.classList.remove("hidden"); return; }
    workspace.classList.remove("hidden"); empty.classList.add("hidden");
    this.instances = []; this.selectedId = null; this.draft = null; this.dragging = null; this.editingBundId = null; this.hiddenInstanceIds = new Set(); this.showSelectedOnly = false; this.canvasImages = {}; this.image = null; this.dirty = false;
    document.querySelector("#image-id").textContent = this.item.image_id;
    document.querySelector("#image-meta").textContent = `${this.item.site_id} / ${this.item.increment_label} / frame ${this.item.actual_frame_index}`;
    document.querySelector("#position").textContent = `${this.offset + 1} / ${this.total}`;
    document.querySelector("#save-message").textContent = "読み込み中…";
    const token = ++this.loadToken;
    try {
      if (!this.source(this.item, this.canvasModality)) this.canvasModality = "left";
      const [image, annotation] = await Promise.all([
        this.loadImage(this.source(this.item, this.canvasModality)),
        fetch(`/api/annotation/${encodeURIComponent(this.item.image_id)}`).then(async response => { const data = await response.json(); if (!response.ok) throw new Error(data.error); return data; }),
      ]);
      if (token !== this.loadToken) return;
      this.image = image; this.canvasImages[this.canvasModality] = image;
      this.instances = annotation.instances.map(instance => this.normalizeInstance(instance));
      const editableBund = this.instances.find(instance => instance.class_id === 0 && instance.edit?.tool === "bund_boundary");
      if (editableBund) this.editBundInstance(editableBund, false);
      this.setStatus(annotation.status); this.resizeCanvas(); this.renderInstances(); this.renderVisibilityControls(); this.syncControls(); this.draw();
      document.querySelector("#save-message").textContent = "";
    } catch (error) { if (token === this.loadToken) this.showError(String(error)); }
  },

  normalizeInstance(instance) {
    const edit = instance.edit || {tool: "polygon", points: instance.polygon};
    return {id: instance.id || this.newId(), class_id: instance.class_id, polygon: instance.polygon.map(point => point.slice()), edit: JSON.parse(JSON.stringify(edit))};
  },
  newId() { return `instance-${Date.now()}-${++this.idCounter}`; },
  loadImage(source) { return new Promise((resolve, reject) => { const image = new Image(); image.onload = () => resolve(image); image.onerror = () => reject(new Error("画像を読み込めません")); image.src = source; }); },

  setStatus(status) {
    const labels = {unannotated: "未処理", positive: "ラベルあり", empty: "全対象なし"};
    const element = document.querySelector("#annotation-status"); element.textContent = labels[status] || status; element.dataset.status = status;
  },

  setClass(id) {
    if (id === this.activeClassId) return;
    if (this.draft?.tool === "polygon" && this.draft.points.length) {
      if (this.draft.points.length < 3) return this.showError("ポリゴンが未完成です。3点以上入力して確定するか、Clearしてください。");
      this.finishPolygon();
    } else if (this.draft?.tool === "bund_boundary" && this.draftHasInput()) {
      if (!this.computeBundPolygon(this.draft)) return this.showError("中畦の境界入力が未完成です。入力を完成させるか、Clearしてください。");
      this.finishBund();
    }
    this.showError("");
    this.classVisibility[id] = true; this.persistClassVisibility(); this.renderVisibilityControls();
    this.activeClassId = id; this.draft = null; this.editingBundId = null; this.selectedId = null; this.syncControls(); this.renderInstances(); this.draw();
  },

  newBundDraft() {
    return {tool: "bund_boundary", mode: "line", left_points: [], right_points: [], far_end: {mode: "image_boundary", points: []}, side: "left"};
  },

  editBundInstance(instance, markDirty = false) {
    const edit = JSON.parse(JSON.stringify(instance.edit));
    edit.side = "done";
    this.activeClassId = 0;
    this.selectedId = instance.id;
    this.editingBundId = instance.id;
    this.draft = edit;
    if (markDirty) this.dirty = true;
  },

  ensureDraft() {
    if (!this.draft) this.draft = this.activeClassId === 0 ? this.newBundDraft() : {tool: "polygon", points: []};
    return this.draft;
  },
  draftHasInput() {
    if (!this.draft) return false;
    if (this.draft.tool === "polygon") return this.draft.points.length > 0;
    return this.draft.left_points.length > 0 || this.draft.right_points.length > 0 || this.draft.far_end.points.length > 0;
  },

  syncControls() {
    document.querySelectorAll("[data-class-id]").forEach(button => button.classList.toggle("active", Number(button.dataset.classId) === this.activeClassId));
    document.querySelector("#bund-controls").classList.toggle("hidden", this.activeClassId !== 0);
    document.querySelector("#polygon-controls").classList.toggle("hidden", this.activeClassId === 0);
    const draft = this.activeClassId === 0 ? this.ensureDraft() : this.draft;
    if (this.activeClassId === 0 && draft) {
      document.querySelector("#mode-line").classList.toggle("active", draft.mode === "line");
      document.querySelector("#mode-curve").classList.toggle("active", draft.mode === "curve");
      document.querySelector("#far-end").value = draft.far_end.mode;
      const confirm = document.querySelector("#confirm-side");
      if (draft.mode === "curve" && draft.side !== "done") {
        confirm.classList.remove("hidden"); confirm.textContent = draft.side === "left" ? "左境界を確定 → 右境界" : "右境界を確定";
        confirm.disabled = (draft.side === "left" ? draft.left_points : draft.right_points).length < 2;
      } else confirm.classList.add("hidden");
    }
    document.querySelector("#finish-polygon").disabled = !this.draft || this.draft.tool !== "polygon" || this.draft.points.length < 3;
    document.querySelector("#finish-bund").disabled = !this.draft || this.draft.tool !== "bund_boundary" || !this.computeBundPolygon(this.draft);
    document.querySelector("#clear").textContent = this.activeClassId === 0 || this.draft ? "Clear" : "選択領域を削除";
    this.stepMessage();
  },

  stepMessage() {
    let text = "";
    if (this.editingBundId) text = "中畦の制御点を編集中。点をドラッグして調整し、保存してください。";
    else if (this.selectedId) text = `${this.classLabel(this.selected().class_id)}の領域を編集中。頂点をドラッグできます。`;
    else if (this.activeClassId !== 0) text = this.draft?.points.length ? `${this.classLabel(this.activeClassId)}の輪郭を入力中（${this.draft.points.length}点）` : `${this.classLabel(this.activeClassId)}の新規ポリゴンを作成します。`;
    else {
      const draft = this.ensureDraft();
      if (draft.mode === "curve") text = draft.side === "left" ? `左境界を入力（${draft.left_points.length}点）` : draft.side === "right" ? `右境界を入力（${draft.right_points.length}点）` : draft.far_end.mode === "line" && draft.far_end.points.length < 2 ? `終端を2点で指定（${draft.far_end.points.length}/2）` : "中畦を追加できます。";
      else if (draft.left_points.length < 2) text = `左境界を2点で指定（${draft.left_points.length}/2）`;
      else if (draft.right_points.length < 2) text = `右境界を2点で指定（${draft.right_points.length}/2）`;
      else if (draft.far_end.mode === "line" && draft.far_end.points.length < 2) text = `終端を2点で指定（${draft.far_end.points.length}/2）`;
      else text = "中畦の入力が完成しました。Canvasをクリックすると領域へ追加します。";
    }
    document.querySelector("#step-message").textContent = text;
  },

  bindControls() {
    ["scope", "status", "sort"].forEach(id => document.querySelector(`#${id}`).addEventListener("change", () => { this.offset = 0; this.loadState(); }));
    let timer; document.querySelector("#search").addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(() => { this.offset = 0; this.loadState(); }, 250); });
    document.querySelector("#mode-line").addEventListener("click", () => this.setBundMode("line"));
    document.querySelector("#mode-curve").addEventListener("click", () => this.setBundMode("curve"));
    document.querySelector("#far-end").addEventListener("change", event => { const draft = this.ensureDraft(); draft.far_end = {mode: event.target.value, points: []}; this.syncControls(); this.draw(); });
    document.querySelector("#confirm-side").addEventListener("click", () => { const draft = this.ensureDraft(); if (draft.side === "left" && draft.left_points.length >= 2) draft.side = "right"; else if (draft.side === "right" && draft.right_points.length >= 2) draft.side = "done"; this.syncControls(); this.draw(); });
    document.querySelector("#finish-bund").addEventListener("click", () => this.finishBund());
    document.querySelector("#finish-polygon").addEventListener("click", () => this.finishPolygon());
    document.querySelector("#cancel-draft").addEventListener("click", () => { this.draft = null; this.syncControls(); this.draw(); });
    [["canvas-left", "left"], ["canvas-depth", "depth"], ["canvas-lateral", "lateral"]].forEach(([id, modality]) => document.querySelector(`#${id}`).addEventListener("click", () => this.setModality(modality)));
    document.querySelector("#lateral-scale").addEventListener("change", event => { this.lateralScale = event.target.value; delete this.canvasImages.lateral; if (this.canvasModality === "lateral") this.setModality("lateral"); });
    document.querySelector("#show-all").addEventListener("click", () => { this.classes.forEach((_, id) => { this.classVisibility[id] = true; }); this.hiddenInstanceIds.clear(); this.showSelectedOnly = false; this.persistClassVisibility(); this.renderVisibilityControls(); this.renderInstances(); this.draw(); });
    document.querySelector("#show-selected-only").addEventListener("click", () => { this.showSelectedOnly = !this.showSelectedOnly; this.renderVisibilityControls(); this.draw(); });
    document.querySelector("#previous").addEventListener("click", () => this.move(-1)); document.querySelector("#next").addEventListener("click", () => this.move(1));
    document.querySelector("#undo").addEventListener("click", () => this.undo()); document.querySelector("#clear").addEventListener("click", () => this.clearAction());
    document.querySelector("#save-current").addEventListener("click", () => this.save(false)); document.querySelector("#save").addEventListener("click", () => this.save(true)); document.querySelector("#empty").addEventListener("click", () => this.saveEmpty()); document.querySelector("#delete").addEventListener("click", () => this.deleteAnnotation());
    window.addEventListener("resize", () => { if (this.image) { this.resizeCanvas(); this.draw(); } });
    document.addEventListener("keydown", event => {
      if (["INPUT", "SELECT", "TEXTAREA"].includes(event.target.tagName)) return;
      if (event.key === "ArrowLeft") this.move(-1); else if (event.key === "ArrowRight") this.move(1);
      else if (event.key === "Enter") this.finishPolygon(); else if (event.key === "Escape") { this.draft = null; this.syncControls(); this.draw(); }
      else if (event.key === "Delete") this.removeSelected();
      else if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "s") { event.preventDefault(); this.save(false); }
      else if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "z") { event.preventDefault(); this.undo(); }
    });
  },

  setBundMode(mode) { if (this.draft?.mode === mode) return; if (this.draftHasInput() && !confirm("現在の境界入力を消してモードを切り替えますか？")) return; this.draft = this.newBundDraft(); this.draft.mode = mode; this.selectedId = this.editingBundId; this.syncControls(); this.draw(); },

  coordinate(event) { const rect = this.canvas.getBoundingClientRect(); return [Math.max(0, Math.min(1, (event.clientX - rect.left) / rect.width)), Math.max(0, Math.min(1, (event.clientY - rect.top) / rect.height))]; },

  bindCanvas() {
    this.canvas.addEventListener("pointerdown", event => {
      if (!this.image) return; event.preventDefault(); const point = this.coordinate(event);
      if (this.draft?.tool === "polygon") {
        const draftVertexIndex = this.draft.points.findIndex(value => this.pixelDistance(point, value) < 12);
        if (draftVertexIndex >= 0) {
          this.dragging = {draftPolygonPoint: true, index: draftVertexIndex};
          this.canvas.setPointerCapture(event.pointerId); return;
        }
      }
      const vertex = this.findVertex(point);
      const draftVertex = this.findDraftVertex(point);
      if (draftVertex) { this.dragging = draftVertex; this.canvas.setPointerCapture(event.pointerId); return; }
      if (vertex) { this.selectedId = vertex.instance.id; this.dragging = vertex; this.canvas.setPointerCapture(event.pointerId); this.renderInstances(); this.draw(); return; }
      const hit = [...this.instances].reverse().find(instance => this.isInstanceVisible(instance) && this.pointInPolygon(point, instance.polygon));
      if (hit && !this.draft) {
        if (hit.class_id === 0 && hit.edit?.tool === "bund_boundary") this.editBundInstance(hit);
        else {
          this.selectedId = hit.id; this.activeClassId = hit.class_id;
        }
        this.renderInstances(); this.syncControls(); this.draw(); return;
      }
      this.selectedId = null; const draft = this.ensureDraft();
      if (draft.tool === "polygon") {
        draft.points.push(point);
      } else this.addBundPoint(draft, point);
      this.dirty = true;
      this.syncControls(); this.draw();
    });
    this.canvas.addEventListener("pointermove", event => {
      if (!this.dragging) return; const point = this.coordinate(event);
      if (this.dragging.draftPolygonPoint) this.draft.points[this.dragging.index] = point;
      else if (this.dragging.draftCollection) this.draft[this.dragging.draftCollection][this.dragging.index] = point;
      else if (this.dragging.endPoint) this.draft.far_end.points[this.dragging.index] = point;
      else {
        this.dragging.instance.polygon[this.dragging.index] = point;
        if (this.dragging.instance.edit.tool === "polygon") this.dragging.instance.edit.points = this.dragging.instance.polygon.map(value => value.slice());
      }
      this.dirty = true; this.draw();
    });
    const finish = () => { this.dragging = null; }; this.canvas.addEventListener("pointerup", finish); this.canvas.addEventListener("pointercancel", finish);
  },

  addBundPoint(draft, point) {
    if (draft.mode === "line") {
      if (draft.left_points.length < 2) draft.left_points.push(point); else if (draft.right_points.length < 2) draft.right_points.push(point); else if (draft.far_end.mode === "line" && draft.far_end.points.length < 2) draft.far_end.points.push(point);
    } else if (draft.side === "left") draft.left_points.push(point); else if (draft.side === "right") draft.right_points.push(point); else if (draft.far_end.mode === "line" && draft.far_end.points.length < 2) draft.far_end.points.push(point);
  },

  finishPolygon() {
    if (!this.draft || this.draft.tool !== "polygon" || this.draft.points.length < 3) return;
    const polygon = this.draft.points.map(point => point.slice());
    const instance = {id: this.newId(), class_id: this.activeClassId, polygon, edit: {tool: "polygon", points: polygon.map(point => point.slice())}};
    this.instances.push(instance); this.selectedId = instance.id; this.draft = null; this.dirty = true; this.renderInstances(); this.syncControls(); this.draw();
  },

  finishBund() {
    if (!this.draft || this.draft.tool !== "bund_boundary") return;
    const polygon = this.computeBundPolygon(this.draft); if (!polygon) return;
    const edit = JSON.parse(JSON.stringify(this.draft)); delete edit.side;
    let instance = this.instances.find(value => value.id === this.editingBundId);
    if (instance) { instance.polygon = polygon; instance.edit = edit; }
    else { instance = {id: this.newId(), class_id: 0, polygon, edit}; this.instances.push(instance); }
    this.selectedId = instance.id; this.editingBundId = null; this.draft = null; this.dirty = true; this.renderInstances(); this.syncControls(); this.draw();
  },

  selected() { return this.instances.find(instance => instance.id === this.selectedId) || null; },
  renderInstances() {
    const list = document.querySelector("#instance-list");
    if (!this.instances.length) { list.innerHTML = "<p>領域はありません</p>"; return; }
    const counts = {};
    list.innerHTML = this.instances.map(instance => {
      counts[instance.class_id] = (counts[instance.class_id] || 0) + 1;
      const visible = !this.hiddenInstanceIds.has(instance.id);
      return `<div class="instance-row ${instance.id === this.selectedId ? "selected" : ""}" style="--class-color:${this.color(instance.class_id)};grid-template-columns:auto 1fr auto"><button data-visible-instance="${instance.id}" title="表示切り替え" style="border-left:1px solid #4a6073">${visible ? "👁" : "🚫"}</button><button data-select="${instance.id}" style="text-align:left;border-left:5px solid ${this.color(instance.class_id)};${instance.id === this.selectedId ? "background:#315f81" : ""}">${this.classLabel(instance.class_id)} #${counts[instance.class_id]}（${instance.polygon.length}点）</button><button class="remove" data-remove="${instance.id}">×</button></div>`;
    }).join("");
    list.querySelectorAll("[data-visible-instance]").forEach(button => button.addEventListener("click", () => { const id = button.dataset.visibleInstance; if (this.hiddenInstanceIds.has(id)) this.hiddenInstanceIds.delete(id); else this.hiddenInstanceIds.add(id); this.renderInstances(); this.draw(); }));
    list.querySelectorAll("[data-select]").forEach(button => button.addEventListener("click", () => { const instance = this.instances.find(value => value.id === button.dataset.select); this.hiddenInstanceIds.delete(instance.id); this.classVisibility[instance.class_id] = true; this.persistClassVisibility(); this.renderVisibilityControls(); if (instance.class_id === 0 && instance.edit?.tool === "bund_boundary") this.editBundInstance(instance); else { this.selectedId = instance.id; this.activeClassId = instance.class_id; this.editingBundId = null; this.draft = null; } this.renderInstances(); this.syncControls(); this.draw(); }));
    list.querySelectorAll("[data-remove]").forEach(button => button.addEventListener("click", () => this.removeInstance(button.dataset.remove)));
  },
  removeInstance(id) { this.instances = this.instances.filter(value => value.id !== id); this.hiddenInstanceIds.delete(id); if (this.selectedId === id) this.selectedId = null; if (this.editingBundId === id) { this.editingBundId = null; this.draft = null; } this.dirty = true; this.renderInstances(); this.syncControls(); this.draw(); },
  removeSelected() { if (this.selectedId) this.removeInstance(this.selectedId); },
  clearAction() {
    if (this.draft?.tool === "bund_boundary") {
      const mode = this.draft.mode, farEndMode = this.draft.far_end.mode;
      this.draft = this.newBundDraft(); this.draft.mode = mode; this.draft.far_end.mode = farEndMode;
      this.dirty = true; this.syncControls(); this.draw(); return;
    }
    if (this.draft?.tool === "polygon") { this.draft = null; this.syncControls(); this.draw(); return; }
    this.removeSelected();
  },

  findVertex(point) {
    const candidates = this.selectedId ? [this.selected()] : this.instances;
    for (const instance of candidates.filter(value => value && this.isInstanceVisible(value))) for (let index = 0; index < instance.polygon.length; index++) if (this.pixelDistance(point, instance.polygon[index]) < 12) return {instance, index};
    return null;
  },
  findDraftVertex(point) {
    if (this.draft?.tool !== "bund_boundary") return null;
    for (const collection of ["left_points", "right_points"]) {
      for (let index = 0; index < this.draft[collection].length; index++) {
        if (this.pixelDistance(point, this.draft[collection][index]) < 12) return {draftCollection: collection, index};
      }
    }
    for (let index = 0; index < this.draft.far_end.points.length; index++) {
      if (this.pixelDistance(point, this.draft.far_end.points[index]) < 12) return {endPoint: true, index};
    }
    return null;
  },
  pixelDistance(a, b) { return Math.hypot((a[0] - b[0]) * this.canvas.width, (a[1] - b[1]) * this.canvas.height); },

  resizeCanvas() {
    const wrap = document.querySelector("#canvas-wrap"), maxWidth = Math.max(320, wrap.clientWidth - 2), maxHeight = Math.max(220, window.innerHeight - 285), aspect = this.image.naturalWidth / this.image.naturalHeight;
    let width = maxWidth, height = width / aspect; if (height > maxHeight) { height = maxHeight; width = height * aspect; }
    this.canvas.width = Math.round(width); this.canvas.height = Math.round(height);
  },

  draw() {
    if (!this.image) return; const {ctx} = this, width = this.canvas.width, height = this.canvas.height;
    ctx.clearRect(0, 0, width, height); ctx.drawImage(this.image, 0, 0, width, height);
    this.instances.forEach(instance => { if (instance.id !== this.editingBundId && this.isInstanceVisible(instance)) this.drawPolygon(instance.polygon, this.color(instance.class_id), instance.id === this.selectedId); });
    if (this.draft?.tool === "polygon") { if (this.draft.points.length) this.drawOpenPolyline(this.draft.points, this.color(this.activeClassId)); this.draft.points.forEach(point => this.drawPoint(point, this.color(this.activeClassId))); }
    if (this.draft?.tool === "bund_boundary" && (!this.editingBundId || this.isInstanceVisible(this.instances.find(instance => instance.id === this.editingBundId)))) this.drawBundDraft(this.draft);
  },

  drawPolygon(points, color, selected = false) {
    if (points.length < 3) return; const {ctx} = this; ctx.beginPath(); ctx.moveTo(points[0][0] * this.canvas.width, points[0][1] * this.canvas.height); points.slice(1).forEach(point => ctx.lineTo(point[0] * this.canvas.width, point[1] * this.canvas.height)); ctx.closePath(); ctx.globalAlpha = .24; ctx.fillStyle = color; ctx.fill(); ctx.globalAlpha = 1; ctx.strokeStyle = color; ctx.lineWidth = selected ? 3 : 1.5; ctx.stroke(); if (selected) points.forEach(point => this.drawPoint(point, color));
  },
  drawOpenPolyline(points, color) { const {ctx} = this; ctx.beginPath(); ctx.moveTo(points[0][0] * this.canvas.width, points[0][1] * this.canvas.height); points.slice(1).forEach(point => ctx.lineTo(point[0] * this.canvas.width, point[1] * this.canvas.height)); ctx.strokeStyle = color; ctx.lineWidth = 2; ctx.stroke(); },
  drawPoint(point, color) { const x = point[0] * this.canvas.width, y = point[1] * this.canvas.height; this.ctx.beginPath(); this.ctx.arc(x, y, 3, 0, Math.PI * 2); this.ctx.fillStyle = color; this.ctx.fill(); this.ctx.strokeStyle = "#fff"; this.ctx.lineWidth = 1; this.ctx.stroke(); },
  drawBundDraft(draft) {
    const left = draft.mode === "curve" ? this.spline(draft.left_points) : draft.left_points, right = draft.mode === "curve" ? this.spline(draft.right_points) : draft.right_points;
    if (left.length >= 2) this.drawOpenPolyline(draft.mode === "line" ? this.lineBounds(left[0], left[1]) : left, "#00e5ff");
    if (right.length >= 2) this.drawOpenPolyline(draft.mode === "line" ? this.lineBounds(right[0], right[1]) : right, "#ffa500");
    if (draft.far_end.points.length === 2) this.drawOpenPolyline(this.lineBounds(draft.far_end.points[0], draft.far_end.points[1]), "#c77dff");
    draft.left_points.forEach(point => this.drawPoint(point, "#00e5ff")); draft.right_points.forEach(point => this.drawPoint(point, "#ffa500")); draft.far_end.points.forEach(point => this.drawPoint(point, "#c77dff"));
    const polygon = this.computeBundPolygon(draft); if (polygon) this.drawPolygon(polygon, this.color(0));
  },

  side(a, b, p) { return (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0]); },
  lineBounds(a,b){const dx=b[0]-a[0],dy=b[1]-a[1],hits=[];if(Math.abs(dx)>1e-12)[0,1].forEach(x=>{const t=(x-a[0])/dx,y=a[1]+t*dy;if(y>=0&&y<=1)hits.push([x,y]);});if(Math.abs(dy)>1e-12)[0,1].forEach(y=>{const t=(y-a[1])/dy,x=a[0]+t*dx;if(x>=0&&x<=1)hits.push([x,y]);});return hits.filter((point,index)=>!hits.slice(0,index).some(other=>Math.abs(point[0]-other[0])<1e-9&&Math.abs(point[1]-other[1])<1e-9)).slice(0,2);},
  intersection(a, b, c, d) { const ax = b[0]-a[0], ay=b[1]-a[1], bx=d[0]-c[0], by=d[1]-c[1], cross=ax*by-ay*bx; if(Math.abs(cross)<1e-12)return a.slice(); const t=((c[0]-a[0])*by-(c[1]-a[1])*bx)/cross; return [a[0]+t*ax,a[1]+t*ay]; },
  clip(polygon, a, b, sign) { const out=[]; polygon.forEach((p,index)=>{const q=polygon[(index+1)%polygon.length],ps=this.side(a,b,p)*sign,qs=this.side(a,b,q)*sign;if(ps>=0){out.push(p);if(qs<0)out.push(this.intersection(p,q,a,b));}else if(qs>=0)out.push(this.intersection(p,q,a,b));});return out; },
  linePolygon(left, right) { if(left.length<2||right.length<2)return null; let polygon=[[0,0],[1,0],[1,1],[0,1]]; const rm=[(right[0][0]+right[1][0])/2,(right[0][1]+right[1][1])/2],lm=[(left[0][0]+left[1][0])/2,(left[0][1]+left[1][1])/2]; polygon=this.clip(polygon,left[0],left[1],this.side(left[0],left[1],rm)>=0?1:-1); return this.clip(polygon,right[0],right[1],this.side(right[0],right[1],lm)>=0?1:-1); },
  catmull(p0,p1,p2,p3,t){const t2=t*t,t3=t2*t;return [0,1].map(axis=>.5*((2*p1[axis])+(-p0[axis]+p2[axis])*t+(2*p0[axis]-5*p1[axis]+4*p2[axis]-p3[axis])*t2+(-p0[axis]+3*p1[axis]-3*p2[axis]+p3[axis])*t3));},
  spline(points) { if(points.length<2)return points.slice(); const out=[]; for(let i=0;i<points.length-1;i++){const p0=points[Math.max(0,i-1)],p1=points[i],p2=points[i+1],p3=points[Math.min(points.length-1,i+2)];for(let j=0;j<16;j++)out.push(this.catmull(p0,p1,p2,p3,j/16));}out.push(points[points.length-1]);return out.map(point=>[Math.max(0,Math.min(1,point[0])),Math.max(0,Math.min(1,point[1]))]);},
  rayBoundary(point,direction){const values=[];if(Math.abs(direction[0])>1e-9)[0,1].forEach(x=>{const t=(x-point[0])/direction[0],y=point[1]+t*direction[1];if(t>0&&y>=0&&y<=1)values.push({point:[x,y],t});});if(Math.abs(direction[1])>1e-9)[0,1].forEach(y=>{const t=(y-point[1])/direction[1],x=point[0]+t*direction[0];if(t>0&&x>=0&&x<=1)values.push({point:[x,y],t});});values.sort((a,b)=>a.t-b.t);return values[0]?.point||null;},
  extendedSpline(points){const dense=this.spline(points);if(points.length<2)return dense;const first=this.rayBoundary(dense[0],[points[0][0]-points[1][0],points[0][1]-points[1][1]]),last=this.rayBoundary(dense[dense.length-1],[points[points.length-1][0]-points[points.length-2][0],points[points.length-1][1]-points[points.length-2][1]]);return [...(first?[first]:[]),...dense,...(last?[last]:[])];},
  curvePolygon(left, right) { if(left.length<2||right.length<2)return null; return [...this.extendedSpline(left), ...this.extendedSpline(right).reverse()]; },
  computeBundPolygon(draft) {
    let polygon = draft.mode === "curve" ? this.curvePolygon(draft.left_points, draft.right_points) : this.linePolygon(draft.left_points, draft.right_points);
    if (!polygon?.length) return null;
    if (draft.far_end.mode === "line") { const end=draft.far_end.points;if(end.length<2)return null; const reference=polygon.reduce((sum,p)=>[sum[0]+p[0]/polygon.length,sum[1]+p[1]/polygon.length],[0,0]); polygon=this.clip(polygon,end[0],end[1],this.side(end[0],end[1],reference)>=0?1:-1); }
    return polygon.length >= 3 ? polygon : null;
  },
  pointInPolygon(point, polygon) { let inside=false; for(let i=0,j=polygon.length-1;i<polygon.length;j=i++){const a=polygon[i],b=polygon[j];if(((a[1]>point[1])!==(b[1]>point[1]))&&(point[0]<(b[0]-a[0])*(point[1]-a[1])/(b[1]-a[1])+a[0]))inside=!inside;}return inside; },

  undo() {
    if (!this.draft) return;
    if (this.draft.tool === "polygon") this.draft.points.pop();
    else { const d=this.draft;if(d.far_end.points.length)d.far_end.points.pop();else if(d.mode==="curve"&&d.side==="done")d.side="right";else if(d.right_points.length)d.right_points.pop();else if(d.mode==="curve"&&d.side==="right")d.side="left";else d.left_points.pop(); }
    this.dirty = true; this.syncControls(); this.draw();
  },

  async setModality(modality) {
    const source=this.source(this.item,modality);if(!source)return;this.canvasModality=modality;document.querySelectorAll(".modality button").forEach(button=>button.classList.remove("active"));document.querySelector(`#canvas-${modality}`).classList.add("active");
    try { this.image=this.canvasImages[modality]||await this.loadImage(source);this.canvasImages[modality]=this.image;this.resizeCanvas();this.draw(); } catch(error){this.showError(String(error));}
  },

  canLeave() { return !this.dirty || confirm("未保存の変更を破棄して移動しますか？"); },
  move(delta) { if(!this.canLeave())return; const target=this.offset+delta;if(target<0||target>=this.total)return;this.offset=target;this.loadState(); },
  async request(path, options) { const response=await fetch(path,options),data=await response.json();if(!response.ok)throw new Error(data.error||"保存に失敗しました");return data; },
  payloadInstances() { return this.instances.map(instance=>({id:instance.id,class_id:instance.class_id,polygon:instance.polygon,edit:instance.edit})); },
  async save(moveNext = false) {
    if(this.saving)return;if(this.draftHasInput()) return this.showError("作成中の領域を明示的に確定するか、別クラスへ切り替えて自動確定してください。");if(!this.instances.length)return this.showError("領域がありません。「全対象なし」または領域を追加してください。");
    this.saving=true;this.showError("");document.querySelector("#save-message").textContent="保存中…";
    try{await this.request(`/api/annotation/${encodeURIComponent(this.item.image_id)}`,{method:"PUT",headers:{"Content-Type":"application/json"},body:JSON.stringify({instances:this.payloadInstances()})});this.dirty=false;this.setStatus("positive");if(moveNext)await this.advance("positive");else document.querySelector("#save-message").textContent="保存済み";}catch(error){this.showError(String(error));}finally{this.saving=false;}
  },
  async saveEmpty(){if(this.saving||!confirm("この画像を全クラス「対象なし」として保存しますか？"))return;this.saving=true;try{await this.request(`/api/annotation/${encodeURIComponent(this.item.image_id)}/empty`,{method:"POST"});this.dirty=false;await this.advance("empty");}catch(error){this.showError(String(error));}finally{this.saving=false;}},
  async deleteAnnotation(){if(this.saving||!confirm("保存済みラベルと編集情報を削除しますか？"))return;this.saving=true;try{await this.request(`/api/annotation/${encodeURIComponent(this.item.image_id)}`,{method:"DELETE"});this.dirty=false;await this.advance("unannotated");}catch(error){this.showError(String(error));}finally{this.saving=false;}},
  async advance(status) {
    this.setStatus(status);
    const filter = document.querySelector("#status").value;
    // When the current image leaves the filtered list, the next image takes its offset.
    if ((!filter || filter === status) && this.offset + 1 < this.total) this.offset += 1;
    await this.loadState();
  },
  showError(message){const element=document.querySelector("#error");element.textContent=message;element.classList.toggle("hidden",!message);},
};

window.addEventListener("DOMContentLoaded", () => app.init());
