'use strict';

const $ = (id) => document.getElementById(id);
const MIN_PANEL = 0.004;
const MAX_HISTORY = 80;

const clamp = (value, min, max) => Math.min(max, Math.max(min, value));
const round = (value, digits = 6) => {
  const factor = 10 ** digits;
  return Math.round(value * factor) / factor;
};
const copyPanels = (panels) => panels.map((panel) => ({ ...panel }));
const fmt = (value) => (Math.round(value * 10000) / 10000).toFixed(4);
const pct = (value) => `${(value * 100).toFixed(1)}%`;
const basename = (value) => String(value).split(/[\\/]/).pop();

const state = {
  session: null,
  view: 'editor',
  pageIndex: 0,
  page: null,
  cache: new Map(),
  selected: -1,
  cornerTarget: null,
  pendingDraw: null,
  hover: null,
  drag: null,
  zoom: 1,
  fitScale: 1,
  forceRedraw: null,
  dirtyPages: new Set(),
  timers: new Map(),
  saveInFlight: false,
  detecting: false,
  detection: {
    timer: null,
    token: 0,
  },
  toastTimer: null,
  history: new Map(),
  loadToken: 0,
  pendingOpenPath: null,
  resumePrompt: null,
  fileDialog: {
    mode: 'open',
    data: null,
    selected: null,
    busy: false,
    busyLabel: '',
    pick: null,
  },
  batch: {
    job: null,
    timer: null,
    startInFlight: false,
    resumeInFlight: false,
    notified: null,
    rtlInitialized: false,
    convertFormats: null,
  },
  upscale: {
    editor: { mounted: false, els: null, model: null, download: null, timer: null },
    batch: { mounted: false, els: null, model: null, download: null, timer: null },
  },
  gray: {
    profiles: null,
    editor: { mounted: false, els: null },
    batch: { mounted: false, els: null },
  },
  collapse: {
    editorUpscale: false,
    editorGray: false,
    batchDetect: false,
    batchUpscale: false,
    batchGray: false,
    batchConvert: false,
  },
};

const els = {
  fileInfo: $('fileInfo'),
  saveState: $('saveState'),
  tabEditor: $('tabEditor'),
  tabBatch: $('tabBatch'),
  workspace: $('workspace'),
  batchView: $('batchView'),
  btnOpen: $('btnOpen'),
  btnExport: $('btnExport'),
  btnSave: $('btnSave'),
  btnPrev: $('btnPrev'),
  btnNext: $('btnNext'),
  pageNumber: $('pageNumber'),
  pageCount: $('pageCount'),
  pageSelect: $('pageSelect'),
  modeHint: $('modeHint'),
  btnZoomOut: $('btnZoomOut'),
  btnZoomIn: $('btnZoomIn'),
  btnFit: $('btnFit'),
  zoomLabel: $('zoomLabel'),
  viewport: $('viewport'),
  page: $('page'),
  pageImage: $('pageImage'),
  overlay: $('overlay'),
  spinner: $('spinner'),
  emptyViewport: $('emptyViewport'),
  welcome: $('welcome'),
  welcomeOpen: $('welcomeOpen'),
  pageName: $('pageName'),
  imageSize: $('imageSize'),
  panelSummary: $('panelSummary'),
  panelList: $('panelList'),
  btnResetPage: $('btnResetPage'),
  btnAddPanel: $('btnAddPanel'),
  btnDrawNew: $('btnDrawNew'),
  btnMoveUp: $('btnMoveUp'),
  btnMoveDown: $('btnMoveDown'),
  outputInfo: $('outputInfo'),
  appVersion: $('appVersion'),
  toast: $('toast'),
  detectOverlay: $('detectOverlay'),
  detectDetail: $('detectDetail'),
  detectCount: $('detectCount'),
  detectProgressBar: $('detectProgressBar'),
  fileModal: $('fileModal'),
  fileModalTitle: $('fileModalTitle'),
  fileModalSubtitle: $('fileModalSubtitle'),
  fileModalClose: $('fileModalClose'),
  btnBrowseHome: $('btnBrowseHome'),
  btnBrowseUp: $('btnBrowseUp'),
  pathInput: $('pathInput'),
  btnBrowseGo: $('btnBrowseGo'),
  showHidden: $('showHidden'),
  fileList: $('fileList'),
  fileNameRow: $('fileNameRow'),
  fileName: $('fileName'),
  fileStatus: $('fileStatus'),
  fileCancel: $('fileCancel'),
  fileConfirm: $('fileConfirm'),
  readingOrderModal: $('readingOrderModal'),
  readingOrderClose: $('readingOrderClose'),
  readingOrderLtr: $('readingOrderLtr'),
  readingOrderRtl: $('readingOrderRtl'),
  resumeModal: $('resumeModal'),
  resumeTitle: $('resumeTitle'),
  resumeSubtitle: $('resumeSubtitle'),
  resumeInfo: $('resumeInfo'),
  resumeContinue: $('resumeContinue'),
  resumeDiscard: $('resumeDiscard'),
  batchFolder: $('batchFolder'),
  btnBatchBrowse: $('btnBatchBrowse'),
  batchInPlace: $('batchInPlace'),
  batchOverwrite: $('batchOverwrite'),
  batchRtl: $('batchRtl'),
  batchExtensions: $('batchExtensions'),
  batchOutputToggle: $('batchOutputToggle'),
  batchOutputRow: $('batchOutputRow'),
  batchOutputDir: $('batchOutputDir'),
  btnBatchOutputBrowse: $('btnBatchOutputBrowse'),
  btnBatchStart: $('btnBatchStart'),
  btnBatchCancel: $('btnBatchCancel'),
  btnBatchResume: $('btnBatchResume'),
  batchHint: $('batchHint'),
  batchBadge: $('batchBadge'),
  batchProgress: $('batchProgress'),
  batchProgressLabel: $('batchProgressLabel'),
  batchProgressCount: $('batchProgressCount'),
  batchProgressBar: $('batchProgressBar'),
  batchList: $('batchList'),
  batchDetectToggle: $('batchDetectToggle'),
  batchDetectCollapse: $('batchDetectCollapse'),
  batchDetectPanel: $('batchDetectPanel'),
  editorUpscaleToggle: $('editorUpscaleToggle'),
  editorUpscaleCollapse: $('editorUpscaleCollapse'),
  editorUpscalePanel: $('editorUpscalePanel'),
  editorUpscaleDetectRow: $('editorUpscaleDetectRow'),
  editorUpscaleDetect: $('editorUpscaleDetect'),
  editorUpscaleWork: $('editorUpscaleWork'),
  batchUpscaleToggle: $('batchUpscaleToggle'),
  batchUpscaleCollapse: $('batchUpscaleCollapse'),
  batchUpscalePanel: $('batchUpscalePanel'),
  upscaleTemplate: $('upscaleOptionsTemplate'),
  editorGrayToggle: $('editorGrayToggle'),
  editorGrayCollapse: $('editorGrayCollapse'),
  editorGrayPanel: $('editorGrayPanel'),
  editorGrayWork: $('editorGrayWork'),
  batchGrayToggle: $('batchGrayToggle'),
  batchGrayCollapse: $('batchGrayCollapse'),
  batchGrayPanel: $('batchGrayPanel'),
  grayTemplate: $('grayOptionsTemplate'),
  batchConvertToggle: $('batchConvertToggle'),
  batchConvertCollapse: $('batchConvertCollapse'),
  batchConvertPanel: $('batchConvertPanel'),
  batchConvertFormat: $('batchConvertFormat'),
  batchConvertQuality: $('batchConvertQuality'),
  batchConvertMaxWidth: $('batchConvertMaxWidth'),
  batchConvertMaxHeight: $('batchConvertMaxHeight'),
  batchConvertNoUpscale: $('batchConvertNoUpscale'),
  batchConvertFormatsHint: $('batchConvertFormatsHint'),
};

function showToast(message, type = 'info', duration = 2600) {
  if (!els.toast) return;
  els.toast.textContent = message;
  els.toast.className = `toast visible ${type}`;
  clearTimeout(state.toastTimer);
  state.toastTimer = setTimeout(() => {
    els.toast.className = 'toast';
  }, duration);
}

async function api(path, options = {}) {
  const opts = {
    method: options.method || 'GET',
    headers: { ...(options.headers || {}) },
  };
  if (options.body !== undefined) {
    opts.body = JSON.stringify(options.body);
    opts.headers['Content-Type'] = 'application/json';
  }
  if (opts.method !== 'GET') opts.headers['X-Editor'] = 'cbxy';

  const response = await fetch(path, opts);
  const text = await response.text();
  let data = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch (_) {
      data = null;
    }
  }
  if (!response.ok) {
    const error = new Error((data && data.error) || `Error HTTP ${response.status}`);
    error.status = response.status;
    error.data = data;
    throw error;
  }
  return data;
}

function historyFor(index) {
  if (!state.history.has(index)) {
    state.history.set(index, { undo: [], redo: [] });
  }
  return state.history.get(index);
}

function pushHistory(snapshot) {
  if (!state.page) return;
  const history = historyFor(state.pageIndex);
  history.undo.push(snapshot);
  if (history.undo.length > MAX_HISTORY) history.undo.shift();
  history.redo = [];
}

function ensureHistory(drag) {
  if (!drag || drag.historyPushed) return;
  pushHistory(drag.historyBefore);
  drag.historyPushed = true;
}

function withHistory(mutator) {
  const before = copyPanels(state.page.panels);
  mutator();
  pushHistory(before);
}

function updateSaveState() {
  const dirty = state.dirtyPages.size > 0;
  els.saveState.textContent = state.saveInFlight
    ? 'Guardando…'
    : dirty
      ? 'Cambios sin guardar'
      : 'Sin cambios';
  els.saveState.classList.toggle('dirty', dirty || state.saveInFlight);
  els.btnSave.disabled = !dirty || state.saveInFlight || state.detecting;
  updateControls();
}

function updateControls() {
  const hasComic = !!(state.session && state.session.comic);
  const hasPage = !!(hasComic && state.page);
  els.btnOpen.disabled = state.saveInFlight || state.detecting;
  els.btnExport.disabled = !hasComic || state.saveInFlight || state.detecting;
  els.btnPrev.disabled = !hasComic || state.detecting;
  els.btnNext.disabled = !hasComic || state.detecting;
  els.pageNumber.disabled = !hasComic || state.detecting;
  els.pageSelect.disabled = !hasComic || state.detecting;
  els.btnZoomIn.disabled = !hasPage || state.detecting;
  els.btnZoomOut.disabled = !hasPage || state.detecting;
  els.btnFit.disabled = !hasPage || state.detecting;
  els.btnAddPanel.disabled = !hasPage || state.detecting;
  els.btnDrawNew.disabled = !hasPage || state.detecting;
  els.btnResetPage.disabled = !hasPage || state.detecting;
  updateOrderControls();
}

function updateOrderControls() {
  const panelCount = state.page ? state.page.panels.length : 0;
  const hasSelection =
    !!state.page && state.selected >= 0 && state.selected < panelCount;
  const locked = state.detecting;
  els.btnMoveUp.disabled = locked || !hasSelection || state.selected <= 0;
  els.btnMoveDown.disabled =
    locked || !hasSelection || state.selected >= panelCount - 1;
  const hint = hasSelection
    ? 'el panel seleccionado en el orden de lectura'
    : 'Selecciona un panel para cambiar su orden';
  els.btnMoveUp.title = hasSelection
    ? `Subir ${hint}`
    : hint;
  els.btnMoveDown.title = hasSelection
    ? `Bajar ${hint}`
    : hint;
}

function updateFileInfo() {
  if (state.session?.comic) {
    const working = state.session.working || state.session.comic;
    const label =
      working === state.session.comic
        ? working
        : `${working} · desde ${state.session.comic}`;
    els.fileInfo.textContent = `${label} · ${state.session.pages.length} páginas`;
    els.fileInfo.title = state.session.source || '';
  } else {
    els.fileInfo.textContent = 'Ningún cómic abierto';
    els.fileInfo.title = '';
  }
}

function updateOutputInfo() {
  if (!state.session?.comic) {
    els.outputInfo.textContent = 'Abre un cómic para empezar.';
    els.outputInfo.title = '';
    return;
  }
  els.outputInfo.textContent = state.session.inPlace
    ? `Se guardará sobre: ${basename(state.session.output)}`
    : `Salida: ${basename(state.session.output)}`;
  els.outputInfo.title = state.session.output;
}

function updatePageChrome() {
  els.pageCount.textContent = state.session ? String(state.session.pages.length) : '0';
  els.pageNumber.max = state.session ? String(state.session.pages.length) : '1';
  els.pageNumber.value = String(state.pageIndex + 1);
  els.pageSelect.value = String(state.pageIndex);
  els.pageName.textContent = state.page ? state.page.name : '—';
  els.imageSize.textContent = state.page
    ? `${state.page.width} × ${state.page.height} px`
    : '—';
}

function updateModeHint() {
  if (!state.page) {
    els.modeHint.textContent = state.session?.comic
      ? 'Cargando…'
      : 'Abre un cómic para empezar.';
    return;
  }
  if (state.cornerTarget) {
    const label = CORNER_LABELS[state.cornerTarget.corner] || '';
    els.modeHint.textContent = `Haz clic o arrastra en la imagen para colocar la esquina ${label}. Esc para cancelar.`;
    return;
  }
  if (state.pendingDraw) {
    els.modeHint.textContent =
      'Haz clic en la esquina opuesta para terminar el panel. Esc para cancelar.';
    return;
  }
  if (state.forceRedraw !== null) {
    els.modeHint.textContent =
      state.forceRedraw === 'new'
        ? 'Haz clic y arrastra sobre la imagen para dibujar un panel nuevo.'
        : 'Haz clic y arrastra sobre la imagen para redibujar el panel seleccionado.';
    return;
  }
  if (state.selected >= 0 && state.page.panels[state.selected]) {
    els.modeHint.textContent =
      `Panel ${state.selected + 1} seleccionado · arrastra los tiradores, usa las esquinas o haz clic fuera para redibujarlo.`;
    return;
  }
  els.modeHint.textContent =
    'Selecciona un panel en la lista o pulsa «Dibujar nuevo» para crear uno.';
}

function populatePageSelect() {
  if (!state.session) return;
  els.pageSelect.innerHTML = '';
  state.session.pages.forEach((page, index) => {
    const option = document.createElement('option');
    option.value = String(index);
    option.textContent = `${index + 1}. ${page.name}`;
    els.pageSelect.appendChild(option);
  });
  els.pageSelect.value = String(state.pageIndex);
}

function showWelcome(show) {
  els.welcome.hidden = !show;
  if (show) {
    els.page.style.display = 'none';
    els.spinner.hidden = true;
    els.emptyViewport.hidden = true;
  } else {
    els.page.style.display = '';
  }
}

async function applySession(session, pageIndex = 0) {
  state.session = session;
  state.cache.clear();
  state.history.clear();
  state.dirtyPages.clear();
  for (const page of session.pages || []) {
    if (page.edited) state.dirtyPages.add(page.index);
  }
  for (const timer of state.timers.values()) clearTimeout(timer);
  state.timers.clear();
  state.page = null;
  state.pageIndex = 0;
  state.selected = -1;
  state.cornerTarget = null;
  state.pendingDraw = null;
  state.hover = null;
  state.drag = null;
  state.forceRedraw = null;
  state.zoom = 1;
  els.pageImage.dataset.page = '';
  els.pageImage.onload = null;
  els.pageImage.onerror = null;
  els.pageImage.removeAttribute('src');
  els.overlay.innerHTML = '';
  els.spinner.hidden = true;
  els.emptyViewport.hidden = true;
  els.zoomLabel.textContent = '100%';

  updateFileInfo();
  updateOutputInfo();
  if (els.appVersion && session.version) {
    els.appVersion.textContent = `v${session.version}`;
    els.appVersion.title = 'Versión de cbx2.0-tool';
  }
  populatePageSelect();
  updatePageChrome();
  updateSaveState();
  updateControls();
  if (!els.batchFolder.value && session.browseRoot) {
    els.batchFolder.value = session.browseRoot;
  }
  if (!state.batch.rtlInitialized) {
    els.batchRtl.checked = !!session.rtl;
    state.batch.rtlInitialized = true;
  }
  updateBatchControls();
  updateUpscaleControls('editor');
  updateGrayControls('editor');

  if (!session.comic || !session.pages.length) {
    state.page = null;
    showWelcome(true);
    renderPanelList();
    updateModeHint();
    return;
  }

  showWelcome(false);
  renderPanelList();
  const index = clamp(
    Number.isFinite(pageIndex) ? pageIndex : 0,
    0,
    session.pages.length - 1,
  );
  await loadPage(index);
}

