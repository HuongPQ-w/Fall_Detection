'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const {test} = require('node:test');

// Execute the real UI script with a small DOM and a controllable network/clock.
async function harness({ignoreAbort = false, frameAge = 0, status = 'running', sourceType = 'webcam',
                        alert = false, downloads = status === 'finished', error = null, videoError = null,
                        withJob = true, storageFailure = '', lostStartResponse = false, statusOffline = false,
                        startRejected = false, healthJobId = null, nowMs = 100000, calendarMarkup = 'current', confidence = 0.2} = {}) {
  let now = nowMs, nextTimer = 0, statusCalls = 0, aborted = 0, uploadXhr = null;
  class ClockDate extends Date {
    constructor(...args) {super(...(args.length ? args : [now]));}
    static now() {return now;}
  }
  const elements = new Map(), timers = new Map(), storage = new Map();
  let workerStarted = Boolean(healthJobId), postCalls = 0, storedBeforeStart = null;
  function element(id) {
    if (!elements.has(id)) elements.set(id, {
      textContent: '', hidden: id === 'stopBtn', value: '', disabled: false, className: '',
      src: '', naturalWidth: 320, checked: false, open: false, listeners: {},
      lastChild: {textContent: ''}, classList: {
        toggle(name, active) {this[name] = active;},
        contains(name) {return Boolean(this[name]);}
      },
      addEventListener(name, callback) {this.listeners[name] = callback;},
      setAttribute(name, value) {this[name] = value;},
      querySelector(selector) {return selector === '[aria-pressed="true"]' ? this.children.find(child => child['aria-pressed'] === 'true') : null;},
      showModal() {this.open = true;}, close() {this.open = false;},
      focus() {context.document.activeElement = this;},
      children: [], replaceChildren(...children) {this.children = children;}, append() {}
    });
    return elements.get(id);
  }
  const confidenceChips = [10, 15, 20, 25, 30, 40, 50].map(value => {
    const chip = element(`confidenceChip${value}`);
    chip.dataset = {conf: String(value)};
    chip.classList.toggle('is-selected', value === 20);
    return chip;
  });
  const sourceTabs = ['ipwebcam', 'video', 'rtsp', 'webcam'].map(kind => {
    const tab = element(`tab-${kind}`);
    tab.dataset = {tab: kind};
    tab.setAttribute('aria-selected', String(kind === 'ipwebcam'));
    return tab;
  });
  const state = () => ({
    status, settings: {confidence, min_hits: 5}, frame: 5,
    event_count: 0, events: [], fall_confidence: 0, votes: 0, fps: 10,
    seconds: 0.5, total_frames: 0, label: 'Fake live camera', source_type: sourceType,
    job_id: 'a'.repeat(32), last_frame_at: now / 1000 - frameAge,
    fall_boxes: alert ? 1 : 0, alert, downloads, error, video_error: videoError
  });
  let respond = false;
  const context = vm.createContext({
    document: {
      getElementById: id => id === 'calendarDays' && calendarMarkup !== 'current' ? null : element(id),
      querySelector: selector => selector === '.calendar-days-grid' && calendarMarkup === 'legacy' ? element('legacyCalendarDays') : null,
      querySelectorAll: selector => selector === '[data-conf]' ? confidenceChips : selector === '[data-tab]' ? sourceTabs : [],
      createElement: () => element(Symbol())
    },
    localStorage: {
      getItem(key) {
        if (storageFailure === 'read') throw new Error('SecurityError');
        return storage.get(key) || null;
      },
      setItem(key, value) {
        if (storageFailure === 'write') throw new Error('QuotaExceededError');
        storage.set(key, value);
      },
      removeItem(key) {
        if (storageFailure === 'remove') throw new Error('SecurityError');
        storage.delete(key);
      }
    },
    window: {}, Date: ClockDate, AbortController,
    FormData: class {append() {}},
    XMLHttpRequest: class {
      constructor() {uploadXhr = this; this.upload = {}; this.aborted = false;}
      open() {} setRequestHeader() {} send() {}
      abort() {this.aborted = true; this.onabort?.();}
    },
    fetch: async (url, options = {}) => {
      if (url === '/api/health') return {ok: true, json: async () => ({device: 'TEST', model: 'TEST', active_job_id: healthJobId})};
      if (url === '/api/jobs') {
        postCalls++;
        storedBeforeStart = storage.get('fallMonitorJob');
        if (startRejected) return {ok: false, status: 400, json: async () => ({error: 'Cấu hình không hợp lệ'})};
        workerStarted = true;
        if (lostStartResponse) throw new TypeError('Failed to fetch');
        return {ok: true, json: async () => ({job_id: 'a'.repeat(32)})};
      }
      statusCalls++;
      if (!withJob && !workerStarted) return {ok: false, status: 404, json: async () => ({error: 'Phiên không tồn tại'})};
      if (statusOffline && !respond) throw new TypeError('Failed to fetch');
      if (statusCalls === 1 || respond || workerStarted) return {ok: true, json: async () => state()};
      return new Promise((resolve, reject) => options.signal?.addEventListener('abort', () => {
        aborted++;
        if (!ignoreAbort) reject(Object.assign(new Error('aborted'), {name: 'AbortError'}));
      }));
    },
    setTimeout: (callback, delay) => {
      const id = ++nextTimer; timers.set(id, {callback, at: now + delay}); return id;
    },
    clearTimeout: id => timers.delete(id),
    setInterval: (callback, delay) => {
      const id = ++nextTimer; timers.set(id, {callback, at: now + delay, interval: delay}); return id;
    },
    clearInterval: id => timers.delete(id)
  });
  const flush = () => new Promise(resolve => setImmediate(resolve));
  vm.runInContext(fs.readFileSync(path.join(__dirname, '../static/js/app.js'), 'utf8'), context);
  await flush();
  if (withJob) {
    element('streamImg').src = `/api/jobs/${'a'.repeat(32)}/stream`;
    vm.runInContext(`jobId='${'a'.repeat(32)}'; running=true; poll();`, context);
  }
  await flush();
  return {
    element, storage, aborted: () => aborted, statusCalls: () => statusCalls, postCalls: () => postCalls,
    uploadXhr: () => uploadXhr,
    storedBeforeStart: () => storedBeforeStart,
    evaluate(code) {return vm.runInContext(code, context);},
    async emit(id, event, data = {}) {
      await element(id).listeners[event]?.({target: element(id), preventDefault() {}, ...data});
      await flush();
    },
    selectSource() {
      vm.runInContext(`selected({source_id:'${'a'.repeat(32)}',label:'test',source_type:'webcam',width:320,height:180,snapshot:'data:image/jpeg;base64,test'});`, context);
      element('confidence').value = '20'; element('minHits').value = '5';
    },
    recover(nextStatus = 'running') {respond = true; status = nextStatus; frameAge = 0; downloads = status === 'finished';},
    async tick(milliseconds) {
      const end = now + milliseconds;
      while (true) {
        const next = [...timers].filter(([, timer]) => timer.at <= end).sort((a, b) => a[1].at - b[1].at)[0];
        if (!next) break;
        const [id, timer] = next;
        now = timer.at; timers.delete(id);
        if (timer.interval) timers.set(id, {...timer, at: now + timer.interval});
        timer.callback();
        await flush();
      }
      now = end;
      await flush();
    }
  };
}

