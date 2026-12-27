// Library page: song list, import (YouTube / file), source preview, stems and key preview.
import { api } from './api.js';
import { t, errorText, onLanguageChange, setText, language } from './i18n.js';
import { $, el, toast, confirmDialog, promptDialog, choiceDialog, fmtDate, fmtTime, fmtBytes } from './ui.js';
import { bus, state, selectSong, songById, mediaUrl, reloadJobs } from './app-state.js';
import { jobBox } from './jobview.js';
import { lyricVideoBody } from './lyric-video.js';
import * as align from './stem-align.js';

let filter = '';
let sortBy = 'created';
let mvFilter = 'all';
try {
  const s = localStorage.getItem('sign2mv.lib.sort');
  if (['created', 'updated', 'size', 'title'].includes(s)) sortBy = s;
  const f = localStorage.getItem('sign2mv.lib.mvFilter');
  if (['all', 'no_mv', 'has_mv'].includes(f)) mvFilter = f;
} catch { /* storage unavailable */ }
let sizes = {};   // song_id -> bytes on disk
const expanded = new Set();   // saved-stem rows whose children are shown

// Collapsible section; open/closed is remembered per section (not per song).
function fold(key, title, info, defaultOpen, ...children) {
  let v = null;
  try { v = localStorage.getItem(`sign2mv.lib.fold.${key}`); } catch { /* storage unavailable */ }
  const d = el('details', { class: 'section cv-fold lib-fold', open: v === null ? defaultOpen : v === '1' },
    el('summary', {}, el('h3', {}, title), info || null), ...children);
  d.addEventListener('toggle', () => {
    try { localStorage.setItem(`sign2mv.lib.fold.${key}`, d.open ? '1' : '0'); } catch { /* ignore */ }
  });
  return d;
}

async function loadSizes() {
  try {
    const res = await api.get('/api/storage');
    sizes = res.songs || {};
    setText($('#library-usage'), 'storage.library', fmtBytes(res.total || 0), fmtBytes((res.disk || {}).free || 0));
    renderList();
  } catch { /* sizes are optional */ }
}

async function loadSongs() {
  try {
    const data = await api.get('/api/songs');
    bus.dispatchEvent(new CustomEvent('songs', { detail: data.songs || [] }));
    renderList();
    renderDetail();
    loadSizes();
  } catch (err) {
    $('#song-list').replaceChildren(el('div', { class: 'empty' }, errorText(err)));
  }
}
bus.addEventListener('reload-songs', loadSongs);

// <library>/成品: readable shortcuts to every finished file (the song folders are named by id)
export async function openFinished(songId) {
  try { await api.post('/api/finished/open', songId ? { song_id: songId } : {}); }
  catch (err) { toast(errorText(err), 'error'); }
}
$('#open-finished')?.addEventListener('click', () => openFinished());
bus.addEventListener('job-finished', () => loadSizes());
// a lyric picture became the song's picture (also when the page was reloaded while it was being made)
bus.addEventListener('job-finished', (e) => { if (e.detail && e.detail.kind === 'lyricvideo' && e.detail.status === 'succeeded') loadSongs(); });
bus.addEventListener('mv-progress', (e) => { if (e.detail && !e.detail.active && e.detail.completed) loadSongs(); });
bus.addEventListener('settings', (e) => { setText($('#library-path'), 'lib.location', e.detail.library_dir || ''); });
bus.addEventListener('song-selected', () => { renderList(); renderDetail(); });
onLanguageChange(() => { renderControls(); renderList(); renderDetail(); });

function renderControls() {
  const sortSel = $('#song-sort');
  if (sortSel) {
    sortSel.replaceChildren(
      el('option', { value: 'created' }, t('lib.sort_created')),
      el('option', { value: 'updated' }, t('lib.sort_updated')),
      el('option', { value: 'size' }, t('lib.sort_size')),
      el('option', { value: 'title' }, t('lib.sort_title')),
    );
    sortSel.value = sortBy;
  }
  const fSel = $('#song-stage-filter');
  if (fSel) {
    fSel.replaceChildren(
      el('option', { value: 'all' }, t('lib.filter_all')),
      el('option', { value: 'no_mv' }, t('lib.filter_no_mv')),
      el('option', { value: 'has_mv' }, t('lib.filter_has_mv')),
    );
    fSel.value = mvFilter;
  }
}
$('#song-sort')?.addEventListener('change', (e) => {
  sortBy = e.target.value;
  try { localStorage.setItem('sign2mv.lib.sort', sortBy); } catch { /* ignore */ }
  renderList();
});
$('#song-stage-filter')?.addEventListener('change', (e) => {
  mvFilter = e.target.value;
  try { localStorage.setItem('sign2mv.lib.mvFilter', mvFilter); } catch { /* ignore */ }
  renderList();
});
renderControls();

export function sourceBadge(s) {
  if (!s.source) return el('span', { class: 'badge failed' }, t('lib.no_source'));
  return el('span', { class: 'badge' }, t(s.source.vocals_only ? 'lib.source.vocals_only' : `lib.source.${s.source.type}`));
}

function stageDots(s) {
  const st = s.stages || {};
  const items = [
    ['stems', t('lib.stage.stems')],
    ['sing', t('lib.stage.sing')],
    ['cover', t('lib.stage.cover')],
    ['mv', t('lib.stage.mv')],
  ];
  return el('div', { class: 'stage-dots' }, ...items.map(([key, label]) => {
    const done = !!st[key];
    return el('span', {
      class: 'stage-dot' + (done ? ` done ${key}` : ''),
      title: t(done ? 'lib.stage.done' : 'lib.stage.todo', label),
    }, label);
  }));
}

function renderList() {
  const list = $('#song-list');
  const songs = state.songs.filter((s) => {
    if (filter && !s.title.toLowerCase().includes(filter)) return false;
    if (mvFilter === 'no_mv' && s.stages && s.stages.mv) return false;
    if (mvFilter === 'has_mv' && !(s.stages && s.stages.mv)) return false;
    return true;
  }).slice();
  if (sortBy === 'updated') songs.sort((a, b) => (b.updated_at || b.created_at || 0) - (a.updated_at || a.created_at || 0));
  else if (sortBy === 'size') songs.sort((a, b) => (sizes[b.song_id] || 0) - (sizes[a.song_id] || 0));
  else if (sortBy === 'title') songs.sort((a, b) => String(a.title || '').localeCompare(String(b.title || ''), language()));
  else songs.sort((a, b) => (b.created_at || 0) - (a.created_at || 0));
  if (!songs.length) { list.replaceChildren(el('div', { class: 'empty' }, t('lib.empty'))); return; }
  list.replaceChildren(...songs.map((s) => el('div', {
    class: 'item' + (state.selectedSongId === s.song_id ? ' selected' : ''), style: 'cursor:pointer',
    onclick: () => selectSong(s.song_id),
  }, el('div', { class: 'grow' }, el('b', {}, s.title), el('div', { class: 'muted small' },
    s.source ? `${fmtTime(s.source.duration)} · ` : '', sizes[s.song_id] ? `${fmtBytes(sizes[s.song_id])} · ` : '',
    fmtDate(s.created_at)), stageDots(s)), sourceBadge(s))));
}

$('#song-search').addEventListener('input', (e) => { filter = e.target.value.trim().toLowerCase(); renderList(); });

$('#new-song-btn').addEventListener('click', async () => {
  const input = $('#new-song-title');
  try {
    const song = await api.post('/api/songs', { title: input.value });
    input.value = '';
    await loadSongs();
    selectSong(song.song_id);
  } catch (err) { toast(errorText(err), true); }
});
$('#new-song-title').addEventListener('keydown', (e) => { if (e.key === 'Enter') $('#new-song-btn').click(); });

// ------------------------------------------------------------------ detail
const RECIPE_DEFAULT = { model: 'demucs', second_pass: false, lead: false };