function layoutPage() {
  if (!state.page) return;
  const width = state.page.width || 1;
  const height = state.page.height || 1;
  const viewportWidth = els.viewport.clientWidth || 900;
  const viewportHeight = els.viewport.clientHeight || 700;
  const availableWidth = Math.max(120, viewportWidth - 48);
  const availableHeight = Math.max(120, viewportHeight - 48);
  state.fitScale = Math.min(availableWidth / width, availableHeight / height);

  const displayWidth = Math.max(1, width * state.fitScale * state.zoom);
  const displayHeight = Math.max(1, height * state.fitScale * state.zoom);
  els.page.style.width = `${displayWidth}px`;
  els.page.style.height = `${displayHeight}px`;
  els.overlay.setAttribute('viewBox', `0 0 ${width} ${height}`);
  els.overlay.setAttribute('preserveAspectRatio', 'none');
  els.zoomLabel.textContent = `${Math.round(state.zoom * 100)}%`;
}

function handlePositions(panel) {
  const { x, y, w, h } = panel;
  return [
    { name: 'nw', x, y },
    { name: 'n', x: x + w / 2, y },
    { name: 'ne', x: x + w, y },
    { name: 'w', x, y: y + h / 2 },
    { name: 'e', x: x + w, y: y + h / 2 },
    { name: 'sw', x, y: y + h },
    { name: 's', x: x + w / 2, y: y + h },
    { name: 'se', x: x + w, y: y + h },
  ];
}

const CORNER_LABELS = {
  nw: 'superior izquierda',
  ne: 'superior derecha',
  sw: 'inferior izquierda',
  se: 'inferior derecha',
};

function rectFrom(a, b) {
  return {
    x: Math.min(a.x, b.x),
    y: Math.min(a.y, b.y),
    w: Math.abs(a.x - b.x),
    h: Math.abs(a.y - b.y),
  };
}

function currentPreview() {
  if (state.drag && state.drag.kind === 'draw') {
    return rectFrom(state.drag.anchor, state.drag.current || state.drag.anchor);
  }
  if (state.pendingDraw && state.hover) {
    return rectFrom(state.pendingDraw.anchor, state.hover);
  }
  return null;
}

function drawOverlay() {
  if (!state.page) {
    els.overlay.innerHTML = '';
    return;
  }
  const width = state.page.width || 1;
  const height = state.page.height || 1;
  const displayWidth = els.page.clientWidth || width;
  const unit = width / Math.max(1, displayWidth);

  const parts = [];
  state.page.panels.forEach((panel, index) => {
    const x = panel.x * width;
    const y = panel.y * height;
    const w = panel.w * width;
    const h = panel.h * height;
    const selected = index === state.selected;

    parts.push(
      `<rect class="panel${selected ? ' selected' : ''}" x="${x}" y="${y}" width="${w}" height="${h}" rx="${2 * unit}" />`,
    );

    const cornerRadius = (selected ? 3.2 : 2) * unit;
    const corners = [
      [x, y],
      [x + w, y],
      [x, y + h],
      [x + w, y + h],
    ];
    for (const [cx, cy] of corners) {
      parts.push(
        `<circle class="panel-corner${selected ? ' selected' : ''}" cx="${cx}" cy="${cy}" r="${cornerRadius}" />`,
      );
    }

    if (w > 30 * unit && h > 30 * unit) {
      const labelX = x + 12 * unit;
      const labelY = y + 12 * unit;
      parts.push(
        `<g><circle class="panel-label-bg" cx="${labelX}" cy="${labelY}" r="${9.5 * unit}" />` +
          `<text class="panel-label-text" x="${labelX}" y="${labelY}" font-size="${11 * unit}">${index + 1}</text></g>`,
      );
    }
  });

  if (state.selected >= 0 && state.page.panels[state.selected]) {
    const panel = state.page.panels[state.selected];
    const half = 4.4 * unit;
    for (const handle of handlePositions(panel)) {
      const hx = handle.x * width;
      const hy = handle.y * height;
      parts.push(
        `<rect class="handle" x="${hx - half}" y="${hy - half}" width="${half * 2}" height="${half * 2}" rx="${1.5 * unit}" />`,
      );
    }
    if (state.cornerTarget && state.cornerTarget.index === state.selected) {
      const target = handlePositions(panel).find(
        (handle) => handle.name === state.cornerTarget.corner,
      );
      if (target) {
        parts.push(
          `<circle class="corner-target" cx="${target.x * width}" cy="${target.y * height}" r="${8 * unit}" />`,
        );
      }
    }
  }

  const preview = currentPreview();
  if (preview) {
    parts.push(
      `<rect class="preview" x="${preview.x * width}" y="${preview.y * height}" width="${preview.w * width}" height="${preview.h * height}" rx="${2 * unit}" stroke-dasharray="${6 * unit} ${4 * unit}" />`,
    );
  }

  if (state.pendingDraw) {
    const anchor = state.pendingDraw.anchor;
    parts.push(
      `<circle class="preview-anchor" cx="${anchor.x * width}" cy="${anchor.y * height}" r="${5 * unit}" />`,
    );
  }

  els.overlay.innerHTML = parts.join('');
}

function eventPoint(event) {
  const rect = els.page.getBoundingClientRect();
  if (!rect.width || !rect.height) return { x: 0, y: 0 };
  return {
    x: clamp((event.clientX - rect.left) / rect.width, 0, 1),
    y: clamp((event.clientY - rect.top) / rect.height, 0, 1),
  };
}

function screenDistance(point, normalizedPoint) {
  const rect = els.page.getBoundingClientRect();
  return Math.hypot(
    (point.x - normalizedPoint.x) * rect.width,
    (point.y - normalizedPoint.y) * rect.height,
  );
}

function hitHandle(point) {
  if (state.selected < 0 || !state.page) return null;
  const panel = state.page.panels[state.selected];
  if (!panel) return null;
  let best = null;
  let bestDistance = 10;
  for (const handle of handlePositions(panel)) {
    const distance = screenDistance(point, handle);
    if (distance <= bestDistance) {
      bestDistance = distance;
      best = handle.name;
    }
  }
  return best;
}

function hitPanel(point) {
  if (!state.page) return null;
  const panels = state.page.panels;
  for (let index = panels.length - 1; index >= 0; index -= 1) {
    const panel = panels[index];
    if (
      point.x >= panel.x &&
      point.x <= panel.x + panel.w &&
      point.y >= panel.y &&
      point.y <= panel.y + panel.h
    ) {
      return index;
    }
  }
  return null;
}

function updateCursor(point) {
  if (!state.page) return;
  if (state.drag) return;
  if (state.pendingDraw || state.cornerTarget) {
    els.page.style.cursor = 'crosshair';
    return;
  }
  if (state.selected >= 0) {
    const handle = hitHandle(point);
    if (handle) {
      const cursors = {
        nw: 'nwse-resize',
        n: 'ns-resize',
        ne: 'nesw-resize',
        e: 'ew-resize',
        se: 'nwse-resize',
        s: 'ns-resize',
        sw: 'nesw-resize',
        w: 'ew-resize',
      };
      els.page.style.cursor = cursors[handle] || 'default';
      return;
    }
  }
  if (hitPanel(point) !== null) {
    els.page.style.cursor = 'move';
    return;
  }
  if (state.selected >= 0 || state.forceRedraw !== null) {
    els.page.style.cursor = 'crosshair';
    return;
  }
  els.page.style.cursor = 'default';
}

function beginDrag(drag) {
  state.drag = drag;
  if (drag.kind === 'draw') els.page.style.cursor = 'crosshair';
  drawOverlay();
}

function resizePanel(panel, handle, point) {
  const before = { ...panel };
  let left = panel.x;
  let top = panel.y;
  let right = panel.x + panel.w;
  let bottom = panel.y + panel.h;
  const x = clamp(point.x, 0, 1);
  const y = clamp(point.y, 0, 1);
  const hasWest = handle.includes('w');
  const hasEast = handle.includes('e');
  const hasNorth = handle.includes('n');
  const hasSouth = handle.includes('s');

  if (hasWest) left = Math.min(x, right - MIN_PANEL);
  if (hasEast) right = Math.max(x, left + MIN_PANEL);
  if (hasNorth) top = Math.min(y, bottom - MIN_PANEL);
  if (hasSouth) bottom = Math.max(y, top + MIN_PANEL);

  left = clamp(left, 0, 1);
  top = clamp(top, 0, 1);
  right = clamp(right, 0, 1);
  bottom = clamp(bottom, 0, 1);
  if (right - left < MIN_PANEL || bottom - top < MIN_PANEL) return false;

  panel.x = left;
  panel.y = top;
  panel.w = right - left;
  panel.h = bottom - top;
  return (
    before.x !== panel.x ||
    before.y !== panel.y ||
    before.w !== panel.w ||
    before.h !== panel.h
  );
}

function onPointerDown(event) {
  if (event.button !== 0 || !state.page || state.saveInFlight || state.detecting) return;
  const point = eventPoint(event);
  event.preventDefault();
  if (els.page.setPointerCapture) els.page.setPointerCapture(event.pointerId);

  if (state.pendingDraw) {
    beginDrag({
      kind: 'draw',
      target: state.pendingDraw.target,
      anchor: state.pendingDraw.anchor,
      current: point,
      moved: false,
      fromPending: true,
      historyBefore: copyPanels(state.page.panels),
      historyPushed: false,
    });
    state.pendingDraw = null;
    return;
  }

  if (state.forceRedraw !== null) {
    const target = state.forceRedraw;
    state.forceRedraw = null;
    if (target !== 'new') state.selected = target;
    beginDrag({
      kind: 'draw',
      target,
      anchor: point,
      current: point,
      moved: false,
      fromPending: false,
      armOnClick: true,
      historyBefore: copyPanels(state.page.panels),
      historyPushed: false,
    });
    updateModeHint();
    return;
  }

  if (state.cornerTarget) {
    const target = state.cornerTarget;
    state.cornerTarget = null;
    if (!state.page.panels[target.index]) {
      updateModeHint();
      return;
    }
    state.selected = target.index;
    beginDrag({
      kind: 'corner',
      index: target.index,
      corner: target.corner,
      start: point,
      original: { ...state.page.panels[target.index] },
      historyBefore: copyPanels(state.page.panels),
      historyPushed: false,
      mutated: false,
    });
    const panel = state.page.panels[target.index];
    if (panel && resizePanel(panel, target.corner, point)) {
      ensureHistory(state.drag);
      state.drag.mutated = true;
      markDirty();
      updatePanelValues(target.index);
      drawOverlay();
    }
    updateModeHint();
    return;
  }

  if (state.selected >= 0) {
    const handle = hitHandle(point);
    if (handle) {
      beginDrag({
        kind: 'resize',
        handle,
        index: state.selected,
        start: point,
        original: { ...state.page.panels[state.selected] },
        historyBefore: copyPanels(state.page.panels),
        historyPushed: false,
        mutated: false,
      });
      return;
    }
  }

  const hit = hitPanel(point);
  if (hit !== null) {
    if (hit !== state.selected) selectPanel(hit);
    beginDrag({
      kind: 'move',
      index: hit,
      start: point,
      original: { ...state.page.panels[hit] },
      historyBefore: copyPanels(state.page.panels),
      historyPushed: false,
      mutated: false,
    });
    return;
  }

  if (state.selected >= 0) {
    beginDrag({
      kind: 'draw',
      target: state.selected,
      anchor: point,
      current: point,
      moved: false,
      fromPending: false,
      armOnClick: true,
      historyBefore: copyPanels(state.page.panels),
      historyPushed: false,
    });
    updateModeHint();
    return;
  }

  selectPanel(-1);
}

function onPointerMove(event) {
  const point = eventPoint(event);
  if (!state.drag && state.pendingDraw) {
    state.hover = point;
    drawOverlay();
    return;
  }
  if (!state.drag) {
    updateCursor(point);
    return;
  }

  const drag = state.drag;
  if (drag.kind === 'draw') {
    drag.current = point;
    const preview = rectFrom(drag.anchor, point);
    const rect = els.page.getBoundingClientRect();
    if (preview.w * rect.width > 3 || preview.h * rect.height > 3) {
      drag.moved = true;
    }
    drawOverlay();
    return;
  }

  if (drag.kind === 'move') {
    const panel = state.page.panels[drag.index];
    if (!panel) return;
    const dx = point.x - drag.start.x;
    const dy = point.y - drag.start.y;
    const rect = els.page.getBoundingClientRect();
    if (Math.abs(dx) * rect.width <= 2 && Math.abs(dy) * rect.height <= 2) return;
    ensureHistory(drag);
    const nextX = clamp(drag.original.x + dx, 0, 1 - drag.original.w);
    const nextY = clamp(drag.original.y + dy, 0, 1 - drag.original.h);
    if (nextX !== panel.x || nextY !== panel.y) {
      panel.x = nextX;
      panel.y = nextY;
      drag.mutated = true;
      markDirty();
      updatePanelValues(drag.index);
      drawOverlay();
    }
    return;
  }

  if (drag.kind === 'resize' || drag.kind === 'corner') {
    const panel = state.page.panels[drag.index];
    if (!panel) return;
    ensureHistory(drag);
    const handle = drag.kind === 'corner' ? drag.corner : drag.handle;
    if (resizePanel(panel, handle, point)) {
      drag.mutated = true;
      markDirty();
      updatePanelValues(drag.index);
      drawOverlay();
    }
  }
}

function commitDraw(target, rect, drag) {
  let x = clamp(rect.x, 0, 1);
  let y = clamp(rect.y, 0, 1);
  let w = clamp(rect.w, 0, 1 - x);
  let h = clamp(rect.h, 0, 1 - y);
  if (w < MIN_PANEL || h < MIN_PANEL) {
    state.pendingDraw = null;
    updateModeHint();
    drawOverlay();
    return;
  }

  const panel = {
    x: round(x),
    y: round(y),
    w: round(w),
    h: round(h),
  };

  if (drag && !drag.historyPushed) {
    pushHistory(drag.historyBefore);
    drag.historyPushed = true;
  } else {
    pushHistory(copyPanels(state.page.panels));
  }

  if (target === 'new') {
    state.page.panels.push(panel);
    state.selected = state.page.panels.length - 1;
  } else if (typeof target === 'number' && state.page.panels[target]) {
    state.page.panels[target] = panel;
    state.selected = target;
  } else {
    state.page.panels.push(panel);
    state.selected = state.page.panels.length - 1;
  }

  state.pendingDraw = null;
  state.forceRedraw = null;
  markDirty();
  renderPanelList();
  drawOverlay();
  updateModeHint();
}

function onPointerUp(event) {
  const drag = state.drag;
  if (!drag) return;
  state.drag = null;
  if (els.page.releasePointerCapture && els.page.hasPointerCapture?.(event.pointerId)) {
    els.page.releasePointerCapture(event.pointerId);
  }

  if (drag.kind === 'draw') {
    if (drag.moved || drag.fromPending) {
      commitDraw(drag.target, rectFrom(drag.anchor, drag.current || drag.anchor), drag);
    } else if (drag.armOnClick) {
      state.pendingDraw = { target: drag.target, anchor: drag.anchor };
      showToast('Haz clic en la esquina opuesta del panel. Esc para cancelar.', 'info', 3200);
    }
  } else if (
    (drag.kind === 'move' || drag.kind === 'resize' || drag.kind === 'corner') &&
    drag.mutated
  ) {
    if (state.page.panels[drag.index]) {
      const panel = state.page.panels[drag.index];
      panel.x = round(clamp(panel.x, 0, 1 - panel.w));
      panel.y = round(clamp(panel.y, 0, 1 - panel.h));
      panel.w = round(clamp(panel.w, MIN_PANEL, 1 - panel.x));
      panel.h = round(clamp(panel.h, MIN_PANEL, 1 - panel.y));
    }
    renderPanelList();
    markDirty();
  } else if (drag.kind === 'corner') {
    renderPanelList();
  }

  state.hover = null;
  updateModeHint();
  drawOverlay();
  updateCursor(eventPoint(event));
}

