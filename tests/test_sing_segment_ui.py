"""Regression tests for Sing segment/boundary bidirectional sync, marker highlight, dropdown stability, and i18n."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SING_DIR = ROOT / "web" / "sing"

pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="node not available")


def _run_node(script: str) -> None:
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", script, str(SING_DIR)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert proc.returncode == 0, f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"


def test_sing_segment_boundary_bidirectional_sync_and_css() -> None:
    _run_node(
        r"""
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const singDir = process.argv[1];

// Verify CSS specificity & active marker rules exist in style.css
const css = fs.readFileSync(path.join(singDir, 'style.css'), 'utf8');
assert.ok(css.includes('#segment-timeline .segment-marker{'), 'Missing #segment-timeline .segment-marker reset rule');
assert.ok(css.includes('#segment-timeline .segment-marker.selected{'), 'Missing #segment-timeline .segment-marker.selected rule');

// Minimal DOM & browser environment mock before importing i18n / recording-segment-ui
class FakeClassList {
  constructor(el) { this.el = el; this.set = new Set(); }
  add(...tokens) { tokens.forEach((t) => t && this.set.add(t)); this._sync(); }
  remove(...tokens) { tokens.forEach((t) => this.set.delete(t)); this._sync(); }
  toggle(token, force) {
    const on = force === undefined ? !this.set.has(token) : !!force;
    if (on) this.set.add(token); else this.set.delete(token);
    this._sync();
    return on;
  }
  contains(token) { return this.set.has(token); }
  _sync() { this.el._className = [...this.set].join(' '); }
  setFromString(val) {
    this.set = new Set(String(val || '').split(/\s+/).filter(Boolean));
    this.el._className = [...this.set].join(' ');
  }
}

class FakeElement {
  constructor(tag = 'div', id = '') {
    this.tagName = tag.toUpperCase();
    this.id = id;
    this.children = [];
    this.parentElement = null;
    this.dataset = {};
    this.style = {};
    this.attributes = new Map();
    this.listeners = new Map();
    this._className = '';
    this.classList = new FakeClassList(this);
    this._value = '';
    this.textContent = '';
    this.hidden = false;
    this.disabled = false;
    this.checked = false;
  }
  get className() { return this._className; }
  set className(val) { this.classList.setFromString(val); }
  get value() {
    if (this.tagName === 'SELECT' && this.children.length) {
      if (this.children.some((c) => c.value === this._value)) return this._value;
    }
    return this._value;
  }
  set value(v) { this._value = String(v); }
  get options() { return this.children.filter((c) => c.tagName === 'OPTION'); }
  append(...nodes) {
    for (const n of nodes) {
      if (typeof n === 'object' && n) {
        n.parentElement = this;
        this.children.push(n);
      }
    }
  }
  replaceChildren(...nodes) {
    this.children.forEach((c) => { if (c) c.parentElement = null; });
    this.children = [];
    this.append(...nodes);
  }
  before() {}
  after() {}
  setAttribute(k, v) { this.attributes.set(k, String(v)); }
  getAttribute(k) { return this.attributes.has(k) ? this.attributes.get(k) : null; }
  removeAttribute(k) { this.attributes.delete(k); }
  hasAttribute(k) { return this.attributes.has(k); }
  addEventListener(type, fn) {
    if (!this.listeners.has(type)) this.listeners.set(type, []);
    this.listeners.get(type).push(fn);
  }
  dispatchClick() { this.onclick?.({}); }
  dispatchInput(val) {
    if (val !== undefined) this.value = val;
    this.oninput?.({});
  }
  dispatchChange(val) {
    if (val !== undefined) this.value = val;
    this.onchange?.({});
  }
  querySelector(sel) {
    const m = sel.match(/^option\[value="([^"]*)"\]$/);
    if (m) return this.options.find((o) => o.value === m[1]) || null;
    return null;
  }
  querySelectorAll() { return []; }
  checkValidity() { return true; }
  reportValidity() {}
  pause() {}
  load() {}
  play() { return Promise.resolve(); }
}

const byId = new Map();
const reg = (id, tag = 'div') => {
  const el = new FakeElement(tag, id);
  if (id) byId.set(id, el);
  return el;
};

const layoutParent = reg('main-layout');
const playerSection = reg('player-section');
playerSection.parentElement = layoutParent;
const segmentSection = reg('segment-section');
segmentSection.parentElement = playerSection;

for (const id of [
  'open', 'whole', 'tools', 'side', 'player-tools', 'transport', 'mode-label', 'song', 'seek', 'position',
  'selected-summary', 'timeline', 'status', 'clear-result', 'balance-help', 'voice-value',
  'backing-value', 'stop', 'download', 'export', 'delete-song-takes', 'record',
  'use-original', 'listen-selected', 'delete-selected', 'take-count', 'take-info', 'coverage',
  'loop', 'original-count', 'original-ranges', 'original-help', 'original-current',
  'original-add', 'earlier', 'later', 'boundary-play', 'merge', 'merge-all', 'undo',
  'play', 'split', 'compose', 'join', 'record-settings', 'offset',
]) reg(`segment-${id}`, 'div');

