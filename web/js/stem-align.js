// Lining up tracks given as separate files (library "分軌輸入"): decode in the browser, find each file's
// offset against the music by cross-correlating onset envelopes, and play them together to check by ear.
// The offsets go to the server with the upload (workers/import_media.py applies them).

const HOP_S = 0.01;          // one envelope value per 10 ms
const MAX_LAG_S = 8;         // search ±8 s
export const SURE_Z = 5;     // a peak this many standard deviations above the other lags is trusted

let ctx = null;
export function audioContext() {
  if (!ctx) ctx = new (window.AudioContext || window.webkitAudioContext)();
  return ctx;
}

const decoded = new WeakMap();   // File -> Promise<AudioBuffer>
export function decode(file) {
  if (!decoded.has(file)) decoded.set(file, file.arrayBuffer().then((b) => audioContext().decodeAudioData(b)));
  return decoded.get(file);
}

// Onset strength: rise of the log level of the signal's first difference (brings out attacks: drums,
// consonants, note starts), 10 ms frames, mean removed. The same in every file of one song, whatever the
// mix of instruments, so the music and a vocal line up on it.
export function onsetEnvelope(buf) {
  const hop = Math.max(1, Math.round(buf.sampleRate * HOP_S));
  const chans = [];
  for (let c = 0; c < buf.numberOfChannels; c++) chans.push(buf.getChannelData(c));
  const n = Math.floor(buf.length / hop);
  const lv = new Float32Array(n);
  let prev = 0;
  for (let i = 0; i < n; i++) {
    let e = 0;
    for (let j = i * hop; j < (i + 1) * hop; j++) {
      let m = 0;
      for (const ch of chans) m += ch[j];
      m /= chans.length;
      const d = m - prev;
      prev = m;
      e += d * d;
    }
    lv[i] = Math.log(Math.sqrt(e / hop) + 1e-5);
  }
  const out = new Float32Array(n);
  let mean = 0;
  for (let i = 1; i < n; i++) { out[i] = Math.max(0, lv[i] - lv[i - 1]); mean += out[i]; }
  mean /= n || 1;
  for (let i = 0; i < n; i++) out[i] -= mean;
  return out;
}

// The offset (s) to give `b` so it lines up with `a` (+ = later), and how sure (z score of the peak).
export function bestOffset(a, b) {
  const n = Math.min(a.length, b.length);
  const maxLag = Math.min(Math.round(MAX_LAG_S / HOP_S), Math.floor(n / 2));
  const scores = new Float64Array(2 * maxLag + 1);
  for (let k = -maxLag; k <= maxLag; k++) {
    let s = 0;
    if (k >= 0) for (let i = k; i < n; i++) s += a[i] * b[i - k];
    else for (let i = 0; i < n + k; i++) s += a[i] * b[i - k];
    scores[k + maxLag] = s / (n - Math.abs(k));
  }
  let best = 0;
  for (let i = 1; i < scores.length; i++) if (scores[i] > scores[best]) best = i;
  let m = 0;
  for (const v of scores) m += v;
  m /= scores.length;
  let sd = 0;
  for (const v of scores) sd += (v - m) ** 2;
  sd = Math.sqrt(sd / scores.length) || 1e-12;
  return { offset: (best - maxLag) * HOP_S, z: (scores[best] - m) / sd };
}

// Play the files together from `from` seconds (song time), each moved by its offset. Returns stop().
export async function playTogether(rows, from) {
  const ac = audioContext();
  if (ac.state === 'suspended') await ac.resume();
  const bufs = await Promise.all(rows.map((r) => decode(r.file)));
  const when = ac.currentTime + 0.15;
  const nodes = rows.map((r, i) => {
    const src = ac.createBufferSource();
    src.buffer = bufs[i];
    src.connect(ac.destination);
    const pos = from - r.offset;   // where in this file the song time `from` is
    src.start(when + Math.max(0, -pos), Math.max(0, pos));
    return src;
  });
  return () => nodes.forEach((s) => { try { s.stop(); } catch { /* already ended */ } });
}