function onPointerCancel() {
  if (!state.drag) return;
  state.drag = null;
  state.hover = null;
  drawOverlay();
  updateModeHint();
}

function pixelHint(panel) {
  if (!state.page) return '';
  const width = state.page.width;
  const height = state.page.height;
  return (
    `x=${Math.round(panel.x * width)} px · y=${Math.round(panel.y * height)} px · ` +
    `${Math.round(panel.w * width)}×${Math.round(panel.h * height)} px`
  );
}

function updateCardHints(card, index) {
  const panel = state.page.panels[index];
  if (!panel || !card) return;
  const size = card.querySelector('.panel-size');
  if (size) size.textContent = `${pct(panel.w)} × ${pct(panel.h)}`;
  const pixels = card.querySelector('.panel-pixels');
  if (pixels) pixels.textContent = pixelHint(panel);
}

function updatePanelValues(index) {
  const card = els.panelList.querySelector(`[data-index="${index}"]`);
  if (!card) return;
  const panel = state.page.panels[index];
  if (!panel) return;
  for (const field of ['x', 'y', 'w', 'h']) {
    const input = card.querySelector(`input[data-field="${field}"]`);
    if (input && document.activeElement !== input) input.value = fmt(panel[field]);
  }
  updateCardHints(card, index);
}

function setPanelField(index, field, value) {
  const panel = state.page.panels[index];
  if (!panel) return;
  const v = clamp(value, 0, 1);
  if (field === 'x') panel.x = clamp(v, 0, 1 - panel.w);
  else if (field === 'y') panel.y = clamp(v, 0, 1 - panel.h);
  else if (field === 'w') panel.w = clamp(v, MIN_PANEL, 1 - panel.x);
  else if (field === 'h') panel.h = clamp(v, MIN_PANEL, 1 - panel.y);
  panel.x = round(panel.x);
  panel.y = round(panel.y);
  panel.w = round(panel.w);
  panel.h = round(panel.h);
  markDirty();
}

function selectPanel(index) {
  if (!state.page) return;
  state.selected =
    index >= 0 && index < state.page.panels.length ? index : -1;
  state.forceRedraw = null;
  state.pendingDraw = null;
  state.cornerTarget = null;
  renderPanelList();
  drawOverlay();
  updateModeHint();
}

function handlePanelAction(action, index) {
  const panels = state.page.panels;
  if (!panels[index] && action !== 'add') return;

  if (action === 'redraw') {
    state.selected = index;
    state.forceRedraw = index;
    state.pendingDraw = null;
    state.cornerTarget = null;
    renderPanelList();
    drawOverlay();
    updateModeHint();
    showToast('Haz clic o arrastra sobre la imagen para redibujar el panel.', 'info', 3000);
    return;
  }

  if (action === 'duplicate') {
    withHistory(() => {
      const source = panels[index];
      const copy = { ...source };
      copy.x = round(clamp(source.x + 0.02, 0, 1 - source.w));
      copy.y = round(clamp(source.y + 0.02, 0, 1 - source.h));
      panels.splice(index + 1, 0, copy);
      state.selected = index + 1;
      markDirty();
    });
    renderPanelList();
    drawOverlay();
    updateModeHint();
    return;
  }

  if (action === 'delete') {
    withHistory(() => {
      panels.splice(index, 1);
      state.selected = Math.min(index, panels.length - 1);
      markDirty();
    });
    renderPanelList();
    drawOverlay();
    updateModeHint();
  }
}

function moveSelectedPanel(direction) {
  if (!state.page) return;
  const panels = state.page.panels;
  const index = state.selected;
  if (index < 0 || !panels[index]) return;
  const target = direction === 'up' ? index - 1 : index + 1;
  if (target < 0 || target >= panels.length) return;

  withHistory(() => {
    const [panel] = panels.splice(index, 1);
    panels.splice(target, 0, panel);
    state.selected = target;
    markDirty();
  });
  renderPanelList();
  drawOverlay();
  updateModeHint();
  updateControls();
}

function addPanel() {
  if (!state.page) return;
  withHistory(() => {
    const panel = { x: 0.34, y: 0.34, w: 0.32, h: 0.32 };
    state.page.panels.push(panel);
    state.selected = state.page.panels.length - 1;
    markDirty();
  });
  renderPanelList();
  drawOverlay();
  updateModeHint();
  showToast('Panel añadido. Ajusta sus valores o redibújalo.', 'info', 2600);
}

function drawNewHandle() {
  if (!state.page) return;
  state.selected = -1;
  state.forceRedraw = 'new';
  state.pendingDraw = null;
  state.cornerTarget = null;
  renderPanelList();
  drawOverlay();
  updateModeHint();
  showToast('Haz clic y arrastra sobre la imagen para dibujar un panel nuevo.', 'info', 3200);
}

function armCorner(index, corner) {
  if (!state.page || !state.page.panels[index]) return;
  state.selected = index;
  state.cornerTarget = { index, corner };
  state.pendingDraw = null;
  state.forceRedraw = null;
  renderPanelList();
  drawOverlay();
  updateModeHint();
  showToast(
    `Haz clic en la imagen para colocar la esquina ${CORNER_LABELS[corner] || ''}.`,
    'info',
    3200,
  );
}

function renderPanelList() {
  updateOrderControls();
  if (!state.page) {
    if (!state.session?.comic) {
      els.panelSummary.textContent = 'Sin cómic';
      els.panelList.innerHTML = `
        <div class="empty-state">
          <p>No hay ningún cómic abierto.</p>
          <p class="muted">Usa el explorador para cargar un CBZ, CBR, ZIP, RAR o PDF.</p>
          <div class="empty-actions">
            <button class="btn secondary" type="button" data-empty-open>Abrir cómic…</button>
          </div>
        </div>`;
      const openButton = els.panelList.querySelector('[data-empty-open]');
      if (openButton) openButton.addEventListener('click', () => openFileDialog('open'));
    } else {
      els.panelSummary.textContent = 'Cargando…';
      els.panelList.innerHTML = '';
    }
    return;
  }
  const panels = state.page.panels;
  const scrollTop = els.panelList.scrollTop;
  els.panelSummary.textContent = `${panels.length} panel${panels.length === 1 ? '' : 'es'} · orden de lectura`;
  els.panelList.innerHTML = '';

  if (panels.length === 0) {
    const empty = document.createElement('div');
    empty.className = 'empty-state';
    empty.innerHTML = `
      <p>Esta página no tiene paneles.</p>
      <p class="muted">Añade uno a mano para empezar.</p>
      <div class="empty-actions">
        <button class="btn secondary" data-empty-action="add">Añadir panel</button>
      </div>`;
    empty
      .querySelector('[data-empty-action="add"]')
      .addEventListener('click', addPanel);
    els.panelList.appendChild(empty);
    return;
  }

  panels.forEach((panel, index) => {
    const card = document.createElement('article');
    card.className = `panel-card${index === state.selected ? ' selected' : ''}`;
    card.dataset.index = String(index);
    const cornerRow =
      index === state.selected
        ? `<div class="panel-corners">
            <span class="corners-label">Esquinas</span>
            ${[
              ['nw', '↖', 'superior izquierda'],
              ['ne', '↗', 'superior derecha'],
              ['sw', '↙', 'inferior izquierda'],
              ['se', '↘', 'inferior derecha'],
            ]
              .map(
                ([corner, glyph, label]) =>
                  `<button type="button" class="corner-btn${
                    state.cornerTarget?.index === index &&
                    state.cornerTarget?.corner === corner
                      ? ' active'
                      : ''
                  }" data-corner="${corner}" title="Colocar la esquina ${label}">${glyph}</button>`,
              )
              .join('')}
          </div>`
        : '';
    card.innerHTML = `
      <div class="panel-card-head">
        <button type="button" class="panel-select" title="Seleccionar panel ${index + 1}">
          <span class="panel-badge">${index + 1}</span>
          <span class="panel-title">Panel ${index + 1}</span>
          <span class="panel-size">${pct(panel.w)} × ${pct(panel.h)}</span>
        </button>
        <div class="panel-actions">
          <button type="button" class="mini-btn" data-action="redraw" title="Redibujar en la imagen">✎</button>
          <button type="button" class="mini-btn" data-action="duplicate" title="Duplicar panel">⧉</button>
          <button type="button" class="mini-btn danger" data-action="delete" title="Eliminar panel">×</button>
        </div>
      </div>
      <div class="panel-values">
        ${['x', 'y', 'w', 'h']
          .map(
            (field) => `
          <label class="value-field">
            <span>${field.toUpperCase()}</span>
            <input type="number" min="0" max="1" step="0.0001" value="${fmt(panel[field])}" data-field="${field}" inputmode="decimal">
          </label>`,
          )
          .join('')}
      </div>
      ${cornerRow}
      <div class="panel-pixels">${pixelHint(panel)}</div>`;

    card.querySelector('.panel-select').addEventListener('click', () => {
      selectPanel(index);
    });
    card.addEventListener('click', (event) => {
      if (!event.target.closest('input, button')) selectPanel(index);
    });
    card.querySelectorAll('[data-action]').forEach((button) => {
      button.addEventListener('click', (event) => {
        event.stopPropagation();
        handlePanelAction(button.dataset.action, index);
      });
    });
    card.querySelectorAll('[data-corner]').forEach((button) => {
      button.addEventListener('click', (event) => {
        event.stopPropagation();
        armCorner(index, button.dataset.corner);
      });
    });
    card.querySelectorAll('input[data-field]').forEach((input) => {
      let before = null;
      const commit = () => {
        const current = state.page.panels[index];
        if (!current) return;
        if (before && JSON.stringify(before) !== JSON.stringify(state.page.panels)) {
          pushHistory(before);
          markDirty();
        }
        before = null;
        input.value = fmt(current[input.dataset.field]);
        updateCardHints(card, index);
      };
      input.addEventListener('focus', () => {
        before = copyPanels(state.page.panels);
      });
      input.addEventListener('input', () => {
        const value = Number.parseFloat(input.value);
        if (!Number.isFinite(value)) return;
        setPanelField(index, input.dataset.field, value);
        updateCardHints(card, index);
        drawOverlay();
      });
      input.addEventListener('change', commit);
      input.addEventListener('blur', commit);
    });

    els.panelList.appendChild(card);
  });
  els.panelList.scrollTop = scrollTop;
}

/* ------------------------------------------------------------------ */
/* File browser                                                       */
/* ------------------------------------------------------------------ */

function dirname(value) {
  const text = String(value || '');
  const index = Math.max(text.lastIndexOf('/'), text.lastIndexOf('\\'));
  if (index < 0) return text;
  let parent = text.slice(0, index);
  if (/^[A-Za-z]:$/.test(parent)) parent += '\\';
  return parent || '/';
}

function joinPath(directory, name) {
  if (!directory) return name;
  const separator =
    state.fileDialog.data?.separator ||
    (directory.includes('\\') && !directory.includes('/') ? '\\' : '/');
  if (directory.endsWith('/') || directory.endsWith('\\')) {
    return directory + name;
  }
  return directory + separator + name;
}

function formatBytes(value) {
  if (!Number.isFinite(value) || value <= 0) return '—';
  const units = ['B', 'KB', 'MB', 'GB'];
  let size = value;
  let unit = 0;
  while (size >= 1024 && unit < units.length - 1) {
    size /= 1024;
    unit += 1;
  }
  const digits = size >= 10 || unit === 0 ? 0 : 1;
  return `${size.toFixed(digits)} ${units[unit]}`;
}

function formatDate(value) {
  if (!value) return '—';
  try {
    return new Date(value * 1000).toLocaleString(undefined, {
      dateStyle: 'short',
      timeStyle: 'short',
    });
  } catch (_) {
    return new Date(value * 1000).toLocaleString();
  }
}

function setFileDialogBusy(busy, label = '') {
  const dialog = state.fileDialog;
  dialog.busy = busy;
  dialog.busyLabel = busy ? label : '';
  els.fileCancel.disabled = busy;
  els.fileModalClose.disabled = busy;
  els.btnBrowseHome.disabled = busy;
  els.btnBrowseUp.disabled = busy || !dialog.data?.parent;
  els.btnBrowseGo.disabled = busy;
  updateFileDialogButtons();
}

function updateFileDialogButtons() {
  const dialog = state.fileDialog;
  const name = els.fileName.value.trim();
  let enabled = false;
  if (!dialog.busy && dialog.data) {
    if (dialog.mode === 'open') {
      enabled = !!dialog.selected;
    } else if (dialog.mode === 'folder') {
      enabled = true;
    } else {
      enabled = !!(state.session?.comic && name);
    }
  }
  els.fileConfirm.disabled = !enabled;
  els.fileConfirm.textContent = dialog.busy
    ? dialog.busyLabel || 'Procesando…'
    : dialog.mode === 'open'
      ? 'Abrir'
      : dialog.mode === 'folder'
        ? 'Usar esta carpeta'
        : 'Exportar';
  els.btnBrowseUp.disabled = dialog.busy || !dialog.data?.parent;
}

function renderFileList() {
  const dialog = state.fileDialog;
  const data = dialog.data;
  els.fileList.innerHTML = '';
  if (!data) return;
  if (!data.entries.length) {
    const empty = document.createElement('div');
    empty.className = 'file-empty';
    empty.textContent = 'Carpeta vacía o sin archivos compatibles.';
    els.fileList.appendChild(empty);
    return;
  }

  data.entries.forEach((entry) => {
    const row = document.createElement('button');
    row.type = 'button';
    row.className = `file-row ${entry.type}`;
    row.dataset.name = entry.name;
    if (entry.type === 'file' && entry.name === dialog.selected) {
      row.classList.add('selected');
    }
    row.title = entry.path;

    const nameCell = document.createElement('span');
    nameCell.className = 'file-name-cell';
    const icon = document.createElement('span');
    icon.className = 'file-icon';
    icon.textContent = entry.type === 'dir' ? '📁' : '📄';
    const label = document.createElement('span');
    label.className = 'file-name';
    label.textContent = entry.name;
    nameCell.append(icon, label);

    const size = document.createElement('span');
    size.className = 'file-size';
    size.textContent = entry.type === 'dir' ? '—' : formatBytes(entry.size);

    const modified = document.createElement('span');
    modified.className = 'file-date';
    modified.textContent = formatDate(entry.modified);

    row.append(nameCell, size, modified);
    row.addEventListener('click', () => {
      if (dialog.busy) return;
      if (entry.type === 'dir') {
        loadBrowse(entry.path);
        return;
      }
      dialog.selected = entry.name;
      if (dialog.mode === 'save') els.fileName.value = entry.name;
      els.fileList.querySelectorAll('.file-row').forEach((item) => {
        item.classList.toggle('selected', item.dataset.name === entry.name);
      });
      updateFileDialogButtons();
    });
    row.addEventListener('dblclick', () => {
      if (dialog.busy || entry.type === 'dir') return;
      if (dialog.mode === 'open') {
        openSelectedComic();
      } else {
        els.fileName.value = entry.name;
        exportToSelectedPath();
      }
    });
    els.fileList.appendChild(row);
  });
  updateFileDialogButtons();
}

async function loadBrowse(path, options = {}) {
  const dialog = state.fileDialog;
  setFileDialogBusy(true, 'Cargando…');
  els.fileStatus.textContent = 'Cargando…';
  try {
    const params = new URLSearchParams();
    if (path) params.set('path', path);
    params.set('mode', dialog.mode);
    if (els.showHidden.checked) params.set('hidden', '1');
    const data = await api(`/api/browse?${params.toString()}`);
    dialog.data = data;
    dialog.selected =
      options.selectName ||
      data.selected ||
      null;
    els.pathInput.value = data.path;
    renderFileList();
    const count = data.entries.length;
    els.fileStatus.textContent = `${count} elemento${count === 1 ? '' : 's'}${
      data.truncated ? ' · lista truncada' : ''
    }`;
  } catch (error) {
    dialog.data = null;
    dialog.selected = null;
    els.fileList.innerHTML = '';
    const message = document.createElement('div');
    message.className = 'file-empty';
    message.textContent = error.message;
    els.fileList.appendChild(message);
    els.fileStatus.textContent = error.message;
  } finally {
    setFileDialogBusy(false);
  }
}

function openFileDialog(mode, pick = null) {
  if (state.saveInFlight || state.detecting) return;
  if (mode === 'save' && !state.session?.comic) {
    showToast('Abre un cómic antes de exportar.', 'error', 3000);
    return;
  }
  const dialog = state.fileDialog;
  dialog.mode = mode;
  dialog.pick = pick;
  dialog.data = null;
  dialog.selected = null;
  dialog.busy = false;
  dialog.busyLabel = '';
  els.fileModal.hidden = false;
  els.fileModalTitle.textContent =
    mode === 'open'
      ? 'Abrir cómic'
      : mode === 'folder'
        ? 'Elegir carpeta'
        : 'Exportar cómic';
  els.fileModalSubtitle.textContent =
    mode === 'open'
      ? 'Selecciona un archivo CBZ, CBR, ZIP, RAR o PDF.'
      : mode === 'folder'
        ? pick === 'batchOutput'
          ? 'Navega hasta la carpeta donde guardar las salidas del lote.'
          : pick && pick.startsWith('upscale:')
            ? 'Navega hasta la carpeta que contiene el modelo (ejecutable + models/).'
            : 'Navega hasta la carpeta que contiene los cómics.'
        : 'Elige la carpeta de destino y el nombre del archivo de salida.';
  els.fileNameRow.hidden = mode !== 'save';
  els.fileStatus.textContent = '';
  els.fileList.innerHTML = '';
  els.pathInput.value = '';
  els.fileCancel.disabled = false;
  els.fileModalClose.disabled = false;

  if (mode === 'save') {
    const session = state.session;
    let name = session?.output ? basename(session.output) : 'comic.edited.cbz';
    if (!name) name = 'comic.edited.cbz';
    els.fileName.value = name;
    els.fileName.focus();
    els.fileName.select();
  }

  let start;
  if (mode === 'save' && state.session?.output) {
    start = dirname(state.session.output);
  } else if (mode === 'folder' && pick === 'batchOutput') {
    start =
      els.batchOutputDir.value.trim() ||
      els.batchFolder.value.trim() ||
      state.session?.browseRoot ||
      null;
  } else if (mode === 'folder' && pick && pick.startsWith('upscale:')) {
    const kind = pick.split(':')[1];
    const group = state.upscale[kind];
    start =
      group?.els?.modelDir.value.trim() ||
      group?.model?.suggestedDir ||
      state.session?.browseRoot ||
      null;
  } else if (mode === 'folder') {
    start =
      els.batchFolder.value.trim() ||
      state.session?.browseRoot ||
      null;
  } else {
    start =
      state.session?.browseRoot ||
      (state.session?.source ? dirname(state.session.source) : null);
  }
  loadBrowse(start);
}

function closeFileDialog(force = false) {
  if (state.fileDialog.busy && !force) return;
  els.fileModal.hidden = true;
  state.fileDialog.data = null;
  state.fileDialog.selected = null;
  state.fileDialog.busy = false;
  state.fileDialog.busyLabel = '';
}

async function openSelectedComic() {
  const dialog = state.fileDialog;
  const data = dialog.data;
  if (!data || !dialog.selected) return;
  const entry = data.entries.find(
    (item) => item.type === 'file' && item.name === dialog.selected,
  );
  const path = entry ? entry.path : joinPath(data.path, dialog.selected);

  if (state.dirtyPages.size) {
    try {
      await flushSync();
    } catch (error) {
      showToast(`No se pudo guardar la sesión antes de abrir: ${error.message}`, 'error', 5000);
      return;
    }
  }
  closeFileDialog(true);
  showReadingOrder(path);
}

function showReadingOrder(path) {
  state.pendingOpenPath = path;
  els.readingOrderModal.hidden = false;
}

function hideReadingOrder() {
  state.pendingOpenPath = null;
  els.readingOrderModal.hidden = true;
}

async function openWithReadingOrder(rtl) {
  const path = state.pendingOpenPath;
  if (!path) return;
  els.readingOrderModal.hidden = true;
  state.pendingOpenPath = null;
  try {
    const session = await api('/api/open', {
      method: 'POST',
      body: { path, rtl },
    });
    await applyDetectedSession(session, {
      notify: `Abierto ${session.comic} (${
        rtl ? 'manga, derecha a izquierda' : 'izquierda a derecha'
      })`,
    });
  } catch (error) {
    showToast(`No se pudo abrir: ${error.message}`, 'error', 6000);
  }
}

async function exportToSelectedPath() {
  const dialog = state.fileDialog;
  const data = dialog.data;
  if (!data) return;
  let name = els.fileName.value.trim();
  if (!name) {
    showToast('Escribe un nombre de archivo.', 'error', 2600);
    return;
  }
  if (/[\\/]/.test(name)) {
    showToast('El nombre no puede contener separadores de carpeta.', 'error', 3200);
    return;
  }
  if (!/\.(cbz|zip)$/i.test(name)) {
    if (/\.[^./\\]+$/.test(name)) {
      showToast('La extensión del archivo debe ser .cbz o .zip.', 'error', 3200);
      return;
    }
    name += '.cbz';
  }
  els.fileName.value = name;
  const path = joinPath(data.path, name);

  setFileDialogBusy(true, 'Exportando…');
  const result = await save({ path, force: true, fromDialog: true });
  if (result?.cancelled) {
    els.fileStatus.textContent = 'Exportación cancelada.';
    setFileDialogBusy(false);
    return;
  }
  if (result?.error) {
    els.fileStatus.textContent = 'No se pudo exportar.';
    setFileDialogBusy(false);
    return;
  }
  closeFileDialog(true);
}

function fileDialogConfirm() {
  if (state.fileDialog.mode === 'open') openSelectedComic();
  else if (state.fileDialog.mode === 'folder') chooseFolder();
  else exportToSelectedPath();
}

function markDirty() {
  if (!state.page) return;
  state.dirtyPages.add(state.pageIndex);
  updateSaveState();
  scheduleSync(state.pageIndex);
}

async function syncPage(index) {
  const page = state.cache.get(index);
  if (!page) return;
  await api(`/api/page/${index}`, {
    method: 'PUT',
    body: { panels: page.panels.map((panel) => ({ ...panel })) },
  });
}

function scheduleSync(index) {
  const previous = state.timers.get(index);
  if (previous) clearTimeout(previous);
  const timer = setTimeout(() => {
    state.timers.delete(index);
    if (!state.dirtyPages.has(index)) return;
    syncPage(index).catch((error) => {
      console.error(error);
      showToast(`No se pudo sincronizar el borrador: ${error.message}`, 'error', 5000);
    });
  }, 450);
  state.timers.set(index, timer);
}

function flushDraftsOnHide() {
  if (state.session?.comic) {
    try {
      fetch('/api/session/view', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Editor': 'cbxy' },
        body: JSON.stringify({ pageIndex: state.pageIndex }),
        keepalive: true,
      }).catch(() => {});
    } catch (_) {
      // Ignore: the page is already leaving.
    }
  }
  for (const index of state.dirtyPages) {
    const page = state.cache.get(index);
    if (!page) continue;
    try {
      fetch(`/api/page/${index}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json', 'X-Editor': 'cbxy' },
        body: JSON.stringify({
          panels: page.panels.map((panel) => ({ ...panel })),
        }),
        keepalive: true,
      }).catch(() => {});
    } catch (_) {
      // Leaving the page must never be blocked by persistence errors.
    }
  }
}