for (const id of ['voice-level', 'backing-level', 'manual', 'allow-gaps', 'name', 'boundary-time', 'delay', 'preroll', 'original-start', 'original-end']) {
  reg(`segment-${id}`, 'input');
}
reg('segment-delay', 'input').value = '0';
reg('segment-preroll', 'input').value = '5';
reg('segment-step', 'select').value = '0.1';
reg('segment-tail', 'select').value = '2';
reg('segment-part', 'select');
reg('segment-boundary', 'select');
reg('segment-take', 'select');
reg('segment-take-mode-selected', 'select').value = 'mix';
const guideSel = reg('segment-guide-mode', 'select');
for (const v of ['original', 'lead', 'backing']) {
  const o = new FakeElement('option'); o.value = v; o.textContent = v; guideSel.append(o);
}
guideSel.value = 'original';
reg('segment-original-mode', 'select').value = 'duet';
const outSel = reg('segment-output', 'select');
const optMix = new FakeElement('option'); optMix.value = 'mix'; optMix.textContent = 'mix';
const optNoBack = new FakeElement('option'); optNoBack.value = 'mix-nobacking'; optNoBack.textContent = 'nobacking';
outSel.append(optMix, optNoBack);
outSel.value = 'mix';
reg('segment-audio', 'audio');
reg('segment-take-audio', 'audio');

const docListeners = new Map();
const winListeners = new Map();

globalThis.Option = function(text, value) {
  const o = new FakeElement('option');
  o.textContent = text;
  o.value = value ?? text;
  return o;
};
globalThis.document = {
  readyState: 'loading',
  documentElement: new FakeElement('html'),
  getElementById: (id) => byId.get(id) || null,
  createComment: () => new FakeElement('#comment'),
  createElement: (tag) => new FakeElement(tag),
  querySelectorAll: () => [],
  addEventListener: (t, fn) => {
    if (!docListeners.has(t)) docListeners.set(t, []);
    docListeners.get(t).push(fn);
  },
};
globalThis.window = {
  addEventListener: (t, fn) => {
    if (!winListeners.has(t)) winListeners.set(t, []);
    winListeners.get(t).push(fn);
  },
  confirm: () => true,
};
globalThis.location = { origin: 'http://localhost' };
const storageMap = new Map();
globalThis.localStorage = {
  getItem: (k) => storageMap.has(k) ? storageMap.get(k) : null,
  setItem: (k, v) => storageMap.set(k, String(v)),
  key: (i) => [...storageMap.keys()][i] ?? null,
  get length() { return storageMap.size; },
};

const { createSegmentRecording } = await import(pathToFileURL(path.join(singDir, 'recording-segment-ui.mjs')).href);
const { segmentDraft, splitSegment, formatSegmentTime: fmt } = await import(pathToFileURL(path.join(singDir, 'recording-segments.mjs')).href);
const { translateMessage } = await import(pathToFileURL(path.join(singDir, 'i18n.mjs')).href);

// Build a 10-segment draft (~290s song, matches screenshot scale)
const ref = { cacheId: 'song_test_0', title: 'Test Song', duration: 290, hasPreview: true };
const draft = segmentDraft(ref);
const cuts = [22.1, 45.2, 72.3, 108.4, 148.061, 174.601, 205.0, 232.0, 260.808];
for (const c of cuts) splitSegment(draft, c);
assert.equal(draft.parts.length, 10);

storageMap.set(`karaoke.segment-draft.v1.${ref.cacheId}`, JSON.stringify({ ...draft, undoHistory: [], savedAt: Date.now() }));
storageMap.set(`karaoke.segment-selection.v1.${ref.cacheId}`, draft.parts[8].id); // 9th segment

const ui = createSegmentRecording({
  reference: () => ref,
  canEnter: () => true,
  changed: () => {},
  pauseOther: () => {},
  player: () => ({ getCurrentTime: () => 0, pauseVideo: () => {}, playVideo: () => {}, seekTo: () => {}, getPlayerState: () => 2 }),
  micReady: () => false,
  startMic: async () => {},
  stopMic: async () => {},
  loadStem: async () => new ArrayBuffer(0),
  recording: {
    store: { list: async () => [] },
    balanceSettings: () => ({ manual: false, voice: 75, backing: 45 }),
    setBalanceSettings: () => {},
    clearPreview: () => {},
    prepare: async () => {},
    stop: async () => null,
    refresh: async () => {},
    playerState: () => {},
  },
});

ui.referenceChanged();
ui.enter();

const blocks = () => byId.get('segment-timeline').children.filter((c) => c.classList.contains('segment-block'));
const markers = () => byId.get('segment-timeline').children.filter((c) => c.classList.contains('segment-marker'));
const partSel = byId.get('segment-part');
const bndSel = byId.get('segment-boundary');
const nameInp = byId.get('segment-name');
const bndTime = byId.get('segment-boundary-time');

// Scenario 3: selection restored -> both part (index 8 = 第 9 段) and boundary (9) synced!
assert.equal(partSel.value, '8');
assert.equal(nameInp.value, '第 9 段');
assert.equal(bndSel.value, '9');
assert.equal(bndTime.value, fmt(draft.parts[9].start));
assert.equal(markers()[8].classList.contains('selected'), true);
assert.equal(markers()[8].getAttribute('aria-pressed'), 'true');