function renderDetail() {
  const box = $('#song-detail');
  const song = songById(state.selectedSongId);
  if (!song) { box.replaceChildren(el('div', { class: 'empty' }, t('lib.pick_song'))); return; }
  // same song, source, title and language: keep the panel (open sections, typed links)
  if (box.dataset.song === song.song_id && box.dataset.sourceKey === JSON.stringify(song.source || null) && box.dataset.title === song.title
      && box.dataset.lang === language()) return;
  box.dataset.lang = language();
  box.dataset.song = song.song_id;
  box.dataset.sourceKey = JSON.stringify(song.source || null);
  box.dataset.title = song.title;

  const header = el('div', { class: 'row' },
    el('h2', { style: 'margin:0;flex:1' }, song.title),
    el('button', { class: 'btn small', title: t('lib.finished_hint'), onclick: () => openFinished(song.song_id) }, t('lib.finished_song')),
    el('button', { class: 'btn small', onclick: () => rename(song) }, t('common.rename')),
    el('button', { class: 'btn small danger', onclick: () => remove(song) }, t('common.delete')));

  const parts = [header];
  if (song.source) {
    const go = (page) => () => bus.dispatchEvent(new CustomEvent('open-workspace', { detail: { page, songId: song.song_id } }));
    parts.push(el('div', { class: 'row workspace-actions' },
      el('button', { class: 'btn primary', onclick: go('sing') }, t('lib.go_sing')),
      el('button', { class: 'btn', onclick: go('mv') }, t('lib.go_mv')),
      el('button', { class: 'btn', onclick: go('cover') }, t('lib.go_cover'))));
  }
  let pick = null;
  let src = null;
  if (song.source) src = sourceSection(song);
  if (song.source && song.source.audio) {
    pick = subtitlePick(song, src.player);
    if (!song.source.video && !src.again) {   // (a picture that only failed to download is fetched again first)
      // a song without a picture shows no words in sing & record: say where they can be added
      parts.push(el('div', { class: 'banner info row', style: 'align-items:center;gap:10px' },
        el('span', { class: 'grow' }, t('lv.tip_no_picture')),
        el('button', { class: 'btn small', onclick: pick.openLyrics }, t('lv.tip_open'))));
    }
  }
  parts.push(importSection(song));
  if (song.source) {
    if (src.again) parts.push(src.again);
    parts.push(src.section);
    if (pick) parts.push(pick.head, pick.shift, pick.lyrics);
    parts.push(stemsSection(song));
  }
  parts.push(storageSection(song));
  box.replaceChildren(...parts);
}

async function rename(song) {
  const title = await promptDialog(t('lib.rename_prompt'), song.title, t('common.rename'));
  if (title === null) return;
  try { await api.patch(`/api/songs/${song.song_id}`, { title }); await loadSongs(); }
  catch (err) { toast(errorText(err), true); }
}

async function remove(song) {
  if (!(await confirmDialog(t('lib.delete_confirm', song.title), t('common.delete')))) return;
  try {
    await api.del(`/api/songs/${song.song_id}`);
    toast(t('lib.deleted', song.title));
    selectSong(null);
    await loadSongs();
  } catch (err) { toast(errorText(err), true); }
}

// YouTube video id from the usual link shapes (watch, youtu.be, shorts, embed, music)
function youtubeId(text) {
  const m = String(text || '').match(/(?:youtube\.com\/(?:watch\?(?:.*&)?v=|shorts\/|embed\/|live\/)|youtu\.be\/)([A-Za-z0-9_-]{11})/);
  return m ? m[1] : '';
}

