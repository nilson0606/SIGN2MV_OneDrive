// SIGN2MV web app shell: navigation, language, status, library, jobs, settings.
import { api } from './api.js';
import { t, setLanguage, language, errorText, onLanguageChange } from './i18n.js';
import { $, $$, el, toast, confirmDialog, fmtBytes, fmtDate } from './ui.js';
import { bus, pages, registerPage, state, selectSong } from './app-state.js';
import { logView } from './joblog.js';
import { stageText, queuedText, elapsedText } from './jobview.js';
import { srvText, onServerTextReady } from './srvtext.js';

let bannerDismissed = '';   // version banner closed for this mismatch

const WEB_API_LEVEL = 1;
let status = null;
let currentPageName = 'home';
let mvProg = null;
let mvProgDoneTimer = null;

// ---------------- navigation ----------------
function showPage(name) {
  if (!$(`#page-${name}`)) name = 'home';
  currentPageName = name;
  $$('section.page').forEach((s) => s.classList.toggle('active', s.id === `page-${name}`));
  $$('#tabs button').forEach((b) => b.classList.toggle('active', b.dataset.page === name));
  // per tab: a new start (start.bat opens a new tab) begins on the home page; reloading a tab keeps its page
  try { sessionStorage.setItem('sign2mv.page', name); } catch { /* storage may be unavailable */ }
  const page = pages.get(name);
  if (page && page.onShow) page.onShow();
}
$$('#tabs button').forEach((b) => b.addEventListener('click', () => showPage(b.dataset.page)));
$$('[data-goto]').forEach((b) => b.addEventListener('click', () => showPage(b.dataset.goto)));
bus.addEventListener('goto', (e) => showPage(e.detail));

// ---------------- language ----------------
function updateManualLink() {
  $('#manual-link').href = `/manual/manual.${language()}.html`;
  $('#lang-select').value = language();
}
// look: console -> classic -> day (old AI cover 「外觀」 button; colours only, nothing else changes)
const THEMES = ['studio', 'classic', 'day'];
function currentTheme() { const th = document.documentElement.dataset.theme; return THEMES.includes(th) ? th : 'studio'; }
function updateThemeButton() {
  const b = $('#theme-btn');
  b.textContent = t('theme.button', t(`theme.${currentTheme()}`));
  b.title = t('theme.hint');
}
$('#theme-btn').addEventListener('click', () => {
  const next = THEMES[(THEMES.indexOf(currentTheme()) + 1) % THEMES.length];
  document.documentElement.dataset.theme = next;
  try { localStorage.setItem('sign2mv.theme', next); } catch { /* ignore */ }
  bus.dispatchEvent(new CustomEvent('theme-change', { detail: next }));
  updateThemeButton();
});
updateThemeButton();
// home cards: a small screenshot of each page, in the interface language
function updateHomeImages() {
  const lang = language() === 'en' ? 'en' : 'zh-TW';
  $$('[data-home-img]').forEach((img) => { img.src = `/img/home/${lang}/${img.dataset.homeImg}.jpg`; });
  $$('[data-home-hero]').forEach((img) => { img.src = `/img/home/${lang}/hero.jpg`; });
}
updateHomeImages();
onLanguageChange(() => { updateManualLink(); renderStatus(); renderHomeRecent(); renderJobs(); renderMvProgressPill(); updateThemeButton(); updateHomeImages(); });
onServerTextReady(() => renderJobs());
$('#lang-select').addEventListener('change', async (e) => {
  setLanguage(e.target.value);
  try { await api.put('/api/settings', { language: e.target.value }); } catch (err) { toast(errorText(err), true); }
});