async function flushSync() {
  const jobs = [];
  for (const index of [...state.dirtyPages]) {
    const timer = state.timers.get(index);
    if (timer) {
      clearTimeout(timer);
      state.timers.delete(index);
    }
    const page = state.cache.get(index);
    if (page) {
      jobs.push(
        api(`/api/page/${index}`, {
          method: 'PUT',
          body: { panels: page.panels.map((panel) => ({ ...panel })) },
        }),
      );
    }
  }
  await Promise.all(jobs);
}

async function save(options = {}) {
  const path = options.path || null;
  const fromDialog = Boolean(options.fromDialog);
  const force = Boolean(options.force);
  let overwrite = Boolean(options.overwrite);

  if (state.saveInFlight) return { cancelled: false };
  if (state.detecting) return { cancelled: false };
  if (state.dirtyPages.size === 0 && !path) {
    showToast('No hay cambios que guardar.', 'info', 2000);
    return { cancelled: false };
  }

  state.saveInFlight = true;
  updateSaveState();
  if (!fromDialog) els.btnSave.textContent = 'Guardando…';
  try {
    await flushSync();
    let result;
    try {
      result = await api('/api/save', {
        method: 'POST',
        body: { path, overwrite, force },
      });
    } catch (error) {
      if (error.status === 409 && error.data?.exists && !overwrite) {
        const targetName = basename(error.data.path || path || '');
        const replace = window.confirm(
          `Ya existe ${targetName}. ¿Quieres reemplazarlo?`,
        );
        if (!replace) return { cancelled: true };
        overwrite = true;
        result = await api('/api/save', {
          method: 'POST',
          body: { path, overwrite: true, force },
        });
      } else {
        throw error;
      }
    }

    state.dirtyPages.clear();
    for (const timer of state.timers.values()) clearTimeout(timer);
    state.timers.clear();
    state.session = await api('/api/session');
    updateFileInfo();
    updateOutputInfo();
    updateSaveState();
    updateControls();
    showToast(
      `${fromDialog ? 'Exportado' : 'Guardado'} en ${basename(result.output)}`,
      'success',
      4200,
    );

    try {
      const page = await api(`/api/page/${state.pageIndex}`);
      state.cache.set(state.pageIndex, page);
      state.page = page;
      state.selected = clamp(state.selected, -1, page.panels.length - 1);
      renderPanelList();
      drawOverlay();
      updatePageChrome();
      updateModeHint();
    } catch (_) {
      /* keep the local copy if the refresh fails */
    }
    return result;
  } catch (error) {
    showToast(
      `${fromDialog ? 'No se pudo exportar' : 'No se pudo guardar'}: ${error.message}`,
      'error',
      7000,
    );
    return { cancelled: false, error };
  } finally {
    state.saveInFlight = false;
    if (!fromDialog) els.btnSave.textContent = 'Guardar';
    updateSaveState();
    updateControls();
  }
}

async function resetPage() {
  if (!state.page) return;
  if (!window.confirm('¿Descartar los cambios de esta página?')) return;
  try {
    const page = await api(`/api/page/${state.pageIndex}/reset`, {
      method: 'POST',
      body: {},
    });
    state.cache.set(state.pageIndex, page);
    state.page = page;
    state.selected = page.panels.length ? 0 : -1;
    state.pendingDraw = null;
    state.forceRedraw = null;
    state.history.delete(state.pageIndex);
    state.dirtyPages.delete(state.pageIndex);
    const timer = state.timers.get(state.pageIndex);
    if (timer) clearTimeout(timer);
    state.timers.delete(state.pageIndex);
    updateSaveState();
    renderPanelList();
    drawOverlay();
    updatePageChrome();
    updateModeHint();
    showToast('Página restablecida desde el archivo.', 'success', 2600);
  } catch (error) {
    showToast(`No se pudo restablecer: ${error.message}`, 'error', 5000);
  }
}

function detectionInProgress(detection) {
  return !!detection && detection.state === 'running';
}

function updateDetectionOverlay(detection) {
  const total = detection?.total || 0;
  const finished = Math.min(detection?.finished || 0, total || Infinity);
  const percent = total ? Math.round((finished / total) * 100) : 0;
  els.detectProgressBar.style.width = `${percent}%`;
  if (detection?.current) {
    els.detectDetail.textContent = `Procesando la página ${detection.current}…`;
  } else if (detection?.state === 'running') {
    els.detectDetail.textContent = 'Cargando el modelo de detección…';
  }
  const parts = total ? [`${finished} / ${total} pendientes`] : ['Preparando…'];
  if (detection?.skipped) {
    parts.push(
      `${detection.skipped} página${detection.skipped === 1 ? '' : 's'} con metadata existente`,
    );
  }
  if (detection?.panels) parts.push(`${detection.panels} paneles`);
  els.detectCount.textContent = parts.join(' · ');
}

function showDetectionOverlay(show, detection = null) {
  state.detecting = !!show;
  els.detectOverlay.hidden = !show;
  if (show) {
    updateDetectionOverlay(detection);
  } else {
    state.detection.token += 1;
    if (state.detection.timer) {
      clearTimeout(state.detection.timer);
      state.detection.timer = null;
    }
  }
  updateControls();
}

function pause(ms) {
  return new Promise((resolve) => {
    state.detection.timer = setTimeout(() => {
      state.detection.timer = null;
      resolve();
    }, ms);
  });
}

async function waitForDetection(detection) {
  const token = ++state.detection.token;
  let current = detection;
  updateDetectionOverlay(current);
  while (current && current.state === 'running') {
    await pause(600);
    if (token !== state.detection.token) return null;
    try {
      const data = await api('/api/detect/status');
      if (token !== state.detection.token) return null;
      current = data ? data.detection : null;
      updateDetectionOverlay(current);
    } catch (error) {
      if (token !== state.detection.token) return null;
      showToast(`No se pudo consultar la detección: ${error.message}`, 'error', 5000);
      return current;
    }
  }
  return current;
}

function detectionToast(detection) {
  if (!detection) return;
  if (detection.state === 'failed') {
    showToast(
      `La detección falló: ${detection.error || 'error desconocido'}. Se muestran los datos existentes.`,
      'error',
      7000,
    );
  } else if (detection.errors) {
    showToast(
      `Paneles generados con ${detection.errors} página${
        detection.errors === 1 ? '' : 's'
      } con error.`,
      'error',
      6000,
    );
  } else if (detection.skipped) {
    showToast(
      `Se conservaron ${detection.skipped} página${
        detection.skipped === 1 ? '' : 's'
      } con metadata existente.`,
      'info',
      3200,
    );
  }
}

function formatSessionDate(value) {
  if (!value) return '';
  try {
    return new Date(value * 1000).toLocaleString();
  } catch (_) {
    return '';
  }
}

function showResumePrompt(session) {
  const pending = session?.pendingState;
  if (!pending || (!pending.resume && !pending.savedElsewhere)) {
    return Promise.resolve('none');
  }
  return new Promise((resolve) => {
    state.resumePrompt = { resolve, session, pending };
    const resume = pending.resume;
    const elsewhere = pending.savedElsewhere;
    if (resume) {
      const pages =
        resume.editedPages === 1
          ? '1 página con cambios pendientes'
          : `${resume.editedPages} páginas con cambios pendientes`;
      const when = formatSessionDate(resume.savedAt);
      els.resumeTitle.textContent = 'Sesión sin guardar';
      els.resumeSubtitle.textContent = `Hay cambios pendientes de ${session.comic || 'este cómic'}.`;
      els.resumeInfo.textContent = `Se guardó una sesión con ${pages}${
        when ? ` el ${when}` : ''
      }. ¿Quieres continuar donde lo dejaste?`;
      els.resumeContinue.textContent = 'Continuar donde lo dejé';
      els.resumeDiscard.textContent = 'Empezar de cero';
    } else {
      const when = formatSessionDate(elsewhere.savedAt);
      els.resumeTitle.textContent = 'Copia guardada disponible';
      els.resumeSubtitle.textContent = `La última edición de ${session.comic || 'este cómic'} se guardó en otro archivo.`;
      els.resumeInfo.textContent = `${basename(elsewhere.path)}${
        when ? ` · ${when}` : ''
      }. ¿Quieres abrir esa copia para seguir editando?`;
      els.resumeContinue.textContent = 'Abrir copia guardada';
      els.resumeDiscard.textContent = 'Seguir con el original';
    }
    els.resumeModal.hidden = false;
    els.resumeContinue.focus();
  });
}

