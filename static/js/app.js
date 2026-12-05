'use strict';
const $ = id => document.getElementById(id);
const terminal = new Set(['finished', 'stopped', 'error']);
let source = null, jobId = null, running = false, busy = false, pollTimer = null;
let renderedEvents = '', lastEventCount = 0, audio = null;
let monitorState = null, lastStatusAt = 0;
let streamFailed = false, streamRetryTimer = null, lastStreamAttemptAt = 0;

function message(text = '') { $('errorBox').textContent = text; $('errorBox').hidden = !text; }
function controls() {
  $('sourceControls').disabled = busy || running;
  $('settingsControls').disabled = busy || running;
  $('startBtn').disabled = busy || running || !source;
  $('startBtn').lastChild.textContent = running ? 'Đang nhận diện…' : 'Bắt đầu nhận diện';
}
function system(text, state = '') {
  $('systemText').textContent = text;
  $('systemStatus').className = `system-status ${state}`;
}
function storeJob(id) {
  try {
    if (id) localStorage.setItem('fallMonitorJob', id);
    else localStorage.removeItem('fallMonitorJob');
  } catch {}
}
async function api(path, data, timeout = 15000) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeout);
  try {
    const response = await fetch(path, {signal: controller.signal, ...(data === undefined ? {} : {
      method: 'POST', headers: {'Content-Type': 'application/json', 'X-Fall-App': '1'}, body: JSON.stringify(data)
    })});
    const result = await response.json();
    if (!response.ok) {
      const error = new Error(result.error || 'Yêu cầu không thành công.');
      error.status = response.status;
      throw error;
    }
    return result;
  } catch (error) {
    if (error.name === 'AbortError') throw new Error('Ứng dụng chưa phản hồi trong thời gian chờ. Vui lòng thử lại.');
    throw error;
  } finally {
    clearTimeout(timer);
  }
}
async function action(work) {
  if (busy || running) return;
  busy = true; controls(); message();
  $('sourceFeedback').textContent = 'Đang đọc nguồn hình ảnh…';
  try { await work(); }
  catch (error) { message(error.message || 'Không kết nối được ứng dụng.'); $('sourceFeedback').textContent = ''; }
  finally { busy = false; controls(); }
}
function clock(seconds) {
  const value = Math.max(0, Math.floor(seconds));
  const hours = Math.floor(value / 3600);
  return (hours ? `${String(hours).padStart(2, '0')}:` : '') + `${String(Math.floor(value / 60) % 60).padStart(2, '0')}:${String(value % 60).padStart(2, '0')}`;
}
function signal(title, detail, state = '') {
  $('signalTitle').textContent = title;
  $('signalDetail').textContent = detail;
  $('signal').className = `signal ${state}`;
}
function updateVisualMeters(confPercent = 0, votesCount = 0, minHits = 5, isAlert = false) {
  const fill = $('confMeterFill');
  if (fill?.style) {
    fill.style.width = `${Math.max(0, Math.min(100, confPercent))}%`;
    fill.className = `conf-meter-fill ${isAlert || confPercent >= 50 ? 'is-danger' : confPercent >= 20 ? 'is-warn' : ''}`;
  }
  const leds = $('voteLedStrip')?.querySelectorAll?.('span');
  if (leds?.length) {
    leds.forEach((led, idx) => {
      const lit = idx < votesCount;
      led.className = `${lit ? (isAlert ? 'is-lit is-alert-lit' : 'is-lit') : ''} ${idx === minHits - 1 ? 'is-threshold' : ''}`.trim();
    });
  }
  $('videoStage')?.classList?.toggle?.('is-alert', Boolean(isAlert));
}
function selected(result) {
  clearTimeout(pollTimer);
  clearTimeout(streamRetryTimer); streamFailed = false;
  source = result; jobId = null; renderedEvents = ''; lastEventCount = 0;
  monitorState = null; lastStatusAt = 0;
  storeJob(null);
  $('sourceFeedback').textContent = `${result.label} · ${result.width} × ${result.height}`;
  $('streamImg').src = result.snapshot;
  $('streamImg').hidden = false; $('stageEmpty').hidden = true;
  $('streamImg').alt = `Xem trước: ${result.label}`;
  $('stageLabel').hidden = false; $('stageLabel').textContent = 'XEM TRƯỚC';
  $('sourceTag').textContent = result.source_type === 'ipwebcam' ? 'ĐIỆN THOẠI ĐÃ KẾT NỐI' : result.source_type === 'video' ? 'VIDEO ĐÃ CHỌN' : 'CAMERA ĐÃ CHỌN';
  $('viewerHeading').lastChild.textContent = 'Khung hình giám sát';
  $('downloads').hidden = true; $('processingProgress').hidden = true;
  $('eventList').replaceChildren(); $('eventsEmpty').hidden = false;
  $('eventCount').textContent = '0'; $('eventBadge').textContent = '0';
  for (const id of ['fallConfidence', 'votes', 'fps']) $(id).textContent = '—';
  updateVisualMeters(0, 0, Number($('minHits').value) || 5, false);
  $('videoTime').textContent = '00:00'; $('frameInfo').textContent = 'Chưa bắt đầu';
  signal('Nguồn hình ảnh đã sẵn sàng', 'Bấm “Bắt đầu nhận diện” để phân tích.');
  system('Sẵn sàng', 'ready');
}
function upload(file) {
  if (!file) return;
  action(async () => {
    if (file.size > 2 * 1024 ** 3) throw new Error('Video vượt quá giới hạn 2 GB.');
    const data = new FormData(); data.append('video', file);
    $('uploadProgress').hidden = false; $('uploadProgress').value = 0;
    let idleTimer;
    try {
      const result = await new Promise((resolve, reject) => {
        const xhr = new XMLHttpRequest();
        xhr.open('POST', '/api/upload'); xhr.setRequestHeader('X-Fall-App', '1');
        const renewDeadline = () => {
          clearTimeout(idleTimer);
          idleTimer = setTimeout(() => {
            reject(new Error('Quá 60 giây không có tiến triển khi tải video. Vui lòng thử lại.'));
            xhr.abort();
          }, 60000);
        };
        xhr.upload.onprogress = event => {
          renewDeadline();
          if (event.lengthComputable) {
            const percent = Math.round(event.loaded / event.total * 100);
            $('uploadProgress').value = percent;
            $('sourceFeedback').textContent = percent === 100 ? 'Đang kiểm tra video…' : `Đang tải video · ${percent}%`;
          }
        };
        xhr.onerror = () => reject(new Error('Mất kết nối trong lúc tải video.'));
        xhr.onabort = () => reject(new Error('Đã hủy tải video. Vui lòng thử lại.'));
        xhr.onprogress = renewDeadline;
        xhr.onload = () => {
          try {
            const response = JSON.parse(xhr.responseText);
            if (xhr.status >= 400) reject(new Error(response.error || 'Không tải được video.'));
            else resolve(response);
          } catch { reject(new Error('Server trả về phản hồi không hợp lệ.')); }
        };
        renewDeadline();
        xhr.send(data);
      });
      selected(result);
    } finally { clearTimeout(idleTimer); $('uploadProgress').hidden = true; $('videoInput').value = ''; }
  });
}
function switchTab(tab) {
  for (const button of document.querySelectorAll('[data-tab]')) {
    const active = button === tab;
    button.setAttribute('aria-selected', String(active)); button.tabIndex = active ? 0 : -1;
    $(`panel-${button.dataset.tab}`).hidden = !active;
  }
}
const tabs = [...document.querySelectorAll('[data-tab]')];
tabs.forEach((tab, i) => {
  tab.addEventListener('click', () => switchTab(tab));
  tab.addEventListener('keydown', event => {
    if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
    event.preventDefault();
    const next = event.key === 'Home' ? 0 : event.key === 'End' ? tabs.length - 1 : (i + (event.key === 'ArrowRight' ? 1 : -1) + tabs.length) % tabs.length;
    switchTab(tabs[next]); tabs[next].focus();
  });
});