function importSection(song) {
  const jb = jobBox();
  const url = el('input', { type: 'url', placeholder: 'https://www.youtube.com/watch?v=...', style: 'flex:1;min-width:240px' });
  const file = el('input', { type: 'file', accept: 'audio/*,video/*,.mkv,.flac,.m4a,.wav,.mp3,.mp4,.mov,.webm' });
  async function afterJob(job) {
    const fin = await jb.follow(job);
    // the audio arrived but the picture did not: say so (it used to pass as a plain "done")
    const noPicture = fin.status === 'succeeded' && fin.result && fin.result.video_missing;
    if (fin.status === 'succeeded') toast(t(noPicture ? 'lib.import_no_video' : 'lib.import_done'), !!noPicture, noPicture ? 12000 : undefined);
    // backing and vocals of different lengths: say so with both lengths (the job box keeps it too)
    if (fin.status === 'failed' && fin.error_code === 'stems_length_mismatch')
      toast(`${errorText({ code: fin.error_code })} ${fin.error_message || ''}`, true, 15000);
    await loadSongs();
  }
  const ytBtn = el('button', { class: 'btn primary', onclick: async () => {
    try { await afterJob(await api.post(`/api/songs/${song.song_id}/import/youtube`, { url: url.value })); }
    catch (err) { toast(errorText(err), true); }
  } }, t('lib.import_youtube'));
  // old 📋 貼上
  const pasteBtn = el('button', { class: 'btn', title: t('lib.paste'), onclick: async () => {
    try { url.value = (await navigator.clipboard.readText()).trim(); preview(); }
    catch { toast(t('lib.paste_denied'), true); url.focus(); }
  } }, '📋');
  // preview card before importing (old YouTube preview: thumbnail, title, id, link, player)
  const card = el('div', { class: 'yt-card hidden' });
  let previewTimer = null;
  let previewFor = '';
  function preview() {
    clearTimeout(previewTimer);
    previewTimer = setTimeout(showPreview, 500);
  }
  async function showPreview() {
    const u = url.value.trim();
    if (u === previewFor) return;
    previewFor = u;
    if (!/^https?:\/\/\S+$/.test(u)) { card.classList.add('hidden'); card.replaceChildren(); return; }
    const id = youtubeId(u);
    const title = el('b', {}, t('lib.yt_reading'));
    const meta = el('div', { class: 'muted small' }, id ? `ID: ${id}` : '');
    const player = el('div', {});
    const thumb = id ? el('img', { class: 'yt-thumb', src: `https://i.ytimg.com/vi/${id}/hqdefault.jpg`, alt: '',
      onerror: (e) => { e.target.style.visibility = 'hidden'; } }) : el('div');
    const links = el('div', { class: 'row', style: 'gap:6px' },
      el('a', { class: 'btn small', href: u, target: '_blank', rel: 'noopener' }, t('lib.yt_open')),
      id ? el('button', { class: 'btn small', onclick: () => {
        if (player.firstChild) { player.replaceChildren(); return; }
        player.replaceChildren(el('iframe', { class: 'yt-frame', src: `https://www.youtube-nocookie.com/embed/${id}?autoplay=1`,
          allow: 'autoplay; encrypted-media; fullscreen', allowfullscreen: true, referrerpolicy: 'strict-origin-when-cross-origin' }));
      } }, t('lib.yt_play')) : null);
    card.replaceChildren(el('div', { class: 'row', style: 'align-items:flex-start;gap:12px' },
      thumb, el('div', { class: 'grow' }, title, meta, links)), player);
    card.classList.remove('hidden');
    try {
      const info = await api.get(`/api/youtube/info?url=${encodeURIComponent(u)}`);
      if (previewFor !== u) return;
      title.textContent = info.title || u;
      meta.textContent = [info.uploader, info.duration ? fmtTime(info.duration) : '', info.id ? `ID: ${info.id}` : ''].filter(Boolean).join(' · ');
      if (!id && info.thumbnail) thumb.replaceWith(el('img', { class: 'yt-thumb', src: info.thumbnail, alt: '', onerror: (e) => { e.target.style.visibility = 'hidden'; } }));
    } catch {
      if (previewFor !== u) return;
      title.textContent = t('lib.yt_no_info');
    }
  }
  url.addEventListener('input', preview);
  url.addEventListener('paste', () => setTimeout(preview, 0));
  // local file: pick or drop (old 拖檔進來即上傳), with a progress bar and the file name
  const bar = el('progress', { max: 100, value: 0, class: 'hidden', style: 'width:160px' });
  const progress = el('span', { class: 'muted small' });
  function upload(f) {
    if (!f) { toast(t('lib.pick_file'), true); return; }
    const fd = new FormData();
    fd.append('file', f, f.name);
    send(fd, 'file', f.name, f.size, bar, progress);
  }
  // the song as its tracks: one or more files each 伴奏 / 主唱 / 和聲; the server checks they are all the
  // same length, sums each role and mixes them; such a song is never separated
  async function uploadStems() {
    const roles = stemRows.map((r) => r.role.value);
    if (!roles.some((r) => r !== 'instrumental')) { toast(t('lib.stems_pick_both'), true); return; }
    // any warning is asked about once more before uploading; still not the same length after lining up:
    // the music sets the length (vocals padded or cut at the end)
    const warns = stemWarnings();
    const fit = stemSpread() > STEM_TOL;
    if (warns.length && !(await confirmDialog(`${warns.join('\n')}\n\n${t(fit ? 'lib.stems_fit_confirm' : 'lib.stems_warn_confirm')}`,
      t(fit ? 'lib.stems_fit_ok' : 'lib.import_stems')))) return;
    if (stopPlay) { stopPlay(); stopPlay = null; playBtn.textContent = t('lib.stems_listen'); }
    const fd = new FormData();
    for (const r of stemRows) fd.append('files', r.file, r.file.name);
    fd.append('roles', JSON.stringify(roles));
    fd.append('offsets', JSON.stringify(stemRows.map((r) => r.offset)));
    if (fit) fd.append('fit', '1');
    send(fd, 'stems', t('lib.stems_count', stemRows.length), stemRows.reduce((n, r) => n + r.file.size, 0), sBar, sProgress);
  }
  function send(fd, kind, label, bytes, bar, progress) {
    const f = { name: label, size: bytes };
    const xhr = new XMLHttpRequest();
    xhr.open('POST', `/api/songs/${song.song_id}/import/${kind}`);
    xhr.setRequestHeader('X-SIGN2MV', '1');
    bar.value = 0;
    bar.classList.remove('hidden');
    progress.className = 'muted small';
    progress.textContent = `${f.name} · ${fmtBytes(f.size)}`;
    xhr.upload.onprogress = (e) => {
      if (!e.lengthComputable) return;
      bar.value = Math.round(e.loaded * 100 / e.total);
      progress.textContent = `${f.name} · ${t('lib.uploading', bar.value)}`;
    };
    xhr.onload = async () => {
      bar.classList.add('hidden');
      let data = null;
      try { data = JSON.parse(xhr.responseText); } catch { /* ignore */ }
      if (xhr.status >= 400) {
        const msg = errorText({ code: (data && data.error) || `http_${xhr.status}` });
        progress.className = 'small cv-warn';
        progress.textContent = `${f.name}：${msg}`;   // the reason stays in the box
        toast(msg, true);
        return;
      }
      progress.textContent = f.name;
      await afterJob(data);
    };
    xhr.onerror = () => {
      bar.classList.add('hidden');
      progress.className = 'small cv-warn';
      progress.textContent = `${f.name}：${errorText({ code: 'server_unreachable' })}`;
      toast(errorText({ code: 'server_unreachable' }), true);
    };
    xhr.send(fd);
  }
  const fileBtn = el('button', { class: 'btn', onclick: () => upload(file.files && file.files[0]) }, t('lib.import_file'));
  const drop = el('div', { class: 'dropzone' },
    el('div', { class: 'row' }, file, fileBtn, bar, progress),
    el('div', { class: 'muted small' }, t('lib.drop_hint')));
  drop.addEventListener('dragover', (e) => { e.preventDefault(); drop.classList.add('over'); });
  drop.addEventListener('dragleave', () => drop.classList.remove('over'));
  drop.addEventListener('drop', (e) => {
    e.preventDefault();
    drop.classList.remove('over');
    const f = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
    if (f) upload(f);
  });
  // 伴奏 + 人聲 as several files (the single file above stays as it was). Each file has an offset (s, + later);
  // auto-align finds it against the music (stem-align.js) and "listen together" checks it by ear
  const STEM_TOL = 0.1;   // workers/import_media.STEMS_LENGTH_TOLERANCE
  const guessRole = (name) => (/和聲|和声|harmon|backing.?vo|\bbv\b|choir|chorus|bgv/i.test(name) ? 'backing'
    : /人聲|人声|主唱|vocal|vox|voice|lead|acapella|a cappella/i.test(name) ? 'lead' : 'instrumental');
  const stemRows = [];
  const stemList = el('div', { class: 'stem-list' });
  const stemWarn = el('div', { class: 'small cv-warn hidden' });
  const alignNote = el('div', { class: 'small muted' });
  const sBar = el('progress', { max: 100, value: 0, class: 'hidden', style: 'width:160px' });
  const sProgress = el('span', { class: 'muted small' });
  const stemsBtn = el('button', { class: 'btn', disabled: true, onclick: () => uploadStems() }, t('lib.import_stems'));
  const alignBtn = el('button', { class: 'btn', disabled: true, onclick: () => autoAlign(true) }, t('lib.stems_align'));
  const fromBox = el('input', { type: 'number', min: 0, step: 1, value: 30, style: 'width:70px' });
  let stopPlay = null;
  const playBtn = el('button', { class: 'btn', disabled: true, onclick: async () => {
    if (stopPlay) { stopPlay(); stopPlay = null; playBtn.textContent = t('lib.stems_listen'); return; }
    try {
      playBtn.textContent = t('lib.stems_stop');
      stopPlay = await align.playTogether(stemRows, Math.max(0, Number(fromBox.value) || 0));
    } catch { playBtn.textContent = t('lib.stems_listen'); toast(t('lib.stems_decode_failed'), true); }
  } }, t('lib.stems_listen'));
  const effLen = (r) => r.secs + r.offset;   // the file's end in song time
  function stemSpread() {
    const known = stemRows.filter((r) => r.secs > 0);
    return known.length > 1 ? Math.max(...known.map(effLen)) - Math.min(...known.map(effLen)) : 0;
  }
  function rawSpread() {
    const known = stemRows.filter((r) => r.secs > 0);
    return known.length > 1 ? Math.max(...known.map((r) => r.secs)) - Math.min(...known.map((r) => r.secs)) : 0;
  }
  // every warning stays on screen (files that do not belong together should not slip through): the files'
  // own lengths differ, a file could not be aligned, the lengths still differ after the offsets
  function stemWarnings() {
    const w = [];
    // vocals only is allowed (the music is silence; an AI cover is then vocals only), but said, in case the
    // music was forgotten
    if (stemRows.length && !stemRows.some((r) => r.role.value === 'instrumental')) w.push(t('lib.stems_no_music'));
    const raw = rawSpread();
    if (raw > STEM_TOL) w.push(t('lib.stems_len_warn', raw.toFixed(2)));
    const unsure = stemRows.filter((r) => r.unsure).map((r) => r.file.name);
    if (unsure.length) w.push(t('lib.stems_align_unsure', unsure.join('、')));
    const spread = stemSpread();
    if (spread > STEM_TOL) w.push(t('lib.stems_len_warn2', spread.toFixed(2)));
    return w;
  }
  function refreshStems() {
    stemList.replaceChildren(...stemRows.map((r) => r.node));
    stemsBtn.disabled = !stemRows.length;
    alignBtn.disabled = stemRows.length < 2;
    playBtn.disabled = !stemRows.length;
    const spread = stemSpread();
    const warns = stemWarnings();
    stemWarn.replaceChildren(...warns.map((w) => el('div', {}, '⚠ ' + w)));
    stemWarn.classList.toggle('hidden', !warns.length);
    for (const r of stemRows) {
      r.len.className = `small ${spread > STEM_TOL ? 'cv-warn' : 'muted'}`;
      if (r.secs) r.len.textContent = fmtTime(r.secs);
      if (document.activeElement !== r.offBox) r.offBox.value = r.offset.toFixed(2);
    }
  }
  // find every file's offset against the first music file; only a clear match is taken
  let aligning = false;
  async function autoAlign(byHand) {
    const ref = stemRows.find((r) => r.role.value === 'instrumental') || stemRows[0];   // vocals only: the first file
    const others = stemRows.filter((r) => r !== ref);
    if (!ref || !others.length || aligning) return;
    aligning = true;
    alignBtn.disabled = true;
    alignNote.textContent = t('lib.stems_aligning');
    try {
      const refEnv = align.onsetEnvelope(await align.decode(ref.file));
      const notes = [];
      if (!ref.byHand || byHand) { ref.offset = 0; ref.byHand = false; }
      for (const r of others) {
        if (r.byHand && !byHand) continue;   // the user's own offset stays; only the button lines it up again
        await new Promise((ok) => setTimeout(ok, 0));   // keep the page responsive between files
        const { offset, z } = align.bestOffset(refEnv, align.onsetEnvelope(await align.decode(r.file)));
        if (r.byHand && !byHand) continue;   // typed while this file was being compared
        r.byHand = false;
        const sure = z >= align.SURE_Z;
        r.unsure = !sure;
        if (sure) r.offset = Math.round(offset * 100) / 100;
        r.alignTag.textContent = sure ? t('lib.stems_aligned', (r.offset >= 0 ? '+' : '') + r.offset.toFixed(2)) : t('lib.stems_unsure');
        r.alignTag.className = `small ${sure ? 'muted' : 'cv-warn'}`;
        if (!sure) notes.push(r.file.name);
      }
      alignNote.textContent = notes.length ? '' : t('lib.stems_align_done');   // the unsure ones are in the warnings
    } catch {
      alignNote.textContent = t('lib.stems_decode_failed');
    } finally {
      aligning = false;
      refreshStems();
      if (byHand) alignBtn.focus();
    }
  }
  let alignTimer = null;
  function addStemFiles(list) {
    for (const f of list || []) {
      if (stemRows.length >= 16) { toast(t('err.stems_count'), true); break; }
      const role = el('select', {},
        ...['instrumental', 'lead', 'backing'].map((v) => el('option', { value: v }, t(`lib.stems_role.${v}`))));
      role.value = guessRole(f.name);
      role.addEventListener('change', () => autoAlign(false));   // the music may have changed
      const len = el('span', { class: 'muted small' }, '…');
      const offBox = el('input', { type: 'number', step: 0.01, value: '0.00', style: 'width:80px', title: t('lib.stems_offset_tip') });
      const alignTag = el('span', { class: 'small muted' });
      const row = { file: f, role, len, offBox, alignTag, secs: 0, offset: 0, byHand: false, node: null };
      offBox.addEventListener('input', () => { row.byHand = true; row.unsure = false; row.offset = Number(offBox.value) || 0; alignTag.textContent = t('lib.stems_by_hand'); alignTag.className = 'small muted'; refreshStems(); });
      row.node = el('div', { class: 'row', style: 'gap:8px;align-items:center' }, role, el('span', { class: 'grow' }, f.name), len,
        el('span', { class: 'small muted' }, t('lib.stems_offset')), offBox, alignTag,
        el('button', { class: 'btn small', title: t('common.delete'), onclick: () => {
          stemRows.splice(stemRows.indexOf(row), 1); refreshStems();
        } }, '✕'));
      align.decode(f).then((buf) => { row.secs = buf.duration; refreshStems(); }, () => { len.textContent = ''; });
      stemRows.push(row);
    }
    refreshStems();
    // line the files up on their own as soon as there is music and a vocal
    clearTimeout(alignTimer);
    alignTimer = setTimeout(() => autoAlign(false), 300);
  }
  const stemPick = el('input', { type: 'file', multiple: true, accept: 'audio/*,.flac,.m4a,.wav,.mp3' });
  stemPick.addEventListener('change', () => { addStemFiles([...stemPick.files]); stemPick.value = ''; });
  const stemsBox = el('div', { class: 'dropzone' },
    el('div', { class: 'row' }, el('b', {}, t('lib.stems_title')), stemPick),
    stemList, stemWarn,
    el('div', { class: 'row', style: 'gap:8px;align-items:center' }, alignBtn, playBtn,
      el('span', { class: 'small muted' }, t('lib.stems_from')), fromBox, el('span', { class: 'small muted' }, t('lib.stems_seconds'))),
    alignNote,
    el('div', { class: 'row' }, stemsBtn, sBar, sProgress),
    el('div', { class: 'muted small' }, t('lib.stems_hint')));
  stemsBox.addEventListener('dragover', (e) => { e.preventDefault(); e.stopPropagation(); stemsBox.classList.add('over'); });
  stemsBox.addEventListener('dragleave', () => stemsBox.classList.remove('over'));
  stemsBox.addEventListener('drop', (e) => {
    e.preventDefault(); e.stopPropagation();
    stemsBox.classList.remove('over');
    addStemFiles([...((e.dataTransfer && e.dataTransfer.files) || [])]);
  });
  const sec = el('div', { class: 'section' },
    el('h3', {}, song.source ? t('lib.reimport') : t('lib.import')),
    el('div', { class: 'row' }, url, pasteBtn, ytBtn),
    card,
    drop,
    stemsBox,
    el('p', { class: 'muted small' }, t('lib.import_hint')),
    jb.el);
  if (song.source) {
    const det = el('details', {}, el('summary', { class: 'muted' }, t('lib.reimport')), ...[...sec.childNodes].slice(1));
    return el('div', { class: 'section' }, det);
  }
  return sec;
}