function resolveResume(action) {
  const prompt = state.resumePrompt;
  if (!prompt) return;
  state.resumePrompt = null;
  els.resumeModal.hidden = true;
  prompt.resolve(action);
}

function resumePrimary() {
  const prompt = state.resumePrompt;
  if (!prompt) return;
  resolveResume(prompt.pending.resume ? 'restore' : 'open-saved');
}

function resumeSecondary() {
  const prompt = state.resumePrompt;
  if (!prompt) return;
  resolveResume(prompt.pending.resume ? 'discard' : 'keep-original');
}

async function resolvePendingState(session) {
  const notices = [];
  let current = session;
  while (current?.pendingState) {
    const action = await showResumePrompt(current);
    if (action === 'none') break;
    try {
      if (action === 'open-saved') {
        const saved = current.pendingState?.savedElsewhere;
        if (!saved?.path) break;
        current = await api('/api/open', {
          method: 'POST',
          body: { path: saved.path, rtl: !!current.rtl },
        });
        notices.push(`Abierto ${basename(saved.path)}.`);
        continue;
      }
      const edited = current.pendingState?.resume?.editedPages || 0;
      const endpoint =
        action === 'restore'
          ? '/api/session/state/restore'
          : action === 'discard'
            ? '/api/session/state/discard'
            : '/api/session/state/continue';
      current = await api(endpoint, { method: 'POST', body: {} });
      if (action === 'restore') {
        notices.push(
          `Sesión restaurada (${edited} página${edited === 1 ? '' : 's'}).`,
        );
      } else if (action === 'discard') {
        notices.push('Sesión anterior descartada.');
      } else {
        notices.push('Continuando con el original.');
      }
    } catch (error) {
      showToast(`No se pudo resolver la sesión: ${error.message}`, 'error', 6000);
      break;
    }
  }
  return { session: current, notices };
}

async function applyDetectedSession(session, options = {}) {
  let notices = [];
  if (session?.pendingState) {
    const resolved = await resolvePendingState(session);
    session = resolved.session;
    notices = resolved.notices;
  }
  const pageIndex = options.pageIndex ?? session?.resumePageIndex ?? 0;
  const detection = session ? session.detection : null;

  if (detectionInProgress(detection)) {
    state.session = session;
    updateFileInfo();
    state.page = null;
    els.spinner.hidden = true;
    els.emptyViewport.hidden = true;
    els.page.style.display = 'none';
    showDetectionOverlay(true, detection);
    const result = await waitForDetection(detection);
    showDetectionOverlay(false);
    let fresh = session;
    try {
      fresh = await api('/api/session');
    } catch (_) {
      /* fall back to the payload we already have */
    }
    await applySession(fresh, pageIndex);
    if (notices.length || options.notify) {
      showToast([...notices, options.notify].filter(Boolean).join(' '), 'success', 4200);
    }
    detectionToast(result);
  } else {
    await applySession(session, pageIndex);
    if (notices.length || options.notify) {
      showToast([...notices, options.notify].filter(Boolean).join(' '), 'success', 4200);
    }
    detectionToast(detection);
  }
}

function undo() {
  if (!state.page) return;
  const history = historyFor(state.pageIndex);
  if (!history.undo.length) {
    showToast('Nada que deshacer.', 'info', 1600);
    return;
  }
  history.redo.push(copyPanels(state.page.panels));
  state.page.panels = history.undo.pop();
  state.selected = clamp(state.selected, -1, state.page.panels.length - 1);
  state.pendingDraw = null;
  markDirty();
  renderPanelList();
  drawOverlay();
  updateModeHint();
}

function redo() {
  if (!state.page) return;
  const history = historyFor(state.pageIndex);
  if (!history.redo.length) {
    showToast('Nada que rehacer.', 'info', 1600);
    return;
  }
  history.undo.push(copyPanels(state.page.panels));
  state.page.panels = history.redo.pop();
  state.selected = clamp(state.selected, -1, state.page.panels.length - 1);
  state.pendingDraw = null;
  markDirty();
  renderPanelList();
  drawOverlay();
  updateModeHint();
}

function nudgePanel(dx, dy) {
  if (state.selected < 0 || !state.page) return;
  const panel = state.page.panels[state.selected];
  if (!panel) return;
  withHistory(() => {
    panel.x = round(clamp(panel.x + dx, 0, 1 - panel.w));
    panel.y = round(clamp(panel.y + dy, 0, 1 - panel.h));
    markDirty();
  });
  updatePanelValues(state.selected);
  drawOverlay();
}

function setZoom(zoom) {
  state.zoom = clamp(zoom, 0.4, 8);
  layoutPage();
  drawOverlay();
}

async function loadPage(index, options = {}) {
  if (!state.session?.comic) return;
  const total = state.session.pages.length;
  if (!total) return;
  const parsed = Number.parseInt(index, 10);
  const target = clamp(Number.isFinite(parsed) ? parsed : 0, 0, total - 1);
  const token = ++state.loadToken;

  showWelcome(false);
  state.pageIndex = target;
  state.pendingDraw = null;
  state.hover = null;
  state.drag = null;
  state.forceRedraw = null;
  state.cornerTarget = null;
  els.pageNumber.value = String(target + 1);
  els.pageSelect.value = String(target);
  history.replaceState(null, '', `#page=${target + 1}`);
  els.spinner.hidden = false;
  els.emptyViewport.hidden = true;
  els.page.style.display = '';

  let page = state.cache.get(target);
  if (!page || options.force) {
    try {
      page = await api(`/api/page/${target}`);
      if (token !== state.loadToken) return;
      state.cache.set(target, page);
    } catch (error) {
      if (token !== state.loadToken) return;
      els.spinner.hidden = true;
      els.page.style.display = 'none';
      els.emptyViewport.hidden = false;
      showToast(error.message, 'error', 6000);
      return;
    }
  }

  state.page = page;
  state.selected = page.panels.length ? 0 : -1;
  if (state.session?.comic) {
    api('/api/session/view', {
      method: 'POST',
      body: { pageIndex: target },
    }).catch(() => {});
  }
  updatePageChrome();
  renderPanelList();
  layoutPage();
  drawOverlay();
  updateModeHint();
  updateSaveState();
  updateControls();
  if (page.warning) showToast(page.warning, 'error', 6000);

  const image = els.pageImage;
  const url = `/api/page/${target}/image`;
  if (image.dataset.page === String(target) && image.complete && image.naturalWidth) {
    els.spinner.hidden = true;
    layoutPage();
    drawOverlay();
    return;
  }
  image.dataset.page = String(target);
  image.onload = () => {
    if (token !== state.loadToken) return;
    els.spinner.hidden = true;
    layoutPage();
    drawOverlay();
  };
  image.onerror = () => {
    if (token !== state.loadToken) return;
    els.spinner.hidden = true;
    els.page.style.display = 'none';
    els.emptyViewport.hidden = false;
    showToast('No se pudo cargar la imagen de la página.', 'error', 6000);
  };
  image.src = url;
}

function onKeyDown(event) {
  if (!els.resumeModal.hidden) {
    if (event.key === 'Escape') {
      event.preventDefault();
      resumeSecondary();
    }
    return;
  }
  if (!els.readingOrderModal.hidden) {
    if (event.key === 'Escape') {
      event.preventDefault();
      hideReadingOrder();
    }
    return;
  }
  if (!els.fileModal.hidden) {
    if (event.key === 'Escape') {
      event.preventDefault();
      closeFileDialog();
    }
    return;
  }
  if (state.detecting) return;
  if (state.view === 'batch') return;

  const key = event.key.toLowerCase();
  const command = event.ctrlKey || event.metaKey;

  if (command && key === 'o') {
    event.preventDefault();
    openFileDialog('open');
    return;
  }
  if (command && event.shiftKey && key === 's') {
    event.preventDefault();
    openFileDialog('save');
    return;
  }
  if (command && key === 's') {
    event.preventDefault();
    save();
    return;
  }
  if (command && key === 'z') {
    event.preventDefault();
    if (event.shiftKey) redo();
    else undo();
    return;
  }
  if (command && key === 'y') {
    event.preventDefault();
    redo();
    return;
  }

  const tag = (event.target.tagName || '').toLowerCase();
  if (tag === 'input' || tag === 'textarea' || tag === 'select') return;

  if (event.key === 'Escape') {
    if (state.cornerTarget) {
      state.cornerTarget = null;
      renderPanelList();
      drawOverlay();
      updateModeHint();
    } else if (state.pendingDraw) {
      state.pendingDraw = null;
      state.hover = null;
      drawOverlay();
      updateModeHint();
    } else if (state.forceRedraw !== null) {
      state.forceRedraw = null;
      updateModeHint();
    } else {
      selectPanel(-1);
    }
    return;
  }

  if (event.key === 'Delete' || event.key === 'Backspace') {
    if (state.selected >= 0) {
      event.preventDefault();
      handlePanelAction('delete', state.selected);
    }
    return;
  }

  if (event.key === 'PageDown') {
    event.preventDefault();
    loadPage(state.pageIndex + 1);
    return;
  }
  if (event.key === 'PageUp') {
    event.preventDefault();
    loadPage(state.pageIndex - 1);
    return;
  }

  if (event.key.startsWith('Arrow') && state.selected >= 0) {
    event.preventDefault();
    const step = event.shiftKey ? 0.01 : 0.002;
    if (event.key === 'ArrowLeft') nudgePanel(-step, 0);
    else if (event.key === 'ArrowRight') nudgePanel(step, 0);
    else if (event.key === 'ArrowUp') nudgePanel(0, -step);
    else if (event.key === 'ArrowDown') nudgePanel(0, step);
  }
}

/* ------------------------------------------------------------------ */
/* Batch detection                                                    */
/* ------------------------------------------------------------------ */

function setView(view) {
  const batch = view === 'batch';
  state.view = batch ? 'batch' : 'editor';
  els.workspace.hidden = batch;
  els.batchView.hidden = !batch;
  els.tabEditor.classList.toggle('active', !batch);
  els.tabBatch.classList.toggle('active', batch);
  els.tabEditor.setAttribute('aria-selected', String(!batch));
  els.tabBatch.setAttribute('aria-selected', String(batch));
  if (batch) {
    refreshBatchStatus({ silent: true });
    loadConvertCapabilities();
    if (els.batchUpscaleToggle.checked) mountUpscalePanel('batch');
    if (els.batchGrayToggle.checked) mountGrayPanel('batch');
    applyBatchSectionVisibility();
  } else {
    layoutPage();
    drawOverlay();
  }
}

function batchStatusLabel(status) {
  return (
    {
      running: 'En curso',
      pausing: 'Parando…',
      paused: 'En pausa',
      interrupted: 'Interrumpido',
      completed: 'Completado',
      cancelled: 'En pausa',
      failed: 'Error',
    }[status] || 'Listo'
  );
}

function batchItemLabel(status, job) {
  if (status === 'running') {
    const steps = batchActiveSteps(job || state.batch.job);
    if (steps.length === 1 && steps[0] === 'convert') return 'Convirtiendo…';
    if (steps.length === 1 && steps[0] === 'gray') return 'Convirtiendo a B/N…';
    if (steps.length === 1 && steps[0] === 'upscale') return 'Reescalando…';
    if (steps.length && !steps.includes('detect')) return 'Procesando…';
    return 'Detectando…';
  }
  return (
    {
      pending: 'En cola',
      running: 'Procesando…',
      success: 'Listo',
      error: 'Error',
      cancelled: 'En pausa',
    }[status] || status
  );
}

function batchActiveSteps(source) {
  const s = source || {};
  const steps = [];
  if (s.upscale && (s.upscale.enabled !== false)) steps.push('upscale');
  if (s.gray && (s.gray.enabled !== false)) steps.push('gray');
  if (s.convert && (s.convert.enabled !== false)) steps.push('convert');
  const detect = s.detect;
  const detectOn = detect === undefined ? true : (typeof detect === 'object' ? detect.enabled !== false : !!detect);
  if (detectOn) steps.push('detect');
  return steps;
}

function batchStepsFromUI() {
  const steps = [];
  if (els.batchUpscaleToggle?.checked) steps.push('upscale');
  if (els.batchGrayToggle?.checked) steps.push('gray');
  if (els.batchConvertToggle?.checked) steps.push('convert');
  if (els.batchDetectToggle?.checked) steps.push('detect');
  return steps;
}

function batchActionLabel(steps, gerund = false) {
  const names = {
    upscale: gerund ? 'Reescalando' : 'Reescalar',
    gray: gerund ? 'Convirtiendo a B/N' : 'Convertir a B/N',
    convert: gerund ? 'Convirtiendo formato' : 'Convertir formato',
    detect: gerund ? 'Detectando paneles' : 'Detectar paneles',
  };
  if (!steps.length) return gerund ? 'Procesando' : 'Iniciar proceso';
  if (steps.length === 1) return (gerund ? '' : '') + names[steps[0]] + (gerund ? '…' : '');
  const parts = steps.map((s) => names[s]);
  if (gerund) return parts.join(', ') + '…';
  return parts.slice(0, -1).join(', ') + ' y ' + parts[parts.length - 1];
}

function collectConvertConfig() {
  return {
    enabled: !!els.batchConvertToggle?.checked,
    format: els.batchConvertFormat?.value || 'jpg',
    quality: Number(els.batchConvertQuality?.value || 90),
    maxWidth: Number(els.batchConvertMaxWidth?.value || 0),
    maxHeight: Number(els.batchConvertMaxHeight?.value || 0),
    noUpscale: !!els.batchConvertNoUpscale?.checked,
  };
}

async function loadConvertCapabilities(force = false) {
  if (state.batch.convertFormats && !force) {
    renderConvertFormats();
    return;
  }
  try {
    const data = await api('/api/convert/capabilities');
    state.batch.convertFormats = Array.isArray(data?.formats) ? data.formats : [];
    renderConvertFormats();
  } catch (error) {
    // keep static options; show hint
    if (els.batchConvertFormatsHint) {
      els.batchConvertFormatsHint.textContent = `No se pudieron consultar los formatos disponibles: ${error.message}`;
    }
  }
}

function renderConvertFormats() {
  const formats = state.batch.convertFormats;
  const select = els.batchConvertFormat;
  if (!select || !Array.isArray(formats) || !formats.length) return;
  const previous = select.value || 'jpg';
  select.innerHTML = '';
  for (const fmt of formats) {
    const option = document.createElement('option');
    option.value = fmt.id;
    option.textContent = `${fmt.label} (.${fmt.ext})${fmt.available ? '' : ' — no disponible'}`;
    option.disabled = !fmt.available;
    select.appendChild(option);
  }
  const available = formats.find((f) => f.id === previous && f.available);
  const first = formats.find((f) => f.available);
  select.value = available ? previous : (first ? first.id : previous);
  const current = formats.find((f) => f.id === select.value);
  if (els.batchConvertQuality) {
    const supportsQ = current ? !!current.supportsQuality : true;
    els.batchConvertQuality.disabled = !supportsQ || !els.batchConvertToggle?.checked;
  }
  if (els.batchConvertFormatsHint) {
    const missing = formats.filter((f) => !f.available).map((f) => f.label);
    els.batchConvertFormatsHint.textContent = missing.length
      ? `No disponibles en este sistema: ${missing.join(', ')}.`
      : 'Todos los formatos están disponibles.';
  }
}