// ---------------- home recent work ----------------
function renderHomeRecent() {
  const panel = $('#home-recent-panel');
  const list = $('#home-recent-list');
  if (!panel || !list) return;
  const songs = Array.isArray(state.songs) ? state.songs : [];
  if (!songs.length) {
    panel.classList.add('hidden');
    list.replaceChildren();
    return;
  }
  panel.classList.remove('hidden');
  const recent = [...songs]
    .sort((a, b) => (b.updated_at || b.created_at || 0) - (a.updated_at || a.created_at || 0))
    .slice(0, 5);
  const stageMeta = [
    ['stems', 'lib.stage.stems'],
    ['sing', 'lib.stage.sing'],
    ['cover', 'lib.stage.cover'],
    ['mv', 'lib.stage.mv'],
  ];
  list.replaceChildren(...recent.map((s) => {
    const st = s.stages || {};
    const dots = el('div', { class: 'stage-dots' }, ...stageMeta.map(([key, labelKey]) => {
      const done = !!st[key];
      const label = t(labelKey);
      return el('span', {
        class: 'stage-dot' + (done ? ` done ${key}` : ''),
        title: t(done ? 'lib.stage.done' : 'lib.stage.todo', label),
      }, label);
    }));
    const ts = s.updated_at || s.created_at || 0;
    return el('div', { class: 'home-recent-row' },
      el('div', { class: 'home-recent-main' },
        el('div', { class: 'home-recent-top' },
          el('button', {
            type: 'button',
            class: 'home-recent-title',
            onclick: () => { selectSong(s.song_id); showPage('library'); },
          }, s.title),
          ts ? el('span', { class: 'muted small home-recent-time' }, fmtDate(ts)) : null),
        dots),
      el('div', { class: 'home-recent-actions' },
        el('button', { type: 'button', class: 'btn small', onclick: () => { selectSong(s.song_id); bus.dispatchEvent(new CustomEvent('open-workspace', { detail: { page: 'sing', songId: s.song_id } })); } }, t('home.recent_sing')),
        el('button', { type: 'button', class: 'btn small', onclick: () => { selectSong(s.song_id); bus.dispatchEvent(new CustomEvent('open-workspace', { detail: { page: 'mv', songId: s.song_id } })); } }, t('home.recent_mv')),
        el('button', { type: 'button', class: 'btn small', onclick: () => { selectSong(s.song_id); bus.dispatchEvent(new CustomEvent('open-workspace', { detail: { page: 'cover', songId: s.song_id } })); } }, t('home.recent_cover'))));
  }));
}
bus.addEventListener('songs', () => renderHomeRecent());

// ---------------- status ----------------
function renderStatus() {
  const kv = $('#status-kv');
  if (!status) { kv.replaceChildren(); return; }
  const ins = status.install || {};
  const rows = [
    [t('home.version'), `${status.version} (API ${status.api_level})`],
    // date of the code, to compare with the latest change on GitHub (see 「更新到新版」 in the manual)
    [t('home.build'), status.build && status.build.date ? `${status.build.date} · ${status.build.commit}` : t('home.build_unknown')],
    [t('home.folder'), status.root],
    [t('home.install'), ins.completed ? t('home.install_ok') : t('home.install_missing')],
    [t('home.device'), ins.device === 'cuda' ? `GPU · ${ins.gpu_name || ''}` : (ins.device ? t('home.cpu_mode') : '-')],
  ];
  if (ins.c_drive_delta_bytes !== null && ins.c_drive_delta_bytes !== undefined) {
    rows.push([t('home.c_delta'), fmtBytes(ins.c_drive_delta_bytes)]);
  }
  const checks = Object.entries(ins.checks || {});
  const items = rows.flatMap(([k, v]) => [el('dt', {}, k), el('dd', {}, v)]);
  if (checks.length) {   // one line of chips instead of a row per check, so the panel stays short
    items.push(el('dt', {}, t('home.checks')),
      el('dd', { class: 'check-chips' }, ...checks.map(([name, ok]) => el('span', { class: 'check-chip' + (ok ? '' : ' bad') }, `${ok ? '✅' : '❌'} ${name}`))));
  }
  kv.replaceChildren(...items);
}

// 「檢查更新」: asks the server, which asks GitHub; nothing is downloaded (updating is the manual copy-over)
async function checkUpdate() {
  const out = $('#update-result'), btn = $('#update-check');
  btn.disabled = true; out.className = 'small muted'; out.textContent = t('home.update_checking');
  try {
    const r = await api.get('/api/system/update-check');
    const latest = !r.latest ? '' : r.latest.tag ? `${r.latest.tag} · ${r.latest.commit}` : `${r.latest.date} · ${r.latest.commit}`;
    const how = el('a', { href: `/manual/manual.${language()}.html#updating`, target: '_blank', rel: 'noopener' }, t('home.update_how'));
    const gh = r.download   // the latest release's SIGN2MV.zip; before the first release, the GitHub page
      ? el('a', { href: r.download, target: '_blank', rel: 'noopener' }, t('home.update_download'))
      : el('a', { href: r.repo, target: '_blank', rel: 'noopener' }, t('home.update_github'));
    const text = {
      latest: () => t('home.update_latest', latest),
      update: () => t('home.update_available', r.behind, latest),
      ahead: () => t('home.update_ahead'),
      unknown: () => t('home.update_unknown', latest),
      offline: () => t('home.update_offline'),
    }[r.state] || (() => t('home.update_offline'));
    out.className = 'small' + (r.state === 'update' ? ' update-new' : ' muted');
    out.replaceChildren(text(), ...(['update', 'unknown'].includes(r.state) ? [' ', how, ' · ', gh] : []));
  } catch (e) {
    out.textContent = errorText(e);
  } finally { btn.disabled = false; }
}
$('#update-check').addEventListener('click', checkUpdate);