function sourceSection(song) {
  const s = song.source;
  const info = [
    t(s.vocals_only ? 'lib.source.vocals_only' : `lib.source.${s.type}`), fmtTime(s.duration),
    s.video_size && s.video_size[0] ? `${s.video_size[0]}×${s.video_size[1]}` : t('lib.no_video'),
  ];
  if (s.lyric_video) info.push(t('lv.info_on'));
  if (Array.isArray(s.stems_files)) info.push(s.stems_files.map((f) => `${t(`lib.stems_role.${f.role}`)} ${f.name}`).join('、'));
  else if (s.original_name) info.push(s.original_name);
  const bust = (url) => `${url}?v=${encodeURIComponent(s.shifted_at || s.imported_at || '')}`;   // a shifted source keeps its file names
  const media = s.video
    ? el('video', { src: bust(mediaUrl(song.song_id, s.video)), controls: true, muted: true, style: 'max-height:240px' })
    : null;
  const player = el('audio', { src: bust(mediaUrl(song.song_id, s.audio)), controls: true, preload: 'none' });
  const link = s.url && /^https?:\/\//.test(s.url)
    ? el('a', { href: s.url, target: '_blank', rel: 'noopener', class: 'small', onclick: (e) => e.stopPropagation() }, s.url) : null;   // old 前往 YouTube 原站
  // a YouTube song without its picture (the picture's download failed while the audio succeeded):
  // fetch only the picture; the audio and everything made from it stay as they are
  let again = null;
  const picture = s.lyric_video ? (s.video_original || {}).video : s.video;
  if (s.type === 'youtube' && s.url && !picture) {
    const jb = jobBox();
    const btn = el('button', { class: 'btn small primary', onclick: async () => {
      btn.disabled = true;
      try {
        const fin = await jb.follow(await api.post(`/api/songs/${song.song_id}/import/video`, {}));
        if (fin.status === 'succeeded') toast(t('lib.video_again_done'));
        await loadSongs();
      } catch (err) { toast(errorText(err), true); }
      finally { btn.disabled = false; }
    } }, t('lib.video_again'));
    again = el('div', { class: 'banner warn' }, el('div', { class: 'row', style: 'align-items:center;gap:10px' },
      el('span', { class: 'grow' }, t('lib.video_missing')), btn), jb.el);
  }
  const section = fold('source', t('lib.source_title'), el('span', { class: 'muted small' }, info.join(' · '), link ? ' · ' : '', link), false,
    player,
    media,
    s.audio ? el('div', { class: 'row' }, mp3Button(song)) : null);
  // 音軌平移 has its own block below (subtitlePick), with its own copy of the picture.
  // again: shown above the section, so it is seen while the section is folded
  return { section, player, again };
}