test('hung status request times out, warns, and recovers', async () => {
  const app = await harness();
  assert.equal(app.element('systemText').textContent, 'Đang nhận diện');
  await app.tick(6000);
  assert.equal(app.aborted(), 1);
  assert.equal(app.element('systemText').textContent, 'Mất kết nối ứng dụng');
  assert.match(app.element('stageLabel').textContent, /MẤT KẾT NỐI/);
  app.recover();
  await app.tick(1500);
  assert.equal(app.element('systemText').textContent, 'Đang nhận diện');
});

test('watchdog warns even if a stalled fetch does not reject', async () => {
  const app = await harness({ignoreAbort: true});
  await app.tick(6500);
  assert.equal(app.element('systemText').textContent, 'Mất kết nối ứng dụng');
});

test('frame becomes stale while waiting for the next response', async () => {
  const app = await harness({ignoreAbort: true, frameAge: 4});
  await app.tick(2000);
  assert.equal(app.element('stageLabel').textContent, 'ĐANG CHỜ KHUNG MỚI');
  assert.equal(app.element('systemText').textContent, 'Đang chờ dữ liệu');
});

test('saving stays unavailable until the completed response arrives', async () => {
  const app = await harness({status: 'saving'});
  assert.equal(app.element('stageLabel').textContent, 'ĐANG LƯU');
  assert.match(app.element('signalTitle').textContent, /lưu kết quả/);
  assert.equal(app.element('downloads').hidden, true);
  assert.equal(app.element('startBtn').disabled, true);
  app.recover('finished');
  await app.tick(500);
  assert.equal(app.element('downloads').hidden, false);
  assert.equal(app.element('systemText').textContent, 'Phiên đã kết thúc');
});