async function loadStatus(first = false) {
  try {
    status = await api.get('/api/system/status');
    window.SIGN2MV_STATUS = status;
    if (first) {
      setLanguage(status.language);
      updateManualLink();
    }
    const banner = $('#version-banner');
    // old banner: "reload page" and ✕ (the same mismatch is not shown again in this window)
    const kind = status.api_level > WEB_API_LEVEL ? 'reload_page' : (status.api_level < WEB_API_LEVEL ? 'restart_server' : '');
    if (kind && bannerDismissed !== kind) {
      banner.replaceChildren(el('span', { class: 'grow' }, t(`banner.${kind}`)),
        kind === 'reload_page' ? el('button', { class: 'btn small', onclick: () => location.reload() }, t('banner.reload_btn')) : null,
        el('button', { class: 'btn small', title: t('common.close'), onclick: () => { bannerDismissed = kind; banner.classList.add('hidden'); } }, '✕'));
      banner.classList.add('row');
      banner.classList.remove('hidden');
    } else {
      banner.classList.add('hidden');
    }
    renderStatus();
  } catch (err) {
    if (first) setLanguage('zh-TW');
  }
}

// ---------------- shutdown ----------------
$('#shutdown-btn').addEventListener('click', async () => {
  const busyPages = [...pages.values()].filter((p) => p.busy && p.busy());
  let message = busyPages.length ? `${busyPages.map((p) => p.busyText()).join('\n')}\n\n${t('shutdown.confirm')}` : t('shutdown.confirm');
  // Windows "Mono audio" switched since SIGN2MV started (e.g. off for singing with one ear): remind to switch it back
  try {
    const wm = (await api.get('/api/system/status')).windows_mono || {};
    if (typeof wm.now === 'boolean' && typeof wm.at_start === 'boolean' && wm.now !== wm.at_start) {
      message = `${t(wm.at_start ? 'shutdown.mono_back_on' : 'shutdown.mono_back_off')}\n\n${message}`;
    }
  } catch { /* status unavailable: plain question */ }
  if (!(await confirmDialog(message, t('nav.shutdown')))) return;
  let force = false;
  try {
    await api.post('/api/system/shutdown', { force: false });
  } catch (err) {
    if (err.code === 'jobs_running') {
      const n = (err.data && err.data.jobs || []).length;
      const extra = ((err.data && err.data.busy) || []).map((b) => t(`shutdown.busy_${b}`)).join('\n');
      if (!(await confirmDialog(t('shutdown.jobs_running', n) + (extra ? `\n${extra}` : ''), t('shutdown.force')))) return;
      force = true;
      try { await api.post('/api/system/shutdown', { force: true }); } catch (e2) { toast(errorText(e2), true); return; }
    } else if (err.code !== 'server_unreachable') {
      toast(errorText(err), true); return;
    }
  }
  bus.dispatchEvent(new CustomEvent('shutdown', { detail: { force } }));
  document.body.append(el('div', { class: 'shutdown-screen' }, t('shutdown.done')));
});

// ---------------- jobs ----------------
let jobs = [];