// 「字幕（二選一）」: two blocks that are always there, the audio shift above (the picture already has
// lyrics; make them come earlier) and the lyric picture below (the picture has none). Each has a tick box,
// unticked and folded at first; ticking one opens it and greys the other, so both can never be ticked.
// A tick that was only tried (nothing applied) can be taken away again, which frees the other. Once one is
// applied (the audio is shifted / the lyric picture is the song's picture) the other stays grey. A song
// whose audio can no longer be shifted (stems, takes, ...) has the shift block grey and folded.
const picks = new Map();   // song_id -> 'shift' | 'lyrics': a tick that is not applied (kept while the page is open)
function subtitlePick(song, sourcePlayer) {
  const s = song.source;
  const sid = song.song_id;
  const lyricsOn = !!s.lyric_video;
  const picture = lyricsOn ? (s.video_original || {}).video : s.video;   // the imported picture, if any
  const bust = (url) => `${url}?v=${encodeURIComponent(s.shifted_at || s.imported_at || '')}`;
  const fmt = (v) => `${v > 0 ? '+' : ''}${v.toFixed(2)}`;
  let st = null;   // the server's word on the audio shift
  const stillShiftable = () => !!(picture && !lyricsOn && st && st.allowed);

  function block(kind, titleKey, subKey) {
    const box = el('input', { type: 'checkbox' });
    const state = el('div', { class: 'small pick-state' });
    const body = el('div', { class: 'pick-body hidden' });
    const root = el('div', { class: `pick pick-${kind}` },
      el('label', { class: 'pick-head' }, box, el('b', {}, t(titleKey)), el('span', { class: 'muted small' }, t(subKey))),
      state, body);
    return { kind, box, state, body, root, built: false };
  }
  const A = block('shift', 'pick.shift_title', 'pick.shift_sub');
  const B = block('lyrics', 'pick.lyrics_title', 'pick.lyrics_sub');

  function buildShift() {
    if (A.built) return;
    A.built = true;
    const video = el('video', { src: bust(mediaUrl(sid, picture)), controls: true, muted: true, preload: 'metadata', style: 'max-height:240px' });
    A.body.replaceChildren(video, shiftBox(song, video, sourcePlayer, bust(mediaUrl(sid, s.audio))));
  }
  function buildLyrics() {
    if (B.built) return;
    B.built = true;
    B.body.replaceChildren(...lyricVideoBody(song, {
      // timing the lines separates the vocals, and a separated song can no longer be shifted: say so first
      beforeAlign: async (what) => {
        await load();
        const dictate = what === 'dictate';
        return !stillShiftable() || confirmDialog(t(dictate ? 'pick.dictate_confirm' : 'pick.align_confirm'),
          t(dictate ? 'pick.dictate_go' : 'pick.align_go'));
      },
    }));
  }

  function show() {
    const offset = st ? Math.round((st.offset || 0) * 100) / 100 : 0;
    const shifted = offset !== 0;
    const picked = picks.get(sid) || null;
    // why the audio shift cannot be ticked (null: it can)
    let aOff = null;
    if (!picture) aOff = t('pick.shift_off_novideo');
    else if (lyricsOn) aOff = t('pick.shift_off_lyrics_on');
    else if (!st) aOff = t('common.loading');
    else if (!st.allowed) aOff = st.reason === 'song_busy' ? t('err.song_busy') : (shifted ? t('pick.shift_off_locked_applied', fmt(offset)) : t('pick.shift_off_locked'));
    else if (picked === 'lyrics') aOff = t('pick.off_other_lyrics');
    let bOff = null;
    if (!lyricsOn && shifted) bOff = t('pick.lyrics_off_shifted', fmt(offset));
    else if (!lyricsOn && picked === 'shift') bOff = t('pick.off_other_shift');
    const aApplied = !aOff && shifted;
    const set = (blk, off, applied, on, appliedText) => {
      blk.root.classList.toggle('off', !!off);
      blk.root.classList.toggle('applied', applied);
      blk.box.checked = !off && on;
      blk.box.disabled = !!off || applied;   // an applied one is undone inside it, not by the tick
      blk.state.textContent = off || (applied ? appliedText : '');
      blk.body.classList.toggle('hidden', !blk.box.checked);
    };
    set(A, aOff, aApplied, aApplied || picked === 'shift', t('pick.shift_applied', fmt(offset)));
    set(B, bOff, lyricsOn, lyricsOn || picked === 'lyrics', t(picture ? 'pick.lyrics_applied' : 'pick.lyrics_applied_audio'));
    if (A.box.checked) buildShift();
    if (B.box.checked) buildLyrics();
  }
  async function load() {
    if (!picture || lyricsOn) { st = { allowed: false, offset: (s.audio_offset_s || 0) }; show(); return; }
    try { st = await api.get(`/api/songs/${encodeURIComponent(sid)}/audio-shift`); } catch { /* keep the last answer */ }
    show();
  }
  A.box.addEventListener('change', () => {
    if (A.box.checked) picks.set(sid, 'shift');
    else {
      picks.delete(sid);
      if (shiftGuard && shiftGuard.songId === sid) shiftGuard.stopPreview();   // a preview does not go on in a folded block
      const v = A.body.querySelector('video');
      if (v) v.pause();
    }
    show();
  });
  B.box.addEventListener('change', () => {
    if (B.box.checked) picks.set(sid, 'lyrics'); else picks.delete(sid);
    show();
  });
  const onJob = () => { if (A.root.isConnected) load(); else bus.removeEventListener('job-finished', onJob); };
  bus.addEventListener('job-finished', onJob);
  window.addEventListener('focus', function again() {
    if (!A.root.isConnected) { window.removeEventListener('focus', again); return; }
    load();
  });
  show();
  load();
  const openLyrics = () => {
    if (!B.box.disabled && !B.box.checked) { B.box.checked = true; B.box.dispatchEvent(new Event('change')); }
    B.root.scrollIntoView({ behavior: 'smooth', block: 'start' });
  };
  return { head: el('div', { class: 'pick-title' }, el('b', {}, t('pick.title')), el('span', { class: 'muted small' }, t('pick.note'))),
    shift: A.root, lyrics: B.root, openLyrics };
}


