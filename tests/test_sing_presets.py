"""Regression tests for Sing post-production presets, HTML slider alignment, and DSP graphs."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SING_DIR = ROOT / "web" / "sing"

pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="node not available")


def _run_node(script: str, *args: str) -> subprocess.CompletedProcess[str]:
    """Run an inline Node ESM check against `web/sing` and assert exit code 0."""
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", script, str(SING_DIR), *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert proc.returncode == 0, f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
    return proc


def test_sing_mjs_syntax() -> None:
    mjs_files = sorted(SING_DIR.glob("*.mjs"))
    assert mjs_files, f"No .mjs files found in {SING_DIR}"
    for path in mjs_files:
        proc = subprocess.run(
            ["node", "--check", str(path)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        assert proc.returncode == 0, f"{path.name}: {proc.stderr}"


def test_sing_presets_and_scenes_dom_roundtrip() -> None:
    _run_node(
        r"""
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const singDir = process.argv[1];
const soften = await import(pathToFileURL(path.join(singDir, 'recording-soften.mjs')).href);
const scenes = await import(pathToFileURL(path.join(singDir, 'recording-scenes.mjs')).href);
const audition = await import(pathToFileURL(path.join(singDir, 'recording-audition.mjs')).href);
const i18n = await import(pathToFileURL(path.join(singDir, 'i18n-catalog.mjs')).href);
const mix = await import(pathToFileURL(path.join(singDir, 'recording-mix.mjs')).href);
const proc = await import(pathToFileURL(path.join(singDir, 'recording-process.mjs')).href);

const html = fs.readFileSync(path.join(singDir, 'index.html'), 'utf8');
const ranges = {};
for (const m of html.matchAll(/<input\b[^>]*\bid="(post-[^"]+)"[^>]*>/g)) {
  const tag = m[0];
  const minM = tag.match(/\bmin="([^"]+)"/), maxM = tag.match(/\bmax="([^"]+)"/), stepM = tag.match(/\bstep="([^"]+)"/);
  if (minM && maxM && stepM) {
    ranges[m[1]] = { min: Number(minM[1]), max: Number(maxM[1]), step: Number(stepM[1]) };
  }
}
const selects = {};
for (const m of html.matchAll(/<select\b[^>]*\bid="(post-[^"]+)"[^>]*>([\s\S]*?)<\/select>/g)) {
  selects[m[1]] = new Set(Array.from(m[2].matchAll(/<option\b[^>]*\bvalue="([^"]*)"/g), (o) => o[1]));
}

const snap = (id, val) => {
  const spec = ranges[id];
  assert.ok(spec, `Missing <input> spec for #${id}`);
  const clamped = Math.min(spec.max, Math.max(spec.min, val));
  return Number((spec.min + Math.round((clamped - spec.min) / spec.step) * spec.step).toFixed(6));
};

// 1. studioMasterPresets uniqueness, select options, i18n, and DOM round-trip
const presetEntries = Object.entries(scenes.studioMasterPresets);
assert.ok(presetEntries.length >= 10, `Expected >= 10 presets, got ${presetEntries.length}`);
const uniqueNormalized = new Set();
for (const [key, preset] of presetEntries) {
  const recipe = soften.vocalEffects(preset.effects);
  assert.equal(recipe.version, 1, key);
  assert.equal(preset.effects.ducking ?? 0, 0, `${key}: preset must default to ducking=0`);
  uniqueNormalized.add(JSON.stringify(recipe));

  assert.equal(typeof i18n.messages[preset.label], 'string', `Missing i18n label: ${key}`);
  assert.ok(i18n.messages[preset.label].length > 0, `Empty i18n label: ${key}`);
  assert.equal(typeof i18n.messages[preset.help], 'string', `Missing i18n help: ${key}`);
  assert.ok(i18n.messages[preset.help].length > 0, `Empty i18n help: ${key}`);

  const c = recipe.cleanup ?? { noise: 0, deess: 0, deessHz: 6000, breath: 0 };
  const p = recipe.pitchCorrection ?? { amount: 0, target: 'chromatic', speedMs: 120, preserveVibrato: true };
  const e = recipe.echo ?? { amount: 0, timeMs: 300, repeats: 3, feedback: 40, pingPong: false };
  const prof = soften.reverbProfile(recipe.reverbOptions);

  assert.ok(selects['post-compression'].has(recipe.compression), `${key}: invalid compression ${recipe.compression}`);
  assert.ok(selects['post-reverb-space'].has(prof.space), `${key}: invalid space ${prof.space}`);
  assert.ok(selects['post-pitch-target'].has(p.target), `${key}: invalid pitch target ${p.target}`);
  assert.ok(selects['post-softening'].has(preset.softening ?? 'off'), `${key}: invalid softening ${preset.softening}`);

  const domEcho = {
    amount: snap('post-echo-amount', e.amount),
    timeMs: snap('post-echo-time', e.timeMs),
    repeats: snap('post-echo-repeats', e.repeats),
    feedback: snap('post-echo-feedback', e.feedback),
    pingPong: !!e.pingPong,
  };
  const customEcho = domEcho.amount || domEcho.timeMs !== 300 || domEcho.repeats !== 3 || domEcho.feedback !== 40 || domEcho.pingPong;
  const readBack = soften.vocalEffects({
    cleanup: {
      noise: snap('post-noise', c.noise),
      deess: snap('post-deess', c.deess),
      deessHz: snap('post-deess-hz', c.deessHz),
      breath: snap('post-breath', c.breath),
    },
    pitchCorrection: {
      amount: snap('post-pitch-correction', p.amount),
      target: p.target,
      speedMs: snap('post-pitch-speed', p.speedMs),
      preserveVibrato: !!p.preserveVibrato,
    },
    hpfHz: snap('post-hpf', recipe.hpfHz ?? 0),
    clarity: snap('post-clarity', recipe.clarity ?? 0),
    warmth: snap('post-warmth', recipe.warmth ?? 0),
    deharsh: snap('post-deharsh', recipe.deharsh ?? 0),
    punch: snap('post-punch', recipe.punch ?? 0),
    air: snap('post-air', recipe.air ?? 0),
    doubler: snap('post-doubler', recipe.doubler ?? 0),
    ducking: snap('post-ducking', recipe.ducking ?? 0),
    normalize: !!recipe.normalize,
    eq: {
      low: snap('post-eq-low', recipe.eq.low),
      mid: snap('post-eq-mid', recipe.eq.mid),
      high: snap('post-eq-high', recipe.eq.high),
    },
    compression: recipe.compression,
    reverb: snap('post-reverb', recipe.reverb),
    reverbOptions: {
      space: prof.space,
      decay: snap('post-reverb-decay', prof.decay),
      preDelayMs: snap('post-reverb-predelay', prof.preDelayMs),
    },
    reverbTone: {
      brightness: snap('post-reverb-brightness', recipe.reverbTone?.brightness ?? 0),
      width: snap('post-reverb-width', recipe.reverbTone?.width ?? 100),
    },
    ...(customEcho ? { echo: domEcho } : {}),
  });
  assert.equal(JSON.stringify(readBack), JSON.stringify(recipe), `Preset "${key}" failed DOM slider round-trip`);
}
assert.equal(uniqueNormalized.size, presetEntries.length, 'Two presets collided after vocalEffects() normalization');

// 2. recordingScenes DOM round-trip
for (const [key, scene] of Object.entries(scenes.recordingScenes)) {
  const e = scene.effects.echo ?? { amount: 0, timeMs: 300, repeats: 3, feedback: 40, pingPong: false };
  const prof = soften.reverbProfile(scene.effects.reverbOptions);
  assert.ok(selects['post-reverb-space'].has(prof.space), `Scene "${key}" invalid space ${prof.space}`);
  const readSpatial = {
    reverb: snap('post-reverb', scene.effects.reverb),
    reverbOptions: {
      space: prof.space,
      decay: snap('post-reverb-decay', prof.decay),
      preDelayMs: snap('post-reverb-predelay', prof.preDelayMs),
    },
    reverbTone: {
      brightness: snap('post-reverb-brightness', scene.effects.reverbTone?.brightness ?? 0),
      width: snap('post-reverb-width', scene.effects.reverbTone?.width ?? 100),
    },
    echo: {
      amount: snap('post-echo-amount', e.amount),
      timeMs: snap('post-echo-time', e.timeMs),
      repeats: snap('post-echo-repeats', e.repeats),
      feedback: snap('post-echo-feedback', e.feedback),
      pingPong: !!e.pingPong,
    },
  };
  assert.equal(scenes.matchingRecordingScene(readSpatial), key, `Scene "${key}" failed DOM slider round-trip`);
}

// 3. recordingEmotions DOM round-trip
for (const [key, emotion] of Object.entries(scenes.recordingEmotions)) {
  assert.ok(selects['post-compression'].has(emotion.compression), `Emotion "${key}" invalid compression`);
  assert.ok(selects['post-softening'].has(emotion.softening), `Emotion "${key}" invalid softening`);
  const round = {
    softening: emotion.softening,
    effects: {
      eq: {
        low: snap('post-eq-low', emotion.eq.low),
        mid: snap('post-eq-mid', emotion.eq.mid),
        high: snap('post-eq-high', emotion.eq.high),
      },
      compression: emotion.compression,
    },
  };
  assert.equal(scenes.matchingRecordingEmotion(round), key, `Emotion "${key}" failed round-trip`);
}

// 4. Range validation & A/B diff coverage for tone sliders
for (const field of ['clarity', 'warmth', 'deharsh', 'punch', 'air', 'doubler', 'ducking']) {
  assert.throws(() => soften.vocalEffects({ [field]: -1 }), `${field} should reject -1`);
  assert.throws(() => soften.vocalEffects({ [field]: 101 }), `${field} should reject 101`);
}
const abDiffs = audition.settingDifferences(
  { effects: scenes.studioMasterPresets.studio_warm_gemini.effects },
  { effects: scenes.studioMasterPresets.studio_silky_gemini.effects },
);
assert.ok(abDiffs.some((d) => d.label === '絲滑去刺耳／高音柔順' && d.a === '0%' && d.b === '80%'));

// 5. Post-production voice/backing & local vocal regions support 0-300%
assert.equal(ranges['post-voice-level']?.max, 300);
assert.equal(ranges['post-backing-level']?.max, 300);
assert.deepEqual(mix.recordingVolume({ voice: 300, backing: 300 }), { voice: 300, backing: 300 });
assert.deepEqual(mix.recordingVolume({ voice: 350, backing: -10 }), { voice: 300, backing: 0 });
assert.equal(soften.vocalEffects({ regions: [{ start: 0, end: 5, volume: 300 }] }).regions[0].volume, 300);
assert.throws(() => soften.vocalEffects({ regions: [{ start: 0, end: 5, volume: 301 }] }));

// 6. Default unedited-take B-slot preset (Intimate Clean) vs A-slot (Original)
assert.equal(scenes.studioMasterPresets.intimate_clean.label, '🎧 貼近清唱自然（預設）');
assert.ok(typeof i18n.messages[scenes.studioMasterPresets.intimate_clean.label] === 'string');
const abDefaultDiffs = audition.settingDifferences(
  { effects: scenes.studioMasterPresets.original.effects },
  { effects: scenes.studioMasterPresets.intimate_clean.effects },
);
assert.ok(abDefaultDiffs.length >= 6, `Expected non-empty default A/B diff, got ${abDefaultDiffs.length}`);

// 7. Current song/Key track scoping for post-production & actions
assert.ok(html.includes('id="post-filter-current"'), 'Missing #post-filter-current checkbox');
const reviewMod = await import(pathToFileURL(path.join(singDir, 'recording-review.mjs')).href);
const refA0 = { cacheId: 'vidA_0_v1', videoId: 'vidA', pitchShift: 0 };
const refAm5 = { cacheId: 'vidA_0_v1_key_m5', videoId: 'vidA', pitchShift: -5 };
const rowA0 = { videoId: 'vidA', post: { reference: refA0 } };
const rowAm5 = { videoId: 'vidA', post: { reference: refAm5 } };
const legacyA = { videoId: 'vidA' };
assert.equal(reviewMod.matchesRecordingReference(rowA0, null), true);
assert.equal(reviewMod.matchesRecordingReference(rowA0, refA0), true);
assert.equal(reviewMod.matchesRecordingReference(rowAm5, refA0), false);
assert.equal(reviewMod.matchesRecordingReference(rowAm5, refAm5), true);
assert.equal(reviewMod.matchesRecordingReference(legacyA, refA0), true);
assert.equal(reviewMod.matchesRecordingReference(legacyA, refAm5), false);
for (const key of [
  '只顯示目前歌曲音軌',
  '清除此音軌全部',
  '目前歌曲音軌尚無已保存錄音',
  '🎤 麥克風被瀏覽器封鎖了：SIGN2MV 獨立視窗沒有網址列，請點「開啟瀏覽器麥克風權限」把「麥克風」改成「允許」後按 F5；或直接切換「本機相容收音」。',
  '已開啟此視窗專屬的 Edge 權限設定頁：請把「麥克風」改成「允許」後，回到這裡按 F5 重新整理。',
  '無法自動開啟 Edge 權限頁：請先重新啟動 SIGN2MV 後再按一次，或用一般 Chrome／Edge 開啟本頁網址，或改用「本機相容收音」。',
  '開啟瀏覽器麥克風權限',
  '改用本機相容收音',
  '開啟此視窗的瀏覽器麥克風權限設定',
]) {
  assert.ok(typeof i18n.messages[key] === 'string' && i18n.messages[key].length > 0, `Missing i18n: ${key}`);
}
const recJs = fs.readFileSync(path.join(singDir, 'recording.mjs'), 'utf8');
const refChangedMatch = recJs.match(/referenceChanged\(\)\{[^\n]+\}/);
assert.ok(refChangedMatch, 'Missing referenceChanged() in recording.mjs');
assert.ok(!refChangedMatch[0].includes('render('), 'referenceChanged() must not re-fetch store.list() during recording');
assert.ok(refChangedMatch[0].includes('renderList(cachedAll)'), 'referenceChanged() should re-render cached list on scope change');

