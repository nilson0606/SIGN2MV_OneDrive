// Sing & record workspace: the sign_record page runs in an iframe (/sing/)
// and talks to the /sr compatibility API. This module only hosts it.
import { $, el } from './ui.js';
import { t, language, onLanguageChange } from './i18n.js';
import { bus, registerPage, state, goto } from './app-state.js';

const page = $('#page-sing');
const frame = el('iframe', { id: 'sing-frame', class: 'workspace-frame', title: 'sing', allow: 'microphone; autoplay; speaker-selection; fullscreen', allowfullscreen: true });
page.replaceChildren(frame);
let loaded = false;
let ready = false;
let pendingSong = null;
let busy = false;

function langParam() { return language() === 'en' ? 'en' : 'zh-Hant'; }
function load() {
  if (loaded) return;
  loaded = true;
  // ?tracePlayback=1 on the SIGN2MV page is passed on (sign_record's playback trace)
  const trace = new URLSearchParams(location.search).get('tracePlayback') === '1' ? '&tracePlayback=1' : '';
  frame.src = `/sing/index.html?lang=${langParam()}${trace}`;
}
function send(message) { frame.contentWindow?.postMessage(message, location.origin); }
function openSong(songId) {
  load();
  if (ready) send({ type: 'sign2mv:select-song', songId });
  else pendingSong = songId;
}

function currentShellTheme() { return document.documentElement.dataset.theme || 'studio'; }
window.addEventListener('message', (event) => {
  if (event.origin !== location.origin || event.source !== frame.contentWindow) return;
  const m = event.data || {};
  if (m.type === 'sign2mv:sing-ready') {
    ready = true;
    send({ type: 'sign2mv:theme', theme: currentShellTheme() });
    if (pendingSong) { send({ type: 'sign2mv:select-song', songId: pendingSong }); pendingSong = null; }
  } else if (m.type === 'sign2mv:sing-state') {
    busy = !!m.busy;
  } else if (m.type === 'sign2mv:open-mv' && typeof m.songId === 'string') {
    bus.dispatchEvent(new CustomEvent('mv-open', { detail: { songId: m.songId, renderId: m.renderId, mode: m.mode } }));
    goto('mv');
  }
});
frame.addEventListener('load', () => { ready = false; });
bus.addEventListener('theme-change', (e) => { if (ready) send({ type: 'sign2mv:theme', theme: e.detail }); });

bus.addEventListener('open-workspace', (e) => {
  if (e.detail.page !== 'sing') return;
  goto('sing');
  openSong(e.detail.songId);
});
bus.addEventListener('songs', () => { if (ready) send({ type: 'sign2mv:refresh-songs' }); });
onLanguageChange(() => { if (loaded) send({ type: 'sign2mv:lang', lang: langParam() }); });

// a cover version made on the AI cover page shows up in the sing page's 「評分對象」 menu
bus.addEventListener('renders-changed', () => { if (ready) send({ type: 'sign2mv:takes-changed' }); });

registerPage('sing', {
  onShow() {
    if (ready) send({ type: 'sign2mv:takes-changed' });
    if (!loaded) {
      load();
      if (state.selectedSongId) pendingSong = state.selectedSongId;
    }
  },
  busy: () => busy,
  busyText: () => t('sing.busy'),
});