// 「音軌平移」: the song audio against the picture, up to ±2 s from the originally imported audio, for a song
// nothing has been made from yet (the server decides). The box shows the total (the current shift when
// it opens); 試播 plays the muted video with the file's audio moved by (value − current) through Web Audio,
// started once at that offset (no correcting while playing: changing the speed was heard as pops) and
// started again only after a pause, a seek or a new value, with 5 ms fades. The preview's own 音量 slider is
// its volume; the video stays muted meanwhile (its volume control would otherwise add the video's own
// sound on top). 套用 is offered only for the value that was played, asks, then rebuilds the source.
const SHIFT_DEFAULT = 1;
// What 「準備分軌」 asks the open song's shift box (separating locks the shift, and starting it while the
// preview played froze the window's drawing on the GPU machine): stop the preview, tell whether a previewed
// value is still waiting for 套用, apply it.
let shiftGuard = null;
// Set when 「先套用再分軌」 was chosen and the shift is done: the panel is drawn again for the new source,
// and its 分軌 section takes this to start the separation with the settings that were chosen.
let pendingPrepare = null;
function shiftBox(song, video, player, audioUrl) {
  const input = el('input', { type: 'number', min: -2, max: 2, step: 0.01, value: '0.00', style: 'width:6em' });
  const playBtn = el('button', { type: 'button', class: 'btn small' }, t('lib.shift_play'));
  const applyBtn = el('button', { type: 'button', class: 'btn small primary shift-apply', disabled: true }, t('lib.shift_apply'));
  const volume = el('input', { type: 'range', min: 0, max: 100, step: 1, value: Math.round((video.volume ?? 1) * 100), style: 'width:8em' });
  const volumeText = el('span', { class: 'muted small' });
  const purpose = el('p', { class: 'shift-purpose' }, t('lib.shift_purpose'));
  const applyNote = el('p', { class: 'shift-purpose shift-apply-note' }, t('lib.shift_apply_note'));
  const note = el('p', { class: 'muted small' }, t('lib.shift_hint'));
  const status = el('p', { class: 'muted small' });
  let allowed = false, previewing = false, loading = false, played = null, current = 0;
  let ac = null, master = null, buffer = null, voice = null, watch = 0, statusText = '', playToken = 0;
  const FADE = 0.005;
  const value = () => {
    const v = Math.round(Number(input.value) * 100) / 100;
    return Number.isFinite(v) ? Math.max(-2, Math.min(2, v)) : 0;
  };
  const fmt = (v) => `${v > 0 ? '+' : ''}${v.toFixed(2)}`;
  const refresh = () => {
    playBtn.disabled = !allowed || loading;
    input.disabled = !allowed;
    applyBtn.disabled = !allowed || loading || played === null || played !== value() || value() === current;
    playBtn.textContent = previewing ? t('lib.shift_stop') : t('lib.shift_play');
    volumeText.textContent = `${volume.value}%`;
  };
  const setVolume = () => {
    if (master) master.gain.setTargetAtTime(Number(volume.value) / 100, ac.currentTime, 0.01);
    refresh();
  };
  volume.addEventListener('input', setVolume);
  function silence() {
    if (!voice) return;
    const { src, gain } = voice, now = ac.currentTime;
    voice = null;
    gain.gain.cancelScheduledValues(now);
    gain.gain.setValueAtTime(gain.gain.value, now);
    gain.gain.linearRampToValueAtTime(0, now + FADE);
    try { src.stop(now + FADE + 0.001); } catch { /* not started */ }
  }
  // video time t plays file audio at t − (value − current); the sound reaches the ears `latency` later
  function start() {
    silence();
    if (!previewing || video.paused || !buffer) return;
    const latency = (ac.outputLatency || 0) + (ac.baseLatency || 0);
    const at = video.currentTime + latency - (value() - current);
    if (at >= buffer.duration) return;
    const when = ac.currentTime + Math.max(0, -at);
    const src = ac.createBufferSource(), gain = ac.createGain();
    src.buffer = buffer;
    src.connect(gain).connect(master);
    gain.gain.setValueAtTime(0, when);
    gain.gain.linearRampToValueAtTime(1, when + FADE);
    src.start(when, Math.max(0, at));
    voice = { src, gain };
  }
  // the video's own volume control unmutes it: take its level for the preview and keep the video silent
  function keepMuted() {
    if (!previewing || video.muted) return;
    volume.value = Math.round(video.volume * 100);
    video.muted = true;
    setVolume();
    status.textContent = t('lib.shift_volume_hint');
  }
  const events = { playing: start, pause: silence, seeking: silence, waiting: silence, seeked: start, volumechange: keepMuted };
  function stop() {
    previewing = false;
    silence();
    clearInterval(watch);
    for (const [ev, fn] of Object.entries(events)) video.removeEventListener(ev, fn);
    video.pause();
    // close the audio device; the decoded audio is kept only while this song is shown (for the next preview)
    if (ac) { const old = ac; ac = null; master = null; old.close().catch(() => {}); }
    refresh();
  }
  playBtn.addEventListener('click', async () => {
    if (previewing) { stop(); return; }
    const token = ++playToken;
    player.pause();
    // the song may have been separated (or more) since this box was drawn: ask again before playing
    if (!(await loadState())) return;
    try {
      if (!ac) {
        ac = new AudioContext();
        master = ac.createGain();
        master.gain.value = Number(volume.value) / 100;
        master.connect(ac.destination);
      }
      await ac.resume();
      if (!buffer) {
        loading = true;
        refresh();
        status.textContent = t('lib.shift_loading');
        const res = await fetch(audioUrl);
        if (!res.ok) throw new Error(`http_${res.status}`);
        buffer = await ac.decodeAudioData(await res.arrayBuffer());
        status.textContent = statusText;
      }
    } catch (e) {
      status.textContent = errorText({ code: e.message || 'unknown_error' });
      return;
    } finally {
      loading = false;
      refresh();
    }
    if (token !== playToken) {        // 分軌 was pressed while the audio was being read: no preview now
      if (ac && !previewing) { const old = ac; ac = null; master = null; old.close().catch(() => {}); }
      return;
    }
    video.muted = true;               // the sound comes from the song audio only
    previewing = true;
    played = value();
    input.value = played.toFixed(2);
    for (const [ev, fn] of Object.entries(events)) video.addEventListener(ev, fn);
    // another song was opened, or the video is no longer on screen (another page of the app, its section folded)
    const shown = () => (video.checkVisibility ? video.checkVisibility() : video.getClientRects().length > 0);
    watch = setInterval(() => { if (!video.isConnected || !shown()) stop(); }, 500);
    refresh();
    if (video.paused) video.play().catch(() => {}); else start();
  });
  const changed = () => {
    if (previewing) { played = value(); start(); }
    refresh();
  };
  input.addEventListener('input', changed);
  input.addEventListener('change', () => { input.value = value().toFixed(2); changed(); });
  // (applied: called once the files are changed, before the page is drawn again)
  async function apply(v, ask = true, applied = null) {
    if (ask && !(await confirmDialog(t('lib.shift_confirm', fmt(v), fmt(current)), t('lib.shift_apply')))) return false;
    let ok = false;
    stop();
    const srcs = [...new Set([video, player, ...document.querySelectorAll('#song-detail video, #song-detail audio')])]
      .map((m) => [m, m.getAttribute('src')]);
    for (const [m] of srcs) {   // let go of the files so the folder can be replaced
      m.removeAttribute('src');
      m.load();
    }
    applyBtn.disabled = playBtn.disabled = input.disabled = true;
    status.textContent = t('lib.shift_working');
    try {
      await api.post(`/api/songs/${encodeURIComponent(song.song_id)}/audio-shift`, { target: v });
      buffer = null;
      ok = true;
      if (applied) applied();
      toast(t('lib.shift_done', fmt(v)));
    } catch (e) {
      toast(errorText(e), true);
      // nothing changed: give the players their files back and show why (the page is not drawn again)
      for (const [m, src] of srcs) if (src) m.setAttribute('src', src);
      loadState(true);
    }
    await loadSongs();
    return ok;
  }
  applyBtn.addEventListener('click', () => apply(value()));
  shiftGuard = {
    songId: song.song_id,
    alive: () => input.isConnected,
    stopPreview() { playToken++; if (previewing) stop(); },
    // a shift this box was used for (something was previewed) and that is not applied, after asking the server
    // once more; ready: 套用 would take it now (it is the value that was played). null: nothing is waiting
    async pending() {
      await loadState();
      const v = value();
      return allowed && played !== null && v !== current ? { value: v, text: fmt(v), ready: played === v } : null;
    },
    apply: (v, applied) => apply(v, false, applied),
  };
  // (first: also fills in the current value; later checks keep what was typed and previewed)
  async function loadState(first = false) {
    try {
      const st = await api.get(`/api/songs/${encodeURIComponent(song.song_id)}/audio-shift`);
      allowed = !!st.allowed;
      const now = Math.round((st.offset || 0) * 100) / 100;
      if (first || now !== current) {
        current = now;
        // a song not shifted yet starts at +1.00 (lyrics 1 s ahead, the usual wish); a shifted one shows its value
        input.value = (allowed && current === 0 ? SHIFT_DEFAULT : current).toFixed(2);
        played = null;
      }
      const parts = [t('lib.shift_total', fmt(current))];
      if (!allowed) parts.push(errorText({ code: st.reason }));
      statusText = status.textContent = parts.join(' ');
    } catch (e) {
      allowed = false;
      status.textContent = errorText(e);
    }
    refresh();
    return allowed;
  }
  loadState(true);
  // separating or preparing the song elsewhere locks it: look again when the window comes back to the front
  window.addEventListener('focus', function again() {
    if (!input.isConnected) { window.removeEventListener('focus', again); return; }
    if (!previewing) loadState();
  });
  return el('div', { class: 'shift-box' },
    el('div', { class: 'row' }, el('b', {}, t('lib.shift_title')), input, el('span', {}, t('lib.shift_unit')), playBtn, applyBtn),
    el('div', { class: 'row' }, el('span', {}, t('lib.shift_volume')), volume, volumeText),
    purpose, applyNote, note, status);
}