// [2026-12-11] Boundaries are not moved on the timeline any more (a slip of the mouse, or an arrow key after a click,
// moved them): no pointer or key handlers, a pointer cursor, and the label says what it is
for (const m of markers()) {
  assert.equal(m.onpointerdown ?? null, null, 'a timeline boundary must not start a drag');
  assert.equal(m.onpointermove ?? null, null);
  assert.equal(m.onkeydown ?? null, null, 'arrow keys on a timeline boundary must not move it');
}
assert.ok(markers()[8].getAttribute('aria-label').startsWith('分界 9，'), markers()[8].getAttribute('aria-label'));
assert.ok(!/\.segment-marker\{[^}]*ew-resize/.test(css), 'the boundary must not show a drag cursor');

// Scenario 1: Segment -> Boundary sync
// Clicking block 6 (index 5) must update boundary from 9 to 6 and boundary-time to parts[6].start
blocks()[5].dispatchClick();
assert.equal(partSel.value, '5');
assert.equal(nameInp.value, '第 6 段');
assert.equal(bndSel.value, '6');
assert.equal(bndTime.value, fmt(draft.parts[6].start));
assert.equal(markers().filter((m) => m.classList.contains('selected')).length, 1);
assert.equal(markers()[5].classList.contains('selected'), true);
assert.equal(markers()[5].getAttribute('aria-pressed'), 'true');
assert.equal(markers()[8].classList.contains('selected'), false);

// Selecting last segment (第 10 段, index 9) clamps boundary to 9
partSel.dispatchChange('9');
assert.equal(partSel.value, '9');
assert.equal(nameInp.value, '第 10 段');
assert.equal(bndSel.value, '9');
assert.equal(bndTime.value, fmt(draft.parts[9].start));

// Selecting first segment (第 1 段, index 0) sets boundary to 1
partSel.dispatchInput('0');
assert.equal(partSel.value, '0');
assert.equal(bndSel.value, '1');
assert.equal(bndTime.value, fmt(draft.parts[1].start));

// Scenario 2: Boundary -> Segment sync
// Reset to segment 9 / boundary 9, then switch #segment-boundary to '6'
partSel.dispatchChange('8');
assert.equal(bndSel.value, '9');
bndSel.dispatchChange('6');
assert.equal(bndSel.value, '6');
assert.equal(partSel.value, '5');
assert.equal(nameInp.value, '第 6 段');
assert.equal(bndTime.value, fmt(draft.parts[6].start));
assert.equal(blocks()[5].classList.contains('selected'), true);
assert.equal(markers()[5].classList.contains('selected'), true);

// Stepping boundary 9 -> 8 jumps to 第 8 段 (index 7)
partSel.dispatchChange('8');
assert.equal(bndSel.value, '9');
bndSel.dispatchInput('8');
assert.equal(bndSel.value, '8');
assert.equal(partSel.value, '7');
assert.equal(nameInp.value, '第 8 段');

// Clicking timeline marker #3 jumps to 第 3 段 (index 2) and boundary 3
markers()[2].dispatchClick();
assert.equal(bndSel.value, '3');
assert.equal(partSel.value, '2');
assert.equal(nameInp.value, '第 3 段');
assert.equal(markers()[2].classList.contains('selected'), true);

// Scenario 4: Dropdown stability when playerState(1) triggers render()
const boundaryOptsBefore = [...bndSel.options];
ui.playerState(1);
const boundaryOptsAfter = [...bndSel.options];
assert.equal(boundaryOptsAfter.length, boundaryOptsBefore.length);
for (let k = 0; k < boundaryOptsBefore.length; k++) {
  assert.strictEqual(boundaryOptsAfter[k], boundaryOptsBefore[k], `boundary option ${k} was unnecessarily rebuilt`);
}

// Scenario 5: i18n translation for new boundary label format
assert.equal(translateMessage('6（第 6／7 段）｜02:54.601', 'en'), '6 (Seg 6/7) | 02:54.601');

// Clean up timer so Node exits immediately
for (const fn of winListeners.get('pagehide') || []) fn();
"""
    )


def test_sing_post_audio_prominent_player_box_and_i18n() -> None:
    _run_node(
        r"""
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const singDir = process.argv[1];
const html = fs.readFileSync(path.join(singDir, 'index.html'), 'utf8');
const css = fs.readFileSync(path.join(singDir, 'style.css'), 'utf8');
const postJs = fs.readFileSync(path.join(singDir, 'recording-post.mjs'), 'utf8');

for (const id of ['post-audio-box', 'post-audio-badge', 'post-audio-title', 'post-audio', 'post-audio-note']) {
  assert.ok(html.includes(`id="${id}"`), `Missing #${id} in web/sing/index.html`);
}
for (const token of ['#post-audio-box{', '#post-audio-box.is-fresh{', '#post-audio-box.is-playing{', '@keyframes post-audio-ready{', 'prefers-reduced-motion']) {
  assert.ok(css.includes(token), `Missing ${token} in web/sing/style.css`);
}
assert.ok(postJs.includes('function showPostAudio('), 'Missing showPostAudio helper in recording-post.mjs');
assert.ok(postJs.includes("scrollIntoView({behavior:'smooth',block:'center'})"), 'Missing smooth scrollIntoView in showPostAudio');
assert.ok(postJs.includes('focus?.({preventScroll:true})'), 'Missing focus({preventScroll:true}) in showPostAudio');
assert.ok(postJs.includes('fresh:true,scroll:true'), 'Missing fresh/scroll flags after post-remix save');
assert.ok(postJs.includes("box.classList.remove('is-fresh','is-playing')"), 'clearAudio must reset post-audio-box state');