// Quick-source pills inside the video stage standby card
document.querySelectorAll('[data-quick-tab]').forEach(chip => {
  chip.addEventListener('click', () => {
    const targetTab = tabs.find(t => t.dataset.tab === chip.dataset.quickTab);
    if (targetTab) switchTab(targetTab);
    if (chip.dataset.quickTab === 'ipwebcam') $('ipWebcamUrl')?.focus?.();
    else if (chip.dataset.quickTab === 'video') $('chooseFile')?.click?.();
    else if (chip.dataset.quickTab === 'webcam') $('cameraIndex')?.focus?.();
  });
});

const pages = [...document.querySelectorAll('[data-page]')];
const gotoTriggers = [...document.querySelectorAll('[data-goto]')];
const navLinks = [...document.querySelectorAll('.luxe-nav [data-goto]')];
const chips = [...document.querySelectorAll('[data-conf]')];

// Animated Number Counter for Landing Page Stats Card
function animateHeroCounters() {
  if (!window.requestAnimationFrame) return;
  const start = Date.now();
  const duration = 750;
  const step = () => {
    const p = Math.min(1, (Date.now() - start) / duration);
    const ease = 1 - Math.pow(1 - p, 3);
    if ($('statCounter1')) $('statCounter1').textContent = `${Math.round(24 * ease)}/7`;
    if ($('statCounter2')) $('statCounter2').textContent = `${Math.round(5 * ease)} / 8`;
    if ($('statCounter3')) $('statCounter3').textContent = `${Math.round(100 * ease)}%`;
    if (p < 1) window.requestAnimationFrame(step);
  };
  window.requestAnimationFrame(step);
}