test('IP Webcam remains a live source and recovers after a network timeout', async () => {
  const app = await harness({sourceType: 'ipwebcam'});
  assert.equal(app.element('sourceTag').textContent, 'IP WEBCAM · ĐIỆN THOẠI');
  assert.equal(app.element('stageLabel').textContent, 'TRỰC TIẾP');
  assert.equal(app.element('processingProgress').hidden, true);
  await app.tick(6000);
  assert.equal(app.element('systemText').textContent, 'Mất kết nối ứng dụng');
  app.recover();
  await app.tick(1500);
  assert.equal(app.element('stageLabel').textContent, 'TRỰC TIẾP');
  assert.equal(app.element('sourceTag').textContent, 'IP WEBCAM · ĐIỆN THOẠI');
});

test('live alert border clears on connection loss and returns on a fresh alert', async () => {
  const app = await harness({alert: true});
  assert.equal(app.element('videoStage').classList.contains('is-alert'), true);
  await app.tick(6000);
  assert.equal(app.element('videoStage').classList.contains('is-alert'), false);
  app.recover();
  await app.tick(1500);
  assert.equal(app.element('videoStage').classList.contains('is-alert'), true);
});

test('stale camera frame no longer shows a live alert border', async () => {
  const app = await harness({ignoreAbort: true, frameAge: 4, alert: true});
  assert.equal(app.element('videoStage').classList.contains('is-alert'), true);
  await app.tick(2000);
  assert.equal(app.element('videoStage').classList.contains('is-alert'), false);
});

test('partial results show the failure and retain verified downloads', async () => {
  const error = 'Video chưa xử lý đầy đủ: đọc được 6/24 khung.';
  const app = await harness({status: 'error', downloads: true, error});
  assert.equal(app.element('downloads').hidden, false);
  assert.match(app.element('downloadsTitle').textContent, /một phần/);
  assert.match(app.element('downloadsDetail').textContent, /6\/24/);
  assert.equal(app.element('dlVideo').hidden, false);
});

test('invalid recording hides only the video download', async () => {
  const error = 'Video kết quả chỉ đọc được 1/24 khung.';
  const app = await harness({status: 'error', downloads: true, error, videoError: error});
  assert.equal(app.element('downloads').hidden, false);
  assert.equal(app.element('dlVideo').hidden, true);
  assert.match(app.element('dlFrames').href, /download\/frames$/);
  assert.match(app.element('dlEvents').href, /download\/events$/);
  assert.match(app.element('downloadsDetail').textContent, /1\/24/);
});

test('lost start response recovers the existing job with one POST', async () => {
  const app = await harness({withJob: false, lostStartResponse: true});
  app.selectSource();
  await app.emit('startBtn', 'click');
  assert.equal(app.storedBeforeStart(), 'a'.repeat(32));
  assert.equal(app.postCalls(), 1);
  assert.ok(app.statusCalls() >= 2);
  assert.equal(app.element('stopBtn').hidden, false);
  assert.equal(app.evaluate('running'), true);
});

test('an uncertain start keeps the job ID and recovers when the API returns', async () => {
  const app = await harness({withJob: false, lostStartResponse: true, statusOffline: true});
  app.selectSource();
  await app.emit('startBtn', 'click');
  assert.equal(app.element('stopBtn').hidden, false);
  assert.equal(app.storage.get('fallMonitorJob'), 'a'.repeat(32));
  app.recover();
  await app.tick(1500);
  assert.equal(app.evaluate('running'), true);
  assert.equal(app.postCalls(), 1);
});

test('browser storage failures preserve source selection and job controls', async () => {
  for (const storageFailure of ['read', 'write', 'remove']) {
    const app = await harness({withJob: false, storageFailure});
    assert.equal(app.element('systemText').textContent, 'Sẵn sàng');
    app.selectSource();
    await app.emit('startBtn', 'click');
    assert.equal(app.postCalls(), 1);
    assert.ok(app.statusCalls() > 0);
    assert.equal(app.element('stopBtn').hidden, false);
    assert.equal(app.evaluate('running'), true);
  }
});