// 「下載 MP3」: the server makes it from the lossless source audio for this click (a few seconds)
function mp3Button(song) {
  const btn = el('button', { type: 'button', class: 'btn small' }, t('lib.download_mp3'));
  btn.addEventListener('click', async () => {
    btn.disabled = true;
    btn.textContent = t('lib.mp3_making');
    try {
      let res;
      try { res = await fetch(`/api/songs/${encodeURIComponent(song.song_id)}/source.mp3`, { cache: 'no-store' }); }
      catch { throw new Error(t('err.server_unreachable')); }
      if (!res.ok) {
        let code = `http_${res.status}`;
        try { code = (await res.json()).error || code; } catch { /* not JSON */ }
        throw new Error(errorText({ code }));
      }
      const url = URL.createObjectURL(await res.blob());
      const a = el('a', { href: url, download: `${song.title || song.song_id}.mp3` });
      document.body.append(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 60000);
    } catch (e) {
      toast(e.message, true);
    } finally {
      btn.disabled = false;
      btn.textContent = t('lib.download_mp3');
    }
  });
  return btn;
}

function stemsSection(song) {
  const model = el('select', {},
    ...['demucs', 'bs_roformer', 'mel_roformer'].map((m) => el('option', { value: m }, t(`sep.model.${m}`))));
  const second = el('input', { type: 'checkbox' });
  const lead = el('input', { type: 'checkbox' });
  const key = el('select', {}, ...Array.from({ length: 25 }, (_, i) => i - 12).map((k) =>
    el('option', { value: k, selected: k === 0 }, k === 0 ? t('key.original') : (k > 0 ? `+${k}` : `${k}`))));
  const tracksBox = el('div', { class: 'tracks' });
  const jb = jobBox();

  function recipe() { return { ...RECIPE_DEFAULT, model: model.value, second_pass: second.checked, lead: lead.checked }; }

  function showTracks(tracks, title) {
    const order = ['mix', 'vocals', 'instrumental', 'residual_vocals', 'lead', 'backing', 'male', 'female'];
    tracksBox.replaceChildren(el('div', { class: 'muted small' }, title),
      ...order.filter((n) => tracks[n]).map((n) => el('div', { class: 'track' },
        el('span', {}, t(`track.${n}`)),
        el('audio', { src: mediaUrl(song.song_id, tracks[n]), controls: true, preload: 'none' }))));
  }

  async function prepare() {
    const guard = shiftGuard && shiftGuard.songId === song.song_id && shiftGuard.alive() ? shiftGuard : null;
    if (guard) {
      guard.stopPreview();
      const wait = await guard.pending();
      if (wait) {
        const choice = await choiceDialog(t(wait.ready ? 'sep.shift_pending' : 'sep.shift_unplayed', wait.text), [
          { id: 'skip', label: t('sep.shift_skip') },
          ...(wait.ready ? [{ id: 'apply', label: t('sep.shift_apply_first', wait.text), primary: true }] : [])]);
        if (!choice) return;
        if (choice === 'apply') {
          const settings = { songId: song.song_id, model: model.value, second: second.checked, lead: lead.checked, key: key.value };
          const ok = await guard.apply(wait.value, () => { pendingPrepare = settings; });
          const left = pendingPrepare === settings;   // the panel was not drawn again: go on here
          if (left) pendingPrepare = null;
          if (!ok || !left) return;                   // refused (the reason is shown), or the new panel has started it
        }
      }
    }
    try {
      const res = await api.post(`/api/songs/${song.song_id}/stems`, { recipe: recipe() });
      if (!res.ready) {
        const fin = await jb.follow(res.job);
        if (fin.status !== 'succeeded') return;
      }
      const k = Number(key.value);
      if (k === 0) { showTracks(res.tracks, t('key.original')); return; }
      const names = ['instrumental', 'vocals'].concat(lead.checked ? ['lead', 'backing'] : []);
      const kr = await api.post(`/api/songs/${song.song_id}/key`, { recipe: recipe(), semitones: k, tracks: names });
      if (!kr.ready) {
        const fin = await jb.follow(kr.job);
        if (fin.status !== 'succeeded') return;
      }
      showTracks(kr.tracks, `${t('key.label')} ${k > 0 ? '+' : ''}${k}`);
    } catch (err) { toast(errorText(err), true); }
    reloadJobs();
    stored.load();
  }

  const stored = storedCopies(song);

  const section = fold('stems', t('sep.title'), null, true,
    el('p', { class: 'muted small' }, t('sep.hint')),
    el('div', { class: 'row' },
      el('label', {}, t('sep.model'), ' ', model),
      el('label', { class: 'check' }, second, t('sep.second_pass')),
      el('label', { class: 'check' }, lead, t('sep.lead')),
      el('label', {}, t('key.label'), ' ', key),
      el('button', { class: 'btn primary', onclick: prepare }, t('sep.prepare'))),
    jb.el, tracksBox, stored.el);
  // 「先套用再分軌」: the shift is applied and this is the new panel; separate with what was chosen
  if (pendingPrepare && pendingPrepare.songId === song.song_id) {
    const p = pendingPrepare;
    pendingPrepare = null;
    model.value = p.model; second.checked = p.second; lead.checked = p.lead; key.value = p.key;
    setTimeout(() => { section.open = true; prepare(); }, 0);
  }
  return section;
}

// ------------------------------------------------------------------ storage overview
const STORAGE_ROWS = [
  ['source', null], ['stems', null], ['cover', 'cover_versions'], ['cover_cache', null],
  ['sing', 'sing_takes'], ['mv', 'mv_projects'], ['other', null],
];