function closeQuickMenu() {
  const pop = $('quickMenuPopover');
  const btn = $('quickMenuBtn');
  if (pop) pop.hidden = true;
  if (btn) btn.setAttribute?.('aria-expanded', 'false');
}

function navigateTo(pageName, activeSourceTab = '') {
  if (!pages.length) return;
  const valid = pages.some(p => p.dataset.page === pageName) ? pageName : 'landing';
  document.body?.setAttribute?.('data-active-page', valid);
  pages.forEach(p => {
    const active = p.dataset.page === valid;
    p.hidden = !active;
    p.classList.toggle('is-active', active);
  });
  navLinks.forEach((link, idx) => {
    let isMatch = false;
    if (valid === 'monitor' && activeSourceTab === 'ipwebcam') {
      isMatch = link.dataset.sourceTab === 'ipwebcam';
    } else if (valid === 'monitor') {
      isMatch = link.dataset.goto === 'monitor' && !link.dataset.sourceTab;
    } else {
      isMatch = link.dataset.goto === valid && idx !== 5;
    }
    link.classList.toggle('is-active', isMatch);
  });
  closeQuickMenu();
  if (valid === 'landing') animateHeroCounters();
  if (window.location && window.location.hash !== `#${valid}`) {
    try { window.history?.replaceState(null, '', `#${valid}`); } catch {}
  }
  if (typeof window.scrollTo === 'function') window.scrollTo({top: 0, behavior: 'smooth'});
}

gotoTriggers.forEach(btn => {
  btn.addEventListener('click', event => {
    event.preventDefault?.();
    const targetPage = btn.dataset.goto;
    const sourceTab = btn.dataset.sourceTab || '';
    navigateTo(targetPage, sourceTab);
    if (sourceTab) {
      const targetTab = tabs.find(t => t.dataset.tab === sourceTab);
      if (targetTab) switchTab(targetTab);
    }
  });
});

// Theme Toggle (Light Editorial <-> Obsidian & Champagne Dark Mode)
function applyTheme(theme) {
  const mode = theme === 'dark' ? 'dark' : 'light';
  document.body?.setAttribute?.('data-theme', mode);
  try { localStorage.setItem('fallTheme', mode); } catch {}
}
try {
  const savedTheme = localStorage.getItem('fallTheme');
  if (savedTheme === 'dark' || window.location?.search?.includes?.('theme=dark')) applyTheme('dark');
} catch {}

$('themeToggleBtn')?.addEventListener('click', () => {
  const current = document.body?.getAttribute?.('data-theme') || 'light';
  applyTheme(current === 'dark' ? 'light' : 'dark');
});

$('quickMenuBtn')?.addEventListener('click', event => {
  event.stopPropagation?.();
  const pop = $('quickMenuPopover');
  if (!pop) return;
  const nextHidden = !pop.hidden;
  pop.hidden = nextHidden;
  $('quickMenuBtn').setAttribute?.('aria-expanded', String(!nextHidden));
});