const jobLogs = new Map();   // job id -> open log viewer (kept across list refreshes)
function jobLine(j) {
  const pct = j.percent;
  let lv = jobLogs.get(j.id);
  const logBtn = el('button', { class: 'btn small', onclick: () => {
    if (!lv) { lv = logView(); jobLogs.set(j.id, lv); lv.follow(j.id); }
    if (!lv.toggle()) { jobLogs.delete(j.id); }
    renderJobs();
  } }, (lv && lv.open ? '▾ ' : '▸ ') + t('joblog.title'));
  const bar = el('div', { class: 'bar' + (j.status === 'running' && (pct === null || pct === undefined) ? ' indet' : '') },
    el('div', { style: `width:${pct || 0}%` }));
  const statusText = j.status === 'queued' ? queuedText(j) : t(`jobs.status.${j.status}`);
  // running: the step, the device and the time it has been running (re-drawn every second)
  const detail = j.error_code ? errorText({ code: j.error_code }) + (j.error_message ? ` (${srvText(j.error_message.slice(0, 160))})` : '')
    : j.status === 'running' ? [j.stage ? stageText(j.stage) : '', srvText(j.message || ''), elapsedText(j)].filter(Boolean).join(' · ')
    : srvText(j.message || '');
  const row = el('div', { class: 'item' },
    el('div', { class: 'grow' },
      el('div', {}, el('span', { class: 'badge gpu' }, t(`jobs.lane_${j.lane}`)), ' ',
        el('b', {}, j.title || j.kind), ' ', el('span', { class: `badge ${j.status}` }, statusText),
        pct !== null && pct !== undefined && j.status === 'running' ? ` ${pct.toFixed(0)}%` : ''),
      el('div', { class: 'muted small' }, detail),
      j.status === 'running' ? bar : null),
    logBtn,
    ['queued', 'running'].includes(j.status)
      ? el('button', { class: 'btn small', onclick: () => cancelJob(j) }, t('common.cancel')) : null);
  if (lv && lv.open) { lv.follow(j.id); return el('div', {}, row, lv.el); }
  return row;
}

function renderMvProgressPill() {
  const pill = $('#mv-progress-pill');
  if (!pill) return;
  if (mvProg && mvProg.active) {
    const pct = Math.max(0, Math.min(100, Math.round(Number(mvProg.percent) || 0)));
    pill.textContent = mvProg.title ? t('mv.prog_pill', mvProg.title, pct) : t('mv.prog_pill_noname', pct);
    pill.title = mvProg.stage || t('mv.prog_hint');
    pill.classList.remove('hidden', 'succeeded');
    pill.classList.add('running');
    return;
  }
  if (mvProg && mvProg.doneBanner) {
    pill.textContent = t('mv.prog_done_pill');
    pill.title = mvProg.stage || t('mv.prog_done_btn');
    pill.classList.remove('hidden', 'running');
    pill.classList.add('succeeded');
    return;
  }
  const job = jobs.find((j) => j.kind === 'mv_render' && j.status === 'running');
  if (job) {
    const pct = Math.max(0, Math.min(100, Math.round(Number(job.percent) || 0)));
    pill.textContent = job.title ? t('mv.prog_pill', job.title, pct) : t('mv.prog_pill_noname', pct);
    pill.title = t('mv.prog_hint');
    pill.classList.remove('hidden', 'succeeded');
    pill.classList.add('running');
    return;
  }
  pill.classList.add('hidden');
  pill.classList.remove('running', 'succeeded');
}
$('#mv-progress-pill')?.addEventListener('click', () => showPage('mv'));
bus.addEventListener('mv-progress', (e) => {
  const d = e.detail || {};
  const wasActive = !!(mvProg && mvProg.active);
  if (d.active) {
    if (mvProgDoneTimer) { clearTimeout(mvProgDoneTimer); mvProgDoneTimer = null; }
    mvProg = { active: true, kind: d.kind || 'render', percent: d.percent, stage: d.stage, title: d.title || '' };
  } else {
    if (wasActive && d.completed && (d.kind === 'render' || (mvProg && mvProg.kind === 'render'))) {
      mvProg = { active: false, doneBanner: true, stage: d.stage, title: d.title || '' };
      if (mvProgDoneTimer) clearTimeout(mvProgDoneTimer);
      mvProgDoneTimer = setTimeout(() => { mvProg = null; mvProgDoneTimer = null; renderMvProgressPill(); }, 8000);
      if (currentPageName !== 'mv') {
        toast(t('mv.prog_done_toast', d.title || 'MV'), false, 10000, { label: t('mv.prog_done_btn'), onClick: () => showPage('mv') });
      }
    } else {
      mvProg = null;
    }
  }
  renderMvProgressPill();
});