test('broken MJPEG stays offline during healthy polling and retries until an image loads', async () => {
  const app = await harness({alert: true});
  app.recover();
  app.element('streamImg').naturalWidth = 0;
  await app.emit('streamImg', 'error');
  assert.match(app.element('systemText').textContent, /luồng hình/);
  assert.equal(app.element('videoStage').classList.contains('is-alert'), false);
  const oldSource = app.element('streamImg').src;
  await app.tick(1600);
  assert.notEqual(app.element('streamImg').src, oldSource);
  assert.match(app.element('systemText').textContent, /luồng hình/);
  app.element('streamImg').naturalWidth = 320;
  await app.emit('streamImg', 'load');
  assert.equal(app.element('systemText').textContent, 'Đang nhận diện');
  assert.equal(app.element('videoStage').classList.contains('is-alert'), true);
});

test('event preview opens and closes the native modal dialog', async () => {
  const app = await harness();
  const template = fs.readFileSync(path.join(__dirname, '../templates/index.html'), 'utf8');
  assert.ok(/<dialog[^>]*id="snapshotLightbox"/.test(template), 'Event preview must use a native dialog');
  app.evaluate("openLightbox('/image.jpg', 'Ảnh ngã', 'Chi tiết')");
  assert.equal(app.element('snapshotLightbox').open, true);
  await app.emit('lightboxCloseBtn', 'click');
  assert.equal(app.element('snapshotLightbox').open, false);
});

test('a rejected start clears the pending ID and leaves controls usable', async () => {
  const app = await harness({withJob: false, startRejected: true});
  app.selectSource();
  await app.emit('startBtn', 'click');
  assert.equal(app.evaluate('running'), false);
  assert.equal(app.storage.has('fallMonitorJob'), false);
  assert.equal(app.element('startBtn').disabled, false);
  assert.equal(app.element('stopBtn').hidden, true);
  assert.match(app.element('errorBox').textContent, /Cấu hình không hợp lệ/);
});

test('reload restores the active server job when browser storage is unavailable', async () => {
  const app = await harness({withJob: false, storageFailure: 'read', healthJobId: 'a'.repeat(32)});
  assert.equal(app.evaluate('jobId'), 'a'.repeat(32));
  assert.equal(app.element('stopBtn').hidden, false);
  assert.equal(app.postCalls(), 0);
  assert.ok(app.statusCalls() > 0);
});

test('the image watchdog recovers MJPEG when the browser emits no error event', async () => {
  const app = await harness();
  app.recover();
  app.element('streamImg').naturalWidth = 0;
  const oldSource = app.element('streamImg').src;
  await app.tick(4000);
  assert.notEqual(app.element('streamImg').src, oldSource);
  assert.match(app.element('systemText').textContent, /luồng hình/);
  app.element('streamImg').naturalWidth = 320;
  await app.tick(1000);
  assert.equal(app.element('systemText').textContent, 'Đang nhận diện');
});

test('Tab and Shift+Tab stay between the dialog controls', async () => {
  const app = await harness();
  app.evaluate("openLightbox('/image.jpg', 'Ảnh ngã', 'Chi tiết')");
  app.element('lightboxCloseBtn').focus();
  await app.emit('snapshotLightbox', 'keydown', {key: 'Tab', shiftKey: true});
  assert.equal(app.evaluate("document.activeElement === $('lightboxOpenLink')"), true);
  await app.emit('snapshotLightbox', 'keydown', {key: 'Tab', shiftKey: false});
  assert.equal(app.evaluate("document.activeElement === $('lightboxCloseBtn')"), true);
});

test('stalled upload aborts and unlocks the form after one minute without progress', async () => {
  const app = await harness({withJob: false});
  app.selectSource();
  app.evaluate('upload({size: 100})');
  await app.tick(60000);
  assert.equal(app.uploadXhr().aborted, true);
  assert.equal(app.evaluate('busy'), false);
  assert.equal(app.element('sourceControls').disabled, false);
  assert.equal(app.element('uploadProgress').hidden, true);
  assert.match(app.element('errorBox').textContent, /60 giây/);
});