// 8. Smooth progressive phrase-bridging ducking envelope (nextDuckingState)
{
  const soft = proc.nextDuckingState(undefined, { rms: 0.02, voiced: true, active: true, dt: 0.1 });
  assert.ok(soft.env < 0.15, `Soft vocal should duck gently, got env=${soft.env}`);

  const loud1 = proc.nextDuckingState(undefined, { rms: 0.2, voiced: true, active: true, dt: 0.1 });
  assert.ok(loud1.env > 0.15 && loud1.env < 0.4, `First step should glide instead of snap, got env=${loud1.env}`);
  let st = loud1;
  for (let k = 0; k < 4; k++) st = proc.nextDuckingState(st, { rms: 0.2, voiced: true, active: true, dt: 0.1 });
  const peak = st.env;
  assert.ok(peak > 0.7 && st.gainDb >= -1.0 && st.eqDb >= -3.0, `Expected smooth climb within gentle dB bounds, got ${JSON.stringify(st)}`);

  // Brief 0.2 s breath pause holds steady instead of pumping back up immediately
  st = proc.nextDuckingState(st, { rms: 0, voiced: false, active: true, dt: 0.1 });
  st = proc.nextDuckingState(st, { rms: 0, voiced: false, active: true, dt: 0.1 });
  assert.equal(st.env, peak, 'Breath hold must keep ducking steady');

  // Smooth release over 1.5 s once hold expires
  for (let k = 0; k < 15; k++) st = proc.nextDuckingState(st, { rms: 0, voiced: false, active: true, dt: 0.1 });
  assert.ok(st.env > 0 && st.env < peak * 0.25, `Expected gradual release, got env=${st.env} from peak=${peak}`);
}

// 9. Linear 32-bit float offline mixing + softLimitAudioBuffer / normalizeAudioBuffer
{
  const mkCtx = () => {
    const counts = { gain: 0, analyser: 0, comp: 0, shaper: 0, disconnected: 0, total: 0 };
    const mk = (kind, extra = {}) => {
      counts[kind]++; counts.total++;
      return { kind, ...extra, connect(t) { return t; }, disconnect() { counts.disconnected++; } };
    };
    return {
      counts,
      currentTime: 0,
      sampleRate: 48000,
      destination: { kind: 'dest' },
      createGain: () => mk('gain', { gain: { value: 1, setTargetAtTime() {} } }),
      createAnalyser: () => mk('analyser', { fftSize: 2048, getFloatTimeDomainData() {} }),
      createDynamicsCompressor: () => mk('comp', { threshold: { value: 0 }, knee: { value: 0 }, ratio: { value: 1 }, attack: { value: 0 }, release: { value: 0 } }),
      createWaveShaper: () => mk('shaper', { curve: null }),
    };
  };
  const fakeMic = { connect(t) { return t; }, disconnect() {} };

  const liveCtx = mkCtx();
  const liveMix = mix.createRecordingMix(liveCtx, fakeMic, liveCtx.destination, { mode: 'mix', settings: {}, voiced: () => false, offline: false });
  assert.equal(liveCtx.counts.comp, 1, 'Live mix must retain safety compressor');
  assert.equal(liveCtx.counts.shaper, 1, 'Live mix must retain safety clipper');
  liveMix.disconnect();
  assert.equal(liveCtx.counts.disconnected, liveCtx.counts.total);

  const offCtx = mkCtx();
  const offMix = mix.createRecordingMix(offCtx, fakeMic, offCtx.destination, { mode: 'mix', settings: {}, voiced: () => false, offline: true });
  assert.equal(offCtx.counts.comp, 0, 'Offline mix must not insert shared 20:1 compressor');
  assert.equal(offCtx.counts.shaper, 0, 'Offline mix must not insert WaveShaper clipper');
  offMix.disconnect();
  assert.equal(offCtx.counts.disconnected, offCtx.counts.total);

  const PrevAudioBuffer = globalThis.AudioBuffer;
  class MockAudioBuffer {
    constructor({ numberOfChannels, length, sampleRate }) {
      this.numberOfChannels = numberOfChannels;
      this.length = length;
      this.sampleRate = sampleRate;
      this.channels = Array.from({ length: numberOfChannels }, () => new Float32Array(length));
    }
    getChannelData(c) { return this.channels[c]; }
  }
  if (typeof globalThis.AudioBuffer !== 'function') globalThis.AudioBuffer = MockAudioBuffer;
  try {
    const clean = new AudioBuffer({ numberOfChannels: 2, length: 128, sampleRate: 48000 });
    clean.getChannelData(0).fill(0.5);
    assert.equal(proc.softLimitAudioBuffer(clean), clean, 'Clean signal must bypass soft limiter untouched');

    const hot = new AudioBuffer({ numberOfChannels: 2, length: 4800, sampleRate: 48000 });
    const ch0 = hot.getChannelData(0), ch1 = hot.getChannelData(1);
    for (let i = 0; i < hot.length; i++) {
      ch0[i] = i === 0 ? 0.3 : 1.6 * Math.sin((2 * Math.PI * 440 * i) / 48000);
      ch1[i] = ch0[i];
    }
    const limited = proc.softLimitAudioBuffer(hot);
    assert.notEqual(limited, hot);
    assert.equal(limited.getChannelData(0)[0], ch0[0], 'Quiet samples below knee stay bit-identical');
    const maxLimited = limited.getChannelData(0).reduce((m, x) => Math.max(m, Math.abs(x)), 0);
    assert.ok(maxLimited > 0.9 && maxLimited < 0.98, `Expected soft-limited peak in (0.9, 0.98), got ${maxLimited}`);

    const normed = proc.normalizeAudioBuffer(hot, -14);
    const n0 = normed.getChannelData(0);
    const rmsNorm = Math.sqrt(n0.reduce((s, x) => s + x * x, 0) / n0.length);
    const rmsNormDb = 20 * Math.log10(rmsNorm);
    const maxNorm = n0.reduce((m, x) => Math.max(m, Math.abs(x)), 0);
    assert.ok(Math.abs(rmsNormDb - (-14)) < 0.8, `Expected hot +4 dBFS buffer scaled to ~-14 dBFS, got ${rmsNormDb.toFixed(2)} dBFS`);
    assert.ok(maxNorm < 0.95, `Expected normalized peak < 0.95, got ${maxNorm}`);
  } finally {
    if (PrevAudioBuffer === undefined) delete globalThis.AudioBuffer;
    else globalThis.AudioBuffer = PrevAudioBuffer;
  }
}
"""
    )


def test_sing_dsp_graph_and_disconnect() -> None:
    _run_node(
        r"""
import assert from 'node:assert/strict';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const singDir = process.argv[1];
const soften = await import(pathToFileURL(path.join(singDir, 'recording-soften.mjs')).href);
const scenes = await import(pathToFileURL(path.join(singDir, 'recording-scenes.mjs')).href);

function biquadCoeffs(type, f0, Q, gainDb, fs = 48000) {
  const w0 = (2 * Math.PI * f0) / fs;
  const cw = Math.cos(w0), sw = Math.sin(w0);
  const A = Math.pow(10, gainDb / 40);
  const alpha = sw / (2 * Math.max(1e-4, Q));
  let b0, b1, b2, a0, a1, a2;
  if (type === 'highpass') {
    b0 = (1 + cw) / 2; b1 = -(1 + cw); b2 = (1 + cw) / 2; a0 = 1 + alpha; a1 = -2 * cw; a2 = 1 - alpha;
  } else if (type === 'lowpass') {
    b0 = (1 - cw) / 2; b1 = 1 - cw; b2 = (1 - cw) / 2; a0 = 1 + alpha; a1 = -2 * cw; a2 = 1 - alpha;
  } else if (type === 'peaking') {
    b0 = 1 + alpha * A; b1 = -2 * cw; b2 = 1 - alpha * A; a0 = 1 + alpha / A; a1 = -2 * cw; a2 = 1 - alpha / A;
  } else if (type === 'lowshelf') {
    const sqA = Math.sqrt(A), alS = (sw / 2) * Math.sqrt((A + 1 / A) * (1 / 0.707 - 1) + 2), s2 = 2 * sqA * alS;
    b0 = A * ((A + 1) - (A - 1) * cw + s2); b1 = 2 * A * ((A - 1) - (A + 1) * cw); b2 = A * ((A + 1) - (A - 1) * cw - s2);
    a0 = (A + 1) + (A - 1) * cw + s2; a1 = -2 * ((A - 1) + (A + 1) * cw); a2 = (A + 1) + (A - 1) * cw - s2;
  } else if (type === 'highshelf') {
    const sqA = Math.sqrt(A), alS = (sw / 2) * Math.sqrt((A + 1 / A) * (1 / 0.707 - 1) + 2), s2 = 2 * sqA * alS;
    b0 = A * ((A + 1) + (A - 1) * cw + s2); b1 = -2 * A * ((A - 1) + (A + 1) * cw); b2 = A * ((A + 1) + (A - 1) * cw - s2);
    a0 = (A + 1) - (A - 1) * cw + s2; a1 = 2 * ((A - 1) - (A + 1) * cw); a2 = (A + 1) - (A - 1) * cw - s2;
  }
  return { b0: b0 / a0, b1: b1 / a0, b2: b2 / a0, a1: a1 / a0, a2: a2 / a0 };
}

function complexEval(c, freq, fs = 48000) {
  const w = (2 * Math.PI * freq) / fs;
  const zr = Math.cos(-w), zi = Math.sin(-w), z2r = Math.cos(-2 * w), z2i = Math.sin(-2 * w);
  const nr = c.b0 + c.b1 * zr + c.b2 * z2r, ni = c.b1 * zi + c.b2 * z2i;
  const dr = 1 + c.a1 * zr + c.a2 * z2r, di = c.a1 * zi + c.a2 * z2i;
  const den = dr * dr + di * di;
  return { r: (nr * dr + ni * di) / den, i: (ni * dr - nr * di) / den };
}