function renderJobs() {
  const list = $('#job-list');
  const shown = [...jobs].reverse().slice(0, 60);
  list.replaceChildren(...(shown.length ? shown.map(jobLine) : [el('div', { class: 'empty' }, t('jobs.empty'))]));
  const active = jobs.filter((j) => ['queued', 'running'].includes(j.status)).length;
  const ind = $('#queue-indicator');
  ind.textContent = active ? t('jobs.active_n', active) : t('jobs.idle');
  ind.classList.toggle('running', active > 0);
  renderMvProgressPill();
}

async function cancelJob(j) {
  try { await api.post(`/api/jobs/${j.id}/cancel`); await loadJobs(); } catch (err) { toast(errorText(err), true); }
}

async function loadJobs() {
  try {
    const data = await api.get('/api/jobs');
    const before = new Map(jobs.map((j) => [j.id, j.status]));
    jobs = data.jobs || [];
    for (const j of jobs) {
      const prev = before.get(j.id);
      if (prev && prev !== j.status) bus.dispatchEvent(new CustomEvent('job-finished', { detail: j }));
    }
    bus.dispatchEvent(new CustomEvent('jobs', { detail: jobs }));
    renderJobs();
  } catch { /* server may be shutting down */ }
}
bus.addEventListener('reload-jobs', loadJobs);
$('#jobs-clear').addEventListener('click', async () => {
  try { const res = await api.post('/api/jobs/clear-finished'); toast(t('jobs.cleared', res.cleared)); await loadJobs(); }
  catch (err) { toast(errorText(err), true); }
});

async function addDemo(lane) {
  const seconds = Number($('#demo-seconds').value) || 10;
  try { await api.post('/api/jobs', { kind: 'demo', lane, seconds, title: t('jobs.demo_title') }); await loadJobs(); }
  catch (err) { toast(errorText(err), true); }
}
$('#demo-gpu').addEventListener('click', () => addDemo('gpu'));
$('#demo-cpu').addEventListener('click', () => addDemo('cpu'));
try {
  if (new URLSearchParams(location.search).get('debug') === '1') {
    $('#jobs-demo-row')?.classList.remove('hidden');
  }
} catch { /* ignore */ }

// ---------------- settings ----------------
async function loadSettings() {
  try {
    const s = await api.get('/api/settings');
    $('#set-library').value = s.library_dir || '';
    $('#set-singer').value = s.cover_singer_name || '';
    $('#set-studio').value = s.studio_name || '';
    bus.dispatchEvent(new CustomEvent('settings', { detail: s }));
  } catch (err) { toast(errorText(err), true); }
}
$('#set-library-pick').addEventListener('click', async () => {
  const cancelBtn = $('#set-library-pick-cancel');
  cancelBtn.classList.remove('hidden');
  $('#set-library-pick').disabled = true;
  try {
    const res = await api.post('/api/settings/pick-library', {});
    if (res.path) $('#set-library').value = res.path;
  } catch (err) { toast(errorText(err), true); }
  cancelBtn.classList.add('hidden');
  $('#set-library-pick').disabled = false;
});
$('#set-library-pick-cancel').addEventListener('click', () => { api.post('/api/settings/pick-library/cancel', {}).catch(() => {}); });
$('#set-library-save').addEventListener('click', async () => {
  try { await api.put('/api/settings', { library_dir: $('#set-library').value }); toast(t('common.saved')); await loadSettings(); bus.dispatchEvent(new Event('reload-songs')); }
  catch (err) { toast(errorText(err), true); }
});
$('#set-names-save').addEventListener('click', async () => {
  try { await api.put('/api/settings', { cover_singer_name: $('#set-singer').value, studio_name: $('#set-studio').value }); toast(t('common.saved')); }
  catch (err) { toast(errorText(err), true); }
});

registerPage('jobs', { onShow: loadJobs });
registerPage('settings', { onShow: loadSettings });
registerPage('home', { onShow: () => { loadStatus(); renderHomeRecent(); } });

// ---------------- start ----------------
(async function start() {
  await loadStatus(true);
  await import('./library.js');
  await Promise.all([loadJobs(), loadSettings()]);
  bus.dispatchEvent(new Event('reload-songs'));
  let last = 'home';
  try { last = sessionStorage.getItem('sign2mv.page') || 'home'; } catch { /* ignore */ }
  // Later stages add their own pages; give their modules a chance to load first.
  await Promise.allSettled([import('./workspaces.js')]);
  showPage(last);
  setInterval(loadJobs, 1000);
  setInterval(() => loadStatus(), 15000);
})();