// Glass Lightbox Modal for Event Snapshots
function openLightbox(imgSrc, titleText, metaText) {
  const box = $('snapshotLightbox');
  if (!box) return;
  $('lightboxImg').src = imgSrc;
  $('lightboxTitle').textContent = titleText;
  $('lightboxMeta').textContent = metaText;
  $('lightboxOpenLink').href = imgSrc;
  if (!box.open) box.showModal();
}
function closeLightbox() {
  $('snapshotLightbox')?.close();
}
$('lightboxCloseBtn')?.addEventListener('click', closeLightbox);
$('snapshotLightbox')?.addEventListener('click', event => {
  if (event.target === $('snapshotLightbox')) closeLightbox();
});
$('snapshotLightbox')?.addEventListener('keydown', event => {
  if (event.key !== 'Tab') return;
  const first = $('lightboxCloseBtn'), last = $('lightboxOpenLink');
  if (event.shiftKey && document.activeElement === first) {
    event.preventDefault(); last.focus();
  } else if (!event.shiftKey && document.activeElement === last) {
    event.preventDefault(); first.focus();
  }
});

document.addEventListener?.('click', event => {
  const pop = $('quickMenuPopover');
  const btn = $('quickMenuBtn');
  if (!pop || pop.hidden) return;
  if (!pop.contains?.(event.target) && !btn?.contains?.(event.target)) closeQuickMenu();
});

document.addEventListener?.('keydown', event => {
  if (event.key === 'Escape') {
    closeQuickMenu();
    closeLightbox();
  }
});

let selectedDate = new Date();
let calendarMonth = new Date(selectedDate.getFullYear(), selectedDate.getMonth(), 1);
function renderCalendar() {
  const grid = $('calendarDays') || document.querySelector('.calendar-days-grid');
  if (!grid) return;
  const year = calendarMonth.getFullYear(), month = calendarMonth.getMonth();
  const firstWeekday = calendarMonth.getDay();
  const daysInMonth = new Date(year, month + 1, 0).getDate();
  const monthLabel = calendarMonth.toLocaleDateString('en-GB', {month: 'short', year: 'numeric'});
  $('calMonthLabel').textContent = monthLabel;
  grid.setAttribute('aria-label', calendarMonth.toLocaleDateString('vi-VN', {month: 'long', year: 'numeric'}));
  $('slotCardSub').textContent = `Ngày ${selectedDate.toLocaleDateString('vi-VN')} · Chọn nguồn để giám sát ngay.`;
  const days = Array.from({length: Math.ceil((firstWeekday + daysInMonth) / 7) * 7}, (_, index) => {
    const date = new Date(year, month, index - firstWeekday + 1);
    const outside = date.getMonth() !== month;
    const selected = date.toDateString() === selectedDate.toDateString();
    const button = document.createElement('button');
    button.type = 'button'; button.textContent = String(date.getDate()); button.disabled = outside;
    button.className = `cal-day${outside ? ' is-muted' : ''}${selected ? ' is-selected' : ''}`;
    button.setAttribute('aria-label', date.toLocaleDateString('vi-VN'));
    button.setAttribute('aria-pressed', String(selected));
    if (!outside) button.addEventListener('click', () => {
      selectedDate = date; renderCalendar();
      grid.querySelector('[aria-pressed="true"]')?.focus();
    });
    return button;
  });
  grid.replaceChildren(...days);
}
$('calPrevBtn')?.addEventListener('click', () => {
  calendarMonth = new Date(calendarMonth.getFullYear(), calendarMonth.getMonth() - 1, 1);
  renderCalendar();
});
$('calNextBtn')?.addEventListener('click', () => {
  calendarMonth = new Date(calendarMonth.getFullYear(), calendarMonth.getMonth() + 1, 1);
  renderCalendar();
});
renderCalendar();

// Subtle pointer parallax on the Landing Page hero stage
let rafParallax = 0;
window.addEventListener?.('pointermove', event => {
  if (!window.innerWidth || document.body?.getAttribute?.('data-active-page') !== 'landing') return;
  if (rafParallax) return;
  rafParallax = window.requestAnimationFrame ? window.requestAnimationFrame(() => {
    rafParallax = 0;
    const nx = (event.clientX / window.innerWidth - 0.5) * 2;
    const ny = (event.clientY / window.innerHeight - 0.5) * 2;
    document.documentElement?.style?.setProperty('--mx', nx.toFixed(3));
    document.documentElement?.style?.setProperty('--my', ny.toFixed(3));
  }) : 0;
});