function applyBatchSectionVisibility() {
  const detectOn = !!els.batchDetectToggle?.checked;
  const upscaleOn = !!els.batchUpscaleToggle?.checked;
  const grayOn = !!els.batchGrayToggle?.checked;
  const convertOn = !!els.batchConvertToggle?.checked;

  if (els.batchDetectPanel) els.batchDetectPanel.hidden = !detectOn || state.collapse.batchDetect === true;
  if (els.batchDetectCollapse) {
    els.batchDetectCollapse.hidden = !detectOn;
    els.batchDetectCollapse.textContent = state.collapse.batchDetect ? 'Mostrar' : 'Ocultar';
    els.batchDetectCollapse.setAttribute('aria-expanded', String(!state.collapse.batchDetect));
  }

  if (els.batchUpscalePanel) els.batchUpscalePanel.hidden = !upscaleOn || state.collapse.batchUpscale === true;
  if (els.batchUpscaleCollapse) {
    els.batchUpscaleCollapse.hidden = !upscaleOn;
    els.batchUpscaleCollapse.textContent = state.collapse.batchUpscale ? 'Mostrar' : 'Ocultar';
    els.batchUpscaleCollapse.setAttribute('aria-expanded', String(!state.collapse.batchUpscale));
  }

  if (els.batchGrayPanel) els.batchGrayPanel.hidden = !grayOn || state.collapse.batchGray === true;
  if (els.batchGrayCollapse) {
    els.batchGrayCollapse.hidden = !grayOn;
    els.batchGrayCollapse.textContent = state.collapse.batchGray ? 'Mostrar' : 'Ocultar';
    els.batchGrayCollapse.setAttribute('aria-expanded', String(!state.collapse.batchGray));
  }

  if (els.batchConvertPanel) els.batchConvertPanel.hidden = !convertOn || state.collapse.batchConvert === true;
  if (els.batchConvertCollapse) {
    els.batchConvertCollapse.hidden = !convertOn;
    els.batchConvertCollapse.textContent = state.collapse.batchConvert ? 'Mostrar' : 'Ocultar';
    els.batchConvertCollapse.setAttribute('aria-expanded', String(!state.collapse.batchConvert));
  }
}

function updateBatchControls() {
  const job = state.batch.job;
  const canDetect = state.session ? !!state.session.canDetect : false;
  const busy = !!(job && (job.canPause || job.canCancel));
  const resumable = !!(job && job.canResume);
  const hasFolder = !!els.batchFolder.value.trim();
  const locked = busy || state.batch.startInFlight || state.batch.resumeInFlight;

  const detectOn = !!els.batchDetectToggle?.checked;
  const upscaleOn = !!els.batchUpscaleToggle?.checked;
  const grayOn = !!els.batchGrayToggle?.checked;
  const convertOn = !!els.batchConvertToggle?.checked;
  const group = state.upscale.batch;
  const upscaleOk = !upscaleOn || !!group.model?.ok;
  const downloading = !!(upscaleOn && group.download?.canCancel);
  const inPlace = !!els.batchInPlace.checked;
  const outputOn = !!els.batchOutputToggle.checked && !inPlace;
  const hasOutput = !!els.batchOutputDir.value.trim();
  const steps = batchStepsFromUI();
  const hasSteps = steps.length > 0;

  els.batchFolder.disabled = locked;
  els.btnBatchBrowse.disabled = locked;
  els.batchInPlace.disabled = locked;
  els.batchOverwrite.disabled = locked;
  els.batchExtensions.disabled = locked;
  els.batchOutputToggle.disabled = locked || inPlace;
  els.batchOutputDir.disabled = locked || !outputOn;
  els.btnBatchOutputBrowse.disabled = locked || !outputOn;
  els.batchOutputRow.hidden = !outputOn;

  if (els.batchDetectToggle) els.batchDetectToggle.disabled = locked;
  if (els.batchRtl) els.batchRtl.disabled = locked || !detectOn;
  if (els.batchUpscaleToggle) els.batchUpscaleToggle.disabled = locked;
  if (els.batchGrayToggle) els.batchGrayToggle.disabled = locked;
  if (els.batchConvertToggle) els.batchConvertToggle.disabled = locked;

  if (upscaleOn && group.els) {
    for (const element of [
      group.els.modelDir, group.els.modelBrowse, group.els.modelCheck,
      group.els.modelSelect, group.els.scale, group.els.format,
      group.els.quality, group.els.blend, group.els.sharpen,
    ]) {
      if (element) element.disabled = locked || downloading;
    }
  }

  if (convertOn) {
    for (const el of [els.batchConvertFormat, els.batchConvertQuality, els.batchConvertMaxWidth, els.batchConvertMaxHeight, els.batchConvertNoUpscale]) {
      if (el) el.disabled = locked;
    }
    const fmt = (state.batch.convertFormats || []).find((f) => f.id === els.batchConvertFormat?.value);
    if (els.batchConvertQuality) els.batchConvertQuality.disabled = locked || !(fmt ? fmt.supportsQuality : true);
  }

  els.btnBatchStart.disabled =
    locked || !hasFolder || !hasSteps || (detectOn && !canDetect) || !upscaleOk || downloading || (outputOn && !hasOutput);
  els.btnBatchStart.textContent = state.batch.startInFlight
    ? 'Iniciando…'
    : batchActionLabel(steps, false) || 'Iniciar proceso';
  els.btnBatchCancel.hidden = !busy;
  els.btnBatchCancel.disabled = !busy || (job && job.status === 'pausing');
  els.btnBatchCancel.textContent = job && job.status === 'pausing' ? 'Parando…' : 'Parar';
  els.btnBatchResume.hidden = !resumable;
  els.btnBatchResume.disabled = !resumable || state.batch.resumeInFlight;
  els.btnBatchResume.textContent = state.batch.resumeInFlight ? 'Reanudando…' : 'Reanudar';

  if (!hasSteps) {
    els.batchHint.textContent = 'Selecciona al menos una operación para el lote.';
  } else if (detectOn && !canDetect) {
    els.batchHint.textContent = 'El modelo de detección no está disponible en este servidor.';
  } else if (upscaleOn && !upscaleOk) {
    els.batchHint.textContent = 'Comprueba o descarga el modelo de reescalado para poder continuar.';
  } else if (outputOn && !hasOutput) {
    els.batchHint.textContent = 'Elige la carpeta de salida o desactiva «Guardar en una carpeta de salida».';
  } else if (!hasFolder) {
    els.batchHint.textContent = 'Elige una carpeta y pulsa el botón para iniciar.';
  } else if (!job) {
    const destination = outputOn ? ` y se guardarán en ${els.batchOutputDir.value.trim()}` : '';
    els.batchHint.textContent = `${batchActionLabel(steps, false)} en los cómics de ${els.batchFolder.value.trim()}${destination}.`;
  }
  updateGrayControls('batch');
}

function renderBatchList(job) {
  const list = els.batchList;
  list.innerHTML = '';
  if (!job) {
    const empty = document.createElement('div');
    empty.className = 'batch-empty';
    empty.textContent = 'Todavía no hay ningún lote. Selecciona una carpeta para empezar.';
    list.appendChild(empty);
    return;
  }

  job.items.forEach((item, index) => {
    const row = document.createElement('div');
    row.className = `batch-row ${item.status}`;
    row.setAttribute('role', 'listitem');

    const dot = document.createElement('span');
    dot.className = 'batch-dot';
    dot.textContent = String(index + 1);

    const main = document.createElement('div');
    main.className = 'batch-item-main';
    const name = document.createElement('span');
    name.className = 'batch-item-name';
    name.textContent = item.name;
    const detail = document.createElement('span');
    detail.className = 'batch-item-detail';
    if (item.status === 'success') {
      detail.textContent = `${item.pages} página${item.pages === 1 ? '' : 's'} · ${basename(item.output)}`;
    } else if (item.status === 'error') {
      detail.textContent = item.error || 'No se pudo procesar.';
    } else if (item.status === 'running') {
      detail.textContent = batchActionLabel(batchActiveSteps(job), true) || 'Procesando…';
    } else {
      detail.textContent = `Salida: ${basename(item.output)}`;
    }
    main.append(name, detail);

    const badge = document.createElement('span');
    badge.className = 'batch-item-badge';
    badge.textContent = batchItemLabel(item.status, job);

    row.append(dot, main, badge);
    list.appendChild(row);
  });
}

function renderBatchJob() {
  const job = state.batch.job;
  els.batchBadge.textContent = batchStatusLabel(job ? job.status : 'idle');
  els.batchBadge.className = `batch-badge ${job ? job.status : 'idle'}`;
  renderBatchList(job);

  if (!job) {
    els.batchProgress.hidden = true;
    updateBatchControls();
    return;
  }

  const total = job.total || 0;
  const finished = job.finished || 0;
  const percent = total ? Math.round((finished / total) * 100) : 0;
  const steps = batchActiveSteps(job);
  const actionGerund = batchActionLabel(steps, true) || 'Procesando…';
  els.batchProgress.hidden = false;
  els.batchProgressLabel.textContent = job.current
    ? `${actionGerund.replace(/…$/, '')}: ${job.current}`
    : job.status === 'completed'
      ? 'Lote completado'
      : job.status === 'paused' || job.status === 'cancelled'
        ? 'Lote en pausa'
        : job.status === 'failed'
          ? 'El lote ha fallado'
          : job.status === 'pausing'
            ? 'Parando tras el cómic actual…'
            : 'Preparando…';
  els.batchProgressCount.textContent = `${finished} / ${total} · ${job.pages || 0} páginas`;
  els.batchProgressBar.style.width = `${percent}%`;
  els.batchProgressBar.className = `batch-progress-bar ${job.status}`;

  if (job.status === 'failed' && job.error) {
    els.batchHint.textContent = job.error;
  } else if (job.status === 'completed') {
    els.batchHint.textContent = `${job.success} completado${job.success === 1 ? '' : 's'}${
      job.failed ? `, ${job.failed} con error` : ''
    } · ${job.folder}`;
  } else if (job.status === 'paused' || job.status === 'cancelled') {
    els.batchHint.textContent = `Lote en pausa tras ${finished} de ${total} cómics. Pulsa «Reanudar» para continuar.`;
  } else if (job.status === 'pausing') {
    els.batchHint.textContent = 'Parando tras el cómic actual. Espera a que termine el proceso en curso.';
  } else if (job.status === 'running') {
    els.batchHint.textContent = `${job.total} cómic${job.total === 1 ? '' : 's'} en ${job.folder}`;
  }
  updateBatchControls();
}

function applyBatchJob(job, options = {}) {
  state.batch.job = job || null;
  if (job) {
    const key = `${job.id}:${job.status}`;
    if (
      ['completed', 'paused', 'cancelled', 'failed'].includes(job.status) &&
      state.batch.notified !== key
    ) {
      state.batch.notified = key;
      if (job.status === 'completed') {
        showToast(
          `Lote completado: ${job.success} cómic${job.success === 1 ? '' : 's'}${
            job.failed ? `, ${job.failed} con error` : ''
          }.`,
          'success',
          5000,
        );
      } else if (job.status === 'paused' || job.status === 'cancelled') {
        showToast('Lote en pausa. Puedes reanudarlo cuando quieras.', 'info', 4200);
      } else {
        showToast(`El lote falló: ${job.error || 'error desconocido'}`, 'error', 7000);
      }
    }
  }
  renderBatchJob();
  if (!options.stopPolling) {
    if (state.batch.job?.canPause || state.batch.job?.canCancel) {
      scheduleBatchPoll();
    } else if (state.batch.job?.canResume) {
      // Keep the list in sync if the job is resumed from another tab.
      scheduleBatchPoll(4000);
    }
  }
}

function scheduleBatchPoll(delay = 1000) {
  if (state.batch.timer) clearTimeout(state.batch.timer);
  state.batch.timer = setTimeout(async () => {
    state.batch.timer = null;
    await refreshBatchStatus({ silent: true });
  }, delay);
}

async function refreshBatchStatus(options = {}) {
  try {
    const data = await api('/api/batch/status');
    applyBatchJob(data ? data.job : null, { stopPolling: true });
  } catch (error) {
    if (!options.silent) {
      showToast(`No se pudo consultar el lote: ${error.message}`, 'error', 5000);
    }
  }
}

function extensionFilter(value) {
  if (value === 'cbz') return ['cbz', 'zip'];
  if (value === 'cbr') return ['cbr', 'rar'];
  if (value === 'pdf') return ['pdf'];
  return null;
}

async function startBatch() {
  const folder = els.batchFolder.value.trim();
  if (!folder) {
    showToast('Elige una carpeta con cómics.', 'error', 2600);
    els.batchFolder.focus();
    return;
  }
  if (state.batch.startInFlight) return;
  const inPlace = els.batchInPlace.checked;
  const outputOn = els.batchOutputToggle.checked && !inPlace;
  const outputDir = outputOn ? els.batchOutputDir.value.trim() : '';
  if (outputOn && !outputDir) {
    showToast('Elige la carpeta de salida.', 'error', 3000);
    els.batchOutputDir.focus();
    return;
  }

  const detectOn = !!els.batchDetectToggle?.checked;
  const upscaleOn = !!els.batchUpscaleToggle?.checked;
  const grayOn = !!els.batchGrayToggle?.checked;
  const convertOn = !!els.batchConvertToggle?.checked;
  if (!detectOn && !upscaleOn && !grayOn && !convertOn) {
    showToast('Selecciona al menos una operación.', 'error', 3000);
    return;
  }

  const upscaleConfig = upscaleOn ? collectUpscaleConfig('batch') : null;
  if (upscaleOn && !state.upscale.batch.model?.ok) {
    showToast('El modelo de reescalado no está listo.', 'error', 3200);
    return;
  }
  const grayConfig = grayOn ? collectGrayConfig('batch') : null;
  const convertConfig = convertOn ? collectConvertConfig() : null;
  if (convertOn && convertConfig) {
    const fmt = (state.batch.convertFormats || []).find((f) => f.id === convertConfig.format);
    if (fmt && !fmt.available) {
      showToast(`El formato ${fmt.label} no está disponible en este sistema.`, 'error', 4500);
      return;
    }
  }

  state.batch.startInFlight = true;
  updateBatchControls();
  try {
    const job = await api('/api/batch/start', {
      method: 'POST',
      body: {
        folder,
        inPlace: !!els.batchInPlace.checked,
        overwrite: !!els.batchOverwrite.checked,
        rtl: !!els.batchRtl?.checked,
        detect: detectOn,
        outputDir: outputOn ? outputDir : null,
        extensions: extensionFilter(els.batchExtensions.value),
        upscale: upscaleOn ? { enabled: true, ...upscaleConfig } : { enabled: false },
        gray: grayOn ? { enabled: true, ...grayConfig } : { enabled: false },
        convert: convertOn ? convertConfig : { enabled: false },
      },
    });
    state.batch.notified = null;
    applyBatchJob(job);
    showToast(`Lote iniciado con ${job.total} cómic${job.total === 1 ? '' : 's'}.`);
  } catch (error) {
    showToast(`No se pudo iniciar el lote: ${error.message}`, 'error', 6000);
  } finally {
    state.batch.startInFlight = false;
    updateBatchControls();
  }
}

async function stopBatch() {
  const job = state.batch.job;
  if (!job || !(job.canPause || job.canCancel)) return;
  els.btnBatchCancel.disabled = true;
  try {
    const data = await api('/api/batch/stop', {
      method: 'POST',
      body: { id: job.id },
    });
    applyBatchJob(data ? data.job : job);
    showToast('Parando el lote tras el cómic actual…', 'info', 3600);
  } catch (error) {
    showToast(`No se pudo parar el lote: ${error.message}`, 'error', 5000);
    updateBatchControls();
  }
}

async function resumeBatch() {
  const job = state.batch.job;
  if (!job || !job.canResume || state.batch.resumeInFlight) return;
  state.batch.resumeInFlight = true;
  updateBatchControls();
  try {
    const data = await api('/api/batch/resume', {
      method: 'POST',
      body: { id: job.id },
    });
    applyBatchJob(data ? data.job : job);
    showToast('Lote reanudado.', 'success', 3000);
  } catch (error) {
    showToast(`No se pudo reanudar el lote: ${error.message}`, 'error', 5000);
  } finally {
    state.batch.resumeInFlight = false;
    updateBatchControls();
  }
}

function chooseFolder() {
  const data = state.fileDialog.data;
  if (!data) return;
  const pick = state.fileDialog.pick || 'batch';
  if (pick === 'batchOutput') {
    els.batchOutputDir.value = data.path;
    closeFileDialog(true);
    updateBatchControls();
  } else if (pick.startsWith('upscale:')) {
    const kind = pick.split(':')[1];
    const group = state.upscale[kind];
    if (group?.els) group.els.modelDir.value = data.path;
    closeFileDialog(true);
    refreshUpscaleModel(kind, data.path);
  } else {
    els.batchFolder.value = data.path;
    closeFileDialog(true);
    updateBatchControls();
  }
}