const { translateMessage } = await import(pathToFileURL(path.join(singDir, 'i18n.mjs')).href);
assert.equal(translateMessage('成品試聽', 'en'), 'Mix preview');
assert.equal(translateMessage('✨ 合成完成 · 立即試聽成品', 'en'), '✨ Mix rendered · Play below to audition');
assert.equal(translateMessage('▶ 成品試聽', 'en'), '▶ Full mix preview');
assert.equal(translateMessage('▶ 純人聲試聽', 'en'), '▶ Vocals-only preview');
"""
    )


def test_sing_audition_editable_diff_table() -> None:
    _run_node(
        r"""
import assert from 'node:assert/strict';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const singDir = process.argv[1];

class FakeClassList {
  constructor(el) { this.el = el; this.set = new Set(); }
  add(...tokens) { tokens.forEach((t) => t && this.set.add(t)); this._sync(); }
  remove(...tokens) { tokens.forEach((t) => this.set.delete(t)); this._sync(); }
  toggle(token, force) {
    const on = force === undefined ? !this.set.has(token) : !!force;
    if (on) this.set.add(token); else this.set.delete(token);
    this._sync();
    return on;
  }
  contains(token) { return this.set.has(token); }
  _sync() { this.el._className = [...this.set].join(' '); }
  setFromString(val) {
    this.set = new Set(String(val || '').split(/\s+/).filter(Boolean));
    this.el._className = [...this.set].join(' ');
  }
}

class FakeElement {
  constructor(tag = 'div', id = '') {
    this.tagName = tag.toUpperCase();
    this.id = id;
    this.children = [];
    this.parentElement = null;
    this.dataset = {};
    this.style = {};
    this.attributes = new Map();
    this.listeners = new Map();
    this._className = '';
    this.classList = new FakeClassList(this);
    this._value = '';
    this.textContent = '';
    this.hidden = false;
    this.disabled = false;
    this.checked = false;
    this.tabIndex = 0;
  }
  get className() { return this._className; }
  set className(val) { this.classList.setFromString(val); }
  get value() {
    if (this.tagName === 'SELECT') {
      const opts = this.options;
      if (opts.length && opts.some((o) => o.value === this._value)) return this._value;
    }
    return this._value;
  }
  set value(v) { this._value = String(v); }
  get options() {
    const out = [];
    for (const c of this.children) {
      if (c.tagName === 'OPTION') out.push(c);
      else if (c.tagName === 'OPTGROUP') out.push(...c.children.filter((o) => o.tagName === 'OPTION'));
    }
    return out;
  }
  append(...nodes) {
    for (const n of nodes) {
      if (typeof n === 'object' && n) {
        if (n.parentElement && n.parentElement !== this) n.remove();
        n.parentElement = this;
        if (!this.children.includes(n)) this.children.push(n);
      }
    }
  }
  insertBefore(node, refNode) {
    if (!node) return node;
    if (node.parentElement) {
      const idx = node.parentElement.children.indexOf(node);
      if (idx >= 0) node.parentElement.children.splice(idx, 1);
    }
    node.parentElement = this;
    if (!refNode) {
      this.children.push(node);
      return node;
    }
    const at = this.children.indexOf(refNode);
    if (at < 0) this.children.push(node);
    else this.children.splice(at, 0, node);
    return node;
  }
  remove() {
    if (!this.parentElement) return;
    const idx = this.parentElement.children.indexOf(this);
    if (idx >= 0) this.parentElement.children.splice(idx, 1);
    this.parentElement = null;
  }
  replaceChildren(...nodes) {
    this.children.forEach((c) => { if (c) c.parentElement = null; });
    this.children = [];
    this.append(...nodes);
  }
  setAttribute(k, v) { this.attributes.set(k, String(v)); }
  getAttribute(k) { return this.attributes.has(k) ? this.attributes.get(k) : null; }
  removeAttribute(k) { this.attributes.delete(k); }
  hasAttribute(k) { return this.attributes.has(k); }
  addEventListener(type, fn) {
    if (!this.listeners.has(type)) this.listeners.set(type, []);
    this.listeners.get(type).push(fn);
  }
  fire(type) {
    for (const fn of this.listeners.get(type) || []) fn({ target: this });
  }
  querySelectorAll(sel) {
    if (sel === 'option[data-legacy="1"]') {
      return this.options.filter((o) => o.dataset.legacy === '1');
    }
    return [];
  }
  pause() {}
  load() {}
  play() { return Promise.resolve(); }
  scrollIntoView() {}
}

const byId = new Map();
const reg = (id, tag = 'div') => {
  const el = new FakeElement(tag, id);
  if (id) byId.set(id, el);
  return el;
};