function syncChips(val) {
  chips.forEach(c => c.classList.toggle('is-selected', Number(c.dataset.conf) === Number(val)));
}
chips.forEach(chip => {
  chip.addEventListener('click', () => {
    if (busy || running) return;
    $('confidence').value = chip.dataset.conf;
    $('confidenceValue').value = `${chip.dataset.conf}%`;
    syncChips(chip.dataset.conf);
  });
});

const runQuickSample = () => {
  navigateTo('monitor');
  const videoTab = tabs.find(t => t.dataset.tab === 'video');
  if (videoTab) switchTab(videoTab);
  action(async () => selected(await api('/api/sample', {})));
};
$('landingDemoBtn').addEventListener('click', runQuickSample);
$('stageQuickSampleBtn').addEventListener('click', runQuickSample);
$('quickMenuSampleBtn').addEventListener('click', runQuickSample);
$('eventsDemoBtn').addEventListener('click', runQuickSample);

if (window.location?.hash) {
  const initialPage = window.location.hash.replace('#', '');
  if (['landing', 'monitor', 'events', 'guide'].includes(initialPage)) navigateTo(initialPage);
}
$('chooseFile').addEventListener('click', () => $('videoInput').click());
$('videoInput').addEventListener('change', event => upload(event.target.files[0]));
for (const name of ['dragover', 'dragleave', 'drop']) $('dropzone').addEventListener(name, event => {
  event.preventDefault();
  $('dropzone').classList.toggle('dragover', name === 'dragover' && !busy && !running);
  if (name === 'drop' && !busy && !running) upload(event.dataTransfer.files[0]);
});
$('sampleBtn').addEventListener('click', () => action(async () => selected(await api('/api/sample', {}))));
$('connectIpWebcam').addEventListener('click', () => action(async () => {
  selected(await api('/api/camera', {kind: 'ipwebcam', url: $('ipWebcamUrl').value.trim()}));
  $('ipWebcamUrl').value = '';
}));
$('ipWebcamUrl').addEventListener('keydown', event => {
  if (event.key === 'Enter') { event.preventDefault(); $('connectIpWebcam').click(); }
});
$('connectRtsp').addEventListener('click', () => action(async () => {
  selected(await api('/api/camera', {kind: 'rtsp', url: $('rtspUrl').value.trim()}));
  $('rtspUrl').value = '';
}));
$('connectWebcam').addEventListener('click', () => action(async () => selected(await api('/api/camera', {kind: 'webcam', index: Number($('cameraIndex').value)}))));
$('confidence').addEventListener('input', () => {
  $('confidenceValue').value = `${$('confidence').value}%`;
  syncChips($('confidence').value);
});
$('minHits').addEventListener('change', () => {
  const mh = Number($('minHits').value) || 5;
  $('voteHint').textContent = `Cần ${mh} khung để cảnh báo`;
  updateVisualMeters(0, 0, mh, false);
});