function measurePreset(effects) {
  const allNodes = [];
  const mk = (kind, extra = {}) => {
    const n = { kind, outputs: [], disconnectCount: 0, ...extra, connect(t) { this.outputs.push(t); return t; }, disconnect() { this.disconnectCount++; this.outputs.length = 0; } };
    allNodes.push(n);
    return n;
  };
  const ctx = {
    sampleRate: 48000,
    createGain: () => mk('gain', { gain: { value: 1, setValueAtTime() {}, linearRampToValueAtTime() {} } }),
    createBiquadFilter: () => mk('biquad', { type: 'lowpass', frequency: { value: 350 }, Q: { value: 1 }, gain: { value: 0 } }),
    createWaveShaper: () => mk('shaper', { curve: null, oversample: 'none' }),
    createDynamicsCompressor: () => mk('comp', { threshold: { value: -24 }, knee: { value: 12 }, ratio: { value: 4 }, attack: { value: 0.01 }, release: { value: 0.16 } }),
    createDelay: () => mk('delay', { delayTime: { value: 0 } }),
    createStereoPanner: () => mk('pan', { pan: { value: 0 } }),
  };
  const src = { kind: 'src', outputs: [], disconnected: false, connect(t) { this.outputs.push(t); return t; }, disconnect() { this.disconnected = true; this.outputs.length = 0; } };
  const recipe = soften.vocalEffects(effects);
  const res = soften.processedVoiceDry(ctx, src, recipe);

  const freqs = [185, 220, 1000, 3100, 3600, 10000];
  const resp = {};
  for (const f of freqs) {
    const memo = new Map([[src, { r: 1, i: 0 }]]);
    const parents = new Map();
    for (const n of [src, ...allNodes]) {
      for (const nxt of n.outputs) {
        if (!parents.has(nxt)) parents.set(nxt, []);
        if (!parents.get(nxt).includes(n)) parents.get(nxt).push(n);
      }
    }
    const getC = (n) => {
      if (memo.has(n)) return memo.get(n);
      let tr = 0, ti = 0;
      for (const p of (parents.get(n) || [])) {
        const pv = getC(p);
        tr += pv.r; ti += pv.i;
      }
      let out = { r: tr, i: ti };
      if (n.kind === 'gain') {
        const g = n.gain.value;
        out = { r: tr * g, i: ti * g };
      } else if (n.kind === 'shaper') {
        assert.ok(n.curve && n.curve.length === 2049 && n.curve.every(Number.isFinite));
        const slope = (n.curve[1025] - n.curve[1023]) / (2 / 1024);
        out = { r: tr * slope, i: ti * slope };
      } else if (n.kind === 'biquad') {
        const h = complexEval(biquadCoeffs(n.type, n.frequency.value, n.Q.value, n.gain.value, 48000), f, 48000);
        out = { r: tr * h.r - ti * h.i, i: tr * h.i + ti * h.r };
      }
      memo.set(n, out);
      return out;
    };
    const v = getC(res.output);
    resp[f] = Number((20 * Math.log10(Math.max(1e-6, Math.hypot(v.r, v.i)))).toFixed(2));
  }
  const rel = Object.fromEntries(Object.entries(resp).map(([k, v]) => [k, Number((v - resp[1000]).toFixed(2))]));
  const summary = {
    rel,
    comps: allNodes.filter((n) => n.kind === 'comp').map((n) => ({ threshold: n.threshold.value, ratio: n.ratio.value })),
    pans: allNodes.filter((n) => n.kind === 'pan').map((n) => n.pan.value),
    delays: allNodes.filter((n) => n.kind === 'delay').map((n) => n.delayTime.value),
  };
  res.disconnect();
  assert.ok(src.disconnected);
  assert.ok(allNodes.every((n) => n.disconnectCount === 1), 'Leaked disconnected node');
  return summary;
}

const measured = {};
for (const [key, preset] of Object.entries(scenes.studioMasterPresets)) {
  measured[key] = measurePreset(preset.effects);
}
const { studio_bright_gemini: b, studio_warm_gemini: w, studio_punch_gemini: p, studio_silky_gemini: s } = measured;
assert.ok(w.rel[185] - b.rel[185] >= 3.0);
assert.ok(b.rel[3600] - w.rel[3600] >= 5.0);
assert.ok(b.rel[3100] - s.rel[3100] >= 3.0);
assert.ok(s.rel[10000] - w.rel[10000] >= 4.5);
assert.ok(p.comps.some((c) => c.ratio === 10 && c.threshold === -36));
assert.deepEqual(p.delays, [0.019, 0.029]);
assert.deepEqual(p.pans, [-0.7, 0.7]);
"""
    )


def test_sing_auto_rescue_dsp() -> None:
    _run_node(
        r"""
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const singDir = process.argv[1];
const repair = await import(pathToFileURL(path.join(singDir, 'recording-repair.mjs')).href);
const soften = await import(pathToFileURL(path.join(singDir, 'recording-soften.mjs')).href);
const audition = await import(pathToFileURL(path.join(singDir, 'recording-audition.mjs')).href);
const i18n = await import(pathToFileURL(path.join(singDir, 'i18n-catalog.mjs')).href);

// 1. HTML checkboxes, settings normalization, filename suffix, A/B diffs, and i18n
const html = fs.readFileSync(path.join(singDir, 'index.html'), 'utf8');
assert.ok(html.includes('id="post-rescue-panel"'), 'Missing collapsible #post-rescue-panel');
for (const opt of repair.rescueOptions) {
  assert.ok(html.includes(`id="post-rescue-${opt.id}"`), `Missing checkbox #post-rescue-${opt.id}`);
}
const allOff = soften.vocalEffects({ rescue: Object.fromEntries(repair.rescueOptions.map((o) => [o.key, false])) });
assert.equal(allOff.rescue, undefined, 'All-false rescue must omit the rescue key');

const withHarsh = soften.vocalEffects({ rescue: { harshHighs: true, loudPeaks: true } });
assert.deepEqual(withHarsh.rescue, { harshHighs: true, loudPeaks: true, weakNotes: false, muddyBoxy: false, plosives: false, hfPlosives: false, phlegmClean: false, pitchDrift: false });
const sfx = soften.recordingEffectsSuffix({ vocalEffects: withHarsh, postVolume: {} });
assert.ok(sfx.includes('補救_高音消刺+爆音壓穩'), sfx);
const phlegmSfx = soften.recordingEffectsSuffix({ vocalEffects: soften.vocalEffects({ rescue: { phlegmClean: true } }), postVolume: {} });
assert.ok(phlegmSfx.includes('補救_去卡痰淨化'), phlegmSfx);
const pitchSfx = soften.recordingEffectsSuffix({ vocalEffects: soften.vocalEffects({ rescue: { pitchDrift: true } }), postVolume: {} });
assert.ok(pitchSfx.includes('補救_走音微調'), pitchSfx);

const diffs = audition.settingDifferences(
  { effects: { rescue: { harshHighs: true } } },
  { effects: {} },
);
assert.ok(diffs.some((d) => d.label === '高音刺耳緊繃自動消刺' && d.a === '開啟' && d.b === '關閉'));
const hfDiffs = audition.settingDifferences(
  { effects: { rescue: { hfPlosives: true } } },
  { effects: {} },
);
assert.ok(hfDiffs.some((d) => d.label === '高頻噴麥／氣爆聲自動消除' && d.a === '開啟' && d.b === '關閉'));
const phlegmDiffs = audition.settingDifferences(
  { effects: { rescue: { phlegmClean: true } } },
  { effects: {} },
);
assert.ok(phlegmDiffs.some((d) => d.label === '卡痰／喉嚨呼嚕聲自動淨化' && d.a === '開啟' && d.b === '關閉'));
const pDiffs = audition.settingDifferences(
  { effects: { rescue: { pitchDrift: true } } },
  { effects: {} },
);
assert.ok(pDiffs.some((d) => d.label === '走音／偏音自動微調修正' && d.a === '開啟' && d.b === '關閉'));

for (const key of [
  '🩺 常見瑕疵自動補救（打勾自動偵測）',
  '高音刺耳緊繃自動消刺',
  '高音爆大聲自動壓穩',
  '小聲句尾／氣虛自動補亮',
  '鼻音／胸悶混濁自動消悶',
  '低頻噴麥／噗噗聲自動消除',
  '高頻噴麥／氣爆聲自動消除',
  '卡痰／喉嚨呼嚕聲自動淨化',
  '走音／偏音自動微調修正',
  '走音自動微調修正',
  '全部取消勾選',
]) {
  assert.ok(typeof i18n.messages[key] === 'string' && i18n.messages[key].length > 0, `Missing i18n: ${key}`);
}

// 2. Synthetic 48 kHz audio verification for all 5 adaptive DSP toggles
const fsHz = 48000;
const makeSignal = (durSec, fn) => {
  const buf = new Float32Array(Math.round(durSec * fsHz));
  for (let i = 0; i < buf.length; i++) buf[i] = fn(i / fsHz);
  return buf;
};
const rmsDb = (arr, s0, s1) => {
  const a = Math.round(s0 * fsHz), b = Math.round(s1 * fsHz);
  let sum = 0;
  for (let i = a; i < b; i++) sum += arr[i] * arr[i];
  return 20 * Math.log10(Math.max(1e-8, Math.sqrt(sum / Math.max(1, b - a))));
};
const synthVoice = (t, f0, amp) => amp * (0.7 * Math.sin(2 * Math.PI * f0 * t) + 0.3 * Math.sin(4 * Math.PI * f0 * t));

// 2a. harshHighs: attenuates loud 3.2 kHz shrill spike, spares normal 300 Hz verse & 10 kHz air
{
  const sig = makeSignal(2.2, (t) => {
    if (t < 1.1) return synthVoice(t, 300, 0.08);
    if (t < 1.7) return synthVoice(t, 300, 0.08) + 0.16 * Math.sin(2 * Math.PI * 3200 * t);
    return synthVoice(t, 300, 0.08) + 0.04 * Math.sin(2 * Math.PI * 10000 * t);
  });
  const res = repair.repairChannels([sig], fsHz, { rescue: { harshHighs: true } });
  const out = res.channels[0];
  const verseDrop = rmsDb(sig, 0.2, 0.9) - rmsDb(out, 0.2, 0.9);
  const harshDrop = rmsDb(sig, 1.2, 1.6) - rmsDb(out, 1.2, 1.6);
  const airDelta = Math.abs(rmsDb(out, 1.85, 2.1) - rmsDb(sig, 1.85, 2.1));
  assert.ok(Math.abs(verseDrop) < 0.6, `harshHighs altered clean verse by ${verseDrop} dB`);
  assert.ok(harshDrop >= 2.5, `harshHighs attenuation too small: ${harshDrop} dB`);
  assert.ok(airDelta < 0.8, `harshHighs muffled 10 kHz air tail by ${airDelta} dB`);
}

// 2a-2. harshHighs throat squeeze (1.0-2.1 kHz): relieves pinched mid-high push + momentary step-back cushion
{
  const sig = makeSignal(2.0, (t) => {
    if (t < 1.1) return synthVoice(t, 300, 0.08);
    return 0.045 * Math.sin(2 * Math.PI * 300 * t) + 0.14 * Math.sin(2 * Math.PI * 1500 * t);
  });
  const res = repair.repairChannels([sig], fsHz, { rescue: { harshHighs: true } });
  const out = res.channels[0];
  const verseDrop = Math.abs(rmsDb(sig, 0.2, 0.9) - rmsDb(out, 0.2, 0.9));
  const squeezeDrop = rmsDb(sig, 1.25, 1.75) - rmsDb(out, 1.25, 1.75);
  assert.ok(verseDrop < 0.6, `harshHighs squeeze relief altered relaxed verse by ${verseDrop} dB`);
  assert.ok(squeezeDrop >= 2.0, `harshHighs throat squeeze relief too small: ${squeezeDrop} dB`);
}

// 2b. loudPeaks & weakNotes: tames +10 dB burst, lifts -10 dB pitched ending, leaves normal verse & silence intact
{
  const sig = makeSignal(2.4, (t) => {
    if (t < 0.9) return synthVoice(t, 330, 0.08);
    if (t < 1.4) return synthVoice(t, 330, 0.28);
    if (t < 2.0) return synthVoice(t, 330, 0.025);
    return 0;
  });
  const res = repair.repairChannels([sig], fsHz, { rescue: { loudPeaks: true, weakNotes: true } });
  const out = res.channels[0];
  const normalDelta = Math.abs(rmsDb(out, 0.2, 0.7) - rmsDb(sig, 0.2, 0.7));
  const peakDrop = rmsDb(sig, 1.0, 1.3) - rmsDb(out, 1.0, 1.3);
  const weakLift = rmsDb(out, 1.55, 1.9) - rmsDb(sig, 1.55, 1.9);
  const silenceOut = rmsDb(out, 2.15, 2.35);
  assert.ok(normalDelta < 0.6, `loudPeaks/weakNotes changed normal phrase by ${normalDelta} dB`);
  assert.ok(peakDrop >= 3.0, `loudPeaks attenuation too small: ${peakDrop} dB`);
  assert.ok(weakLift >= 1.5, `weakNotes lift too small: ${weakLift} dB`);
  assert.ok(silenceOut < -70, `weakNotes raised silence floor to ${silenceOut} dBFS`);
}

// 2c. muddyBoxy: attenuates 300 Hz excess mud while sparing clear 1.2 kHz voice
{
  const sig = makeSignal(1.8, (t) => {
    if (t < 0.9) return 0.08 * Math.sin(2 * Math.PI * 1200 * t);
    return 0.16 * Math.sin(2 * Math.PI * 300 * t) + 0.03 * Math.sin(2 * Math.PI * 1200 * t);
  });
  const res = repair.repairChannels([sig], fsHz, { rescue: { muddyBoxy: true } });
  const out = res.channels[0];
  const cleanDelta = Math.abs(rmsDb(out, 0.2, 0.7) - rmsDb(sig, 0.2, 0.7));
  const mudDrop = rmsDb(sig, 1.05, 1.65) - rmsDb(out, 1.05, 1.65);
  assert.ok(cleanDelta < 0.5, `muddyBoxy changed clear 1.2 kHz phrase by ${cleanDelta} dB`);
  assert.ok(mudDrop >= 2.0, `muddyBoxy attenuation too small: ${mudDrop} dB`);
}

