
(function () {
  'use strict';

  const CFG = JSON.parse(document.getElementById('boardConfig').textContent);
  const IS_TEACHER = CFG.role === 'teacher';
  const CSRF = document.querySelector('input[name=csrfmiddlewaretoken]').value;

  const $ = (id) => document.getElementById(id);
  const stage = $('stage');
  const canvas = $('canvas');
  let ctx = canvas.getContext('2d');   
  const cursorsLayer = $('cursors');
  const textEditor = $('textEditor');
  const remoteCursors = new Map();     

  const uuid = () => (crypto.randomUUID ? crypto.randomUUID() : 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, (c) => {
    const r = Math.random() * 16 | 0; return (c === 'x' ? r : (r & 0x3 | 0x8)).toString(16);
  }));
  const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
  const now = () => performance.now();

  const USER_COLORS = ['#7c6aff', '#1cb0f6', '#58cc02', '#ffb020', '#ff6b6b', '#e455b6', '#0e9f7e', '#c57000'];
  const userColor = (id) => USER_COLORS[Math.abs(Number(id) || 0) % USER_COLORS.length];

  
  const state = {
    elements: new Map(),        
    order: [],                  
    selection: new Set(),
    tool: 'pen',
    color: '#1a1a2e',
    width: 4,
    fill: false,
    view: { x: 0, y: 0, scale: 1 },
    canEdit: CFG.canEdit,
    studentsCanEdit: CFG.studentsCanEdit,
    isOpen: CFG.isOpen,
    requiresKey: CFG.requiresKey,
    accessKey: CFG.accessKey || '',
    users: [],
    liveStrokes: new Map(),    
    dragPreview: new Map(),     
    images: new Map(),          
    dirty: true,
  };

  if (document.documentElement.classList.contains('dark')) state.color = '#edeef4';

  function sortOrder() {
    state.order = [...state.elements.values()].sort((a, b) => (a.z || 0) - (b.z || 0)).map((e) => e.id);
  }
  function putElement(el) {
    state.elements.set(el.id, el);
    sortOrder();
    if (el.kind === 'image') loadImage(el.image);
    requestRender();
  }
  function removeElements(ids) {
    for (const id of ids) { state.elements.delete(id); state.selection.delete(id); }
    sortOrder();
    requestRender();
  }
  function loadImage(imageId) {
    if (state.images.has(imageId)) return;
    const img = new Image();
    img.onload = requestRender;
    img.src = CFG.urls.image.replace('00000000-0000-0000-0000-000000000000', imageId);
    state.images.set(imageId, img);
  }


  const toWorld = (sx, sy) => ({ x: sx / state.view.scale + state.view.x, y: sy / state.view.scale + state.view.y });
  const toScreen = (wx, wy) => ({ x: (wx - state.view.x) * state.view.scale, y: (wy - state.view.y) * state.view.scale });

  function bounds(el) {
    switch (el.kind) {
      case 'path': {
        let x1 = Infinity, y1 = Infinity, x2 = -Infinity, y2 = -Infinity;
        for (const [x, y] of el.points) { if (x < x1) x1 = x; if (y < y1) y1 = y; if (x > x2) x2 = x; if (y > y2) y2 = y; }
        const p = (el.stroke || 3) / 2;
        return { x: x1 - p, y: y1 - p, w: x2 - x1 + p * 2, h: y2 - y1 + p * 2 };
      }
      case 'line': {
        const x = Math.min(el.x, el.x2), y = Math.min(el.y, el.y2);
        return { x, y, w: Math.abs(el.x2 - el.x), h: Math.abs(el.y2 - el.y) };
      }
      case 'text': {
        const m = measureText(el);
        return { x: el.x, y: el.y, w: m.w, h: m.h };
      }
      default:
        return { x: el.x, y: el.y, w: el.w, h: el.h };
    }
  }

  function measureText(el) {
    ctx.save();
    ctx.font = `700 ${el.size}px Nunito, sans-serif`;
    const lines = (el.text || '').split('\n');
    let w = 0;
    for (const line of lines) w = Math.max(w, ctx.measureText(line || ' ').width);
    ctx.restore();
    return { w: Math.max(w, el.size * 0.6), h: lines.length * el.size * 1.25 };
  }

  function distToSegment(px, py, ax, ay, bx, by) {
    const dx = bx - ax, dy = by - ay;
    const len2 = dx * dx + dy * dy;
    let t = len2 ? ((px - ax) * dx + (py - ay) * dy) / len2 : 0;
    t = clamp(t, 0, 1);
    const cx = ax + t * dx, cy = ay + t * dy;
    return Math.hypot(px - cx, py - cy);
  }

  function hitTest(el, wx, wy, tol) {
    const b = bounds(el);
    if (wx < b.x - tol || wx > b.x + b.w + tol || wy < b.y - tol || wy > b.y + b.h + tol) return false;
    if (el.kind === 'path') {
      const r = (el.stroke || 3) / 2 + tol;
      const pts = el.points;
      if (pts.length === 1) return Math.hypot(wx - pts[0][0], wy - pts[0][1]) <= r;
      for (let i = 1; i < pts.length; i++) {
        if (distToSegment(wx, wy, pts[i - 1][0], pts[i - 1][1], pts[i][0], pts[i][1]) <= r) return true;
      }
      return false;
    }
    if (el.kind === 'line') return distToSegment(wx, wy, el.x, el.y, el.x2, el.y2) <= (el.stroke || 3) / 2 + tol;
    if ((el.kind === 'rect' || el.kind === 'ellipse') && !el.fill) {
      
      const inner = tol + (el.stroke || 3);
      const inside = wx > b.x + inner && wx < b.x + b.w - inner && wy > b.y + inner && wy < b.y + b.h - inner;
      return !inside;
    }
    return true;
  }

  function pickAt(wx, wy) {
    const tol = 6 / state.view.scale;
    for (let i = state.order.length - 1; i >= 0; i--) {
      const el = state.elements.get(state.order[i]);
      if (el && hitTest(el, wx, wy, tol)) return el;
    }
    return null;
  }

  function canModify(el) {
    if (!state.canEdit) return false;
    return IS_TEACHER || el.by === CFG.me.id;
  }


  let renderQueued = false;
  function requestRender() {
    if (renderQueued) return;
    renderQueued = true;
    requestAnimationFrame(() => { renderQueued = false; render(); });
  }

  function resizeCanvas() {
    const dpr = window.devicePixelRatio || 1;
    const rect = stage.getBoundingClientRect();
    canvas.width = Math.round(rect.width * dpr);
    canvas.height = Math.round(rect.height * dpr);
    requestRender();
  }

  function drawGrid(w, h) {
    const s = state.view.scale;
    let step = 40;
    while (step * s < 24) step *= 2;
    while (step * s > 96) step /= 2;
    const startX = Math.floor(state.view.x / step) * step;
    const startY = Math.floor(state.view.y / step) * step;
    ctx.strokeStyle = getComputedStyle(document.documentElement).getPropertyValue('--grid').trim() || '#e6e8f0';
    ctx.lineWidth = 1;
    ctx.beginPath();
    for (let x = startX; x < state.view.x + w / s; x += step) { const sx = Math.round((x - state.view.x) * s) + .5; ctx.moveTo(sx, 0); ctx.lineTo(sx, h); }
    for (let y = startY; y < state.view.y + h / s; y += step) { const sy = Math.round((y - state.view.y) * s) + .5; ctx.moveTo(0, sy); ctx.lineTo(w, sy); }
    ctx.stroke();
  }

  function drawPath(points, color, width, opacity) {
    if (!points.length) return;
    ctx.globalAlpha = opacity ?? 1;
    ctx.strokeStyle = color; ctx.lineWidth = width; ctx.lineCap = 'round'; ctx.lineJoin = 'round';
    ctx.beginPath();
    if (points.length === 1) {
      ctx.arc(points[0][0], points[0][1], width / 2, 0, Math.PI * 2);
      ctx.fillStyle = color; ctx.fill();
    } else {
      ctx.moveTo(points[0][0], points[0][1]);
      for (let i = 1; i < points.length - 1; i++) {
        const mx = (points[i][0] + points[i + 1][0]) / 2, my = (points[i][1] + points[i + 1][1]) / 2;
        ctx.quadraticCurveTo(points[i][0], points[i][1], mx, my);
      }
      const last = points[points.length - 1];
      ctx.lineTo(last[0], last[1]);
      ctx.stroke();
    }
    ctx.globalAlpha = 1;
  }

  function wrapLines(text, maxWidth) {
    const out = [];
    for (const para of (text || '').split('\n')) {
      let line = '';
      for (const word of para.split(' ')) {
        const test = line ? line + ' ' + word : word;
        if (ctx.measureText(test).width > maxWidth && line) { out.push(line); line = word; } else line = test;
      }
      out.push(line);
    }
    return out;
  }

  function drawElement(el, offset) {
    const dx = offset ? offset.dx : 0, dy = offset ? offset.dy : 0;
    ctx.save();
    if (dx || dy) ctx.translate(dx, dy);
    switch (el.kind) {
      case 'path':
        drawPath(el.points, el.color, el.stroke, el.opacity);
        break;
      case 'rect':
        ctx.lineWidth = el.stroke; ctx.strokeStyle = el.color;
        if (el.fill) { ctx.fillStyle = el.fill; ctx.fillRect(el.x, el.y, el.w, el.h); }
        ctx.strokeRect(el.x, el.y, el.w, el.h);
        break;
      case 'ellipse':
        ctx.lineWidth = el.stroke; ctx.strokeStyle = el.color;
        ctx.beginPath(); ctx.ellipse(el.x + el.w / 2, el.y + el.h / 2, el.w / 2, el.h / 2, 0, 0, Math.PI * 2);
        if (el.fill) { ctx.fillStyle = el.fill; ctx.fill(); }
        ctx.stroke();
        break;
      case 'line': {
        ctx.lineWidth = el.stroke; ctx.strokeStyle = el.color; ctx.lineCap = 'round';
        ctx.beginPath(); ctx.moveTo(el.x, el.y); ctx.lineTo(el.x2, el.y2); ctx.stroke();
        if (el.arrow) {
          const ang = Math.atan2(el.y2 - el.y, el.x2 - el.x);
          const len = Math.max(10, el.stroke * 4);
          ctx.fillStyle = el.color;
          ctx.beginPath();
          ctx.moveTo(el.x2, el.y2);
          ctx.lineTo(el.x2 - len * Math.cos(ang - 0.45), el.y2 - len * Math.sin(ang - 0.45));
          ctx.lineTo(el.x2 - len * Math.cos(ang + 0.45), el.y2 - len * Math.sin(ang + 0.45));
          ctx.closePath(); ctx.fill();
        }
        break;
      }
      case 'text': {
        ctx.font = `700 ${el.size}px Nunito, sans-serif`;
        ctx.fillStyle = el.color; ctx.textBaseline = 'top';
        el.text.split('\n').forEach((line, i) => ctx.fillText(line, el.x, el.y + i * el.size * 1.25));
        break;
      }
      case 'note': {
        ctx.fillStyle = el.color;
        ctx.shadowColor = 'rgba(0,0,0,.18)'; ctx.shadowBlur = 12; ctx.shadowOffsetY = 4;
        roundRect(el.x, el.y, el.w, el.h, 10); ctx.fill();
        ctx.shadowColor = 'transparent';
        ctx.fillStyle = '#1a1a2e'; ctx.textBaseline = 'top';
        const size = 18;
        ctx.font = `700 ${size}px Nunito, sans-serif`;
        const lines = wrapLines(el.text, el.w - 28);
        const maxLines = Math.floor((el.h - 28) / (size * 1.3));
        lines.slice(0, Math.max(1, maxLines)).forEach((line, i) => ctx.fillText(line, el.x + 14, el.y + 14 + i * size * 1.3));
        break;
      }
      case 'image': {
        const img = state.images.get(el.image);
        if (img && img.complete && img.naturalWidth) ctx.drawImage(img, el.x, el.y, el.w, el.h);
        else { ctx.fillStyle = 'rgba(124,106,255,.08)'; ctx.fillRect(el.x, el.y, el.w, el.h); }
        break;
      }
    }
    ctx.restore();
  }

  function roundRect(x, y, w, h, r) {
    r = Math.min(r, w / 2, h / 2);
    ctx.beginPath();
    ctx.moveTo(x + r, y); ctx.arcTo(x + w, y, x + w, y + h, r); ctx.arcTo(x + w, y + h, x, y + h, r);
    ctx.arcTo(x, y + h, x, y, r); ctx.arcTo(x, y, x + w, y, r); ctx.closePath();
  }

  function drawSelection() {
    if (!state.selection.size) return;
    const s = state.view.scale;
    ctx.save();
    ctx.strokeStyle = '#7c6aff'; ctx.lineWidth = 1.5 / s; ctx.setLineDash([6 / s, 4 / s]);
    for (const id of state.selection) {
      const el = state.elements.get(id);
      if (!el) continue;
      const off = draft && draft.type === 'move' ? draft.offset : null;
      const b = bounds(el);
      const pad = 6 / s;
      const x = b.x - pad + (off ? off.dx : 0), y = b.y - pad + (off ? off.dy : 0);
      ctx.strokeRect(x, y, b.w + pad * 2, b.h + pad * 2);
      if (state.selection.size === 1 && canResize(el)) {
        ctx.setLineDash([]);
        ctx.fillStyle = '#fff';
        const hs = 9 / s;
        ctx.fillRect(x + b.w + pad * 2 - hs / 2, y + b.h + pad * 2 - hs / 2, hs, hs);
        ctx.strokeRect(x + b.w + pad * 2 - hs / 2, y + b.h + pad * 2 - hs / 2, hs, hs);
        ctx.setLineDash([6 / s, 4 / s]);
      }
    }
    ctx.restore();
  }

  const canResize = (el) => ['rect', 'ellipse', 'note', 'image', 'text'].includes(el.kind);

  function resizeHandleAt(el, wx, wy) {
    if (!canResize(el)) return false;
    const s = state.view.scale;
    const b = bounds(el);
    const pad = 6 / s, hs = 14 / s;
    const hx = b.x + b.w + pad, hy = b.y + b.h + pad;
    return Math.abs(wx - hx) <= hs && Math.abs(wy - hy) <= hs;
  }

  function render() {
    const dpr = window.devicePixelRatio || 1;
    const w = canvas.width / dpr, h = canvas.height / dpr;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    drawGrid(w, h);

    ctx.save();
    ctx.scale(state.view.scale, state.view.scale);
    ctx.translate(-state.view.x, -state.view.y);

    for (const id of state.order) {
      const el = state.elements.get(id);
      if (!el) continue;
      let offset = state.dragPreview.get(id) || null;
      if (draft && draft.type === 'move' && state.selection.has(id)) offset = draft.offset;
      if (draft && draft.type === 'resize' && draft.id === id) { drawElement(draft.preview); continue; }
      drawElement(el, offset);
    }

    for (const ls of state.liveStrokes.values()) drawPath(ls.points, ls.color, ls.stroke, ls.opacity);
    if (draft && draft.type === 'draw') drawPath(draft.points, draft.color, draft.stroke, draft.opacity);
    if (draft && draft.type === 'shape') drawElement(draft.el);

    drawSelection();
    ctx.restore();

    for (const node of remoteCursors.values()) placeCursor(node);
  }


  const net = {
    ws: null, retries: 0, alive: false, pingTimer: null,
    connect() {
      setConn('connecting');
      const proto = location.protocol === 'https:' ? 'wss://' : 'ws://';
      const ws = new WebSocket(proto + location.host + CFG.wsPath);
      this.ws = ws;
      ws.onopen = () => { this.retries = 0; this.alive = true; setConn('online'); this.startPing(); };
      ws.onmessage = (e) => { let msg; try { msg = JSON.parse(e.data); } catch { return; } handleMessage(msg); };
      ws.onclose = (e) => {
        this.alive = false; this.stopPing();
        if ([4001, 4003, 4004, 4005].includes(e.code)) { setConn('offline'); return; }
        if (!state.isOpen) { setConn('offline'); return; }
        setConn('offline');
        const delay = Math.min(15000, 800 * Math.pow(1.7, this.retries++));
        setTimeout(() => this.connect(), delay);
      };
      ws.onerror = () => {};
    },
    send(obj) {
      if (this.alive && this.ws.readyState === WebSocket.OPEN) this.ws.send(JSON.stringify(obj));
    },
    startPing() { this.stopPing(); this.pingTimer = setInterval(() => this.send({ t: 'ping' }), 25000); },
    stopPing() { if (this.pingTimer) clearInterval(this.pingTimer); this.pingTimer = null; },
  };

  function setConn(stateName) {
    const pill = $('connPill');
    pill.dataset.state = stateName;
    $('connText').textContent = { online: 'Онлайн', connecting: 'Подключение…', offline: 'Нет связи' }[stateName];
  }

  function handleMessage(msg) {
    switch (msg.t) {
      case 'init':
        state.elements.clear();
        for (const el of msg.elements) { state.elements.set(el.id, el); if (el.kind === 'image') loadImage(el.image); }
        sortOrder();
        applySettings(msg.settings, msg.me);
        setUsers(msg.users);
        if (!initialFitDone) { initialFitDone = true; zoomFit(); }
        requestRender();
        break;
      case 'add':
      case 'update':
        putElement(msg.el);
        state.liveStrokes.delete(msg.el.id);
        for (const id of [msg.el.id]) state.dragPreview.delete(id);
        break;
      case 'delete':
        removeElements(msg.ids);
        break;
      case 'clear':
        state.elements.clear(); state.selection.clear(); sortOrder(); history.clear(); requestRender();
        if (msg.by !== CFG.me.id) toast('Преподаватель очистил доску');
        break;
      case 'stroke':
        if (msg.by === CFG.me.id) break;
        if (msg.start || !state.liveStrokes.has(msg.id)) state.liveStrokes.set(msg.id, { points: [], color: msg.color, stroke: msg.stroke, opacity: msg.opacity });
        state.liveStrokes.get(msg.id).points.push(...msg.pts);
        requestRender();
        break;
      case 'drag':
        if (msg.by === CFG.me.id) break;
        for (const id of msg.ids) { if (msg.dx === 0 && msg.dy === 0) state.dragPreview.delete(id); else state.dragPreview.set(id, { dx: msg.dx, dy: msg.dy }); }
        requestRender();
        break;
      case 'cursor':
        if (msg.by !== CFG.me.id) updateRemoteCursor(msg);
        break;
      case 'presence':
      case 'pong':
        setUsers(msg.users);
        break;
      case 'settings':
        applySettings({ students_can_edit: msg.students_can_edit }, { can_edit: msg.can_edit });
        if (!IS_TEACHER) toast(msg.can_edit ? 'Преподаватель разрешил рисовать' : 'Преподаватель отключил редактирование');
        break;
      case 'renamed':
        setTitle(msg.title);
        break;
      case 'closed':
        state.isOpen = false;
        if (IS_TEACHER) { toast('Доска закрыта для студентов'); setConn('offline'); }
        else showOverlay('Доска закрыта', 'Преподаватель завершил работу с доской.');
        break;
      case 'kicked':
        showOverlay('Доступ отозван', msg.reason || 'Введите новый ключ доступа.');
        break;
      case 'error':
        toast(msg.msg || 'Ошибка', 'error');
        if (msg.code === 'forbidden' || msg.code === 'invalid' || msg.code === 'limit') history.dropLast();
        break;
    }
  }

  function applySettings(settings, me) {
    if (settings && typeof settings.students_can_edit === 'boolean') state.studentsCanEdit = settings.students_can_edit;
    if (settings && settings.title) setTitle(settings.title);
    if (me && typeof me.can_edit === 'boolean') state.canEdit = me.can_edit;
    else state.canEdit = IS_TEACHER || state.studentsCanEdit;
    updateEditUI();
  }


  const history = {
    undo: [], redo: [], max: 60,
    push(entry) { this.undo.push(entry); if (this.undo.length > this.max) this.undo.shift(); this.redo = []; },
    dropLast() { this.undo.pop(); },
    clear() { this.undo = []; this.redo = []; },
    doUndo() {
      const e = this.undo.pop(); if (!e) return;
      this.apply(invert(e)); this.redo.push(e);
    },
    doRedo() {
      const e = this.redo.pop(); if (!e) return;
      this.apply(e); this.undo.push(e);
    },
    apply(e) {
      if (e.type === 'add') { for (const el of e.els) { putElement(el); net.send({ t: 'add', el }); } }
      if (e.type === 'delete') { removeElements(e.els.map((x) => x.id)); net.send({ t: 'delete', ids: e.els.map((x) => x.id) }); }
      if (e.type === 'update') { for (const el of e.after) { putElement(el); net.send({ t: 'update', el }); } }
    },
  };
  function invert(e) {
    if (e.type === 'add') return { type: 'delete', els: e.els };
    if (e.type === 'delete') return { type: 'add', els: e.els };
    return { type: 'update', before: e.after, after: e.before };
  }

  function commitAdd(el) {
    el.by = CFG.me.id; el.z = (state.order.length ? (state.elements.get(state.order[state.order.length - 1]).z || 0) : 0) + 1;
    putElement(el);
    net.send({ t: 'add', el });
    history.push({ type: 'add', els: [el] });
  }
  function commitUpdate(before, after) {
    putElement(after);
    net.send({ t: 'update', el: after });
    history.push({ type: 'update', before: [before], after: [after] });
  }
  function commitDelete(ids) {
    const els = ids.map((id) => state.elements.get(id)).filter(Boolean).filter(canModify);
    if (!els.length) return;
    removeElements(els.map((e) => e.id));
    net.send({ t: 'delete', ids: els.map((e) => e.id) });
    history.push({ type: 'delete', els });
  }


  let draft = null;        
  let spaceDown = false;
  let initialFitDone = false;
  let lastCursorSent = 0;
  let lastStrokeSent = 0;
  let lastDragSent = 0;

  const pointerPos = (e) => { const r = canvas.getBoundingClientRect(); return { x: e.clientX - r.left, y: e.clientY - r.top }; };

  function setTool(tool) {
    if (!state.canEdit && !['select', 'hand'].includes(tool)) tool = 'hand';
    if (tool === 'image') { $('fileInput').click(); return; }
    state.tool = tool;
    stage.dataset.tool = tool;
    document.querySelectorAll('.tool[data-tool]').forEach((b) => b.classList.toggle('is-active', b.dataset.tool === tool));
    const stylebar = $('stylebar');
    const showStyle = ['pen', 'marker', 'rect', 'ellipse', 'line', 'arrow', 'text', 'note'].includes(tool) || (tool === 'select' && state.selection.size);
    stylebar.classList.toggle('is-hidden', !showStyle);
    const fillable = ['rect', 'ellipse'].includes(tool) || (tool === 'select' && [...state.selection].some((id) => ['rect', 'ellipse'].includes((state.elements.get(id) || {}).kind)));
    $('fillToggle').hidden = !fillable; $('fillSep').hidden = !fillable;
    $('widths').hidden = ['text', 'note'].includes(tool);
    if (tool !== 'select') { state.selection.clear(); requestRender(); }
  }

  canvas.addEventListener('pointerdown', (e) => {
    if (e.button === 1 || spaceDown || state.tool === 'hand' || (!state.canEdit && state.tool !== 'select')) {
      startPan(e); return;
    }
    if (textEditor.hidden === false) commitTextEditor();
    const p = pointerPos(e), w = toWorld(p.x, p.y);
    canvas.setPointerCapture(e.pointerId);

    if (state.tool === 'select') {
  
      if (state.selection.size === 1) {
        const el = state.elements.get([...state.selection][0]);
        if (el && canModify(el) && resizeHandleAt(el, w.x, w.y)) {
          draft = { type: 'resize', id: el.id, start: w, before: JSON.parse(JSON.stringify(el)), preview: JSON.parse(JSON.stringify(el)) };
          stage.classList.add('is-resizing');
          return;
        }
      }
      const hit = pickAt(w.x, w.y);
      if (hit) {
        if (!e.shiftKey && !state.selection.has(hit.id)) state.selection.clear();
        state.selection.add(hit.id);
        if (canModify(hit)) {
          draft = { type: 'move', start: w, offset: { dx: 0, dy: 0 }, ids: [...state.selection].filter((id) => canModify(state.elements.get(id))), moved: false };
          stage.classList.add('is-moving');
        }
      } else {
        state.selection.clear();
        startPan(e);
      }
      setTool('select');
      requestRender();
      return;
    }

    if (!state.canEdit) return;

    if (state.tool === 'pen' || state.tool === 'marker') {
      const isMarker = state.tool === 'marker';
      draft = {
        type: 'draw', id: uuid(), points: [[w.x, w.y]], pending: [[w.x, w.y]],
        color: state.color, stroke: isMarker ? state.width * 3 : state.width, opacity: isMarker ? 0.35 : 1, started: false,
      };
      requestRender();
      return;
    }
    if (state.tool === 'eraser') {
      draft = { type: 'erase', erased: new Set() };
      eraseAt(w);
      return;
    }
    if (['rect', 'ellipse', 'line', 'arrow'].includes(state.tool)) {
      const kind = state.tool === 'arrow' ? 'line' : state.tool;
      const el = { id: uuid(), kind, x: w.x, y: w.y, color: state.color, stroke: state.width };
      if (kind === 'line') { el.x2 = w.x; el.y2 = w.y; el.arrow = state.tool === 'arrow'; }
      else { el.w = 1; el.h = 1; el.fill = state.fill ? withAlpha(state.color) : ''; }
      draft = { type: 'shape', start: w, el };
      return;
    }
    if (state.tool === 'text') {
      e.preventDefault(); 
      openTextEditor({ id: uuid(), kind: 'text', x: w.x, y: w.y, size: fontSizeForWidth(), color: state.color, text: '' }, true);
      return;
    }
    if (state.tool === 'note') {
      e.preventDefault();
      const el = { id: uuid(), kind: 'note', x: w.x - 110, y: w.y - 80, w: 220, h: 160, color: noteColor(), text: '' };
      openTextEditor(el, true);
      return;
    }
  });

  canvas.addEventListener('pointermove', (e) => {
    const p = pointerPos(e), w = toWorld(p.x, p.y);
    const t = now();
    if (t - lastCursorSent > 60) { lastCursorSent = t; net.send({ t: 'cursor', x: Math.round(w.x), y: Math.round(w.y) }); }

    if (!draft) {
      if (state.tool === 'select') {
        const sel = state.selection.size === 1 ? state.elements.get([...state.selection][0]) : null;
        stage.classList.toggle('is-resizing', !!(sel && canModify(sel) && resizeHandleAt(sel, w.x, w.y)));
      }
      return;
    }
    switch (draft.type) {
      case 'pan':
        state.view.x = draft.viewStart.x - (p.x - draft.start.x) / state.view.scale;
        state.view.y = draft.viewStart.y - (p.y - draft.start.y) / state.view.scale;
        requestRender();
        break;
      case 'draw': {
        const last = draft.points[draft.points.length - 1];
        if (Math.hypot(w.x - last[0], w.y - last[1]) < 0.75 / state.view.scale) break;
        if (draft.points.length >= 4000) break;
        const pt = [Math.round(w.x * 100) / 100, Math.round(w.y * 100) / 100];
        draft.points.push(pt); draft.pending.push(pt);
        if (t - lastStrokeSent > 45) flushStroke();
        requestRender();
        break;
      }
      case 'erase':
        eraseAt(w);
        break;
      case 'shape': {
        const el = draft.el;
        if (el.kind === 'line') {
          el.x2 = w.x; el.y2 = w.y;
          if (e.shiftKey) { const ang = Math.round(Math.atan2(w.y - el.y, w.x - el.x) / (Math.PI / 4)) * (Math.PI / 4); const len = Math.hypot(w.x - el.x, w.y - el.y); el.x2 = el.x + Math.cos(ang) * len; el.y2 = el.y + Math.sin(ang) * len; }
        } else {
          let dw = w.x - draft.start.x, dh = w.y - draft.start.y;
          if (e.shiftKey) { const m = Math.max(Math.abs(dw), Math.abs(dh)); dw = Math.sign(dw || 1) * m; dh = Math.sign(dh || 1) * m; }
          el.x = Math.min(draft.start.x, draft.start.x + dw); el.y = Math.min(draft.start.y, draft.start.y + dh);
          el.w = Math.max(1, Math.abs(dw)); el.h = Math.max(1, Math.abs(dh));
        }
        requestRender();
        break;
      }
      case 'move':
        draft.offset = { dx: w.x - draft.start.x, dy: w.y - draft.start.y };
        draft.moved = draft.moved || Math.hypot(draft.offset.dx, draft.offset.dy) > 1 / state.view.scale;
        if (t - lastDragSent > 60) { lastDragSent = t; net.send({ t: 'drag', ids: draft.ids.slice(0, 50), dx: Math.round(draft.offset.dx), dy: Math.round(draft.offset.dy) }); }
        requestRender();
        break;
      case 'resize': {
        const b = draft.before, pv = draft.preview;
        const nw = Math.max(8, (b.kind === 'text' ? measureText(b).w : b.w) + (w.x - draft.start.x));
        if (b.kind === 'text') {
          const ratio = nw / Math.max(1, measureText(b).w);
          pv.size = clamp(b.size * ratio, 8, 240);
        } else {
          const keep = b.kind === 'image' || e.shiftKey;
          pv.w = nw;
          pv.h = keep ? nw * (b.h / b.w) : Math.max(8, b.h + (w.y - draft.start.y));
        }
        requestRender();
        break;
      }
    }
  });

  canvas.addEventListener('pointerup', finishPointer);
  canvas.addEventListener('pointercancel', finishPointer);

  function finishPointer(e) {
    if (!draft) return;
    const d = draft; draft = null;
    stage.classList.remove('is-panning', 'is-moving', 'is-resizing');
    try { canvas.releasePointerCapture(e.pointerId); } catch {}
    switch (d.type) {
      case 'draw': {
        draft = d; flushStroke(); draft = null;
        commitAdd({ id: d.id, kind: 'path', points: d.points, color: d.color, stroke: d.stroke, opacity: d.opacity });
        break;
      }
      case 'shape': {
        const el = d.el;
        const size = el.kind === 'line' ? Math.hypot(el.x2 - el.x, el.y2 - el.y) : Math.max(el.w, el.h);
        if (size >= 3 / state.view.scale) commitAdd(el);
        requestRender();
        break;
      }
      case 'move': {
        net.send({ t: 'drag', ids: d.ids.slice(0, 50), dx: 0, dy: 0 });
        if (d.moved) {
          const before = [], after = [];
          for (const id of d.ids) {
            const el = state.elements.get(id); if (!el) continue;
            const moved = translated(el, d.offset.dx, d.offset.dy);
            before.push(el); after.push(moved);
            putElement(moved); net.send({ t: 'update', el: moved });
          }
          if (after.length) history.push({ type: 'update', before, after });
        }
        requestRender();
        break;
      }
      case 'resize': {
        const el = state.elements.get(d.id);
        if (el) commitUpdate(d.before, d.preview);
        break;
      }
      case 'erase':
        break;
    }
  }

  function startPan(e) {
    const p = pointerPos(e);
    draft = { type: 'pan', start: p, viewStart: { ...state.view } };
    stage.classList.add('is-panning');
    canvas.setPointerCapture(e.pointerId);
  }

  function flushStroke() {
    if (!draft || draft.type !== 'draw' || !draft.pending.length) return;
    lastStrokeSent = now();
    net.send({ t: 'stroke', id: draft.id, pts: draft.pending.splice(0, 200), color: draft.color, stroke: draft.stroke, opacity: draft.opacity, start: !draft.started });
    draft.started = true;
  }

  function eraseAt(w) {
    const el = pickAt(w.x, w.y);
    if (el && canModify(el) && !draft.erased.has(el.id)) { draft.erased.add(el.id); commitDelete([el.id]); }
  }

  function translated(el, dx, dy) {
    const c = JSON.parse(JSON.stringify(el));
    if (c.kind === 'path') c.points = c.points.map(([x, y]) => [Math.round((x + dx) * 100) / 100, Math.round((y + dy) * 100) / 100]);
    else { c.x += dx; c.y += dy; if (c.kind === 'line') { c.x2 += dx; c.y2 += dy; } }
    return c;
  }

  
  function withAlpha(hex) {
    const n = parseInt(hex.slice(1), 16);
    const mix = (c) => Math.round(c + (255 - c) * 0.72).toString(16).padStart(2, '0');
    return '#' + mix(n >> 16 & 255) + mix(n >> 8 & 255) + mix(n & 255);
  }
  const fontSizeForWidth = () => ({ 2: 18, 4: 24, 8: 36, 14: 56 }[state.width] || 24);
  const NOTE_COLORS = { '#1a1a2e': '#fff3a3', '#edeef4': '#fff3a3', '#7c6aff': '#e6e1ff', '#1cb0f6': '#d6f0ff', '#58cc02': '#dcf7c5', '#ffb020': '#ffe9b8', '#ff6b6b': '#ffd9d9', '#ffffff': '#ffffff' };
  const noteColor = () => NOTE_COLORS[state.color] || '#fff3a3';

  
  stage.addEventListener('wheel', (e) => {
    e.preventDefault();
    const p = pointerPos(e);
    if (e.ctrlKey || e.metaKey) {
      zoomAt(p, Math.exp(-e.deltaY * 0.0015));
    } else {
      state.view.x += e.deltaX / state.view.scale;
      state.view.y += e.deltaY / state.view.scale;
      requestRender();
    }
  }, { passive: false });

  function zoomAt(p, factor) {
    const before = toWorld(p.x, p.y);
    state.view.scale = clamp(state.view.scale * factor, 0.1, 8);
    const after = toWorld(p.x, p.y);
    state.view.x += before.x - after.x; state.view.y += before.y - after.y;
    updateZoomLabel(); requestRender();
  }
  function updateZoomLabel() { $('zoomVal').textContent = Math.round(state.view.scale * 100) + '%'; }
  function zoomFit() {
    const rect = stage.getBoundingClientRect();
    if (!state.elements.size) { state.view = { x: -rect.width / 2, y: -rect.height / 2, scale: 1 }; updateZoomLabel(); requestRender(); return; }
    let x1 = Infinity, y1 = Infinity, x2 = -Infinity, y2 = -Infinity;
    for (const el of state.elements.values()) { const b = bounds(el); x1 = Math.min(x1, b.x); y1 = Math.min(y1, b.y); x2 = Math.max(x2, b.x + b.w); y2 = Math.max(y2, b.y + b.h); }
    const pad = 80;
    const scale = clamp(Math.min(rect.width / (x2 - x1 + pad * 2), rect.height / (y2 - y1 + pad * 2)), 0.1, 2);
    state.view.scale = scale;
    state.view.x = (x1 + x2) / 2 - rect.width / 2 / scale;
    state.view.y = (y1 + y2) / 2 - rect.height / 2 / scale;
    updateZoomLabel(); requestRender();
  }

  
  let pinch = null;
  stage.addEventListener('touchstart', (e) => { if (e.touches.length === 2) { draft = null; pinch = pinchInfo(e); } }, { passive: true });
  stage.addEventListener('touchmove', (e) => {
    if (e.touches.length !== 2 || !pinch) return;
    e.preventDefault();
    const cur = pinchInfo(e);
    zoomAt(cur.center, cur.dist / pinch.dist);
    state.view.x -= (cur.center.x - pinch.center.x) / state.view.scale;
    state.view.y -= (cur.center.y - pinch.center.y) / state.view.scale;
    pinch = cur; requestRender();
  }, { passive: false });
  stage.addEventListener('touchend', () => { pinch = null; }, { passive: true });
  function pinchInfo(e) {
    const r = canvas.getBoundingClientRect();
    const a = e.touches[0], b = e.touches[1];
    return { dist: Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY), center: { x: (a.clientX + b.clientX) / 2 - r.left, y: (a.clientY + b.clientY) / 2 - r.top } };
  }


  canvas.addEventListener('dblclick', (e) => {
    if (!state.canEdit) return;
    const p = pointerPos(e), w = toWorld(p.x, p.y);
    const el = pickAt(w.x, w.y);
    if (el && (el.kind === 'text' || el.kind === 'note') && canModify(el)) { setTool('select'); state.selection.clear(); openTextEditor(JSON.parse(JSON.stringify(el)), false); }
  });


  let editing = null;
  function openTextEditor(el, isNew) {
    editing = { el, isNew, before: isNew ? null : state.elements.get(el.id) };
    if (isNew && !el.id) el.id = uuid();
    positionTextEditor();
    textEditor.value = el.text || '';
    textEditor.hidden = false;
    requestAnimationFrame(() => { textEditor.focus(); if (!isNew) textEditor.select(); });
    requestRender();
  }
  function positionTextEditor() {
    const el = editing.el, s = state.view.scale;
    const sp = toScreen(el.x, el.y);
    textEditor.style.left = sp.x + (el.kind === 'note' ? 14 * s : 0) + 'px';
    textEditor.style.top = sp.y + (el.kind === 'note' ? 14 * s : 0) + 'px';
    if (el.kind === 'note') {
      textEditor.style.width = (el.w - 28) * s + 'px'; textEditor.style.height = (el.h - 28) * s + 'px';
      textEditor.style.font = `700 ${18 * s}px Nunito, sans-serif`; textEditor.style.lineHeight = '1.3'; textEditor.style.color = '#1a1a2e';
      textEditor.style.background = el.color; textEditor.style.borderRadius = 10 * s + 'px'; textEditor.style.padding = '0';
    } else {
      textEditor.style.width = Math.max(120, measureText({ ...el, text: textEditor.value || el.text || 'Текст' }).w * s + 40) + 'px';
      textEditor.style.height = 'auto';
      textEditor.style.font = `700 ${el.size * s}px Nunito, sans-serif`; textEditor.style.lineHeight = '1.25'; textEditor.style.color = el.color;
      textEditor.style.background = 'transparent'; textEditor.style.borderRadius = '4px';
    }
    autosizeEditor();
  }
  function autosizeEditor() {
    if (!editing || editing.el.kind === 'note') return;
    textEditor.style.height = 'auto';
    textEditor.style.height = textEditor.scrollHeight + 'px';
    textEditor.style.width = Math.max(120, measureText({ ...editing.el, text: textEditor.value || 'Текст' }).w * state.view.scale + 40) + 'px';
  }
  textEditor.addEventListener('input', autosizeEditor);
  textEditor.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') { e.preventDefault(); cancelTextEditor(); }
    if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); commitTextEditor(); }
    e.stopPropagation();
  });
  textEditor.addEventListener('blur', () => { if (editing) commitTextEditor(); });

  function commitTextEditor() {
    if (!editing) return;
    const { el, isNew, before } = editing;
    editing = null;
    textEditor.hidden = true;
    const text = textEditor.value.replace(/\s+$/, '');
    if (!text.trim()) {
      if (!isNew && before) commitDelete([before.id]);
      requestRender(); return;
    }
    el.text = text.slice(0, 4000);
    if (isNew) commitAdd(el);
    else if (before && before.text !== el.text) commitUpdate(before, el);
    requestRender();
  }
  function cancelTextEditor() { editing = null; textEditor.hidden = true; requestRender(); }

  
  $('fileInput').addEventListener('change', (e) => { const f = e.target.files[0]; if (f) uploadImage(f, null); e.target.value = ''; });

  stage.addEventListener('dragover', (e) => { if (!state.canEdit) return; e.preventDefault(); stage.classList.add('is-dragover'); $('dropHint').hidden = false; });
  stage.addEventListener('dragleave', () => { stage.classList.remove('is-dragover'); $('dropHint').hidden = true; });
  stage.addEventListener('drop', (e) => {
    e.preventDefault(); stage.classList.remove('is-dragover'); $('dropHint').hidden = true;
    if (!state.canEdit) return;
    const f = [...(e.dataTransfer.files || [])].find((x) => x.type.startsWith('image/'));
    if (f) { const p = pointerPos(e); uploadImage(f, toWorld(p.x, p.y)); }
  });
  document.addEventListener('paste', (e) => {
    if (!state.canEdit || !textEditor.hidden) return;
    const item = [...(e.clipboardData.items || [])].find((x) => x.type.startsWith('image/'));
    if (item) { e.preventDefault(); uploadImage(item.getAsFile(), null); }
  });

  async function uploadImage(file, worldPos) {
    if (!state.canEdit) { toast('Редактирование отключено', 'error'); return; }
    if (file.size > 15 * 1024 * 1024) { toast('Файл больше 15 МБ', 'error'); return; }
    toast('Загрузка картинки…');
    const fd = new FormData(); fd.append('file', file);
    try {
      const res = await fetch(CFG.urls.upload, { method: 'POST', body: fd, headers: { 'X-CSRFToken': CSRF, 'X-Requested-With': 'XMLHttpRequest' }, credentials: 'same-origin' });
      const data = await res.json();
      if (!res.ok || !data.ok) { toast(data.error || 'Не удалось загрузить', 'error'); return; }
      const rect = stage.getBoundingClientRect();
      const center = worldPos || toWorld(rect.width / 2, rect.height / 2);
      const maxSide = Math.min(480, rect.width * 0.6) / state.view.scale;
      const ratio = Math.min(1, maxSide / Math.max(data.width, data.height));
      const w = Math.round(data.width * ratio), h = Math.round(data.height * ratio);
      commitAdd({ id: uuid(), kind: 'image', image: data.id, x: center.x - w / 2, y: center.y - h / 2, w, h });
      setTool('select');
    } catch {
      toast('Ошибка сети при загрузке', 'error');
    }
  }


  document.addEventListener('keydown', (e) => {
    if (e.target && ['INPUT', 'TEXTAREA'].includes(e.target.tagName)) return;
    if (e.code === 'Space') { spaceDown = true; stage.classList.add('is-panning'); e.preventDefault(); return; }
    const mod = e.ctrlKey || e.metaKey;
    if (mod && e.key.toLowerCase() === 'z') { e.preventDefault(); if (!state.canEdit) return; e.shiftKey ? history.doRedo() : history.doUndo(); return; }
    if (mod && e.key.toLowerCase() === 'y') { e.preventDefault(); if (state.canEdit) history.doRedo(); return; }
    if (mod && e.key === '0') { e.preventDefault(); state.view.scale = 1; updateZoomLabel(); requestRender(); return; }
    if (mod && (e.key === '=' || e.key === '+')) { e.preventDefault(); zoomCenter(1.2); return; }
    if (mod && e.key === '-') { e.preventDefault(); zoomCenter(1 / 1.2); return; }
    if (mod) return;
    if (e.key === 'Delete' || e.key === 'Backspace') { if (state.selection.size) { e.preventDefault(); commitDelete([...state.selection]); } return; }
    if (e.key === 'Escape') { state.selection.clear(); closePopovers(); requestRender(); return; }
    const map = { v: 'select', h: 'hand', p: 'pen', m: 'marker', e: 'eraser', r: 'rect', o: 'ellipse', l: 'line', a: 'arrow', t: 'text', n: 'note', i: 'image' };
    const tool = map[e.key.toLowerCase()];
    if (tool) setTool(tool);
  });
  document.addEventListener('keyup', (e) => { if (e.code === 'Space') { spaceDown = false; if (!draft) stage.classList.remove('is-panning'); } });

  function zoomCenter(f) { const r = stage.getBoundingClientRect(); zoomAt({ x: r.width / 2, y: r.height / 2 }, f); }


  document.querySelectorAll('.tool[data-tool]').forEach((b) => b.addEventListener('click', () => setTool(b.dataset.tool)));
  $('undoBtn').addEventListener('click', () => history.doUndo());
  $('redoBtn').addEventListener('click', () => history.doRedo());

  function setColor(c) {
    state.color = c;
    document.querySelectorAll('.swatch[data-color]').forEach((s) => s.classList.toggle('is-active', s.dataset.color === c));
    applyStyleToSelection((el) => {
      if (el.kind === 'note') el.color = NOTE_COLORS[c] || el.color;
      else if (el.kind !== 'image') { el.color = c; if (el.fill) el.fill = withAlpha(c); }
    });
  }
  function setWidth(w) {
    state.width = w;
    document.querySelectorAll('.width-btn').forEach((b) => b.classList.toggle('is-active', Number(b.dataset.width) === w));
    applyStyleToSelection((el) => { if (['path', 'rect', 'ellipse', 'line'].includes(el.kind)) el.stroke = el.opacity && el.opacity < 1 ? w * 3 : w; if (el.kind === 'text') el.size = fontSizeForWidth(); });
  }
  function applyStyleToSelection(mutate) {
    if (state.tool !== 'select' || !state.selection.size) return;
    const before = [], after = [];
    for (const id of state.selection) {
      const el = state.elements.get(id); if (!el || !canModify(el)) continue;
      const copy = JSON.parse(JSON.stringify(el)); mutate(copy);
      if (JSON.stringify(copy) === JSON.stringify(el)) continue;
      before.push(el); after.push(copy); putElement(copy); net.send({ t: 'update', el: copy });
    }
    if (after.length) history.push({ type: 'update', before, after });
  }
  document.querySelectorAll('.swatch[data-color]').forEach((s) => s.addEventListener('click', () => setColor(s.dataset.color)));
  $('customColor').addEventListener('input', (e) => setColor(e.target.value.toLowerCase()));
  document.querySelectorAll('.width-btn').forEach((b) => b.addEventListener('click', () => setWidth(Number(b.dataset.width))));
  $('fillCheck').addEventListener('change', (e) => {
    state.fill = e.target.checked;
    applyStyleToSelection((el) => { if (el.kind === 'rect' || el.kind === 'ellipse') el.fill = state.fill ? withAlpha(el.color) : ''; });
  });

  $('zoomIn').addEventListener('click', () => zoomCenter(1.2));
  $('zoomOut').addEventListener('click', () => zoomCenter(1 / 1.2));
  $('zoomVal').addEventListener('click', () => { state.view.scale = 1; updateZoomLabel(); requestRender(); });
  $('zoomFit').addEventListener('click', zoomFit);

  
  const popovers = ['usersPop', 'keyPop', 'morePop'].map($).filter(Boolean);
  function closePopovers(except) { for (const p of popovers) if (p !== except) p.hidden = true; }
  function togglePop(id) { const p = $(id); if (!p) return; const willOpen = p.hidden; closePopovers(p); p.hidden = !willOpen; if (id === 'keyPop' && willOpen) renderKeyPop(); }
  $('usersBtn').addEventListener('click', () => togglePop('usersPop'));
  if ($('keyBtn')) $('keyBtn').addEventListener('click', () => togglePop('keyPop'));
  if ($('moreBtn')) $('moreBtn').addEventListener('click', () => togglePop('morePop'));
  document.addEventListener('pointerdown', (e) => {
    if (e.target.closest('.popover') || e.target.closest('.pill-btn')) return;
    closePopovers();
  });

  function setUsers(users) {
    if (!Array.isArray(users)) return;
    state.users = users;
    $('usersCount').textContent = users.length;
    const list = $('usersList'); list.innerHTML = '';
    for (const u of users) {
      const li = document.createElement('li');
      const dot = document.createElement('span'); dot.className = 'u-dot'; dot.style.setProperty('--cc', userColor(u.id));
      const name = document.createElement('span'); name.textContent = u.name + (u.id === CFG.me.id ? ' (вы)' : '');
      li.append(dot, name);
      if (u.role === 'teacher') { const r = document.createElement('span'); r.className = 'u-role'; r.textContent = 'преподаватель'; li.append(r); }
      list.append(li);
    }
  
    const ids = new Set(users.map((u) => String(u.id)));
    for (const [uid, node] of remoteCursors) if (!ids.has(uid)) { node.remove(); remoteCursors.delete(uid); }
  }

 
  function updateRemoteCursor(msg) {
    const uid = String(msg.by);
    let node = remoteCursors.get(uid);
    if (!node) {
      node = document.createElement('div'); node.className = 'remote-cursor'; node.style.setProperty('--cc', userColor(msg.by));
      node.innerHTML = `<svg width="18" height="18" viewBox="0 0 24 24" fill="${userColor(msg.by)}" stroke="#fff" stroke-width="1.5" stroke-linejoin="round"><path d="M4 3 20 11.5 12.5 13.5 10 21z"/></svg><span></span>`;
      cursorsLayer.append(node); remoteCursors.set(uid, node);
    }
    node.querySelector('span').textContent = msg.name || '';
    node._world = { x: msg.x, y: msg.y };
    placeCursor(node);
    clearTimeout(node._hide); node._hide = setTimeout(() => { node.remove(); remoteCursors.delete(uid); }, 8000);
  }
  function placeCursor(node) { const s = toScreen(node._world.x, node._world.y); node.style.transform = `translate(${s.x - 3}px, ${s.y - 3}px)`; }

 
  function setTitle(t) { const n = $('titleBtn') || $('titleText'); if (n) n.textContent = t; document.title = t + ' — доска'; }

  async function post(url, body) {
    const res = await fetch(url, { method: 'POST', body: body || null, headers: { 'X-CSRFToken': CSRF, 'X-Requested-With': 'XMLHttpRequest', 'Accept': 'application/json' }, credentials: 'same-origin' });
    let data = {}; try { data = await res.json(); } catch {}
    if (!res.ok) throw new Error(data.error || 'Ошибка запроса');
    return data;
  }

  if (IS_TEACHER) {
    $('titleBtn').addEventListener('click', async () => {
      const t = prompt('Название доски', $('titleBtn').textContent);
      if (t === null) return;
      try { const d = await post(CFG.urls.rename, new URLSearchParams({ title: t.trim() })); setTitle(d.title); } catch (err) { toast(err.message, 'error'); }
    });
    $('lockBtn').addEventListener('click', async () => {
      try { const d = await post(CFG.urls.toggleEdit); state.studentsCanEdit = d.students_can_edit; updateEditUI(); toast(d.students_can_edit ? 'Студенты могут рисовать' : 'Студенты только смотрят'); } catch (err) { toast(err.message, 'error'); }
    });
    $('setKeyBtn').addEventListener('click', async () => {
      if (state.requiresKey && !confirm('Сменить ключ? Все студенты, вошедшие по старому ключу, будут отключены и должны ввести новый.')) return;
      try { const d = await post(CFG.urls.setKey); state.requiresKey = true; state.accessKey = d.access_key; renderKeyPop(); updateEditUI(); toast('Ключ включён'); } catch (err) { toast(err.message, 'error'); }
    });
    $('removeKeyBtn').addEventListener('click', async () => {
      try { await post(CFG.urls.removeKey); state.requiresKey = false; state.accessKey = ''; renderKeyPop(); updateEditUI(); toast('Ключ убран: доска открыта всем студентам курса'); } catch (err) { toast(err.message, 'error'); }
    });
    $('copyKeyBtn').addEventListener('click', async () => {
      try { await navigator.clipboard.writeText(state.accessKey); toast('Ключ скопирован', 'ok'); } catch { toast('Не удалось скопировать', 'error'); }
    });
    $('clearBtn').addEventListener('click', async () => {
      closePopovers();
      if (!confirm('Очистить доску полностью? Это действие нельзя отменить.')) return;
      try { await post(CFG.urls.clear); } catch (err) { toast(err.message, 'error'); }
    });
    $('closeBoardBtn').addEventListener('click', async () => {
      closePopovers();
      if (!confirm('Закрыть доску? Студенты будут отключены. Доску можно открыть снова из списка досок.')) return;
      try { await post(CFG.urls.close); state.isOpen = false; toast('Доска закрыта'); } catch (err) { toast(err.message, 'error'); }
    });
  }

  function renderKeyPop() {
    if (!IS_TEACHER) return;
    const has = state.requiresKey;
    $('keyDisplay').hidden = !has;
    $('keyValue').textContent = state.accessKey;
    $('keyHint').textContent = has
      ? 'Войти на доску смогут только студенты курса, которые введут этот ключ. Отправьте его нужным студентам.'
      : 'Сейчас доска открыта всем студентам курса. Включите ключ, чтобы пустить только тех, кому вы его отправите.';
    $('setKeyBtn').textContent = has ? 'Сменить ключ' : 'Включить ключ';
    $('removeKeyBtn').hidden = !has;
  }

  function updateEditUI() {
    state.canEdit = IS_TEACHER || state.studentsCanEdit;
    stage.classList.toggle('is-readonly', !state.canEdit);
    document.querySelectorAll('.needs-edit').forEach((b) => { b.disabled = !state.canEdit; });
    $('readonlyBanner').hidden = state.canEdit;
    if (!state.canEdit && !['select', 'hand'].includes(state.tool)) setTool('hand');
    if (IS_TEACHER) {
      $('lockBtn').classList.toggle('is-locked', !state.studentsCanEdit);
      $('lockText').textContent = state.studentsCanEdit ? 'Студенты рисуют' : 'Только просмотр';
      $('keyBtn').classList.toggle('is-on', state.requiresKey);
      $('keyText').textContent = state.requiresKey ? 'Ключ: ' + state.accessKey : 'Без ключа';
    }
    if (!state.canEdit && editing) cancelTextEditor();
  }

 
  $('downloadBtn').addEventListener('click', () => {
    if (!state.elements.size) { toast('Доска пустая', 'error'); return; }
    let x1 = Infinity, y1 = Infinity, x2 = -Infinity, y2 = -Infinity;
    for (const el of state.elements.values()) { const b = bounds(el); x1 = Math.min(x1, b.x); y1 = Math.min(y1, b.y); x2 = Math.max(x2, b.x + b.w); y2 = Math.max(y2, b.y + b.h); }
    const pad = 40, maxSide = 6000;
    const w = x2 - x1 + pad * 2, h = y2 - y1 + pad * 2;
    const scale = Math.min(2, maxSide / Math.max(w, h));
    const off = document.createElement('canvas'); off.width = Math.ceil(w * scale); off.height = Math.ceil(h * scale);
    const octx = off.getContext('2d');
   
    octx.fillStyle = getComputedStyle(document.documentElement).getPropertyValue('--canvas-bg').trim() || '#ffffff';
    octx.fillRect(0, 0, off.width, off.height);
    octx.scale(scale, scale); octx.translate(-x1 + pad, -y1 + pad);
    const saved = ctx;
    ctx = octx; 
    try { for (const id of state.order) { const el = state.elements.get(id); if (el) drawElement(el); } }
    finally { ctx = saved; }
    off.toBlob((blob) => {
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = (CFG.title || 'board').replace(/[^\wа-яА-ЯёЁ\- ]+/g, '').trim() + '.png';
      a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 2000);
    }, 'image/png');
  });
  
  function toast(text, kind) {
    const n = document.createElement('div'); n.className = 'toast' + (kind ? ' toast--' + kind : ''); n.textContent = text;
    $('toasts').append(n); setTimeout(() => n.remove(), 2800);
  }
  function showOverlay(title, text) {
    $('overlayTitle').textContent = title; $('overlayText').textContent = text;
    $('overlayIcon').innerHTML = '<svg width="30" height="30" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><rect width="18" height="11" x="3" y="11" rx="2" ry="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/></svg>';
    $('overlay').hidden = false;
  }


  window.addEventListener('resize', resizeCanvas);
  resizeCanvas();
  setColor(state.color); setWidth(state.width);
  updateEditUI();
  setTool(state.canEdit ? 'pen' : 'hand');
  if (!state.isOpen && IS_TEACHER) toast('Доска закрыта для студентов — вы можете смотреть и скачать её');
  net.connect();
})();