for (const id of [
  'post-ab-editor', 'post-delay', 'post-audition-differences-count', 'post-audition-differences-prune',
  'post-audition-differences-table', 'post-audition-differences-body', 'post-audition-status',
  'post-audition-fields', 'post-audition-reset', 'post-audition-position', 'post-audition-stop',
  'post-audition-from-playhead', 'post-audition-a-tab', 'post-audition-b-tab', 'post-audition-a-pane',
  'post-audition-b-pane', 'post-audition-a-edit', 'post-audition-b-edit', 'post-audition-a-play',
  'post-audition-b-play', 'post-audition-a-apply', 'post-audition-b-apply', 'post-audition-a-info',
  'post-audition-b-info',
]) reg(id);
for (const id of ['start', 'end', 'match']) reg(`post-audition-${id}`, 'input');
byId.get('post-audition-match').checked = true;
reg('post-audition-mode', 'select');

const winListeners = new Map();
globalThis.document = {
  readyState: 'loading',
  documentElement: new FakeElement('html'),
  getElementById: (id) => byId.get(id) || null,
  createElement: (tag) => new FakeElement(tag),
  querySelectorAll: () => [],
  addEventListener: () => {},
};
globalThis.window = {
  addEventListener: (t, fn) => {
    if (!winListeners.has(t)) winListeners.set(t, []);
    winListeners.get(t).push(fn);
  },
};
globalThis.Audio = class {
  pause() {}
  removeAttribute() {}
  load() {}
  play() { return Promise.resolve(); }
};
globalThis.URL = { revokeObjectURL() {}, createObjectURL: () => 'blob:mock' };

const { studioMasterPresets } = await import(pathToFileURL(path.join(singDir, 'recording-scenes.mjs')).href);
const { vocalEffects } = await import(pathToFileURL(path.join(singDir, 'recording-soften.mjs')).href);
const { recordingVolume } = await import(pathToFileURL(path.join(singDir, 'recording-mix.mjs')).href);
const { createRecordingAudition } = await import(pathToFileURL(path.join(singDir, 'recording-audition.mjs')).href);
const { translateMessage } = await import(pathToFileURL(path.join(singDir, 'i18n.mjs')).href);
const i18nCatalog = await import(pathToFileURL(path.join(singDir, 'i18n-catalog.mjs')).href);

// Live fake editor state simulating #post-ab-editor read()/apply() round-trips
let editorDraft = null;
const appliedSnapshots = [];
const audition = createRecordingAudition({
  run: (fn) => fn(editorDraft),
  defaults: () => ({ delayMs: 0, softening: 'off', volume: recordingVolume(), effects: vocalEffects(studioMasterPresets.original.effects) }),
  initialB: (_row, settings) => ({ ...settings, effects: vocalEffects(studioMasterPresets.intimate_clean.effects) }),
  read: () => structuredClone(editorDraft),
  apply: (s) => {
    editorDraft = structuredClone(s);
    appliedSnapshots.push(structuredClone(s));
  },
  render: async () => null,
  beforePlay: () => {},
});

const baseRow = {
  id: 'rec-1',
  complete: true,
  rawBytes: 1024,
  seconds: 12,
  sourceSeconds: 12,
  mode: 'mix',
  post: { segments: [{ offset: 0, songTime: 0, duration: 12 }], offsetMs: 0 },
};
editorDraft = { delayMs: 0, softening: 'off', volume: recordingVolume(), effects: vocalEffects(studioMasterPresets.original.effects) };
audition.reset(baseRow);

const tbody = byId.get('post-audition-differences-body');
const pruneBtn = byId.get('post-audition-differences-prune');
const rowByLabel = (txt) => tbody.children.find((tr) => tr.children[0].children[0].children[0].textContent === txt);

// 1. Initial differences between A (original) and B (intimate_clean) render interactive controls
assert.ok(tbody.children.length >= 6);
assert.equal(pruneBtn.hidden, true);
const airRow = rowByLabel('空氣感／光澤');
assert.ok(airRow, 'Expected 空氣感／光澤 diff row');
const airRangeA = airRow.children[1].children[0].children[0];
const airRangeB = airRow.children[2].children[0].children[0];
assert.equal(airRangeA.tagName, 'INPUT');
assert.equal(airRangeA.value, '0');
assert.equal(airRangeB.value, '20');
assert.equal(airRangeB.disabled, false);

// 2. Adding a brand-new difference in #post-ab-editor (doubler = 30) automatically appends a new editable row
editorDraft.effects = vocalEffects({ ...editorDraft.effects, doubler: 30 });
byId.get('post-ab-editor').fire('input');
const doublerRow = rowByLabel('雙軌立體加厚');
assert.ok(doublerRow, 'New edit below must appear automatically in diff table');
assert.equal(doublerRow.children[2].children[0].children[0].value, '30');

// 3. Changing B's specialFx inside #post-ab-editor then editing inside diff table stays synced & keeps DOM identity
editorDraft.effects = vocalEffects({ ...editorDraft.effects, specialFx: { type: 'autotune', amount: 75 } });
byId.get('post-ab-editor').fire('change');
const sfxRow = rowByLabel('人聲特殊效果');
assert.ok(sfxRow);
const sfxSelectB = sfxRow.children[2].children[0];
assert.equal(sfxSelectB.value, 'autotune');
sfxSelectB.value = 'demon';
sfxSelectB.fire('change');
assert.strictEqual(rowByLabel('人聲特殊效果').children[2].children[0], sfxSelectB, '<select> node must not be replaced across refresh');
assert.equal(editorDraft.effects.specialFx?.type, 'demon');
assert.equal(editorDraft.effects.specialFx?.amount, 75);