// 2d. plosives: suppresses 70 Hz sub-bass pop burst while sparing 440 Hz singing
{
  const sig = makeSignal(1.8, (t) => {
    if (t < 0.9) return synthVoice(t, 440, 0.08);
    return 0.25 * Math.sin(2 * Math.PI * 70 * t) + synthVoice(t, 440, 0.03);
  });
  const res = repair.repairChannels([sig], fsHz, { rescue: { plosives: true } });
  const out = res.channels[0];
  const cleanDelta = Math.abs(rmsDb(out, 0.2, 0.7) - rmsDb(sig, 0.2, 0.7));
  const popDrop = rmsDb(sig, 1.05, 1.65) - rmsDb(out, 1.05, 1.65);
  assert.ok(cleanDelta < 0.5, `plosives changed clean 440 Hz phrase by ${cleanDelta} dB`);
  assert.ok(popDrop >= 5.0, `plosives attenuation too small: ${popDrop} dB`);
}

// 2e. hfPlosives: fast-suppresses unvoiced 2.5-12 kHz air blast while sparing bright voiced vowel
{
  const blastFreqs = [3200, 4150, 5300, 6700, 8100, 9800];
  const sig = makeSignal(1.8, (t) => {
    if (t < 0.9) return synthVoice(t, 350, 0.08) + 0.02 * Math.sin(2 * Math.PI * 6000 * t);
    let burst = 0;
    for (let j = 0; j < blastFreqs.length; j++) burst += 0.08 * Math.cos(2 * Math.PI * blastFreqs[j] * t + j * 1.1);
    return burst;
  });
  const res = repair.repairChannels([sig], fsHz, { rescue: { hfPlosives: true } });
  const out = res.channels[0];
  const cleanDelta = Math.abs(rmsDb(out, 0.2, 0.7) - rmsDb(sig, 0.2, 0.7));
  const blastDrop = rmsDb(sig, 1.05, 1.45) - rmsDb(out, 1.05, 1.45);
  assert.ok(cleanDelta < 0.5, `hfPlosives changed clean voiced vowel by ${cleanDelta} dB`);
  assert.ok(blastDrop >= 6.0, `hfPlosives attenuation too small: ${blastDrop} dB`);
}

// 2e-2. phlegmClean: suppresses subharmonic diplophonia rattle & inter-harmonic mucus rasp while sparing clean vowels, true harmonics, and unvoiced /s/
{
  const tonesDb = (arr, s0, s1, freqs) => {
    const a = Math.round(s0 * fsHz), b = Math.round(s1 * fsHz), len = Math.max(1, b - a);
    let pow = 0;
    for (const freq of freqs) {
      let re = 0, im = 0, wSum = 0;
      for (let i = 0; i < len; i++) {
        const w = 0.5 - 0.5 * Math.cos(2 * Math.PI * i / Math.max(1, len - 1));
        const x = arr[a + i] * w, ang = 2 * Math.PI * freq * ((a + i) / fsHz);
        re += x * Math.cos(ang); im -= x * Math.sin(ang); wSum += w;
      }
      const mag = 2 * Math.hypot(re, im) / Math.max(1e-8, wSum);
      pow += 0.5 * mag * mag;
    }
    return 10 * Math.log10(Math.max(1e-16, pow));
  };

  // 1) Clean 220 Hz voiced vowel (harmonics 1..8)
  const cleanHarmonics = [1, 2, 3, 4, 5, 6, 7, 8].map((m) => m * 220);
  const cleanSig = makeSignal(1.2, (t) => {
    let x = 0;
    for (let m = 1; m <= 8; m++) x += (0.14 / m) * Math.sin(2 * Math.PI * (220 * m) * t);
    return x;
  });
  const cleanOut = repair.repairChannels([cleanSig], fsHz, { rescue: { phlegmClean: true } }).channels[0];
  const cleanDelta = Math.abs(rmsDb(cleanOut, 0.25, 0.95) - rmsDb(cleanSig, 0.25, 0.95));
  assert.ok(cleanDelta < 0.35, `phlegmClean altered clean voiced vowel by ${cleanDelta} dB`);

  // 2) Exact period-doubled diplophonia rattle (0-1.15s clean 220 Hz phrase -> 1.15-1.85s 220 Hz + strong 110 / 330 / 550 Hz rattle)
  const subSig = makeSignal(1.85, (t) => {
    let x = 0;
    for (let m = 1; m <= 5; m++) x += (0.12 / m) * Math.sin(2 * Math.PI * (220 * m) * t);
    if (t >= 1.15) {
      x += 0.095 * Math.sin(2 * Math.PI * 110 * t)
        + 0.065 * Math.sin(2 * Math.PI * 330 * t)
        + 0.05 * Math.sin(2 * Math.PI * 550 * t);
    }
    return x;
  });
  const subOut = repair.repairChannels([subSig], fsHz, { rescue: { phlegmClean: true } }).channels[0];
  const subCleanDelta = Math.abs(rmsDb(subOut, 0.2, 0.9) - rmsDb(subSig, 0.2, 0.9));
  const subDrop = tonesDb(subSig, 1.3, 1.75, [110, 330, 550]) - tonesDb(subOut, 1.3, 1.75, [110, 330, 550]);
  const subHarmLoss = tonesDb(subSig, 1.3, 1.75, [220, 440, 660]) - tonesDb(subOut, 1.3, 1.75, [220, 440, 660]);
  assert.ok(subCleanDelta < 0.35, `phlegmClean altered clean phrase before rattle by ${subCleanDelta} dB`);
  assert.ok(subDrop >= 6.0, `phlegmClean subharmonic rattle drop too small: ${subDrop} dB`);
  assert.ok(Math.abs(subHarmLoss) < 1.0, `phlegmClean harmed true 220 Hz harmonics: ${subHarmLoss} dB`);

  // 2b) Inharmonic throat flutter (107 / 324 / 542 Hz on 220 Hz vowel)
  const realSig = makeSignal(1.8, (t) => {
    let x = 0;
    for (let m = 1; m <= 6; m++) x += (0.14 / m) * Math.sin(2 * Math.PI * (220 * m) * t);
    if (t >= 0.8) {
      x += 0.065 * Math.sin(2 * Math.PI * 107 * t)
        + 0.055 * Math.sin(2 * Math.PI * 324 * t)
        + 0.045 * Math.sin(2 * Math.PI * 542 * t);
    }
    return x;
  });
  const realOut = repair.repairChannels([realSig], fsHz, { rescue: { phlegmClean: true } }).channels[0];
  const realDrop = tonesDb(realSig, 0.95, 1.55, [107, 324, 542]) - tonesDb(realOut, 0.95, 1.55, [107, 324, 542]);
  const realHarmLoss = tonesDb(realSig, 0.95, 1.55, [220, 440, 660]) - tonesDb(realOut, 0.95, 1.55, [220, 440, 660]);
  assert.ok(realDrop >= 6.0, `phlegmClean inharmonic rattle drop too small: ${realDrop} dB`);
  assert.ok(Math.abs(realHarmLoss) < 1.0, `phlegmClean harmed 220 Hz harmonics on flutter: ${realHarmLoss} dB`);

  // 3) Mid-high inter-harmonic mucus rasp (240 Hz vowel + inter-harmonic tones)
  const raspFreqs = [1560, 2040, 2520, 3000, 3480, 3960];
  const true240Harm = [240, 480, 720, 1440, 1920, 2400];
  const raspSig = makeSignal(1.2, (t) => {
    let x = 0;
    for (const f of true240Harm) x += (f < 1000 ? 0.08 : 0.04) * Math.sin(2 * Math.PI * f * t);
    for (let j = 0; j < raspFreqs.length; j++) x += 0.032 * Math.sin(2 * Math.PI * raspFreqs[j] * t + j * 0.7);
    return x;
  });
  const raspOut = repair.repairChannels([raspSig], fsHz, { rescue: { phlegmClean: true } }).channels[0];
  const raspDrop = tonesDb(raspSig, 0.3, 0.9, raspFreqs) - tonesDb(raspOut, 0.3, 0.9, raspFreqs);
  const raspHarmLoss = tonesDb(raspSig, 0.3, 0.9, true240Harm) - tonesDb(raspOut, 0.3, 0.9, true240Harm);
  assert.ok(raspDrop >= 3.5, `phlegmClean sparse inter-harmonic rasp drop too small: ${raspDrop} dB`);
  assert.ok(Math.abs(raspHarmLoss) < 1.0, `phlegmClean harmed true 240 Hz harmonics: ${raspHarmLoss} dB`);

  const denseRaspFreqs = Array.from({ length: 12 }, (_, idx) => (idx + 5 + 0.5) * 240);
  const denseRaspSig = makeSignal(1.2, (t) => {
    let x = 0;
    for (const f of true240Harm) x += (f < 1000 ? 0.08 : 0.04) * Math.sin(2 * Math.PI * f * t);
    for (let j = 0; j < denseRaspFreqs.length; j++) x += 0.032 * Math.sin(2 * Math.PI * denseRaspFreqs[j] * t + j * 0.7);
    return x;
  });
  const denseRaspOut = repair.repairChannels([denseRaspSig], fsHz, { rescue: { phlegmClean: true } }).channels[0];
  const denseRaspDrop = tonesDb(denseRaspSig, 0.3, 0.9, denseRaspFreqs) - tonesDb(denseRaspOut, 0.3, 0.9, denseRaspFreqs);
  const denseHarmLoss = tonesDb(denseRaspSig, 0.3, 0.9, true240Harm) - tonesDb(denseRaspOut, 0.3, 0.9, true240Harm);
  assert.ok(denseRaspDrop >= 6.0, `phlegmClean dense inter-harmonic rasp drop too small: ${denseRaspDrop} dB`);
  assert.ok(Math.abs(denseHarmLoss) < 1.0, `phlegmClean harmed true 240 Hz harmonics on dense rasp: ${denseHarmLoss} dB`);

  // 4) Unvoiced consonant /s/ (6200-9200 Hz burst) after voiced vowel
  const sFreqs = [6200, 6850, 7500, 8250, 9100];
  const consSig = makeSignal(1.6, (t) => {
    if (t < 0.8) return synthVoice(t, 260, 0.1);
    let x = 0;
    for (let j = 0; j < sFreqs.length; j++) x += 0.05 * Math.sin(2 * Math.PI * sFreqs[j] * t + j * 0.9);
    return x;
  });
  const consOut = repair.repairChannels([consSig], fsHz, { rescue: { phlegmClean: true } }).channels[0];
  const consDelta = Math.abs(rmsDb(consOut, 0.95, 1.4) - rmsDb(consSig, 0.95, 1.4));
  assert.ok(consDelta < 0.5, `phlegmClean dulled unvoiced /s/ consonant by ${consDelta} dB`);
}

// 2f. pitchDrift & upgraded note-centered pitchCorrection
{
  const inTune = makeSignal(1.0, (t) => synthVoice(t, 220, 0.2));
  const cleanOut = repair.repairChannels([inTune], fsHz, { rescue: { pitchDrift: true } }).channels[0];
  let maxDiff = 0;
  for (let i = 0; i < inTune.length; i++) maxDiff = Math.max(maxDiff, Math.abs(cleanOut[i] - inTune[i]));
  assert.equal(maxDiff, 0, `pitchDrift deadzone must leave exact in-tune singing untouched, got ${maxDiff}`);

  // +45 ct sharp note with +/-20 ct 2.2 Hz natural vibrato (resolvable by 128 ms analysis window)
  const durSharp = 1.4, nSharp = Math.round(fsHz * durSharp), sharpVib = new Float32Array(nSharp);
  let phase = 0;
  for (let i = 0; i < nSharp; i++) {
    const t = i / fsHz;
    const f = 220 * 2 ** ((45 + 20 * Math.sin(2 * Math.PI * 2.2 * t)) / 1200);
    phase += (2 * Math.PI * f) / fsHz;
    sharpVib[i] = 0.22 * (0.7 * Math.sin(phase) + 0.3 * Math.sin(2 * phase));
  }
  const measureMidStats = (buf) => {
    const an = repair.analyzeRepairVoice([buf], fsHz);
    const centsList = an.frames
      .filter((f) => f.hz && f.confidence >= 0.72 && f.time >= 0.2 && f.time <= 1.2)
      .map((f) => 1200 * Math.log2(f.hz / 220))
      .sort((a, b) => a - b);
    const med = centsList[Math.floor(centsList.length / 2)];
    const spread = centsList[Math.floor(centsList.length * 0.9)] - centsList[Math.floor(centsList.length * 0.1)];
    const win = Math.round(fsHz * 0.015);
    let dips = 0;
    for (let i = Math.round(0.1 * fsHz); i < nSharp - Math.round(0.1 * fsHz) - win; i += win) {
      let sx = 0, sy = 0;
      for (let k = i; k < i + win; k++) { sx += sharpVib[k] ** 2; sy += buf[k] ** 2; }
      if (Math.sqrt(sy / win) < Math.sqrt(sx / win) * 0.6) dips++;
    }
    return { med, spread, dips };
  };

  const rescueOut = repair.repairChannels([sharpVib], fsHz, { rescue: { pitchDrift: true } }).channels[0];
  const rStats = measureMidStats(rescueOut);
  assert.ok(Math.abs(rStats.med) <= 16, `pitchDrift expected median within 16ct of 220Hz, got ${rStats.med}`);
  assert.ok(rStats.spread >= 15, `pitchDrift crushed vibrato spread to ${rStats.spread}ct`);
  assert.equal(rStats.dips, 0, `pitchDrift produced ${rStats.dips} dropouts`);

  const manualOut = repair.repairChannels([sharpVib], fsHz, {
    pitchCorrection: { amount: 100, target: 'chromatic', speedMs: 120, preserveVibrato: true },
  }).channels[0];
  const mStats = measureMidStats(manualOut);
  assert.ok(Math.abs(mStats.med) <= 10, `manual chromatic 100% expected median within 10ct, got ${mStats.med}`);
  assert.ok(mStats.spread >= 15, `manual preserveVibrato crushed spread to ${mStats.spread}ct`);
  assert.equal(mStats.dips, 0, `manual pitchCorrection produced ${mStats.dips} dropouts`);

  const anSharp = repair.analyzeRepairVoice([sharpVib], fsHz);
  const yieldCurve = repair.rescuePitchCurve(anSharp, {}, 0, { specialFx: { type: 'autotune', amount: 80 } });
  assert.ok(yieldCurve.every((c) => c === 0), 'pitchDrift must yield when Auto-Tune special FX is active');
}
"""
    )


def test_sing_audition_loudness_matching() -> None:
    _run_node(
        r"""