/* ------------------------------------------------------------------ */
/* Blend upscaling (optional, inside Editor and Lote)                  */
/* ------------------------------------------------------------------ */

function upscaleGroup(kind) {
  return state.upscale[kind];
}

function mountUpscalePanel(kind) {
  const group = upscaleGroup(kind);
  if (!group || group.mounted) return group?.els || null;
  const host =
    kind === 'editor' ? els.editorUpscalePanel : els.batchUpscalePanel;
  if (!host || !els.upscaleTemplate) return null;
  host.appendChild(els.upscaleTemplate.content.cloneNode(true));
  const q = (role) => host.querySelector(`[data-role="${role}"]`);
  group.els = {
    modelDir: q('modelDir'),
    modelBrowse: q('modelBrowse'),
    modelCheck: q('modelCheck'),
    modelBadge: q('modelBadge'),
    modelHint: q('modelHint'),
    downloadRow: q('downloadRow'),
    downloadLabel: q('downloadLabel'),
    downloadCount: q('downloadCount'),
    downloadBar: q('downloadBar'),
    modelDownload: q('modelDownload'),
    downloadCancel: q('downloadCancel'),
    modelSelect: q('modelSelect'),
    scale: q('scale'),
    format: q('format'),
    quality: q('quality'),
    blend: q('blend'),
    blendValue: q('blendValue'),
    sharpen: q('sharpen'),
  };
  group.mounted = true;
  bindUpscalePanel(kind, group.els);
  refreshUpscaleModel(kind);
  return group.els;
}

function bindUpscalePanel(kind, group) {
  group.modelBrowse.addEventListener('click', () =>
    openFileDialog('folder', `upscale:${kind}`),
  );
  group.modelCheck.addEventListener('click', () => refreshUpscaleModel(kind));
  group.modelDir.addEventListener('keydown', (event) => {
    if (event.key !== 'Enter') return;
    event.preventDefault();
    refreshUpscaleModel(kind);
  });
  group.modelDownload.addEventListener('click', () => downloadUpscaleModel(kind));
  group.downloadCancel.addEventListener('click', () =>
    cancelUpscaleDownload(kind),
  );
  group.blend.addEventListener('input', () => {
    group.blendValue.textContent = `${group.blend.value}%`;
  });
  group.modelSelect.addEventListener('change', () => updateUpscaleControls(kind));
  updateUpscaleControls(kind);
}

function renderUpscaleModel(kind, model, modelDir) {
  const group = upscaleGroup(kind);
  if (!group?.els) return;
  group.model = model || null;
  if (modelDir && !group.els.modelDir.value.trim()) {
    group.els.modelDir.value = modelDir;
  }
  const info = group.model;
  const ok = !!info?.ok;
  group.els.modelBadge.textContent = ok
    ? 'Modelo listo'
    : 'Modelo no encontrado';
  group.els.modelBadge.className = `batch-badge ${ok ? 'completed' : 'failed'}`;
  group.els.modelHint.textContent = ok
    ? `${basename(info.binary)} · ${info.models.length} modelo(s)`
    : info?.error || 'Selecciona la carpeta del modelo o descárgalo.';

  const select = group.els.modelSelect;
  const previous = select.value;
  const models = info?.blendModels || [];
  select.innerHTML = '';
  if (!models.length) {
    const option = document.createElement('option');
    option.value = '';
    option.textContent = 'Sin modelos 2x disponibles';
    select.appendChild(option);
    select.disabled = true;
  } else {
    models.forEach((name) => {
      const option = document.createElement('option');
      option.value = name;
      option.textContent = name;
      select.appendChild(option);
    });
    select.value =
      previous && models.includes(previous)
        ? previous
        : info?.defaultModel && models.includes(info.defaultModel)
          ? info.defaultModel
          : models[0];
  }
  updateUpscaleControls(kind);
}

async function refreshUpscaleModel(kind, path = null, options = {}) {
  const group = upscaleGroup(kind);
  if (!group?.els) return;
  group.els.modelCheck.disabled = true;
  try {
    const params = new URLSearchParams();
    const target = path || group.els.modelDir.value.trim();
    if (target) params.set('path', target);
    const data = await api(`/api/upscale/model?${params.toString()}`);
    if (data?.modelDir) group.els.modelDir.value = data.modelDir;
    renderUpscaleModel(kind, data?.model, data?.modelDir);
    if (data?.download) applyUpscaleDownload(kind, data.download);
  } catch (error) {
    group.model = null;
    group.els.modelBadge.textContent = 'Error';
    group.els.modelBadge.className = 'batch-badge failed';
    group.els.modelHint.textContent = error.message;
    if (!options.silent) {
      showToast(
        `No se pudo comprobar el modelo: ${error.message}`,
        'error',
        5000,
      );
    }
  } finally {
    group.els.modelCheck.disabled = false;
    updateUpscaleControls(kind);
  }
}

function applyUpscaleDownload(kind, download) {
  const group = upscaleGroup(kind);
  if (!group?.els) return;
  group.download = download || null;
  const active = !!download && download.canCancel;
  group.els.downloadRow.hidden = !download || download.status === 'completed';
  group.els.downloadCancel.hidden = !active;
  if (download) {
    const percent =
      download.percent != null
        ? download.percent
        : download.total
          ? Math.round((download.done / download.total) * 100)
          : 0;
    group.els.downloadLabel.textContent =
      download.status === 'failed'
        ? `Error: ${download.error || 'descarga fallida'}`
        : download.status === 'cancelled'
          ? 'Descarga cancelada'
          : 'Descargando modelo…';
    group.els.downloadCount.textContent = `${percent}%`;
    group.els.downloadBar.style.width = `${percent}%`;
    group.els.downloadBar.className = `batch-progress-bar ${download.status}`;
  }
  if (active) scheduleUpscaleDownloadPoll(kind);
  updateUpscaleControls(kind);
  if (kind === 'batch') updateBatchControls();
}

function scheduleUpscaleDownloadPoll(kind) {
  const group = upscaleGroup(kind);
  if (!group) return;
  if (group.timer) clearTimeout(group.timer);
  group.timer = setTimeout(async () => {
    group.timer = null;
    await refreshUpscaleDownload(kind);
  }, 800);
}

async function refreshUpscaleDownload(kind) {
  const group = upscaleGroup(kind);
  if (!group?.els) return;
  try {
    const data = await api('/api/upscale/download/status');
    applyUpscaleDownload(kind, data?.download || null);
    if (data?.download?.status === 'completed' && data?.model) {
      renderUpscaleModel(kind, data.model, data.modelDir);
      showToast('Modelo descargado y listo.', 'success', 4200);
    } else if (data?.download?.status === 'failed') {
      showToast(
        `No se pudo descargar el modelo: ${data.download.error || 'error'}`,
        'error',
        6000,
      );
    }
  } catch (error) {
    console.error(error);
  }
}

async function downloadUpscaleModel(kind) {
  const group = upscaleGroup(kind);
  if (!group?.els) return;
  const path = group.els.modelDir.value.trim() || group.model?.suggestedDir;
  if (!path) {
    showToast('Indica la carpeta donde descargar el modelo.', 'error', 3000);
    return;
  }
  group.els.modelDir.value = path;
  group.els.modelDownload.disabled = true;
  try {
    const data = await api('/api/upscale/model/download', {
      method: 'POST',
      body: { path },
    });
    applyUpscaleDownload(kind, data?.download || null);
    showToast('Descargando el modelo…');
  } catch (error) {
    showToast(`No se pudo iniciar la descarga: ${error.message}`, 'error', 6000);
    updateUpscaleControls(kind);
  }
}

async function cancelUpscaleDownload(kind) {
  try {
    const data = await api('/api/upscale/model/cancel', {
      method: 'POST',
      body: {},
    });
    applyUpscaleDownload(kind, data?.download || null);
  } catch (error) {
    showToast(
      `No se pudo cancelar la descarga: ${error.message}`,
      'error',
      5000,
    );
  }
}

function updateUpscaleControls(kind) {
  const group = upscaleGroup(kind);
  if (!group?.els) return;
  const modelOk = !!group.model?.ok;
  const downloading = !!group.download?.canCancel;
  const locked = downloading;
  for (const element of [
    group.els.modelDir,
    group.els.modelBrowse,
    group.els.modelCheck,
    group.els.modelSelect,
    group.els.scale,
    group.els.format,
    group.els.quality,
    group.els.blend,
    group.els.sharpen,
  ]) {
    if (element) element.disabled = locked;
  }
  group.els.modelSelect.disabled =
    locked || !(group.model?.blendModels || []).length;
  group.els.blendValue.textContent = `${group.els.blend.value}%`;
  group.els.modelDownload.hidden = modelOk;
  group.els.modelDownload.disabled = locked || !group.model?.downloadSupported;
  if (kind === 'editor') {
    els.editorUpscaleWork.disabled = !modelOk || !state.session?.comic;
    els.editorUpscaleWork.textContent = els.editorUpscaleDetect.checked
      ? 'Reescalar y detectar'
      : 'Solo reescalar';
  }
  if (kind === 'batch') updateBatchControls();
}

function collectUpscaleConfig(kind) {
  const group = upscaleGroup(kind);
  if (!group?.els) return null;
  return {
    modelDir: group.els.modelDir.value.trim(),
    modelName: group.els.modelSelect.value,
    scale: Number(group.els.scale.value),
    blend: Number(group.els.blend.value) / 100,
    sharpen: group.els.sharpen.checked,
    format: group.els.format.value,
    quality: clamp(Number(group.els.quality.value) || 60, 1, 100),
  };
}

function updateCollapseButton(button, collapsed) {
  if (!button) return;
  button.textContent = collapsed ? 'Mostrar' : 'Ocultar';
  button.setAttribute('aria-expanded', String(!collapsed));
}

function applyEditorUpscaleVisibility() {
  const enabled = els.editorUpscaleToggle.checked;
  const collapsed = state.collapse.editorUpscale;
  els.editorUpscaleCollapse.hidden = !enabled;
  els.editorUpscalePanel.hidden = !enabled || collapsed;
  els.editorUpscaleDetectRow.hidden = !enabled || collapsed;
  els.editorUpscaleWork.hidden = !enabled || collapsed;
  updateCollapseButton(els.editorUpscaleCollapse, collapsed);
}

function toggleEditorUpscale() {
  const enabled = els.editorUpscaleToggle.checked;
  if (enabled) {
    state.collapse.editorUpscale = false;
    mountUpscalePanel('editor');
  }
  applyEditorUpscaleVisibility();
  updateUpscaleControls('editor');
}

function toggleEditorUpscaleCollapse() {
  if (!els.editorUpscaleToggle.checked) return;
  state.collapse.editorUpscale = !state.collapse.editorUpscale;
  applyEditorUpscaleVisibility();
}

function toggleBatchUpscale() {
  const enabled = els.batchUpscaleToggle.checked;
  if (enabled) {
    state.collapse.batchUpscale = false;
    mountUpscalePanel('batch');
  }
  applyBatchSectionVisibility();
  updateBatchControls();
}

function toggleBatchUpscaleCollapse() {
  if (!els.batchUpscaleToggle.checked) return;
  state.collapse.batchUpscale = !state.collapse.batchUpscale;
  applyBatchSectionVisibility();
}

function toggleBatchOutput() {
  const enabled = els.batchOutputToggle.checked && !els.batchInPlace.checked;
  els.batchOutputRow.hidden = !enabled;
  updateBatchControls();
}

async function workEditorUpscale() {
  if (!state.session?.comic) {
    showToast('Abre un cómic antes de reescalar.', 'error', 3000);
    return;
  }
  const group = upscaleGroup('editor');
  if (!group?.model?.ok) {
    showToast('El modelo de reescalado no está listo.', 'error', 3200);
    return;
  }
  const detect = els.editorUpscaleDetect.checked;
  if (
    !window.confirm(
      `Se reescalarán todas las páginas del cómic abierto. ${
        detect
          ? 'Después se detectarán de nuevo los paneles y se sustituirán los actuales.'
          : 'Se conservarán los paneles actuales.'
      } El resultado se guardará en ${
        state.session.inPlace
          ? 'el archivo original'
          : basename(state.session.output || 'el archivo de salida')
      }. ¿Continuar?`,
    )
  ) {
    return;
  }
  els.editorUpscaleWork.disabled = true;
  els.editorUpscaleWork.textContent = 'Reescalando…';
  try {
    const session = await api('/api/upscale/session', {
      method: 'POST',
      body: { ...collectUpscaleConfig('editor'), detect },
    });
    await applyDetectedSession(session, {
      pageIndex: 0,
      notify: detect ? 'Cómic reescalado.' : 'Cómic reescalado sin detectar paneles.',
    });
  } catch (error) {
    showToast(`No se pudo reescalar: ${error.message}`, 'error', 7000);
  } finally {
    els.editorUpscaleWork.textContent = '';
    updateUpscaleControls('editor');
  }
}

/* ------------------------------------------------------------------ */
/* E-ink grayscale (optional, inside Editor and Lote)                  */
/* ------------------------------------------------------------------ */

function grayGroup(kind) {
  return state.gray[kind];
}

function grayProfiles() {
  return state.gray.profiles?.profiles || [];
}

function findGrayProfile(id) {
  return grayProfiles().find((profile) => profile.id === id) || null;
}

function mountGrayPanel(kind) {
  const group = grayGroup(kind);
  if (!group || group.mounted) return group?.els || null;
  const host = kind === 'editor' ? els.editorGrayPanel : els.batchGrayPanel;
  if (!host || !els.grayTemplate) return null;
  host.appendChild(els.grayTemplate.content.cloneNode(true));
  const q = (role) => host.querySelector(`[data-role="${role}"]`);
  group.els = {
    profile: q('grayProfile'),
    levels: q('grayLevels'),
    width: q('grayWidth'),
    height: q('grayHeight'),
    hint: q('grayHint'),
    customRow: q('grayCustomRow'),
    name: q('grayName'),
    save: q('graySave'),
    remove: q('grayDelete'),
  };
  group.mounted = true;
  bindGrayPanel(kind, group.els);
  loadGrayProfiles(kind);
  return group.els;
}

function bindGrayPanel(kind, group) {
  group.profile.addEventListener('change', () => applyGrayProfile(kind));
  for (const element of [group.levels, group.width, group.height]) {
    element.addEventListener('input', () => updateGrayControls(kind));
  }
  group.name.addEventListener('input', () => updateGrayControls(kind));
  group.save.addEventListener('click', () => saveGrayProfile(kind));
  group.remove.addEventListener('click', () => deleteGrayProfile(kind));
  updateGrayControls(kind);
}

async function loadGrayProfiles(kind, force = false) {
  const group = grayGroup(kind);
  if (!group?.els) return;
  if (state.gray.profiles && !force) {
    renderGrayProfiles(kind);
    return;
  }
  try {
    const data = await api('/api/gray/profiles');
    state.gray.profiles = data;
    for (const target of ['editor', 'batch']) {
      if (state.gray[target].mounted) renderGrayProfiles(target);
    }
  } catch (error) {
    group.els.hint.textContent = `No se pudieron cargar los perfiles: ${error.message}`;
  }
}

function grayOption(value, label) {
  const option = document.createElement('option');
  option.value = value;
  option.textContent = label;
  return option;
}

function renderGrayProfiles(kind, preferredId = null) {
  const group = grayGroup(kind);
  if (!group?.els) return;
  const select = group.els.profile;
  const previous = preferredId || select.value || 'custom';
  const profiles = grayProfiles();
  select.innerHTML = '';
  select.appendChild(grayOption('custom', 'Personalizado'));
  const builtins = profiles.filter((profile) => profile.builtin);
  const customs = profiles.filter((profile) => !profile.builtin);
  if (builtins.length) {
    const section = document.createElement('optgroup');
    section.label = 'Perfiles integrados';
    for (const profile of builtins) {
      section.appendChild(grayOption(profile.id, profile.name));
    }
    select.appendChild(section);
  }
  if (customs.length) {
    const section = document.createElement('optgroup');
    section.label = 'Perfiles propios';
    for (const profile of customs) {
      section.appendChild(grayOption(profile.id, profile.name));
    }
    select.appendChild(section);
  }
  const ids = new Set(['custom', ...profiles.map((profile) => profile.id)]);
  select.value = ids.has(previous) ? previous : 'custom';
  applyGrayProfile(kind);
}