// 4. Editing A directly while editor is on B updates A slot without overwriting B's active editorDraft
const revRow = rowByLabel('殘響音量');
assert.ok(revRow);
const revRangeA = revRow.children[1].children[0].children[0];
const revBBefore = editorDraft.effects.reverb;
revRangeA.value = '28';
revRangeA.fire('input');
assert.equal(editorDraft.effects.reverb, revBBefore, 'Editing A must not overwrite B editorDraft');
assert.equal(rowByLabel('殘響音量').children[1].children[0].children[1].textContent, '28%');

// 5. Anti-jump pinning: making air match (B air -> 0%) keeps row pinned with is-same badge, then prune clears it
airRangeB.value = '0';
airRangeB.fire('input');
assert.equal(editorDraft.effects.air ?? 0, 0);
assert.ok(rowByLabel('空氣感／光澤'), 'Matched row edited inline must remain pinned');
assert.equal(airRow.classList.contains('is-same'), true);
assert.equal(airRow.children[0].children[0].children[1].hidden, false); // sameBadge visible
assert.equal(pruneBtn.hidden, false);
pruneBtn.fire('click');
assert.equal(rowByLabel('空氣感／光澤'), undefined, 'Prune must collapse matched rows');
assert.equal(pruneBtn.hidden, true);

// 6. HPF snapping (0 -> 25 -> 50, 50 -> 45 -> 0) stays valid in vocalEffects
const hpfRow = rowByLabel('低切濾波 (HPF)');
assert.ok(hpfRow);
const hpfRangeA = hpfRow.children[1].children[0].children[0];
hpfRangeA.value = '25';
hpfRangeA.fire('input');
assert.equal(hpfRangeA.value, '50');
hpfRangeA.value = '45';
hpfRangeA.fire('input');
assert.equal(hpfRangeA.value, '0');

// 7. i18n checks for new UI strings & template
assert.equal(i18nCatalog.messages['收起已相同項目'], 'Hide matched items');
assert.equal(i18nCatalog.messages['已相同'], 'Matched');
assert.equal(translateMessage('人聲特殊效果 (B)', 'en'), 'Special FX (B)');

for (const fn of winListeners.get('pagehide') || []) fn();
"""
    )


def test_sing_level_match_ui_persistence_and_upgrade_notice() -> None:
    _run_node(
        r"""
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const singDir = process.argv[1];

// 1. Source wiring checks in recording-post.mjs
const postJs = fs.readFileSync(path.join(singDir, 'recording-post.mjs'), 'utf8');
assert.ok(postJs.includes('levelMatch=recipe.levelMatch===true;'), 'setEffects() must remember levelMatch');
assert.ok(postJs.includes('...(levelMatch?{levelMatch:true}:{}),'), 'readEffects() must preserve levelMatch');
assert.ok(postJs.includes('setEffects(defaultRecordingEffects());'), '#post-effects-reset must preserve default levelMatch:true');
assert.ok(postJs.includes('effects:vocalEffects({...preset.effects,levelMatch:true})'), 'initialB must enable levelMatch:true');

// 2. Real createRecordingAudition + createPackageMenu DOM harness
class FakeClassList {
  constructor(el) { this.el = el; this.set = new Set(); }
  add(...tokens) { tokens.forEach((t) => t && this.set.add(t)); this._sync(); }
  remove(...tokens) { tokens.forEach((t) => this.set.delete(t)); this._sync(); }
  toggle(token, force) {
    const on = force === undefined ? !this.set.has(token) : !!force;
    if (on) this.set.add(token); else this.set.delete(token);
    this._sync();
    return on;
  }
  contains(token) { return this.set.has(token); }
  _sync() { this.el._className = [...this.set].join(' '); }
  setFromString(val) { this.set = new Set(String(val || '').split(/\s+/).filter(Boolean)); this._sync(); }
}