function storageSection(song) {
  const info = el('span', { class: 'muted small' });
  const body = el('div', {}, el('div', { class: 'muted small' }, t('common.loading')));
  async function load() {
    try {
      const res = await api.get(`/api/songs/${song.song_id}/storage`);
      const cats = res.categories || {};
      const max = Math.max(1, ...Object.values(cats));
      const rows = STORAGE_ROWS.filter(([c]) => cats[c] > 0 || c === 'source').map(([c, countKey]) => {
        let count = countKey ? t(`storage.count.${countKey}`, (res.counts || {})[countKey] || 0) : '';
        if (c === 'mv' && (res.counts || {}).quick_mvs) count += ' ' + t('storage.count.quick_mvs', res.counts.quick_mvs);
        return el('div', { class: 'storage-row' },
          el('div', { class: 'storage-name' }, el('b', {}, t(`storage.cat.${c}`)), count ? el('span', { class: 'muted small' }, ' ' + count) : null),
          el('div', { class: 'storage-bar' }, el('span', { style: `width:${Math.max(1, Math.round(cats[c] * 100 / max))}%` })),
          el('div', { class: 'storage-size' }, fmtBytes(cats[c] || 0)),
          el('div', { class: 'muted small storage-hint' }, t(`storage.hint.${c}`)));
      });
      info.textContent = fmtBytes(res.total || 0);
      body.replaceChildren(
        el('div', { class: 'muted small' }, t('storage.song_total', fmtBytes(res.total || 0), fmtBytes((res.disk || {}).free || 0))),
        ...rows);
    } catch (err) { body.replaceChildren(el('div', { class: 'muted small' }, errorText(err))); }
  }
  const sec = fold('storage', t('storage.title'), info, false,
    el('div', { class: 'row', style: 'justify-content:flex-end' },
      el('button', { class: 'btn small', onclick: () => { load(); loadSizes(); } }, t('common.refresh'))),
    body);
  const onJob = () => {
    if (sec.isConnected) { load(); return; }
    bus.removeEventListener('job-finished', onJob);
    bus.removeEventListener('storage-changed', onJob);
  };
  bus.addEventListener('job-finished', onJob);
  bus.addEventListener('storage-changed', onJob);
  load();
  return sec;
}

// ------------------------------------------------------------------ stored copies
const MODEL_NAME = { demucs: 'Demucs', bs_roformer: 'BS-RoFormer', mel_roformer: 'Mel-RoFormer',
  karaoke: 'Karaoke', karaoke_becruily: 'Karaoke becruily', aufr33: 'aufr33', sucial: 'Sucial' };

function trackName(n) {
  const key = `track.${n}`;
  const s = t(key);
  return s === key ? n : s;
}

function copyLabel(it, byDir) {
  const model = MODEL_NAME[it.model] || it.model || '';
  if (it.type === 'incomplete') return t('stored.incomplete');
  if (it.type === 'key') {
    const k = Number(it.semitones) || 0;
    return t('stored.key', `${k > 0 ? '+' : ''}${k}`, (it.tracks || []).map(trackName).join('、')) + (it.formant ? t(it.engine === 'r3' ? 'stored.key_formant' : 'stored.key_formant_old') : '');
  }
  if (it.kind === 'lead') {
    const parent = byDir[(it.parents || [])[0]];
    return parent && parent.kind === 'lead' ? t('stored.lead2') : t('stored.lead');
  }
  const clip = /^sing\/clips\/clip_(\d+)s\.wav$/.exec(it.input || '');
  return t(`stored.${it.kind}`, model) + (clip ? t('stored.clip', clip[1]) : '');
}

function dependentsOf(items, target) {
  const gone = [target];
  let changed = true;
  while (changed) {
    changed = false;
    for (const it of items) {
      if (!gone.includes(it.dir) && (it.parents || []).some((p) => gone.includes(p))) { gone.push(it.dir); changed = true; }
    }
  }
  return gone;
}

function storedCopies(song) {
  const info = el('span', { class: 'muted small' });
  const box = el('div', {});
  const wrap = fold('stored', t('stored.title'), info, false, box);
  wrap.classList.add('stored');
  let items = [];
  let loaded = false;

  async function load() {
    loaded = true;
    try {
      const res = await api.get(`/api/songs/${song.song_id}/stems`);
      items = res.items || [];
      render(res);
    } catch (err) { box.replaceChildren(el('div', { class: 'muted small' }, errorText(err))); }
  }

  function render(res) {
    info.textContent = items.length ? t('stored.summary', items.length, fmtBytes(res.total_bytes || 0)) : t('stored.empty');
    if (!items.length) { box.replaceChildren(el('div', { class: 'muted small' }, t('stored.empty'))); return; }
    const byDir = Object.fromEntries(items.map((i) => [i.dir, i]));
    const kids = {};
    const roots = [];
    for (const it of items) {
      const p = (it.parents || []).find((d) => byDir[d]);
      if (p) (kids[p] = kids[p] || []).push(it); else roots.push(it);
    }
    const order = (a, b) => (a.created_at || 0) - (b.created_at || 0);
    const rows = [];
    const count = (it) => (kids[it.dir] || []).reduce((n, c) => n + 1 + count(c), 0);
    const walk = (it, depth) => {
      const n = count(it);
      rows.push(row(it, depth, byDir, n));
      if (n && expanded.has(it.dir)) (kids[it.dir] || []).sort(order).forEach((c) => walk(c, depth + 1));
    };
    roots.sort((a, b) => (a.type === 'layer' ? 0 : 1) - (b.type === 'layer' ? 0 : 1) || order(a, b)).forEach((r) => walk(r, 0));
    box.replaceChildren(
      el('div', { class: 'muted small' }, t('stored.total', fmtBytes(res.total_bytes || 0)), res.busy ? ' · ' + t('stored.busy') : ''),
      ...rows);
    last = res;
  }
  let last = null;

  function row(it, depth, byDir, nKids) {
    const names = (it.used_by || []).map((u) => t(`stored.used.${u.type}`, u.label));
    const used = names.slice(0, 3).map((n) => el('span', { class: 'badge' }, n));
    if (names.length > 3) used.push(el('span', { class: 'badge', title: names.join('\n') }, t('stored.more', names.length - 3)));
    const files = (it.type === 'layer' ? (it.files || []).map((f) => trackName(f.replace(/\.wav$/, ''))).join('、') : '');
    const open = expanded.has(it.dir);
    const toggle = nKids ? el('button', { class: 'btn small', onclick: () => {
      if (open) expanded.delete(it.dir); else expanded.add(it.dir);
      if (last) render(last);
    } }, (open ? '▾ ' : '▸ ') + t('stored.children', nKids)) : null;
    return el('div', { class: 'item stored-row', style: `margin-left:${depth * 22}px` },
      el('div', { class: 'grow', style: 'white-space:normal' },
        el('b', {}, copyLabel(it, byDir)),
        el('div', { class: 'muted small' }, [files, fmtBytes(it.bytes), fmtDate(it.created_at)].filter(Boolean).join(' · ')),
        used.length ? el('div', { class: 'row', style: 'gap:4px;margin-top:4px' }, ...used) : null),
      toggle,
      el('button', { class: 'btn small danger', onclick: () => remove(it, byDir) }, t('common.delete')));
  }

  async function remove(it, byDir) {
    const gone = dependentsOf(items, it.dir);
    const bytes = gone.reduce((n, d) => n + ((byDir[d] && byDir[d].bytes) || 0), 0);
    const users = [];
    for (const d of gone) for (const u of (byDir[d] && byDir[d].used_by) || []) {
      const s = t(`stored.used.${u.type}`, u.label);
      if (!users.includes(s)) users.push(s);
    }
    let msg = t('stored.confirm', copyLabel(it, byDir), fmtBytes(bytes));
    if (gone.length > 1) msg += '\n' + t('stored.confirm_children', gone.length - 1);
    if (users.length) msg += '\n\n' + t('stored.confirm_used') + '\n' + users.map((u) => '• ' + u).join('\n');
    if (!(await confirmDialog(msg, t('common.delete')))) return;
    try {
      const res = await api.del(`/api/songs/${song.song_id}/${it.dir}`);
      toast(t('stored.deleted', fmtBytes(res.bytes || 0)));
    } catch (err) { toast(errorText(err), true); }
    load();
    loadSongs();
    bus.dispatchEvent(new CustomEvent('storage-changed'));
  }

  const onJob = (e) => {
    if (!box.isConnected && loaded) { bus.removeEventListener('job-finished', onJob); return; }
    if (box.isConnected) load();
  };
  bus.addEventListener('job-finished', onJob);
  load();
  return { el: wrap, load };
}

export { loadSongs };