import assert from 'node:assert/strict';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const singDir = process.argv[1];
const audition = await import(pathToFileURL(path.join(singDir, 'recording-audition.mjs')).href);

const fsHz = 48000;
const mkBuf = (durSec, fn) => {
  const arr = new Float32Array(Math.round(durSec * fsHz));
  for (let i = 0; i < arr.length; i++) arr[i] = fn(i / fsHz);
  return {
    sampleRate: fsHz,
    numberOfChannels: 1,
    length: arr.length,
    getChannelData: () => arr,
  };
};

// 1. Unmatched always returns unity
const quiet = mkBuf(1.0, (t) => 0.1 * Math.sin(2 * Math.PI * 2000 * t));
const loud = mkBuf(1.0, (t) => 0.2 * Math.sin(2 * Math.PI * 2000 * t));
assert.deepEqual(audition.comparisonLevels([quiet, loud], false), [1, 1]);

// 2. Matched tones halve amplitude cleanly without boosting quiet clip above 1
const matchedLevels = audition.comparisonLevels([quiet, loud], true);
assert.equal(matchedLevels[0], 1);
assert.ok(Math.abs(matchedLevels[1] - 0.5) < 0.02, `Expected ~0.5, got ${matchedLevels[1]}`);

// 3. K-weighting prioritizes 2.5 kHz vocal presence over equal-RMS 80 Hz sub-bass
const sub = mkBuf(1.0, (t) => 0.1 * Math.sin(2 * Math.PI * 80 * t));
const pres = mkBuf(1.0, (t) => 0.1 * Math.sin(2 * Math.PI * 2500 * t));
const kLevels = audition.comparisonLevels([sub, pres], true);
assert.equal(kLevels[0], 1);
assert.ok(kLevels[1] < 0.7, `K-weighted pres attenuation expected < 0.7, got ${kLevels[1]}`);

// 4. Relative gating ignores leading/trailing silence padding
const padded = mkBuf(1.5, (t) => (t >= 0.5 ? 0.1 * Math.sin(2 * Math.PI * 2000 * t) : 0));
const gateLevels = audition.comparisonLevels([quiet, padded], true);
assert.ok(Math.abs(gateLevels[0] - gateLevels[1]) < 0.05, `Silence gating skewed levels: ${gateLevels}`);
"""
    )


def test_recording_archive_list_encoded_cache(tmp_path) -> None:
    """Per-record encoded listing matches list() across cold/warm cache, update, patch, missing audio, and delete."""
    import io
    import json
    import struct
    import uuid
    import wave

    from app.sing_archive import RecordingArchive

    def wav_bytes(seconds: float = 0.5, rate: int = 48000) -> bytes:
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(rate)
            w.writeframes(b"\x00\x00" * int(seconds * rate))
        return buf.getvalue()

    arc = RecordingArchive(tmp_path / "recordings")
    arc.ready()

    def import_take(created: float, title: str, with_voice: bool = False) -> str:
        rid = str(uuid.uuid4())
        mix = wav_bytes(0.5)
        voice = wav_bytes(0.5) if with_voice else b""
        meta = {
            "id": rid,
            "title": title,
            "mime": "audio/wav",
            "created": created,
            "seconds": 0.5,
            "bytes": len(mix),
            "videoId": "vid1",
            "complete": True,
            "post": {"version": 1},
        }
        if with_voice:
            meta["rawMime"] = "audio/wav"
            meta["rawBytes"] = len(voice)
        raw = json.dumps(meta).encode("utf-8")
        bundle = tmp_path / f"{rid}.bundle"
        bundle.write_bytes(struct.pack("<I", len(raw)) + raw + mix + voice)
        arc.import_bundle(rid, bundle)
        return rid

    def decode_encoded(cache: dict) -> dict:
        head, items, tail = arc.list_encoded(cache)
        payload = head + b",".join(items) + tail
        return json.loads(payload.decode("utf-8"))

    r1 = import_take(1000.0, "第一首", with_voice=False)
    r2 = import_take(2000.0, "第二首", with_voice=True)
    cache: dict = {}

    expected = arc.list()
    assert decode_encoded(cache) == expected
    assert len(cache) == 2
    assert decode_encoded(cache) == expected

    m1 = arc.get(r1)
    arc.update(r1, {**m1, "title": "更新後"})
    assert decode_encoded(cache) == arc.list()

    arc.patch(r1, {"post.rmvpeAnalysis": {"version": 1, "hz": [440]}})
    assert decode_encoded(cache) == arc.list()

    (arc.dir(r2) / "voice.wav").unlink()
    expected_corrupt = arc.list()
    assert [r["id"] for r in expected_corrupt["records"]] == [r1]
    assert decode_encoded(cache) == expected_corrupt
    assert (str(arc.root), r2) not in cache

    arc.delete(r1)
    expected_del = arc.list()
    assert decode_encoded(cache) == expected_del
    assert expected_del["records"] == []
    assert cache == {}


def test_open_mic_permissions_endpoint(client, monkeypatch, root) -> None:
    """Browser-mic settings shortcut requires auth, validates local host, and targets runtime/browser."""
    from app import browser
    from app.paths import Paths

    assert client.post("/sr/microphone/permissions").status_code == 403
    tok = client.get("/sr/session").json()["token"]
    h = {"X-Karaoke-Token": tok}
    assert client.post("/sr/microphone/permissions", headers={**h, "host": "example.com"}).status_code in (400, 403)

    seen = []
    monkeypatch.setattr(browser, "open_mic_permissions", lambda paths, origin: seen.append((paths, origin)) or True)
    res = client.post("/sr/microphone/permissions", headers=h)
    assert res.status_code == 200 and res.json() == {"opened": True, "origin": "http://127.0.0.1:9700"}
    assert len(seen) == 1 and seen[0][1] == "http://127.0.0.1:9700"

    monkeypatch.undo()
    monkeypatch.delenv("SIGN2MV_NO_BROWSER", raising=False)
    monkeypatch.setattr(browser.os, "name", "nt")
    monkeypatch.setattr(browser, "find_edge", lambda: r"C:\Edge\msedge.exe")
    popen_calls = []
    monkeypatch.setattr(browser.subprocess, "Popen", lambda args, **kw: popen_calls.append(args))
    paths = Paths(root)
    assert browser.open_mic_permissions(paths, "http://127.0.0.1:9700") is True
    assert len(popen_calls) == 1
    args = popen_calls[0]
    assert args[0] == r"C:\Edge\msedge.exe"
    assert f"--user-data-dir={paths.browser_profile}" in args
    assert not any(a.startswith("--app=") for a in args)
    assert "edge://settings/content/siteDetails?site=http%3A%2F%2F127.0.0.1%3A9700" in args


def test_sing_special_fx_presets_dsp_and_pcm() -> None:
    _run_node(
        r"""
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const singDir = process.argv[1];
const soften = await import(pathToFileURL(path.join(singDir, 'recording-soften.mjs')).href);
const sfx = await import(pathToFileURL(path.join(singDir, 'recording-special-fx.mjs')).href);
const repair = await import(pathToFileURL(path.join(singDir, 'recording-repair.mjs')).href);
const audition = await import(pathToFileURL(path.join(singDir, 'recording-audition.mjs')).href);
const i18n = await import(pathToFileURL(path.join(singDir, 'i18n-catalog.mjs')).href);
const { translateMessage } = await import(pathToFileURL(path.join(singDir, 'i18n.mjs')).href);