class FakeElement {
  constructor(tag = 'div', id = '') {
    this.tagName = tag.toUpperCase();
    this.id = id;
    this.children = [];
    this.parentElement = null;
    this.dataset = {};
    this.style = {};
    this.attributes = new Map();
    this.listeners = new Map();
    this._className = '';
    this.classList = new FakeClassList(this);
    this._value = '';
    this.textContent = '';
    this.hidden = false;
    this.disabled = false;
    this.checked = false;
    this.tabIndex = 0;
  }
  get className() { return this._className; }
  set className(val) { this.classList.setFromString(val); }
  get value() {
    if (this.tagName === 'SELECT') {
      const opts = this.options;
      if (opts.length && opts.some((o) => o.value === this._value)) return this._value;
      if (opts.length) return opts[0].value;
    }
    return this._value;
  }
  set value(v) { this._value = String(v); }
  get options() {
    const out = [];
    for (const c of this.children) {
      if (c.tagName === 'OPTION') out.push(c);
      else if (c.tagName === 'OPTGROUP') out.push(...c.children.filter((o) => o.tagName === 'OPTION'));
    }
    return out;
  }
  get length() { return this.children.length; }
  set length(n) { this.children.length = n; }
  append(...nodes) {
    for (const n of nodes) {
      if (typeof n === 'object' && n) {
        if (n.parentElement && n.parentElement !== this) n.remove();
        n.parentElement = this;
        if (!this.children.includes(n)) this.children.push(n);
      }
    }
  }
  insertBefore(node, refNode) {
    if (!node) return node;
    if (node.parentElement) {
      const idx = node.parentElement.children.indexOf(node);
      if (idx >= 0) node.parentElement.children.splice(idx, 1);
    }
    node.parentElement = this;
    const at = refNode ? this.children.indexOf(refNode) : -1;
    if (at < 0) this.children.push(node);
    else this.children.splice(at, 0, node);
    return node;
  }
  remove() {
    if (!this.parentElement) return;
    const idx = this.parentElement.children.indexOf(this);
    if (idx >= 0) this.parentElement.children.splice(idx, 1);
    this.parentElement = null;
  }
  replaceChildren(...nodes) {
    this.children.forEach((c) => { if (c) c.parentElement = null; });
    this.children = [];
    this.append(...nodes);
  }
  setAttribute(k, v) { this.attributes.set(k, String(v)); }
  getAttribute(k) { return this.attributes.has(k) ? this.attributes.get(k) : null; }
  removeAttribute(k) { this.attributes.delete(k); }
  hasAttribute(k) { return this.attributes.has(k); }
  addEventListener(type, fn) {
    if (!this.listeners.has(type)) this.listeners.set(type, []);
    this.listeners.get(type).push(fn);
  }
  dispatchEvent(ev) {
    for (const fn of this.listeners.get(ev.type) || []) fn({ target: this, ...ev });
  }
  fire(type) { this.dispatchEvent({ type }); }
  querySelector(sel) {
    if (sel === 'ul') return this.children.find((c) => c.tagName === 'UL') || null;
    return null;
  }
  querySelectorAll(sel) {
    if (sel === 'input[data-lock]') return this.children.filter((c) => c.dataset.lock !== undefined);
    if (sel === 'option[data-legacy="1"]') return this.options.filter((o) => o.dataset.legacy === '1');
    return [];
  }
  matches() { return false; }
  scrollIntoView() {}
  focus() {}
  pause() {}
  load() {}
  play() { return Promise.resolve(); }
}

const byId = new Map();
const reg = (id, tag = 'div') => { const el = new FakeElement(tag, id); if (id) byId.set(id, el); return el; };

for (const id of [
  'post-ab-editor', 'post-delay', 'post-audition-differences-count', 'post-audition-differences-prune',
  'post-audition-differences-table', 'post-audition-differences-body', 'post-audition-status',
  'post-audition-fields', 'post-audition-reset', 'post-audition-position', 'post-audition-stop',
  'post-audition-from-playhead', 'post-audition-a-tab', 'post-audition-b-tab', 'post-audition-a-pane',
  'post-audition-b-pane', 'post-audition-a-edit', 'post-audition-b-edit', 'post-audition-a-play',
  'post-audition-b-play', 'post-audition-a-apply', 'post-audition-b-apply', 'post-audition-a-info',
  'post-audition-b-info', 'mix-message', 'post-master-status', 'mix-applied', 'mix-apply',
  'mix-save', 'mix-remove', 'mix-back', 'mix-listen', 'mix-name', 'post-rescue-reset',
  'post-voice-level', 'post-backing-level',
]) reg(id);
byId.get('post-ab-editor').dataset.slot = 'b';
for (const n of [1, 2, 3, 4, 5, 6]) reg(`mix-step-${n}`);
const mixLocks = reg('mix-locks');
for (const n of [1, 2, 3, 4, 5, 6]) {
  const box = new FakeElement('input');
  box.type = 'checkbox';
  box.dataset.lock = String(n);
  box.checked = n === 1 || n === 6;
  box.parentElement = { textContent: `Step ${n}` };
  mixLocks.children.push(box);
}
const warnings = reg('mix-warnings');
warnings.append(new FakeElement('ul'));
const presetSel = reg('post-master-preset', 'select');
presetSel.append(Object.assign(new FakeElement('option'), { value: '', textContent: '自訂設定' }));
const intensitySel = reg('mix-intensity', 'select');
for (const v of ['natural', 'standard', 'strong']) intensitySel.append(Object.assign(new FakeElement('option'), { value: v, textContent: v }));
intensitySel.value = 'standard';
for (const id of ['start', 'end', 'match']) reg(`post-audition-${id}`, 'input');
byId.get('post-audition-match').checked = true;
reg('post-audition-mode', 'select');

const winListeners = new Map();
globalThis.Option = function(text, value) { const o = new FakeElement('option'); o.textContent = text; o.value = value ?? text; return o; };
globalThis.Event = class { constructor(type) { this.type = type; } };
globalThis.localStorage = { getItem: () => null, setItem() {} };
globalThis.document = {
  readyState: 'loading',
  documentElement: new FakeElement('html'),
  getElementById: (id) => byId.get(id) || null,
  createElement: (tag) => new FakeElement(tag),
  querySelectorAll: () => [],
  addEventListener: () => {},
};
globalThis.window = { addEventListener: (t, fn) => { if (!winListeners.has(t)) winListeners.set(t, []); winListeners.get(t).push(fn); } };
globalThis.Audio = class { pause() {} removeAttribute() {} load() {} play() { return Promise.resolve(); } };
globalThis.URL = { revokeObjectURL() {}, createObjectURL: () => 'blob:mock' };