test('upload progress renews the deadline and external abort releases controls', async () => {
  const app = await harness({withJob: false});
  app.selectSource();
  app.evaluate('upload({size: 100})');
  for (let i = 1; i <= 4; i++) {
    await app.tick(30000);
    app.uploadXhr().upload.onprogress({lengthComputable: true, loaded: i, total: 5});
  }
  assert.equal(app.uploadXhr().aborted, false, 'Active uploads may take longer than a minute');
  app.uploadXhr().abort();
  await app.tick(0);
  assert.equal(app.evaluate('busy'), false);
  assert.equal(app.element('uploadProgress').hidden, true);
  assert.match(app.element('errorBox').textContent, /hủy/);
});

test('calendar has valid month lengths and moves forward across the year boundary', async () => {
  const app = await harness({withJob: false, nowMs: new Date(2026, 10, 10).getTime()});
  const days = () => app.element('calendarDays').children.filter(day => !day.disabled);
  assert.equal(days().length, 30);
  assert.equal(app.element('calendarDays').children[0].textContent, '1', 'November starts on Sunday');
  for (const [month, count] of [['Dec 2026', 31], ['Jan 2027', 31], ['Feb 2027', 28]]) {
    await app.emit('calNextBtn', 'click');
    assert.equal(app.element('calMonthLabel').textContent, month);
    assert.equal(days().length, count);
  }
  await app.emit('calPrevBtn', 'click');
  assert.equal(app.element('calMonthLabel').textContent, 'Jan 2027');
  days()[30].listeners.click();
  assert.match(app.element('slotCardSub').textContent, /31/);
  assert.equal(days()[30]['aria-pressed'], 'true');
  assert.equal(app.evaluate('document.activeElement'), days()[30]);
});

test('calendar includes February 29 only in leap years', async () => {
  const app = await harness({withJob: false, nowMs: new Date(2024, 1, 10).getTime()});
  const days = app.element('calendarDays').children.filter(day => !day.disabled);
  assert.equal(days.length, 29);
  assert.equal(days.at(-1).textContent, '29');
});

test('successful upload clears the deadline and keeps the selected source usable', async () => {
  const app = await harness({withJob: false});
  app.evaluate('upload({size: 100})');
  const xhr = app.uploadXhr();
  xhr.status = 200;
  xhr.responseText = JSON.stringify({source_id: 'b'.repeat(32), source_type: 'video', label: 'test.mp4',
                                    width: 160, height: 120, snapshot: 'data:image/jpeg;base64,test'});
  xhr.onload();
  await app.tick(60000);
  assert.equal(xhr.aborted, false);
  assert.equal(app.evaluate('busy'), false);
  assert.equal(app.element('startBtn').disabled, false);
  assert.equal(app.element('uploadProgress').hidden, true);
  assert.equal(app.element('errorBox').hidden, true);
});

test('legacy or absent calendar markup cannot disable upload and camera controls', async () => {
  for (const calendarMarkup of ['legacy', 'none']) {
    const app = await harness({withJob: false, calendarMarkup, nowMs: new Date(2026, 10, 11).getTime()});
    for (const [id, event] of [['chooseFile', 'click'], ['videoInput', 'change'],
                               ['connectIpWebcam', 'click'], ['connectRtsp', 'click'], ['connectWebcam', 'click']]) {
      assert.equal(typeof app.element(id).listeners[event], 'function', `${id} must work with ${calendarMarkup} markup`);
    }
    if (calendarMarkup === 'legacy') {
      assert.equal(app.element('legacyCalendarDays').children.filter(day => !day.disabled).length, 30);
    }
  }
});

test('restored confidence selects the same quick threshold as the slider', async () => {
  const app = await harness({confidence: 0.5});
  assert.equal(Number(app.element('confidence').value), 50);
  assert.equal(app.element('confidenceValue').value, '50%');
  assert.equal(app.element('confidenceChip50').classList.contains('is-selected'), true);
  assert.equal(app.element('confidenceChip20').classList.contains('is-selected'), false);
});

test('restoring a video session selects its source tab once', async () => {
  const app = await harness({sourceType: 'video'});
  assert.equal(app.element('tab-video')['aria-selected'], 'true');
  assert.equal(app.element('tab-ipwebcam')['aria-selected'], 'false');
  assert.equal(app.element('panel-video').hidden, false);
  app.evaluate("switchTab($('tab-rtsp')); render(monitorState);");
  assert.equal(app.element('tab-rtsp')['aria-selected'], 'true');
});