async function prepareAudio() {
  if (!$('soundEnabled').checked) return;
  try {
    audio ||= new (window.AudioContext || window.webkitAudioContext)();
    await audio.resume();
  } catch { $('soundEnabled').checked = false; message('Trình duyệt không hỗ trợ âm thanh. Cảnh báo trên màn hình vẫn hoạt động.'); }
}
function beep() {
  if (!$('soundEnabled').checked || !audio || audio.state !== 'running') return;
  const oscillator = audio.createOscillator(), gain = audio.createGain();
  oscillator.connect(gain); gain.connect(audio.destination);
  oscillator.frequency.value = 750; gain.gain.value = 0.10;
  gain.gain.exponentialRampToValueAtTime(0.001, audio.currentTime + 0.5);
  oscillator.start(); oscillator.stop(audio.currentTime + 0.5);
}
$('soundEnabled').addEventListener('change', prepareAudio);
function loadStream() {
  clearTimeout(streamRetryTimer);
  lastStreamAttemptAt = Date.now();
  $('streamImg').src = `/api/jobs/${jobId}/stream?t=${Date.now()}`;
}
function connectJob(id) {
  jobId = id; running = true; lastEventCount = 0;
  monitorState = null; lastStatusAt = 0; streamFailed = false;
  storeJob(jobId);
  loadStream();
  $('streamImg').alt = 'Hình ảnh đang được nhận diện té ngã';
  $('stopBtn').hidden = false; $('stopBtn').disabled = false;
  $('downloads').hidden = true;
  controls();
}
function streamUnavailable() {
  updateVisualMeters(0, 0, Number($('minHits').value) || 5, false);
  system('Mất luồng hình', 'offline');
  signal('Không tải được hình giám sát', 'Đang thử tải lại luồng hình. Kiểm tra kết nối ứng dụng.', 'pending');
  $('stageLabel').textContent = 'MẤT LUỒNG HÌNH';
}
$('streamImg').addEventListener('error', () => {
  if (!running || !jobId || !$('streamImg').src.includes(`/api/jobs/${jobId}/stream`)) return;
  streamFailed = true;
  streamUnavailable();
  const target = jobId;
  clearTimeout(streamRetryTimer);
  streamRetryTimer = setTimeout(() => {
    if (jobId === target && running) loadStream();
  }, 1500);
});
$('streamImg').addEventListener('load', () => {
  if (!jobId || !$('streamImg').src.includes(`/api/jobs/${jobId}/stream`) || !$('streamImg').naturalWidth) return;
  streamFailed = false;
  clearTimeout(streamRetryTimer);
  if (monitorState?.job_id === jobId) {
    if (running && Date.now() - lastStatusAt > 5000) connectionLost();
    else render(monitorState);
  }
});
$('startBtn').addEventListener('click', () => action(async () => {
  await prepareAudio();
  const target = source.source_id;
  storeJob(target);
  try {
    await api('/api/jobs', {source_id: target, settings: {
      confidence: Number($('confidence').value) / 100, min_hits: Number($('minHits').value)
    }});
  } catch (error) {
    try { await api(`/api/jobs/${target}`, undefined, 5000); }
    catch (lookupError) {
      if (lookupError.status === 404) { storeJob(null); throw error; }
    }
  }
  connectJob(target);
  await poll();
}));
$('stopBtn').addEventListener('click', async () => {
  if (!jobId) return;
  $('stopBtn').disabled = true;
  signal('Đang dừng và lưu kết quả', 'Đợi video và nhật ký được ghi hoàn chỉnh.');
  try { await api(`/api/jobs/${jobId}/stop`, {}); }
  catch (error) { message(error.message); $('stopBtn').disabled = false; }
});
function renderEvents(state) {
  const key = JSON.stringify(state.events);
  if (key === renderedEvents) return;
  renderedEvents = key;
  $('eventsEmpty').hidden = state.events.length > 0;
  const nodes = state.events.map(event => {
    const row = document.createElement('li');
    const top = document.createElement('div'); top.className = 'event-top';
    const title = document.createElement('strong'); title.textContent = `Nghi ngã · #${String(event.id).padStart(2, '0')}`;
    const time = document.createElement('span'); time.textContent = clock(event.start_seconds);
    top.append(title, time);
    const body = document.createElement('div'); body.className = 'event-body';
    const image = document.createElement('img'); image.src = `/api/jobs/${state.job_id}/snapshot/${event.id}`;
    image.alt = ''; image.loading = 'lazy'; image.width = 76; image.height = 54;
    const peakPct = Math.round(event.peak_confidence * 100);
    const info = document.createElement('div'); info.textContent = `Đỉnh tin cậy ${peakPct}%`;
    const link = document.createElement('a'); link.href = image.src; link.target = '_blank'; link.rel = 'noopener'; link.textContent = 'Xem ảnh xác nhận ↗';
    const status = document.createElement('span'); status.className = 'event-state';
    status.textContent = event.end_seconds === null ? 'Đang cảnh báo · cần kiểm tra' : event.end_reason === 'quiet_period' ? 'Đã hết tín hiệu cảnh báo' : 'Phiên / nguồn đã ngắt';
    const showPreview = ev => {
      ev?.preventDefault?.();
      openLightbox(image.src, title.textContent, `Thời điểm: ${time.textContent} · Đỉnh tin cậy: ${peakPct}% · ${status.textContent}`);
    };
    image.addEventListener?.('click', showPreview);
    link.addEventListener?.('click', showPreview);
    info.append(link, status); body.append(image, info); row.append(top, body); return row;
  });
  $('eventList').replaceChildren(...nodes);
}
function render(state) {
  const done = terminal.has(state.status);
  const stale = state.last_frame_at && Date.now() / 1000 - state.last_frame_at > 5;
  const liveAlert = state.status === 'running' && !stale && !streamFailed && state.alert;
  running = !done;
  $('confidence').value = Math.round(state.settings.confidence * 100);
  $('confidenceValue').value = `${$('confidence').value}%`;
  syncChips($('confidence').value);
  $('minHits').value = state.settings.min_hits;
  $('eventCount').textContent = state.event_count; $('eventBadge').textContent = state.event_count;
  const confPct = state.frame ? Math.round(state.fall_confidence * 100) : 0;
  $('fallConfidence').textContent = state.frame ? confPct : '—';
  $('votes').textContent = state.frame ? state.votes : '—';
  $('fps').textContent = state.frame ? state.fps.toFixed(1) : '—';
  $('voteHint').textContent = `Cần ${state.settings.min_hits} khung để cảnh báo`;
  updateVisualMeters(confPct, state.frame ? state.votes : 0, state.settings.min_hits, liveAlert);
  $('videoTime').textContent = clock(state.seconds);
  $('frameInfo').textContent = state.total_frames ? `${state.frame} / ${state.total_frames} khung` : `${state.frame} khung đã xử lý`;
  $('sourceFeedback').textContent = state.label;
  $('stageEmpty').hidden = true; $('streamImg').hidden = false; $('stageLabel').hidden = false;
  $('sourceTag').textContent = state.source_type === 'ipwebcam' ? 'IP WEBCAM · ĐIỆN THOẠI' : state.source_type === 'video' ? 'PHÂN TÍCH VIDEO' : 'CAMERA TRỰC TIẾP';
  $('processingProgress').hidden = state.source_type !== 'video';
  $('processingProgress').value = state.status === 'finished' ? 100 : Math.min(99, state.total_frames ? state.frame / state.total_frames * 100 : 0);
  $('stopBtn').hidden = done;
  $('stopBtn').disabled = state.status === 'stopping' || state.status === 'saving';
  if (done) {
    clearTimeout(streamRetryTimer);
    if (streamFailed) loadStream();
    source = null; $('stageLabel').textContent = 'KHUNG HÌNH CUỐI';
    const title = state.status === 'finished' ? 'Đã phân tích xong video' : state.status === 'stopped' ? 'Phiên nhận diện đã dừng' : 'Phiên xử lý gặp lỗi';
    signal(title, `${state.event_count} đợt cảnh báo được ghi nhận. Chọn nguồn để bắt đầu phiên mới.`);
    system('Phiên đã kết thúc');
    if (state.error) message(state.error);
  } else if (state.status === 'reconnecting') {
    $('stageLabel').textContent = 'MẤT TÍN HIỆU · ẢNH CUỐI';
    signal('Mất kết nối camera', 'Đang thử kết nối lại. Hiện chưa thể nhận diện.', 'pending');
    system('Đang kết nối lại', 'offline');
  } else if (state.status === 'stopping' || state.status === 'saving') {
    signal(state.status === 'stopping' ? 'Đang dừng và lưu kết quả' : 'Đang lưu kết quả', 'Đợi video và nhật ký được ghi hoàn chỉnh.');
    $('stageLabel').textContent = 'ĐANG LƯU';
    system('Đang lưu kết quả');
  } else if (streamFailed) {
    streamUnavailable();
  } else {
    $('stageLabel').textContent = stale ? 'ĐANG CHỜ KHUNG MỚI' : state.source_type === 'video' ? 'ĐANG XỬ LÝ VIDEO' : 'TRỰC TIẾP';
    if (stale) signal('Đang chờ kết quả mới', 'Khung hình hiện tại đã cũ. Kiểm tra tốc độ xử lý hoặc kết nối.', 'pending');
    else if (state.alert) signal('Phát hiện dấu hiệu té ngã — cần kiểm tra', 'Tín hiệu đã qua bước xác nhận nhiều khung hình.', 'alert');
    else if (state.fall_boxes > 0) signal('Có dấu hiệu nghi ngã · đang xác nhận', `${state.votes} / ${state.settings.min_hits} khung đạt ngưỡng trong cửa sổ 8 khung.`, 'pending');
    else if (!state.frame) signal('Đang khởi tạo nhận diện', 'Chờ khung hình đầu tiên được phân tích.');
    else signal('Chưa ghi nhận tín hiệu ngã', 'Hệ thống tiếp tục quan sát nguồn hình ảnh.');
    system(stale ? 'Đang chờ dữ liệu' : 'Đang nhận diện', stale ? '' : 'ready');
  }
  renderEvents(state);
  if (state.event_count > lastEventCount) beep();
  lastEventCount = state.event_count;
  $('downloads').hidden = !state.downloads;
  $('downloadsTitle').textContent = state.status === 'error' ? 'Kết quả một phần · phiên gặp lỗi' :
    state.status === 'stopped' ? 'Kết quả đến thời điểm dừng phiên' : 'Kết quả phiên nhận diện đã sẵn sàng';
  $('downloadsDetail').textContent = state.status === 'error' ?
    `${state.error || state.video_error || 'Phiên xử lý gặp lỗi.'} Dữ liệu đã lưu có thể tải bên dưới.` :
    `Đã lưu ${state.frame} khung. Tải video MP4, CSV sự kiện và CSV từng khung hình bên dưới.`;
  $('dlVideo').hidden = Boolean(state.video_error);
  for (const [id, kind] of [['dlVideo', 'video'], ['dlEvents', 'events'], ['dlFrames', 'frames']]) $(id).href = `/api/jobs/${state.job_id}/download/${kind}`;
  controls();
}
function connectionLost() {
  updateVisualMeters(0, 0, Number($('minHits').value) || 5, false);
  system('Mất kết nối ứng dụng', 'offline');
  signal('Chưa nhận được trạng thái mới', 'Đang thử lại kết nối. Không dùng ảnh cũ để kết luận.', 'pending');
  $('stageLabel').textContent = 'MẤT KẾT NỐI · ẢNH CUỐI';
}
function checkFreshness() {
  if (!running || !monitorState || monitorState.job_id !== jobId) return;
  if (Date.now() - lastStatusAt > 5000) connectionLost();
  else if (monitorState.status === 'running' && !$('streamImg').naturalWidth && Date.now() - lastStreamAttemptAt > 3000) {
    streamFailed = true;
    streamUnavailable();
    loadStream();
  } else if (streamFailed && $('streamImg').naturalWidth) {
    streamFailed = false;
    clearTimeout(streamRetryTimer);
    render(monitorState);
  } else if (monitorState.status === 'running' && monitorState.last_frame_at && Date.now() / 1000 - monitorState.last_frame_at > 5) render(monitorState);
}
async function poll() {
  clearTimeout(pollTimer);
  const target = jobId;
  if (!target) return;
  try {
    const state = await api(`/api/jobs/${target}`, undefined, 5000);
    if (jobId !== target) return;
    if (!monitorState) switchTab($(`tab-${state.source_type}`));
    monitorState = state; lastStatusAt = Date.now();
    message(); render(state);
    if (!terminal.has(state.status)) pollTimer = setTimeout(poll, 500);
  } catch (error) {
    if (jobId !== target) return;
    if (error.status === 404) {
      running = false; source = null; jobId = null; storeJob(null); controls();
      clearTimeout(streamRetryTimer);
      updateVisualMeters(0, 0, Number($('minHits').value) || 5, false);
      $('stopBtn').hidden = true; message(error.message);
      signal('Phiên trước không còn trong bộ nhớ', 'Chọn lại nguồn để bắt đầu. Kết quả cũ vẫn nằm trong thư mục outputs.');
      system('Chọn lại nguồn');
    } else {
      lastStatusAt = 0;
      connectionLost();
      pollTimer = setTimeout(poll, 1500);
    }
  }
}
async function initialize() {
  try {
    const health = await api('/api/health', undefined, 5000);
    $('deviceLabel').textContent = `${health.device} · YOLOv8n P5Fall`;
    system('Sẵn sàng', 'ready');
    let previous = null;
    try { previous = localStorage.getItem('fallMonitorJob'); } catch {}
    previous = health.active_job_id || previous;
    if (previous && /^[a-f0-9]{32}$/.test(previous)) {
      navigateTo('monitor');
      connectJob(previous);
      await poll();
    }
  } catch { system('Chưa kết nối server', 'offline'); message('Không kết nối được server. Hãy kiểm tra cửa sổ chạy ứng dụng rồi tải lại trang.'); }
}
setInterval(checkFreshness, 1000);
initialize();
