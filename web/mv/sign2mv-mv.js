// SIGN2MV glue for the MV workspace page (the MV Studio page of AI_COVER_MV).
// Loaded before the page script: patches fetch, provides branding helpers and
// handles "make an MV of this song / this take" requests from the SIGN2MV shell.
(function () {
  'use strict';
  // Every request that changes something carries the SIGN2MV control header.
  const nativeFetch = window.fetch.bind(window);
  window.fetch = function (input, init) {
    init = init || {};
    const method = String(init.method || (input && input.method) || 'GET').toUpperCase();
    const url = typeof input === 'string' ? input : (input && input.url) || '';
    const sameOrigin = url.startsWith('/') || url.startsWith(location.origin);
    if (method !== 'GET' && method !== 'HEAD' && sameOrigin) {
      const headers = new Headers(init.headers || (input && input.headers) || {});
      headers.set('X-SIGN2MV', '1');
      init = Object.assign({}, init, { headers });
    }
    return nativeFetch(input, init);
  };
})();

var MV_BRAND = {};
var MV_SONGS = [];
var sign2mvPending = null;   // {songId, audio} waiting for a new project

const SIGN2MV_LABELS = {
  zh: { lyricist: '作詞：', composer: '作曲：', arranger: '編曲：', original: '原唱：', cover: '翻唱者：' },
  en: { lyricist: 'Lyrics: ', composer: 'Music: ', arranger: 'Arrangement: ', original: 'Original: ', cover: 'Cover: ' },
};

function sign2mvLabel(p, key) {
  const lang = (p && p.credit_lang) || MV_BRAND.lang || 'zh';
  return (SIGN2MV_LABELS[lang] || SIGN2MV_LABELS.zh)[key] || '';
}

// Same rule as the server (core.sanitize_no_ai): the MV never shows "AI".
function sign2mvNoAI(v) {
  const singer = MV_BRAND.singer || '';
  const coverWord = singer ? `${singer} 翻唱` : '翻唱';
  // [2026-11-18] 圖卡的畫風「AI 繪圖」／"AI drawing" 可以留著（使用者要它跟色調一起出現在第一頁名牌卡）；規則管的是「AI 翻唱」
  const keep = ['AI 繪圖', 'AI drawing'];
  let t = String(v || '');
  keep.forEach((k, n) => { t = t.split(k).join(`\u0000${n}\u0000`); });
  t = t.replace(/AI\s*翻唱/gi, coverWord).replace(/AI\s*Cover/gi, coverWord)
    .replace(/(?<![a-zA-Z])AI(?![a-zA-Z])/gi, singer);
  if (!singer) t = t.replace(/\s{2,}/g, ' ');
  keep.forEach((k, n) => { t = t.split(`\u0000${n}\u0000`).join(k); });
  return t;
}

function sign2mvFillAudioSelect() {
  const sel = document.getElementById('selAudioQuick');
  if (!sel || typeof availableAudios === 'undefined') return;
  const songId = currentProject ? currentProject.song_id : null;
  sel.innerHTML = '<option value="">-- 選擇這首歌的音檔 --</option>';
  availableAudios.filter(a => !songId || a.song_id === songId).forEach(a => {
    const opt = document.createElement('option');
    opt.value = a.path;
    opt.textContent = `${a.name} (${a.size_mb} MB)`;
    sel.appendChild(opt);
  });
  const bound = currentProject && currentProject.audio_file;
  if (bound) {
    sel.value = bound;
    // [2026-12-21] a bound file the list does not know still shows (an empty menu looked like nothing was placed)
    if (sel.value !== bound) {
      const opt = new Option(`目前使用：${bound.split(/[\\/]/).pop()}`, bound);
      sel.appendChild(opt);
      sel.value = bound;
    }
  }
  // the closed menu is narrow: the whole name on hover
  sel.title = sel.selectedIndex > 0 ? sel.options[sel.selectedIndex].textContent : '';
  if (!sel.dataset.sign2mvTitle) {
    sel.dataset.sign2mvTitle = '1';
    sel.addEventListener('change', () => { sel.title = sel.selectedIndex > 0 ? sel.options[sel.selectedIndex].textContent : ''; });
  }
}

// [2026-11-22] the server can bind another file than the one picked (a saved take of the sing page becomes the
// song's copy of it, a file from elsewhere a copy in the project): read the list again so the menu shows it
async function sign2mvRefreshAudios() {
  const res = await fetch('/api/mv/projects');
  if (!res.ok) return;
  const data = await res.json();
  availableAudios = data.available_audios || [];
  sign2mvFillAudioSelect();
}