const scenes = await import(pathToFileURL(path.join(singDir, 'recording-scenes.mjs')).href);
const soften = await import(pathToFileURL(path.join(singDir, 'recording-soften.mjs')).href);
const mix = await import(pathToFileURL(path.join(singDir, 'recording-mix.mjs')).href);
const { createRecordingAudition } = await import(pathToFileURL(path.join(singDir, 'recording-audition.mjs')).href);
const { createPackageMenu } = await import(pathToFileURL(path.join(singDir, 'recording-stage-ui.mjs')).href);

// Live state simulating recording-post.mjs draft/applyDraft + hidden levelMatch
let live = null;
const read = () => structuredClone(live);
const apply = (s) => {
  live = structuredClone(s);
  byId.get('post-voice-level').value = String(live.volume.voice);
  byId.get('post-backing-level').value = String(live.volume.backing);
};

const menu = createPackageMenu({ read, apply, stop: () => {} });
const audition = createRecordingAudition({
  run: (fn) => fn(legacyRow),
  defaults: () => ({ delayMs: 0, softening: 'off', volume: mix.recordingVolume(), effects: soften.vocalEffects(scenes.defaultRecordingEffects()) }),
  initialB: (_row, settings) => ({ ...settings, effects: soften.vocalEffects({ ...scenes.studioMasterPresets.intimate_clean.effects, levelMatch: true }) }),
  onEditor: (name) => { byId.get('post-ab-editor').dataset.slot = name; menu.show(name); },
  read,
  apply,
  render: async () => null,
  beforePlay: () => {},
});

const legacyRow = {
  id: 'legacy-1',
  complete: true,
  rawBytes: 1024,
  seconds: 12,
  sourceSeconds: 12,
  mode: 'mix',
  postVolume: { voice: 100, backing: 200 },
  vocalEffects: soften.vocalEffects({ compression: 'medium', reverb: 18 }),
  post: { segments: [{ offset: 0, songTime: 0, duration: 12 }], offsetMs: 0 },
};

// A is legacy (no levelMatch, backing 200%); B is new (levelMatch:true)
apply({ delayMs: 0, softening: 'off', volume: { voice: 100, backing: 200 }, effects: structuredClone(legacyRow.vocalEffects) });
menu.reset(legacyRow);
audition.reset(legacyRow);

// Check A vs B isolation across tab switches and inline edit
byId.get('post-audition-a-tab').fire('click');
assert.equal(live.effects.levelMatch, undefined, 'A must stay legacy without levelMatch');
assert.equal(live.volume.backing, 200);
byId.get('post-audition-b-tab').fire('click');
assert.equal(live.effects.levelMatch, true, 'B must keep levelMatch:true');
// Inline diff edit on B must preserve levelMatch
const airRow = byId.get('post-audition-differences-body').children.find((tr) => tr.children[0].children[0].children[0].textContent === '空氣感／光澤');
assert.ok(airRow);
const airRangeB = airRow.children[2].children[0].children[0];
airRangeB.value = '35';
airRangeB.fire('input');
assert.equal(live.effects.levelMatch, true, 'Inline edit on B must preserve levelMatch');
byId.get('post-audition-a-tab').fire('click');
assert.equal(live.effects.levelMatch, undefined, 'A must still lack levelMatch after editing B');

// Upgrade hint when A (legacy, backing 200%) applies a new built-in preset with step 4 unlocked
presetSel.value = 'studio_pop';
presetSel.fire('change');
assert.equal(live.effects.levelMatch, true, 'Applying new preset upgrades A to levelMatch:true');
assert.equal(live.volume.backing, 200, 'Upgrade must NOT auto-modify user volume');
assert.ok(byId.get('mix-applied').textContent.includes('建議把 ① 的音量調回 100%'), `Missing upgrade hint: ${byId.get('mix-applied').textContent}`);

// No hint when volumes are already 100%/100%
apply({ delayMs: 0, softening: 'off', volume: { voice: 100, backing: 100 }, effects: structuredClone(legacyRow.vocalEffects) });
presetSel.value = 'wide_chorus';
presetSel.fire('change');
assert.equal(live.effects.levelMatch, true);
assert.ok(!byId.get('mix-applied').textContent.includes('建議把 ① 的音量調回 100%'), '100%/100% must not show reset hint');

// No hint when step 4 is locked (levelMatch stays legacy)
apply({ delayMs: 0, softening: 'off', volume: { voice: 100, backing: 200 }, effects: structuredClone(legacyRow.vocalEffects) });
const lock4 = mixLocks.children.find((b) => b.dataset.lock === '4');
lock4.checked = true;
lock4.fire('change');
presetSel.value = 'studio_pop';
presetSel.fire('change');
assert.equal(live.effects.levelMatch, undefined, 'Locked step 4 must keep legacy levelMatch');
assert.ok(!byId.get('mix-applied').textContent.includes('建議把 ① 的音量調回 100%'), 'Locked step 4 must not show upgrade hint');

// Restore editor defaults restores levelMatch:true
byId.get('post-audition-reset').fire('click');
assert.equal(live.effects.levelMatch, true, 'restoreEditor must restore default levelMatch:true');

for (const fn of winListeners.get('pagehide') || []) fn();
"""
    )