function applyGrayProfile(kind) {
  const group = grayGroup(kind);
  if (!group?.els) return;
  const selected = group.els.profile.value;
  const profile = selected === 'custom' ? null : findGrayProfile(selected);
  if (profile) {
    group.els.levels.value = String(profile.levels);
    group.els.width.value = String(profile.maxWidth || 0);
    group.els.height.value = String(profile.maxHeight || 0);
    group.els.name.value = profile.builtin ? '' : profile.name;
    const resolution =
      profile.maxWidth || profile.maxHeight
        ? ' La imagen solo se reduce si es mayor que la pantalla.'
        : ' Se mantiene la resolución original.';
    group.els.hint.textContent = `${profile.description || profile.name}.${resolution}`;
  } else {
    group.els.name.value = '';
    group.els.hint.textContent =
      '0 = mantener la resolución original. La reducción usa promedio de área gamma-correcto y enfoque suave.';
  }
  const editable = !profile || !profile.builtin;
  group.els.customRow.hidden = !editable;
  group.els.save.textContent =
    profile && !profile.builtin ? 'Actualizar perfil' : 'Crear perfil';
  group.els.remove.hidden = !(profile && !profile.builtin);
  updateGrayControls(kind);
}

function updateGrayControls(kind) {
  const group = grayGroup(kind);
  if (!group?.els) return;
  const profileId = group.els.profile.value;
  const profile = profileId === 'custom' ? null : findGrayProfile(profileId);
  const builtin = !!profile?.builtin;
  const job = state.batch.job;
  const batchLocked = !!(
    (job && (job.canPause || job.canCancel)) ||
    state.batch.startInFlight ||
    state.batch.resumeInFlight
  );
  const locked = kind === 'batch' ? batchLocked : false;
  group.els.profile.disabled = locked;
  group.els.levels.disabled = locked || builtin;
  group.els.width.disabled = locked || builtin;
  group.els.height.disabled = locked || builtin;
  group.els.name.disabled = locked || builtin;
  group.els.save.disabled = locked || builtin || !group.els.name.value.trim();
  group.els.remove.disabled = locked || builtin;
  if (kind === 'editor') {
    els.editorGrayWork.disabled = !state.session?.comic;
  }
}

async function saveGrayProfile(kind) {
  const group = grayGroup(kind);
  if (!group?.els) return;
  const name = group.els.name.value.trim();
  if (!name) {
    showToast('Escribe un nombre para el perfil.', 'error', 3000);
    group.els.name.focus();
    return;
  }
  const selected = group.els.profile.value;
  const existing = selected === 'custom' ? null : findGrayProfile(selected);
  if (existing?.builtin) {
    showToast('Los perfiles integrados no se pueden modificar.', 'error', 3600);
    return;
  }
  const profile = {
    name,
    levels: clamp(Number(group.els.levels.value) || 16, 2, 256),
    maxWidth: clamp(Number(group.els.width.value) || 0, 0, 10000),
    maxHeight: clamp(Number(group.els.height.value) || 0, 0, 10000),
  };
  if (existing) profile.id = existing.id;
  group.els.save.disabled = true;
  try {
    const data = await api('/api/gray/profiles/save', {
      method: 'POST',
      body: { profile },
    });
    state.gray.profiles = data;
    const savedId = data.saved?.id || 'custom';
    for (const target of ['editor', 'batch']) {
      if (state.gray[target].mounted) {
        renderGrayProfiles(target, target === kind ? savedId : null);
      }
    }
    showToast('Perfil guardado.', 'success');
  } catch (error) {
    showToast(`No se pudo guardar el perfil: ${error.message}`, 'error', 5000);
  } finally {
    updateGrayControls(kind);
  }
}

async function deleteGrayProfile(kind) {
  const group = grayGroup(kind);
  const selected = group?.els?.profile.value;
  const profile = selected && selected !== 'custom' ? findGrayProfile(selected) : null;
  if (!profile || profile.builtin) return;
  if (!window.confirm(`¿Eliminar el perfil «${profile.name}»?`)) return;
  try {
    const data = await api('/api/gray/profiles/delete', {
      method: 'POST',
      body: { id: profile.id },
    });
    state.gray.profiles = data;
    for (const target of ['editor', 'batch']) {
      if (state.gray[target].mounted) {
        renderGrayProfiles(target, target === kind ? 'custom' : null);
      }
    }
    showToast('Perfil eliminado.');
  } catch (error) {
    showToast(`No se pudo eliminar el perfil: ${error.message}`, 'error', 5000);
  }
}

function collectGrayConfig(kind) {
  const group = grayGroup(kind);
  if (!group?.els) {
    return { profileId: null, levels: 16, maxWidth: 0, maxHeight: 0 };
  }
  const selected = group.els.profile.value;
  const profile = selected === 'custom' ? null : findGrayProfile(selected);
  return {
    profileId: profile ? profile.id : null,
    levels: clamp(Number(group.els.levels.value) || 16, 2, 256),
    maxWidth: clamp(Number(group.els.width.value) || 0, 0, 10000),
    maxHeight: clamp(Number(group.els.height.value) || 0, 0, 10000),
  };
}

function applyEditorGrayVisibility() {
  const enabled = els.editorGrayToggle.checked;
  const collapsed = state.collapse.editorGray;
  els.editorGrayCollapse.hidden = !enabled;
  els.editorGrayPanel.hidden = !enabled || collapsed;
  els.editorGrayWork.hidden = !enabled || collapsed;
  updateCollapseButton(els.editorGrayCollapse, collapsed);
}

function toggleEditorGray() {
  const enabled = els.editorGrayToggle.checked;
  if (enabled) {
    state.collapse.editorGray = false;
    mountGrayPanel('editor');
  }
  applyEditorGrayVisibility();
  updateGrayControls('editor');
}

function toggleEditorGrayCollapse() {
  if (!els.editorGrayToggle.checked) return;
  state.collapse.editorGray = !state.collapse.editorGray;
  applyEditorGrayVisibility();
}

function toggleBatchGray() {
  const enabled = els.batchGrayToggle.checked;
  if (enabled) {
    state.collapse.batchGray = false;
    mountGrayPanel('batch');
  }
  applyBatchSectionVisibility();
  updateBatchControls();
}

function toggleBatchGrayCollapse() {
  if (!els.batchGrayToggle.checked) return;
  state.collapse.batchGray = !state.collapse.batchGray;
  applyBatchSectionVisibility();
}

function toggleBatchDetect() {
  applyBatchSectionVisibility();
  updateBatchControls();
}

function toggleBatchDetectCollapse() {
  if (!els.batchDetectToggle.checked) return;
  state.collapse.batchDetect = !state.collapse.batchDetect;
  applyBatchSectionVisibility();
}

function toggleBatchConvert() {
  applyBatchSectionVisibility();
  updateBatchControls();
}

function toggleBatchConvertCollapse() {
  if (!els.batchConvertToggle.checked) return;
  state.collapse.batchConvert = !state.collapse.batchConvert;
  applyBatchSectionVisibility();
}

async function workEditorGray() {
  if (!state.session?.comic) {
    showToast('Abre un cómic antes de convertirlo.', 'error', 3000);
    return;
  }
  if (
    !window.confirm(
      `Se convertirán todas las páginas del cómic abierto a blanco y negro y se guardará en ${
        state.session.inPlace
          ? 'el archivo original'
          : basename(state.session.output || 'el archivo de salida')
      }. Los paneles detectados se conservan. ¿Continuar?`,
    )
  ) {
    return;
  }
  els.editorGrayWork.disabled = true;
  els.editorGrayWork.textContent = 'Convirtiendo…';
  try {
    const session = await api('/api/gray/session', {
      method: 'POST',
      body: collectGrayConfig('editor'),
    });
    await applyDetectedSession(session, {
      pageIndex: 0,
      notify: 'Cómic convertido a blanco y negro.',
    });
  } catch (error) {
    showToast(
      `No se pudo convertir a blanco y negro: ${error.message}`,
      'error',
      7000,
    );
  } finally {
    els.editorGrayWork.disabled = false;
    els.editorGrayWork.textContent = 'Convertir a blanco y negro';
  }
}

function bindEvents() {
  els.tabEditor.addEventListener('click', () => setView('editor'));
  els.tabBatch.addEventListener('click', () => setView('batch'));
  els.btnBatchBrowse.addEventListener('click', () => openFileDialog('folder', 'batch'));
  els.btnBatchOutputBrowse.addEventListener('click', () =>
    openFileDialog('folder', 'batchOutput'),
  );
  els.batchOutputToggle.addEventListener('change', toggleBatchOutput);
  els.batchOutputDir.addEventListener('input', updateBatchControls);
  els.batchExtensions.addEventListener('change', updateBatchControls);
  els.batchInPlace.addEventListener('change', () => {
    if (els.batchInPlace.checked) els.batchOutputToggle.checked = false;
    toggleBatchOutput();
  });
  els.editorUpscaleToggle.addEventListener('change', toggleEditorUpscale);
  els.editorUpscaleCollapse.addEventListener(
    'click',
    toggleEditorUpscaleCollapse,
  );
  els.editorUpscaleDetect.addEventListener('change', () =>
    updateUpscaleControls('editor'),
  );
  els.editorUpscaleWork.addEventListener('click', workEditorUpscale);
  els.batchUpscaleToggle.addEventListener('change', toggleBatchUpscale);
  els.batchUpscaleCollapse.addEventListener(
    'click',
    toggleBatchUpscaleCollapse,
  );
  els.editorGrayToggle.addEventListener('change', toggleEditorGray);
  els.editorGrayCollapse.addEventListener('click', toggleEditorGrayCollapse);
  els.editorGrayWork.addEventListener('click', workEditorGray);
  els.batchGrayToggle.addEventListener('change', toggleBatchGray);
  els.batchGrayCollapse.addEventListener('click', toggleBatchGrayCollapse);
  els.batchDetectToggle.addEventListener('change', toggleBatchDetect);
  els.batchDetectCollapse.addEventListener('click', toggleBatchDetectCollapse);
  els.batchConvertToggle.addEventListener('change', toggleBatchConvert);
  els.batchConvertCollapse.addEventListener('click', toggleBatchConvertCollapse);
  for (const element of [
    els.batchConvertFormat,
    els.batchConvertQuality,
    els.batchConvertMaxWidth,
    els.batchConvertMaxHeight,
    els.batchConvertNoUpscale,
    els.batchRtl,
  ]) {
    if (!element) continue;
    element.addEventListener('change', updateBatchControls);
    if (element.tagName === 'INPUT' && element.type !== 'checkbox') {
      element.addEventListener('input', updateBatchControls);
    }
  }
  els.btnBatchStart.addEventListener('click', startBatch);
  els.btnBatchCancel.addEventListener('click', stopBatch);
  els.btnBatchResume.addEventListener('click', resumeBatch);
  els.batchFolder.addEventListener('input', updateBatchControls);
  els.batchFolder.addEventListener('keydown', (event) => {
    if (event.key !== 'Enter') return;
    event.preventDefault();
    startBatch();
  });
  els.btnSave.addEventListener('click', () => save());
  els.btnOpen.addEventListener('click', () => openFileDialog('open'));
  els.welcomeOpen.addEventListener('click', () => openFileDialog('open'));
  els.btnExport.addEventListener('click', () => openFileDialog('save'));
  els.fileModalClose.addEventListener('click', () => closeFileDialog());
  els.fileCancel.addEventListener('click', () => closeFileDialog());
  const backdrop = els.fileModal.querySelector('[data-close-modal]');
  if (backdrop) backdrop.addEventListener('click', () => closeFileDialog());
  els.btnBrowseHome.addEventListener('click', () =>
    loadBrowse(state.fileDialog.data?.home || null),
  );
  els.btnBrowseUp.addEventListener('click', () => {
    const parent = state.fileDialog.data?.parent;
    if (parent) loadBrowse(parent);
  });
  els.btnBrowseGo.addEventListener('click', () =>
    loadBrowse(els.pathInput.value.trim()),
  );
  els.pathInput.addEventListener('keydown', (event) => {
    if (event.key !== 'Enter') return;
    event.preventDefault();
    loadBrowse(els.pathInput.value.trim());
  });
  els.showHidden.addEventListener('change', () => {
    const current =
      state.fileDialog.data?.path || els.pathInput.value.trim() || null;
    loadBrowse(current);
  });
  els.fileName.addEventListener('input', updateFileDialogButtons);
  els.fileName.addEventListener('keydown', (event) => {
    if (event.key !== 'Enter') return;
    event.preventDefault();
    fileDialogConfirm();
  });
  els.fileConfirm.addEventListener('click', fileDialogConfirm);
  els.readingOrderLtr.addEventListener('click', () => openWithReadingOrder(false));
  els.readingOrderRtl.addEventListener('click', () => openWithReadingOrder(true));
  els.readingOrderClose.addEventListener('click', hideReadingOrder);
  els.resumeContinue.addEventListener('click', resumePrimary);
  els.resumeDiscard.addEventListener('click', resumeSecondary);
  const readingBackdrop = els.readingOrderModal.querySelector(
    '[data-close-reading-order]',
  );
  if (readingBackdrop) {
    readingBackdrop.addEventListener('click', hideReadingOrder);
  }

  els.btnPrev.addEventListener('click', () => loadPage(state.pageIndex - 1));
  els.btnNext.addEventListener('click', () => loadPage(state.pageIndex + 1));
  els.pageNumber.addEventListener('change', () => {
    loadPage(Number.parseInt(els.pageNumber.value, 10) - 1);
  });
  els.pageSelect.addEventListener('change', () => {
    loadPage(Number.parseInt(els.pageSelect.value, 10));
  });
  els.btnZoomIn.addEventListener('click', () => setZoom(state.zoom * 1.2));
  els.btnZoomOut.addEventListener('click', () => setZoom(state.zoom / 1.2));
  els.btnFit.addEventListener('click', () => setZoom(1));
  els.btnAddPanel.addEventListener('click', addPanel);
  els.btnDrawNew.addEventListener('click', drawNewHandle);
  els.btnMoveUp.addEventListener('click', () => moveSelectedPanel('up'));
  els.btnMoveDown.addEventListener('click', () => moveSelectedPanel('down'));
  els.btnResetPage.addEventListener('click', resetPage);

  els.page.addEventListener('pointerdown', onPointerDown);
  els.page.addEventListener('pointermove', onPointerMove);
  els.page.addEventListener('pointerup', onPointerUp);
  els.page.addEventListener('pointercancel', onPointerCancel);
  els.page.addEventListener('pointerleave', () => {
    if (state.drag) return;
    state.hover = null;
    els.page.style.cursor = 'default';
    drawOverlay();
  });

  window.addEventListener('resize', () => {
    layoutPage();
    drawOverlay();
  });
  window.addEventListener('keydown', onKeyDown);
  window.addEventListener('pagehide', flushDraftsOnHide);
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'hidden') flushDraftsOnHide();
  });
  els.viewport.addEventListener(
    'wheel',
    (event) => {
      if (!event.ctrlKey) return;
      event.preventDefault();
      setZoom(state.zoom * (event.deltaY < 0 ? 1.12 : 0.89));
    },
    { passive: false },
  );
}

async function init() {
  bindEvents();
  const requestedView = new URLSearchParams(location.search).get('view');
  if (requestedView === 'batch') {
    setView('batch');
  }
  try {
    const session = await api('/api/session');
    const match = location.hash.match(/page=(\d+)/);
    const initial = match ? Number.parseInt(match[1], 10) - 1 : undefined;
    await applyDetectedSession(session, { pageIndex: initial });
    await refreshBatchStatus({ silent: true });
    updateBatchControls();
  } catch (error) {
    showToast(`No se pudo iniciar el editor: ${error.message}`, 'error', 8000);
    els.modeHint.textContent = 'Error al cargar el editor.';
  }
}

init();