// 1. HTML controls, grouped optgroups, & i18n coverage (off + 30 FX; [2026-12-10] 10 more by Claude)
assert.equal(sfx.specialFxOrder.length, 31, 'Expected off + 30 special FX');
assert.equal(sfx.specialFxGroups.length, 6);
const html = fs.readFileSync(path.join(singDir, 'index.html'), 'utf8');
assert.ok(html.includes('id="post-special-fx-panel"'), 'Missing #post-special-fx-panel');
const fxSelectM = html.match(/<select\b[^>]*\bid="post-special-fx"[^>]*>([\s\S]*?)<\/select>/);
assert.ok(fxSelectM, 'Missing <select id="post-special-fx">');
const fxOpts = new Set(Array.from(fxSelectM[1].matchAll(/<option\b[^>]*\bvalue="([^"]*)"/g), (o) => o[1]));
assert.deepEqual([...fxOpts].sort(), [...sfx.specialFxOrder].sort());
const optgroupLabels = Array.from(fxSelectM[1].matchAll(/<optgroup\b[^>]*\blabel="([^"]*)"/g), (o) => o[1]);
assert.deepEqual(optgroupLabels, sfx.specialFxGroups.map((g) => g.label));
for (const grp of sfx.specialFxGroups) {
  assert.ok(typeof i18n.messages[grp.label] === 'string' && i18n.messages[grp.label].length > 0, `Missing optgroup i18n: ${grp.label}`);
  assert.notEqual(translateMessage(grp.label, 'en'), grp.label);
}

const amtTagM = html.match(/<input\b[^>]*\bid="post-special-fx-amount"[^>]*>/);
assert.ok(amtTagM, 'Missing #post-special-fx-amount');
assert.ok(amtTagM[0].includes('min="0"') && amtTagM[0].includes('max="100"') && amtTagM[0].includes('step="5"'));

for (const key of sfx.specialFxOrder) {
  const p = sfx.specialFxPresets[key];
  assert.ok(typeof i18n.messages[p.label] === 'string' && i18n.messages[p.label].length > 0, `Missing label i18n: ${key}`);
  assert.ok(typeof i18n.messages[p.shortLabel] === 'string' && i18n.messages[p.shortLabel].length > 0, `Missing shortLabel i18n: ${key}`);
  assert.ok(typeof i18n.messages[p.help] === 'string' && i18n.messages[p.help].length > 0, `Missing help i18n: ${key}`);
}
assert.equal(translateMessage('已開啟：復古電話 · 80%', 'en'), 'Active: Telephone · 80%');
assert.equal(translateMessage('電音 Auto-Tune 鎖音 50%…', 'en'), 'Hard-tuning vocals 50%…');
assert.equal(translateMessage('人聲創意變調處理 60%…', 'en'), 'Pitch-shifting vocal FX 60%…');
assert.equal(translateMessage('套用 8-Bit 數位顆粒 100%…', 'en'), 'Applying 8-Bit crusher 100%…');
assert.equal(translateMessage('套用復古質感紋理 100%…', 'en'), 'Applying vintage FX texture 100%…');

// 2. Schema normalization, omission when off/0, and region overrides
const offCanon = soften.vocalEffects({ specialFx: { type: 'off', amount: 75 } });
assert.equal(offCanon.specialFx, undefined, 'type=off must omit specialFx');
const zeroCanon = soften.vocalEffects({ specialFx: { type: 'robot', amount: 0 } });
assert.equal(zeroCanon.specialFx, undefined, 'amount=0 must omit specialFx');
const telCanon = soften.vocalEffects({ specialFx: { type: 'telephone', amount: 80 } });
assert.deepEqual(telCanon.specialFx, { type: 'telephone', amount: 80 });
assert.ok(soften.recordingEffectsSuffix({ vocalEffects: telCanon }).includes('特效_復古電話80%'));

assert.throws(() => soften.vocalEffects({ specialFx: { type: 'bad_fx', amount: 50 } }));
assert.throws(() => soften.vocalEffects({ specialFx: { type: 'robot', amount: 101 } }));
assert.throws(() => soften.vocalEffects({ effectRegions: [{ start: 0, end: 2, reverb: 0, echo: 0, decay: 1, specialFx: 'bad_fx' }] }));
assert.throws(() => soften.vocalEffects({ effectRegions: [{ start: 0, end: 2, reverb: 0, echo: 0, decay: 1, specialFx: 'space', specialFxAmount: -5 }] }));

const regCanon = soften.vocalEffects({
  specialFx: { type: 'telephone', amount: 80 },
  effectRegions: [
    { start: 0, end: 2, reverb: 0, echo: 0, decay: 1, specialFx: 'inherit', specialFxAmount: 75 },
    { start: 2, end: 4, reverb: 0, echo: 0, decay: 1, specialFx: 'off' },
    { start: 4, end: 6, reverb: 0, echo: 0, decay: 1, specialFx: 'robot', specialFxAmount: 65 },
  ],
});
assert.equal(regCanon.effectRegions[0].specialFx, undefined);
assert.equal(regCanon.effectRegions[1].specialFx, 'off');
assert.equal(regCanon.effectRegions[2].specialFx, 'robot');
assert.equal(regCanon.effectRegions[2].specialFxAmount, 65);
assert.deepEqual(sfx.specialFxAt(regCanon, 1.0), { type: 'telephone', amount: 80 });
assert.deepEqual(sfx.specialFxAt(regCanon, 3.0), { type: 'off', amount: 0 });
assert.deepEqual(sfx.specialFxAt(regCanon, 5.0), { type: 'robot', amount: 65 });

// 3. processedVoiceDry DSP graph & oscillator/node disconnect lifecycle
function runDryGraph(effects) {
  const allNodes = [];
  const oscs = [];
  const mk = (kind, extra = {}) => {
    const n = {
      kind,
      outputs: [],
      disconnectCount: 0,
      ...extra,
      connect(t) { this.outputs.push(t); return t; },
      disconnect() { this.disconnectCount++; this.outputs.length = 0; },
    };
    allNodes.push(n);
    return n;
  };
  const ctx = {
    sampleRate: 48000,
    createGain: () => mk('gain', { gain: { value: 1, setValueAtTime() {}, linearRampToValueAtTime() {} } }),
    createBiquadFilter: () => mk('biquad', { type: 'lowpass', frequency: { value: 350 }, Q: { value: 1 }, gain: { value: 0 } }),
    createWaveShaper: () => mk('shaper', { curve: null, oversample: 'none' }),
    createDynamicsCompressor: () => mk('comp', { threshold: { value: -24 }, knee: { value: 12 }, ratio: { value: 4 }, attack: { value: 0.01 }, release: { value: 0.16 } }),
    createDelay: () => mk('delay', { delayTime: { value: 0 } }),
    createStereoPanner: () => mk('pan', { pan: { value: 0 } }),
    createOscillator: () => {
      const o = mk('osc', {
        type: 'sine',
        frequency: { value: 440 },
        started: false,
        stopped: false,
        start() { this.started = true; },
        stop() { this.stopped = true; },
      });
      oscs.push(o);
      return o;
    },
  };
  const src = {
    kind: 'src',
    outputs: [],
    disconnected: false,
    connect(t) { this.outputs.push(t); return t; },
    disconnect() { this.disconnected = true; this.outputs.length = 0; },
  };
  const recipe = soften.vocalEffects(effects);
  const res = soften.processedVoiceDry(ctx, src, recipe);
  const nodeCount = allNodes.length;
  const compCount = allNodes.filter((n) => n.kind === 'comp').length;
  res.disconnect();
  assert.equal(src.disconnected, true);
  assert.ok(allNodes.every((n) => n.disconnectCount === 1), 'Every node must disconnect exactly once');
  assert.ok(oscs.every((o) => o.started && o.stopped), 'Every oscillator must be started and stopped on disconnect');
  return { nodeCount, oscCount: oscs.length, compCount };
}

assert.equal(runDryGraph({}).nodeCount, 0, 'Off special FX must allocate 0 DSP nodes');
const oscFxTypes = new Set(['robot', 'vinyl', 'radio', 'cassette', 'tremolo', 'space', 'angel', 'underwater', 'autopan', 'choir', 'phaser']);
for (const fxType of sfx.specialFxOrder.filter((k) => k !== 'off')) {
  const res = runDryGraph({ specialFx: { type: fxType, amount: 80 } });
  assert.ok(res.nodeCount > 0, `${fxType} should allocate DSP nodes`);
  assert.equal(res.compCount, 0, `${fxType} must not insert a 6 ms lookahead DynamicsCompressorNode`);
  if (oscFxTypes.has(fxType)) {
    assert.ok(res.oscCount >= 1, `${fxType} should create & stop oscillator`);
  }
}
const regionGraph = runDryGraph({
  specialFx: { type: 'telephone', amount: 75 },
  effectRegions: [
    { start: 1, end: 3, reverb: 0, echo: 0, decay: 1, specialFx: 'robot', specialFxAmount: 70 },
    { start: 4, end: 6, reverb: 0, echo: 0, decay: 1, specialFx: 'off' },
  ],
});
assert.ok(regionGraph.nodeCount > 10 && regionGraph.oscCount >= 1);

// 4. Real PCM verification for Bitcrusher (with region isolation) and Auto-Tune worker pipeline
const rate = 48000;
const dur = 0.6;
const nSamples = Math.round(rate * dur);
const sine = new Float32Array(nSamples);
for (let i = 0; i < nSamples; i++) {
  sine[i] = 0.4 * Math.sin((2 * Math.PI * 226 * i) / rate); // slightly sharp A3 (~+47 cents)
}
const bitRecipe = soften.vocalEffects({
  effectRegions: [{ start: 0.2, end: 0.4, reverb: 0, echo: 0, decay: 1, specialFx: 'bitcrusher', specialFxAmount: 90 }],
});
assert.equal(repair.repairEnabled(bitRecipe), true);
const bitOut = sfx.applyBitcrusherChannels([sine], rate, bitRecipe, 0);
assert.equal(bitOut[0][Math.round(0.05 * rate)], sine[Math.round(0.05 * rate)], 'Outside bitcrusher region must be unchanged');
assert.notEqual(bitOut[0][Math.round(0.30 * rate)], sine[Math.round(0.30 * rate)], 'Inside bitcrusher region must quantize/decimate');
assert.ok(bitOut[0].every(Number.isFinite));

// Bitcrusher-only run in repairChannels completes cleanly without pitch analysis
const bitRepair = repair.repairChannels([sine], rate, bitRecipe);
assert.notEqual(bitRepair.channels[0][Math.round(0.30 * rate)], sine[Math.round(0.30 * rate)]);

const autoRecipe = soften.vocalEffects({ specialFx: { type: 'autotune', amount: 100 } });
assert.equal(repair.repairEnabled(autoRecipe), true);
const autoRes = repair.repairChannels([sine], rate, autoRecipe);
assert.equal(autoRes.channels[0].length, sine.length);
assert.ok(autoRes.channels[0].every(Number.isFinite));
let autoDiff = 0;
for (let i = Math.round(0.05 * rate); i < Math.round(0.55 * rate); i++) {
  autoDiff += Math.abs(autoRes.channels[0][i] - sine[i]);
}
assert.ok(autoDiff > 0.1, '100% Auto-Tune on +47ct detuned sine must shift samples toward nearest semitone');

// Continuous Auto-Tune on a pitch-gliding + vibrato phrase must produce zero 0-crossing phase dropouts or clicks
{
  const glideDur = 1.2, glideN = Math.round(rate * glideDur), glide = new Float32Array(glideN);
  let phase = 0, rawMaxJump = 0;
  for (let i = 0; i < glideN; i++) {
    const t = i / rate;
    const f = 215 + (30 * t) / glideDur + 2.5 * Math.sin(2 * Math.PI * 5.2 * t);
    phase += (2 * Math.PI * f) / rate;
    glide[i] = 0.4 * Math.sin(phase);
    if (i) rawMaxJump = Math.max(rawMaxJump, Math.abs(glide[i] - glide[i - 1]));
  }
  const win = Math.round(rate * 0.01);
  for (const amt of [20, 75]) {
    const out = repair.repairChannels([glide], rate, { specialFx: { type: 'autotune', amount: amt } }).channels[0];
    let dips = 0, maxJump = 0;
    for (let i = Math.round(rate * 0.05); i < glideN - Math.round(rate * 0.05) - win; i += win) {
      let sx = 0, sy = 0;
      for (let k = i; k < i + win; k++) {
        sx += glide[k] * glide[k];
        sy += out[k] * out[k];
        maxJump = Math.max(maxJump, Math.abs(out[k] - out[k - 1]));
      }
      if (Math.sqrt(sy / win) < Math.sqrt(sx / win) * 0.65) dips++;
    }
    assert.equal(dips, 0, `Auto-Tune ${amt}% produced ${dips} phase-cancellation dropouts during glide`);
    assert.ok(maxJump <= rawMaxJump * 1.35, `Auto-Tune ${amt}% produced click spike ${maxJump} vs raw ${rawMaxJump}`);
  }
}

// Harmonic-rich low male voice (~98 Hz with F1/F2 formants) must stay phase-locked with 0 dropouts
{
  const durM = 0.8, nM = Math.round(rate * durM), male = new Float32Array(nM);
  let phase = 0, rawMaxJump = 0;
  for (let i = 0; i < nM; i++) {
    const f0 = 98 + 0.8 * Math.sin((2 * Math.PI * 3.5 * i) / rate);
    phase += (2 * Math.PI * f0) / rate;
    let s = 0;
    for (let h = 1; h <= 12; h++) {
      const fh = h * f0;
      const w = 1 / (1 + ((fh - 500) / 140) ** 2) + 0.9 / (1 + ((fh - 1200) / 180) ** 2) + 0.25 / h;
      s += w * Math.sin(h * phase);
    }
    male[i] = 0.08 * s;
    if (i) rawMaxJump = Math.max(rawMaxJump, Math.abs(male[i] - male[i - 1]));
  }
  const maleOut = repair.repairChannels([male], rate, { specialFx: { type: 'autotune', amount: 50 } }).channels[0];
  const win20 = Math.round(rate * 0.02);
  let maleDips = 0, maxJump = 0;
  for (let i = Math.round(rate * 0.05); i < nM - Math.round(rate * 0.05) - win20; i += win20) {
    let sx = 0, sy = 0;
    for (let k = i; k < i + win20; k++) {
      sx += male[k] * male[k];
      sy += maleOut[k] * maleOut[k];
      maxJump = Math.max(maxJump, Math.abs(maleOut[k] - maleOut[k - 1]));
    }
    if (Math.sqrt(sy / win20) < Math.sqrt(sx / win20) * 0.72) maleDips++;
  }
  assert.equal(maleDips, 0, `Harmonic-rich low male voice produced ${maleDips} dropouts`);
  assert.ok(maxJump <= rawMaxJump * 1.35, `Harmonic-rich low male voice jump ${maxJump} vs raw ${rawMaxJump}`);
}

// Held note centered on a semitone midpoint (180 Hz ~ MIDI 53.53) with +/-25ct vibrato must NOT flip F#3 <-> F3 mid-word
{
  const durV = 0.8, nV = Math.round(rate * durV), vib = new Float32Array(nV);
  let phase = 0;
  for (let i = 0; i < nV; i++) {
    const f = 180 * 2 ** ((25 * Math.sin((2 * Math.PI * 5.5 * i) / rate)) / 1200);
    phase += (2 * Math.PI * f) / rate;
    vib[i] = 0.35 * Math.sin(phase);
  }
  const analysisV = repair.analyzeRepairVoice([vib], rate);
  const curveV = repair.autotuneCorrectionCurve(analysisV, { specialFx: { type: 'autotune', amount: 100 } }, 0);
  const iStart = Math.round(0.1 / analysisV.hop), iEnd = Math.round(0.7 / analysisV.hop);
  let midFlips = 0;
  for (let i = iStart + 1; i <= iEnd; i++) {
    if (Math.abs(curveV[i] - curveV[i - 1]) > 35) midFlips++;
  }
  assert.equal(midFlips, 0, `Midpoint vibrato caused ${midFlips} mid-syllable semitone flips`);
}

// Pure Web Audio FX must NOT trigger CPU repair worker
for (const webOnlyFx of ['telephone', 'robot', 'space', 'megaphone', 'cassette', 'intercom', 'overdrive', 'tremolo', 'whisper', 'underwater', 'autopan',
  'toy', 'ktv', 'bathroom', 'stadium', 'cave', 'slapback', 'choir', 'phaser', 'autowah']) {
  assert.equal(repair.repairEnabled(soften.vocalEffects({ specialFx: { type: webOnlyFx, amount: 80 } })), false, `${webOnlyFx} should stay Web Audio only`);
}

// Pitch-shift FX (demon, chipmunk, deep, harmony_fifth, angel) trigger CPU TD-PSOLA, keep zero dropouts, and preserve silence
{
  const pitchDur = 0.8, pitchN = Math.round(rate * pitchDur), voice220 = new Float32Array(pitchN);
  for (let i = 0; i < pitchN; i++) {
    const t = i / rate;
    // Active 220 Hz harmonic tone between 0.1s and 0.6s; exact silence elsewhere
    if (t >= 0.1 && t < 0.6) {
      voice220[i] = 0.28 * Math.sin(2 * Math.PI * 220 * t) + 0.1 * Math.sin(2 * Math.PI * 440 * t) + 0.05 * Math.sin(2 * Math.PI * 660 * t);
    }
  }
  const win10 = Math.round(rate * 0.01);
  for (const fxType of sfx.pitchShiftFxTypes) {
    const recipe = soften.vocalEffects({ specialFx: { type: fxType, amount: 85 } });
    assert.equal(repair.repairEnabled(recipe), true, `${fxType} must enable repair worker`);
    const out = repair.repairChannels([voice220], rate, recipe).channels[0];
    assert.equal(out.length, pitchN);
    assert.ok(out.every(Number.isFinite), `${fxType} produced non-finite sample`);
    assert.equal(out[Math.round(0.02 * rate)], 0, `${fxType} must keep pure silence at 0`);
    let diff = 0, dips = 0;
    for (let i = Math.round(0.2 * rate); i < Math.round(0.5 * rate) - win10; i += win10) {
      let sx = 0, sy = 0;
      for (let k = i; k < i + win10; k++) {
        diff += Math.abs(out[k] - voice220[k]);
        sx += voice220[k] * voice220[k];
        sy += out[k] * out[k];
      }
      if (fxType === 'demon' || fxType === 'chipmunk') {
        if (Math.sqrt(sy / win10) < Math.sqrt(sx / win10) * 0.55) dips++;
      }
    }
    assert.ok(diff > 0.5, `${fxType} produced negligible output difference`);
    if (fxType === 'demon' || fxType === 'chipmunk') {
      assert.equal(dips, 0, `${fxType} produced ${dips} dropouts`);
      const midAnalysis = repair.analyzeRepairVoice([out.slice(Math.round(0.18 * rate), Math.round(0.52 * rate))], rate);
      const medianHz = midAnalysis.frames.filter((f) => f.hz && f.confidence >= 0.6).map((f) => f.hz).sort((a, b) => a - b);
      assert.ok(medianHz.length >= 3, `${fxType} should produce tracked pitch frames`);
      const est = medianHz[Math.floor(medianHz.length / 2)];
      if (fxType === 'demon') assert.ok(est > 95 && est < 130, `demon pitch expected ~110 Hz, got ${est}`);
      if (fxType === 'chipmunk') assert.ok(est > 400 && est < 480, `chipmunk pitch expected ~440 Hz, got ${est}`);
    }
  }
}

// Texture FX (vinyl, radio, bitcrusher) keep pure silence at exact 0 and stay isolated to active regions
{
  const texDur = 0.6, texN = Math.round(rate * texDur), texIn = new Float32Array(texN);
  for (let i = Math.round(0.2 * rate); i < Math.round(0.45 * rate); i++) {
    texIn[i] = 0.25 * Math.sin((2 * Math.PI * 300 * i) / rate);
  }
  for (const fxType of sfx.textureSpecialFxTypes) {
    const recipe = soften.vocalEffects({
      effectRegions: [{ start: 0.2, end: 0.45, reverb: 0, echo: 0, decay: 1, specialFx: fxType, specialFxAmount: 90 }],
    });
    assert.equal(repair.repairEnabled(recipe), true, `${fxType} must enable repair worker`);
    const out = sfx.applyTextureFxChannels([texIn], rate, recipe, 0)[0];
    assert.ok(out.every(Number.isFinite));
    assert.equal(out[Math.round(0.05 * rate)], 0, `${fxType} altered pure silence`);
    let regionDiff = 0;
    for (let i = Math.round(0.25 * rate); i < Math.round(0.4 * rate); i++) {
      regionDiff += Math.abs(out[i] - texIn[i]);
    }
    assert.ok(regionDiff > 0.01, `${fxType} did not modify active region`);
  }
}

// 4b. [2026-12-10] Walkie-talkie squelch: one short burst of static when a line ends, none for a short blip
{
  const wDur = 1.4, wN = Math.round(rate * wDur), line = new Float32Array(wN);
  for (let i = Math.round(0.1 * rate); i < Math.round(0.5 * rate); i++) line[i] = 0.3 * Math.sin((2 * Math.PI * 220 * i) / rate);
  for (let i = Math.round(0.9 * rate); i < Math.round(0.98 * rate); i++) line[i] = 0.3 * Math.sin((2 * Math.PI * 220 * i) / rate);
  const recipe = soften.vocalEffects({ specialFx: { type: 'walkie', amount: 100 } });
  assert.equal(repair.repairEnabled(recipe), true, 'walkie must run its squelch in the repair worker');
  const out = sfx.applyWalkieSquelchChannels([line], rate, recipe, 0)[0];
  const energy = (t0, t1) => { let e = 0; for (let i = Math.round(t0 * rate); i < Math.round(t1 * rate); i++) e += out[i] * out[i]; return e; };
  assert.equal(out[Math.round(0.05 * rate)], 0, 'walkie altered silence before the first line');
  let first = -1;
  for (let i = Math.round(0.6 * rate); i < Math.round(0.9 * rate); i++) if (out[i] !== 0) { first = i / rate; break; }
  assert.ok(first > 0.6 && first < 0.75, `the squelch should come about 0.2 s after the line, not at ${first}`);
  assert.ok(energy(first, first + 0.15) > 0.5, `squelch too faint: ${energy(first, first + 0.15)}`);
  assert.equal(energy(first + 0.16, 0.9), 0, 'the squelch must stop');
  assert.equal(energy(1.1, 1.4), 0, 'a 0.08 s blip must not fire a squelch');
  assert.ok(out.every(Number.isFinite));
  const off = sfx.applyWalkieSquelchChannels([line], rate, soften.vocalEffects({}), 0)[0];
  assert.equal(off, line, 'walkie off must return the input untouched');
}

// 5. A/B difference table covers specialFx and region overrides
const fxDiff = audition.settingDifferences(
  { effects: soften.vocalEffects({}) },
  { effects: soften.vocalEffects({ specialFx: { type: 'robot', amount: 65 }, effectRegions: [{ start: 0, end: 5, reverb: 0, echo: 0, decay: 1, specialFx: 'space', specialFxAmount: 50 }] }) },
);
assert.ok(fxDiff.some((d) => d.label === '人聲特殊效果' && d.a === '關閉（原聲）' && d.b.includes('機器人')));
assert.ok(fxDiff.some((d) => d.label === '特殊效果強度' && d.a === '0%' && d.b === '65%'));
assert.ok(fxDiff.some((d) => d.label.includes('特殊效果') && d.b === '迷幻太空'));

// 6. Recording lineage grouping (source take + derived post-processed versions) & i18n
const store = await import(pathToFileURL(path.join(singDir, 'recording-store.mjs')).href);
{
  const t1 = { id: 't1' };
  const t2 = { id: 't2' };
  const r1 = { id: 'r1', parentId: 't1' };
  const r1b = { id: 'r1b', parentId: 'r1' };
  const r2 = { id: 'r2', parentId: 't2' };
  const byId = new Map([t1, t2, r1, r1b, r2].map((x) => [x.id, x]));
  assert.equal(store.recordingLineageRoot(t1, byId), 't1');
  assert.equal(store.recordingLineageRoot(r1, byId), 't1');
  assert.equal(store.recordingLineageRoot(r1b, byId), 't1');
  assert.equal(store.recordingLineageRoot(t2, byId), 't2');
  assert.equal(store.recordingLineageRoot(r2, byId), 't2');

  // Deleted original t1: surviving r1, r1b, and explicit rootId child still share root t1
  const orphanExplicit = { id: 'r1c', parentId: 'missing_mid', rootId: 't1' };
  const withoutT1 = new Map([r1, r1b, orphanExplicit].map((x) => [x.id, x]));
  assert.equal(store.recordingLineageRoot(r1, withoutT1), 't1');
  assert.equal(store.recordingLineageRoot(r1b, withoutT1), 't1');
  assert.equal(store.recordingLineageRoot(orphanExplicit, withoutT1), 't1');

  // Cycle safety
  const cycA = { id: 'ca', parentId: 'cb' };
  const cycB = { id: 'cb', parentId: 'ca' };
  const cycMap = new Map([cycA, cycB].map((x) => [x.id, x]));
  assert.ok(['ca', 'cb'].includes(store.recordingLineageRoot(cycA, cycMap)));

  for (const key of ['目前選中', '同源原始錄音', '同源後製']) {
    assert.ok(typeof i18n.messages[key] === 'string' && i18n.messages[key].length > 0, `Missing lineage i18n: ${key}`);
  }
}
"""
    )


def test_sing_level_match_recipe_and_remix() -> None:
    _run_node(
        r"""
import assert from 'node:assert/strict';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const singDir = process.argv[1];
const soften = await import(pathToFileURL(path.join(singDir, 'recording-soften.mjs')).href);
const scenes = await import(pathToFileURL(path.join(singDir, 'recording-scenes.mjs')).href);
const stages = await import(pathToFileURL(path.join(singDir, 'recording-stages.mjs')).href);
const proc = await import(pathToFileURL(path.join(singDir, 'recording-process.mjs')).href);
const i18n = await import(pathToFileURL(path.join(singDir, 'i18n-catalog.mjs')).href);

// 1. vocalEffects() preserves levelMatch only when strictly true, keeps version 1, no filename tag
assert.equal(soften.vocalEffects({}).levelMatch, undefined);
assert.equal(soften.vocalEffects({ levelMatch: false }).levelMatch, undefined);
assert.equal(soften.vocalEffects({ levelMatch: 1 }).levelMatch, undefined);
const lm = soften.vocalEffects({ levelMatch: true });
assert.equal(lm.version, 1);
assert.equal(lm.levelMatch, true);
assert.equal(soften.recordingEffectsSuffix({ vocalEffects: lm, postVolume: {} }), '');

// 2. defaultRecordingEffects() / initialRecordingEffects()
assert.equal(scenes.defaultRecordingEffects().levelMatch, true);
assert.equal(scenes.initialRecordingEffects(null).levelMatch, true);
assert.equal(scenes.initialRecordingEffects({}).levelMatch, true);
assert.equal(scenes.initialRecordingEffects({ vocalEffects: { version: 1, eq: { low: 0, mid: 0, high: 0 }, compression: 'medium', reverb: 0, regions: [] } }).levelMatch, undefined);
assert.equal(scenes.initialRecordingEffects({ vocalEffects: { levelMatch: true } }).levelMatch, true);

// 3. All packages carry levelMatch:true across all intensities
const pkgKeys = Object.keys(stages.packages);
assert.ok(pkgKeys.length >= 33, `Expected >= 33 packages, got ${pkgKeys.length}`);
for (const id of pkgKeys) {
  for (const level of ['natural', 'standard', 'strong']) {
    const p = stages.packageSettings(id, level);
    assert.equal(p.effects.levelMatch, true, `${id}/${level} missing levelMatch`);
  }
}

// 4. stageRecipe() copies levelMatch from step 4 onward only
const fullDraft = { delayMs: 0, softening: 'off', volume: { voice: 100, backing: 100 }, effects: stages.packageSettings('studio_pop').effects, edit: {} };
for (const st of ['1', '2', '3']) {
  assert.equal(stages.stageRecipe(st, fullDraft).effects.levelMatch, undefined, `step ${st} must omit levelMatch`);
}
for (const st of ['4', 'FX', '5', '6']) {
  assert.equal(stages.stageRecipe(st, fullDraft).effects.levelMatch, true, `step ${st} must preserve levelMatch`);
}

// 5. applyPackage() preserves old levelMatch when step 4 is locked, updates when unlocked; portableSettings() keeps it
const legacyCur = { delayMs: 0, softening: 'off', volume: { voice: 100, backing: 200 }, effects: soften.vocalEffects({ compression: 'medium' }) };
const newPkg = stages.packageSettings('studio_pop');
const locked4 = stages.packageLocks({ 4: true });
assert.equal(stages.applyPackage(legacyCur, newPkg, locked4).effects.levelMatch, undefined);
const unlocked4 = stages.packageLocks({ 4: false });
assert.equal(stages.applyPackage(legacyCur, newPkg, unlocked4).effects.levelMatch, true);
assert.equal(stages.portableSettings({ ...fullDraft }).effects.levelMatch, true);
const oldPersonal = { effects: soften.vocalEffects({ compression: 'light' }), softening: 'off', volume: { voice: 100, backing: 100 } };
assert.equal(stages.applyPackage(fullDraft, oldPersonal, unlocked4).effects.levelMatch, undefined);

// 6. i18n entry exists
const hintKey = '新版套餐不再壓低配樂，建議把 ① 的音量調回 100% 後再試聽。';
assert.ok(typeof i18n.messages[hintKey] === 'string' && i18n.messages[hintKey].length > 0);

// 7. Deterministic mock OfflineAudioContext + AudioBuffer simulating +10 dB compressor auto-makeup
const PrevAudioBuffer = globalThis.AudioBuffer;
const PrevOfflineAudioContext = globalThis.OfflineAudioContext;

let renderCount = 0;
let lastMainMatchGain = null;
const compGainDb = { light: 8, medium: 10, strong: 12 };

class MockAudioBuffer {
  constructor({ numberOfChannels, length, sampleRate }) {
    this.numberOfChannels = numberOfChannels;
    this.length = length;
    this.sampleRate = sampleRate;
    this.duration = length / sampleRate;
    this.channels = Array.from({ length: numberOfChannels }, () => new Float32Array(length));
  }
  getChannelData(c) { return this.channels[c]; }
  copyToChannel(src, c) { this.channels[c].set(src); }
}

class MockParam {
  constructor(v = 0) { this.value = v; this.events = []; }
  setValueAtTime(v, t) { this.events.push(['set', v, t]); this.value = v; }
  linearRampToValueAtTime(v, t) { this.events.push(['ramp', v, t]); }
  setTargetAtTime(v, t) { this.events.push(['target', v, t]); }
  setValueCurveAtTime(curve, t, d) { this.events.push(['curve', curve, t, d]); }
}

class MockNode {
  constructor(kind) {
    this.kind = kind;
    this.inputs = [];
    this.outputs = [];
    this.gain = new MockParam(1);
    this.frequency = new MockParam(1000);
    this.Q = new MockParam(1);
    this.threshold = new MockParam(-24);
    this.knee = new MockParam(12);
    this.ratio = new MockParam(1);
    this.attack = new MockParam(0.01);
    this.release = new MockParam(0.16);
    this.delayTime = new MockParam(0);
    this.pan = new MockParam(0);
    this.curve = null;
    this.buffer = null;
    this.type = 'allpass';
    this.startAt = 0;
    this.startOffset = 0;
    this.startDur = null;
    this.disconnected = 0;
  }
  connect(target) {
    if (!this.outputs.includes(target)) this.outputs.push(target);
    if (!target.inputs.includes(this)) target.inputs.push(this);
    return target;
  }
  disconnect() { this.disconnected++; }
  start(when = 0, offset = 0, dur = null) {
    this.startAt = when; this.startOffset = offset; this.startDur = dur;
  }
}

class MockOfflineAudioContext {
  constructor(channels, length, sampleRate) {
    this.channels = channels;
    this.length = length;
    this.sampleRate = sampleRate;
    this.nodes = [];
    this.destination = new MockNode('dest');
  }
  _mk(k) { const n = new MockNode(k); this.nodes.push(n); return n; }
  createBuffer(c, l, r) { return new MockAudioBuffer({ numberOfChannels: c, length: l, sampleRate: r }); }
  createBufferSource() { return this._mk('src'); }
  createGain() { return this._mk('gain'); }
  createBiquadFilter() { return this._mk('biquad'); }
  createDynamicsCompressor() { return this._mk('comp'); }
  createWaveShaper() { return this._mk('shaper'); }
  createConvolver() { return this._mk('conv'); }
  createDelay() { return this._mk('delay'); }
  createStereoPanner() { return this._mk('pan'); }
  createAnalyser() { const n = this._mk('analyser'); n.fftSize = 2048; return n; }
  async startRendering() {
    renderCount++;
    const out = new MockAudioBuffer({ numberOfChannels: 2, length: this.length, sampleRate: this.sampleRate });
    const evalNode = (node) => {
      if (node.kind === 'src') {
        const res = [new Float32Array(this.length), new Float32Array(this.length)];
        if (!node.buffer) return res;
        const s0 = Math.round(node.startAt * this.sampleRate);
        const off = Math.round(node.startOffset * this.sampleRate);
        const maxLen = node.startDur == null ? node.buffer.length - off : Math.round(node.startDur * this.sampleRate);
        const nCopy = Math.max(0, Math.min(this.length - s0, maxLen, node.buffer.length - off));
        for (let c = 0; c < 2; c++) {
          const srcCh = node.buffer.getChannelData(Math.min(c, node.buffer.numberOfChannels - 1));
          for (let i = 0; i < nCopy; i++) res[c][s0 + i] = srcCh[off + i];
        }
        return res;
      }
      const sum = [new Float32Array(this.length), new Float32Array(this.length)];
      for (const inp of node.inputs) {
        const sig = evalNode(inp);
        for (let c = 0; c < 2; c++) for (let i = 0; i < this.length; i++) sum[c][i] += sig[c][i];
      }
      let mul = 1;
      if (node.kind === 'gain') mul = node.gain.value;
      else if (node.kind === 'comp') {
        const db = node.threshold.value <= -32 ? compGainDb.strong : node.threshold.value <= -28 ? compGainDb.medium : compGainDb.light;
        mul = 10 ** (db / 20);
      }
      if (mul !== 1) {
        for (let c = 0; c < 2; c++) for (let i = 0; i < this.length; i++) sum[c][i] *= mul;
      }
      return sum;
    };
    const res = evalNode(this.destination);
    for (let c = 0; c < 2; c++) out.getChannelData(c).set(res[c]);
    // Record the matchGain value when this is a full/preview remix (not a K-weight probe)
    const isProbe = this.destination.inputs.length === 1 && this.destination.inputs[0].kind === 'biquad';
    if (!isProbe) {
      const compNode = this.nodes.find((n) => n.kind === 'comp');
      if (compNode) {
        let cur = compNode.outputs[0];
        while (cur && cur.kind !== 'gain') cur = cur.outputs[0];
        // makeup -> matchGain -> voiceGate
        if (cur && cur.outputs[0]?.kind === 'gain') lastMainMatchGain = cur.outputs[0].gain.value;
      }
    }
    return out;
  }
}

globalThis.AudioBuffer = MockAudioBuffer;
globalThis.OfflineAudioContext = MockOfflineAudioContext;

try {
  const sr = 16000;
  const mkTone = (durSec, amp, freq = 440) => {
    const buf = new MockAudioBuffer({ numberOfChannels: 2, length: Math.round(durSec * sr), sampleRate: sr });
    for (let i = 0; i < buf.length; i++) {
      const s = amp * Math.sin((2 * Math.PI * freq * i) / sr);
      buf.getChannelData(0)[i] = s;
      buf.getChannelData(1)[i] = s;
    }
    return buf;
  };
  const rmsDb = (buf) => {
    const ch = buf.getChannelData(0);
    let e = 0;
    for (let i = 0; i < ch.length; i++) e += ch[i] * ch[i];
    return 20 * Math.log10(Math.max(1e-12, Math.sqrt(e / ch.length)));
  };
  const mkMeta = (durSec) => ({
    mode: 'voice',
    seconds: durSec,
    sourceSeconds: durSec,
    stems: ['backing'],
    fixedMixGains: { version: 1, voice: 1, backing: 1 },
    post: { segments: [{ offset: 0, songTime: 0, duration: durSec }], samples: [], reference: { duration: durSec } },
  });

  // 7a. Legacy (no levelMatch) keeps old boosted level (+10 dB comp + 4.5 dB makeup = +14.5 dB)
  const raw = mkTone(1.0, 0.1);
  const meta = mkMeta(1.0);
  const legacyOut = await proc.remixRecording(raw, [], meta, 0, {
    effects: { compression: 'medium', normalize: false },
    volume: { voice: 100, backing: 100 },
  });
  const baseDb = rmsDb(raw);
  const legacyDelta = rmsDb(legacyOut) - baseDb;
  assert.ok(legacyDelta > 13.5 && legacyDelta < 15.0, `Legacy boost should stay intact, got ${legacyDelta.toFixed(2)} dB`);

  // 7b. levelMatch:true cancels compressor + makeup back to ~0 dB delta
  renderCount = 0;
  const matchedOut = await proc.remixRecording(raw, [], meta, 0, {
    effects: { compression: 'medium', normalize: false, levelMatch: true },
    volume: { voice: 100, backing: 100 },
  });
  const matchedDelta = rmsDb(matchedOut) - baseDb;
  assert.ok(Math.abs(matchedDelta) < 0.15, `Expected ~0 dB delta with levelMatch, got ${matchedDelta.toFixed(2)} dB`);
  assert.equal(renderCount, 3, 'First matched render runs before + after + main');

  // 7c. Cache reuse when spatial/non-dry-tone params change (reverb, reverbOptions, reverbTone, echo, ducking, normalize, regions, fades, specialFxBypass)
  renderCount = 0;
  await proc.voiceMatchGain(raw, raw, soften.vocalEffects({
    compression: 'medium',
    levelMatch: true,
    reverb: 25,
    reverbOptions: { space: 'church', decay: 4.2, preDelayMs: 45 },
    reverbTone: { brightness: -20, width: 60 },
    echo: { amount: 15, timeMs: 400, repeats: 3, feedback: 40, pingPong: true },
    ducking: 30,
    normalize: true,
    specialFxBypass: true,
    regions: [{ start: 0, end: 0.5, volume: 150 }],
    fades: [{ start: 0.5, end: 0.8, type: 'out' }],
  }), 'off');
  assert.equal(renderCount, 0, 'Non-dry-tone param changes must hit matchCache with 0 extra renders');

  // 7d. rawMatchCache skips re-rendering `before` on a second preset for the same raw
  renderCount = 0;
  const gStrong = await proc.voiceMatchGain(raw, raw, soften.vocalEffects({ compression: 'strong', levelMatch: true }), 'off');
  assert.equal(renderCount, 1, 'Second preset on same raw must reuse rawMatchCache (only 1 after-render)');
  assert.ok(gStrong < 0.2, `Expected strong attenuation gain, got ${gStrong}`);

  // 7e. Fast-path returns 1 with 0 renders when dry tone is off
  renderCount = 0;
  const gDry = await proc.voiceMatchGain(raw, raw, soften.vocalEffects({ levelMatch: true }), 'off');
  assert.equal(gDry, 1);
  assert.equal(renderCount, 0, 'Dry fast-path must perform 0 offline renders');

  // 7f. Quiet vocal (-38 dBFS, below 0.018 gate) falls back to 0.003 gate and still matches
  const quiet = mkTone(1.0, 0.012);
  const gQuiet = await proc.voiceMatchGain(quiet, quiet, soften.vocalEffects({ compression: 'strong', levelMatch: true }), 'off');
  assert.ok(Math.abs(20 * Math.log10(gQuiet) - (-18.5)) < 0.2, `Quiet vocal should still cancel +18.5 dB boost, got ${(20 * Math.log10(gQuiet)).toFixed(2)} dB`);

  // 7g. Complete silence returns 1 cleanly with no NaN
  const silent = mkTone(0.5, 0);
  const gSilent = await proc.voiceMatchGain(silent, silent, soften.vocalEffects({ compression: 'strong', levelMatch: true }), 'off');
  assert.equal(gSilent, 1);
  const silentOut = await proc.remixRecording(silent, [], mkMeta(0.5), 0, {
    effects: { compression: 'strong', levelMatch: true },
    volume: { voice: 100, backing: 100 },
  });
  assert.ok(silentOut.getChannelData(0).every(Number.isFinite));

  // 7h. previewWindow applies the exact same matchGain as full render
  lastMainMatchGain = null;
  await proc.remixRecording(raw, [], meta, 0, {
    effects: { compression: 'medium', levelMatch: true },
    volume: { voice: 100, backing: 100 },
  });
  const fullGain = lastMainMatchGain;
  lastMainMatchGain = null;
  await proc.remixRecording(raw, [], meta, 0, {
    effects: { compression: 'medium', levelMatch: true },
    volume: { voice: 100, backing: 100 },
    previewWindow: { start: 0.2, end: 0.6 },
  });
  assert.equal(lastMainMatchGain, fullGain, 'previewWindow must use the identical full-song matchGain');

  // 7i. Local volume regions & fades remain active when levelMatch:true
  const withRegion = await proc.remixRecording(raw, [], meta, 0, {
    effects: {
      compression: 'medium',
      levelMatch: true,
      regions: [{ start: 0, end: 0.5, volume: 200 }],
      fades: [{ start: 0.5, end: 1.0, type: 'out' }],
    },
    volume: { voice: 100, backing: 100 },
  });
  assert.ok(withRegion.getChannelData(0).every(Number.isFinite));
} finally {
  if (PrevAudioBuffer === undefined) delete globalThis.AudioBuffer;
  else globalThis.AudioBuffer = PrevAudioBuffer;
  if (PrevOfflineAudioContext === undefined) delete globalThis.OfflineAudioContext;
  else globalThis.OfflineAudioContext = PrevOfflineAudioContext;
}
"""
    )


