// Library: the lyric picture of a song. Paste the lyrics, time them (the quick MV's editor and saved
// lines), make a picture with the lines as subtitles and use it as the song's picture, so that sing &
// record shows the words. The audio is not touched; the original picture is kept and can be put back.
import { api } from './api.js';
import { el, toast } from './ui.js';
import { t, errorText } from './i18n.js';
import { bus, mediaUrl } from './app-state.js';
import { jobBox } from './jobview.js';
import { lyricsEditor } from './qmv-lyrics.js';
import { colorPicker, isHex } from './color-pick.js';

const pref = (k, d) => { try { return localStorage.getItem(`sign2mv.lyricvideo.${k}`) || d; } catch { return d; } };
const keep = (k, v) => { try { localStorage.setItem(`sign2mv.lyricvideo.${k}`, v); } catch { /* ignore */ } };

// opts.beforeAlign(what): asked before Whisper first listens to the song (see qmv-lyrics.js); what = 'dictate'
// for 「自動聽寫歌詞」, else the timing
export function lyricVideoBody(song, opts = {}) {
  const sid = song.song_id;
  const s = song.source;
  const now = el('p', { class: 'small' });
  const editor = lyricsEditor({ title: 'lv.step_lyrics', hint: 'lv.lyrics_hint', beforeAlign: opts.beforeAlign, dictate: true });
  const jb = jobBox();
  const plain = el('input', { type: 'radio', name: `lv-style-${sid}`, value: 'plain' });
  const overlay = el('input', { type: 'radio', name: `lv-style-${sid}`, value: 'overlay' });
  const overlayNote = el('span', { class: 'muted small' });
  const lead = el('input', { type: 'number', min: '0', max: '3', step: '0.1', style: 'width:72px' });
  const FONT_SIZES = ['small', 'medium', 'large', 'xlarge'];
  const fontSize = el('select', { 'aria-label': t('lv.font_size') },
    ...FONT_SIZES.map((k) => el('option', { value: k }, t(`lv.font_size_${k}`))));
  // [2026-12-07] the colour of the title (lyrics only) and of the lines; remembered like the lead
  const titleColor = colorPicker({ label: t('lv.title_color'), onChange: (v) => keep('title_color', v) });
  const lineColor = colorPicker({ label: t('lv.line_color'), onChange: (v) => keep('line_color', v) });
  const titleLabel = el('span', { style: 'display:inline-flex;align-items:center;gap:6px' }, t('lv.title_color'), titleColor.swatch);
  const titleNote = el('span', { class: 'muted small' });
  const colorReset = el('button', { class: 'btn small', type: 'button' }, t('lv.color_default'));
  const makeBtn = el('button', { class: 'btn primary' }, t('lv.make'));
  const offBtn = el('button', { class: 'btn' });
  const onBtn = el('button', { class: 'btn' }, t('lv.use_again'));
  const buttons = [makeBtn, offBtn, onBtn];
  let st = null;

  function syncTitle() {   // the overlay picture has no title
    const off = overlay.checked && !overlay.disabled;
    titleColor.disabled = off;
    titleLabel.style.opacity = off ? '.45' : '';
    titleNote.textContent = off ? t('lv.title_plain_only') : '';
  }

  function show() {
    if (!st) return;
    const cur = st.current;
    now.textContent = cur
      ? t('lv.now_on', t(`lv.style_${cur.style}`), cur.lines, cur.lead)
      : t(st.has_picture ? 'lv.now_original' : 'lv.now_none');
    overlay.disabled = !st.has_picture;
    overlayNote.textContent = st.has_picture ? '' : t('lv.overlay_needs_picture');
    const want = pref('style', 'plain');
    (want === 'overlay' && st.has_picture ? overlay : plain).checked = true;
    syncTitle();
    offBtn.textContent = t(st.has_picture ? 'lv.restore' : 'lv.remove');
    offBtn.classList.toggle('hidden', !st.active);
    onBtn.classList.toggle('hidden', st.active || !st.made);
    makeBtn.textContent = t(st.active || st.made ? 'lv.make_again' : 'lv.make');
  }

  async function load() {
    try {
      st = await api.get(`/api/songs/${sid}/lyric-video`);
      const saved = Number(pref('lead', ''));
      lead.value = String(st.current ? st.current.lead : (pref('lead', '') !== '' && saved >= 0 && saved <= st.lead_max ? saved : st.lead_default));
      // the picture in use shows its own colours (one made before they could be chosen: the defaults)
      const color = (k, d) => {
        const v = st.current ? st.current[k] : pref(k, '');
        return isHex(v) ? v : d;
      };
      titleColor.value = color('title_color', st.title_color_default);
      lineColor.value = color('line_color', st.line_color_default);
      const sizes = Array.isArray(st.font_sizes) && st.font_sizes.length ? st.font_sizes : FONT_SIZES;
      const defSize = sizes.includes(st.font_size_default) ? st.font_size_default : 'medium';
      const curSize = st.current ? st.current.font_size : pref('font_size', '');
      fontSize.value = sizes.includes(curSize) ? curSize : defSize;
      show();
    } catch (err) { now.textContent = errorText(err); }
  }

  const busy = (on) => buttons.forEach((b) => { b.disabled = on; });

  makeBtn.addEventListener('click', async () => {
    if (!st) return;
    const lines = editor.lines();
    if (!lines.length) { toast(t('lv.need_lines'), true); return; }
    const sec = Number(lead.value);
    if (lead.value.trim() === '' || !Number.isFinite(sec) || sec < 0 || sec > (st ? st.lead_max : 3)) { toast(t('err.lyricvideo_lead'), true); return; }
    busy(true);
    try {
      await editor.save();
      const style = overlay.checked && !overlay.disabled ? 'overlay' : 'plain';
      keep('style', style);
      keep('lead', String(sec));
      keep('title_color', titleColor.value);
      keep('line_color', lineColor.value);
      keep('font_size', fontSize.value);
      const res = await api.post(`/api/songs/${sid}/lyric-video`,
        { lines, style, lead: sec, title_color: titleColor.value, line_color: lineColor.value, font_size: fontSize.value });
      const fin = await jb.follow(res.job);
      if (fin.status === 'succeeded') {
        toast(t('lv.done'));
        bus.dispatchEvent(new CustomEvent('reload-songs'));   // the panel is drawn again for the new picture
      }
    } catch (err) { toast(errorText(err), true); }
    finally { busy(false); }
  });

  async function use(on) {
    busy(true);
    try {
      st = await api.post(`/api/songs/${sid}/lyric-video/use`, { on });
      toast(t(on ? 'lv.done' : (st.has_picture ? 'lv.restored' : 'lv.removed')));
      bus.dispatchEvent(new CustomEvent('reload-songs'));
    } catch (err) { toast(errorText(err), true); }
    finally { busy(false); }
  }
  offBtn.addEventListener('click', () => use(false));
  onBtn.addEventListener('click', () => use(true));
  [plain, overlay].forEach((r) => r.addEventListener('change', () => { keep('style', overlay.checked ? 'overlay' : 'plain'); syncTitle(); }));
  fontSize.addEventListener('change', () => keep('font_size', fontSize.value));
  colorReset.addEventListener('click', () => {
    if (!st) return;
    titleColor.value = st.title_color_default;
    lineColor.value = st.line_color_default;
    keep('title_color', titleColor.value);
    keep('line_color', lineColor.value);
  });

  editor.load(sid, 'original', mediaUrl(sid, s.audio), song.title || s.title || '');
  load();
  return [
    el('p', { class: 'muted small', style: 'margin:0 0 8px' }, t('lv.note')),
    now,
    editor.el,
    el('div', { class: 'lv-panel-box' },
      el('h4', { class: 'lv-panel-title' }, t('lv.step_picture')),
      el('div', { class: 'lv-form-grid' },
        el('div', { class: 'lv-label' }, t('lv.row_style')),
        el('div', { class: 'lv-ctrl row', style: 'flex-wrap:wrap;gap:14px;align-items:center' },
          el('label', { class: 'check' }, plain, t('lv.style_plain')),
          el('label', { class: 'check' }, overlay, t('lv.style_overlay')),
          overlayNote),
        el('div', { class: 'lv-label' }, t('lv.row_colors')),
        el('div', { class: 'lv-ctrl' },
          el('div', { class: 'row', style: 'flex-wrap:wrap;gap:12px;align-items:center' },
            titleLabel,
            el('span', { style: 'display:inline-flex;align-items:center;gap:6px' }, t('lv.line_color'), lineColor.swatch),
            colorReset, titleNote),
          titleColor.panel, lineColor.panel),
        el('div', { class: 'lv-label' }, t('lv.row_size')),
        el('div', { class: 'lv-ctrl row', style: 'flex-wrap:wrap;gap:8px;align-items:center' },
          fontSize, el('span', { class: 'muted small' }, t('lv.font_size_hint'))),
        el('div', { class: 'lv-label' }, t('lv.row_lead')),
        el('div', { class: 'lv-ctrl row', style: 'align-items:center;gap:6px' },
          el('span', {}, t('lv.lead_before')), lead, el('span', {}, t('lv.lead_after')))),
      el('div', { class: 'row lv-actions' }, makeBtn, onBtn, offBtn),
      jb.el),
  ];
}