function sign2mvFillModalSongs(preselect) {
  const sel = document.getElementById('modSong');
  if (!sel) return;
  sel.innerHTML = '';
  sel.appendChild(new Option(MV_SONGS.length ? '-- 選擇歌曲 --' : '（歌曲庫還沒有歌曲，請先到「歌曲庫」匯入）', ''));
  MV_SONGS.forEach(s => sel.appendChild(new Option(s.title, s.song_id)));
  const want = preselect || (sign2mvPending && sign2mvPending.songId) || (currentProject && currentProject.song_id) || '';
  if (want) sel.value = want;
  sign2mvModalSongChanged();
}

function sign2mvModalSongChanged() {
  const sel = document.getElementById('modSong');
  const title = document.getElementById('modTitle');
  const song = MV_SONGS.find(s => s.song_id === sel.value);
  if (song && title && (!title.value || title.dataset.auto === 'true')) {
    title.value = song.title;
    title.dataset.auto = 'true';
    if (typeof onModalTitleInput === 'function') onModalTitleInput(song.title);
  }
}

function sign2mvTakePendingAudio(songId) {
  if (sign2mvPending && sign2mvPending.songId === songId) {
    const audio = sign2mvPending.audio || '';
    sign2mvPending = null;
    return audio;
  }
  return '';
}

async function sign2mvOpenForSong(songId, renderId, explicit) {
  await initStudio();
  const audio = renderId ? availableAudios.find(a => a.render_id === renderId) : null;
  const projects = allProjects.filter(p => p.song_id === songId).sort((a, b) => (b.mtime || 0) - (a.mtime || 0));
  if (projects.length) {
    await loadProject(projects[0].slug);
    if (audio && currentProject && currentProject.audio_file !== audio.path) {
      document.getElementById('inpAudioFile').value = audio.path;
      await bindAndProbeAudioPath(audio.path);
    }
    return;
  }
  sign2mvPending = { songId, audio: audio ? audio.path : '' };
  // only a 完整 MV button asks for a new project; just opening the page does not pop up a dialog
  if (explicit) openNewProjectModal();
}

// [SIGN2MV] while a render runs the page is locked (Nilson's rule). Opening another song's project from another
// page, or the refresh that reloads the project, would rebuild parts of the page unlocked and the finished MV
// would then be shown on the wrong project. During a render: 「製作 MV」 does not switch (a note says so) and a
// refresh waits until the render has ended (setRenderingUiLocked(false) calls sign2mvAfterRender).
let sign2mvRefreshAfterRender = false;
function sign2mvRendering() {
  return typeof isRenderingInProgress !== 'undefined' && isRenderingInProgress;
}
// the refresh reloads the project, which ends on a single frame: keep showing the MV that just finished
function sign2mvAfterRender() {
  if (!sign2mvRefreshAfterRender) return;
  sign2mvRefreshAfterRender = false;
  const vid = document.getElementById('mvVideoPlayer');
  const watching = !!(vid && vid.style.display !== 'none' && vid.getAttribute('src'));
  initStudio().then(() => {
    if (watching && currentProject && currentProject.output_mv) switchPreviewMode('video');
  });
}
// resumeRunningRender reloads once itself: it takes the held refresh instead of letting the unlock run it
function sign2mvTakeHeldRefresh() {
  const held = sign2mvRefreshAfterRender;
  sign2mvRefreshAfterRender = false;
  return held;
}

window.addEventListener('message', (event) => {
  if (event.origin !== location.origin || event.source !== window.parent) return;
  const m = event.data || {};
  if (m.type === 'sign2mv:mv-open' && typeof m.songId === 'string') {
    if (sign2mvRendering()) {
      if (m.explicit !== false) showToast('⏳ MV 正在渲染，完成前不會切換專案。渲染完成後請再按一次「製作 MV」。', true);
      return;
    }
    sign2mvOpenForSong(m.songId, m.renderId || '', m.explicit !== false).catch(e => showToast(`❌ ${e.message}`, true));
  } else if (m.type === 'sign2mv:refresh') {
    if (sign2mvRendering()) { sign2mvRefreshAfterRender = true; return; }
    initStudio();
  }
});

window.sign2mvReady = function () {
  // no project yet: the project bar says how to start (no dialog popping up on its own)
  if (window.parent !== window) window.parent.postMessage({ type: 'sign2mv:mv-ready' }, location.origin);
};
