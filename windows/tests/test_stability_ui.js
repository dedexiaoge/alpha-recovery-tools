// No Electron process or devices: exercise the exclusive-worker UI contract in a VM.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const script = fs.readFileSync(require('node:path').join(__dirname, '../app/stability.js'), 'utf8');
function fixture() {
  const nodes = new Map();
  const byId = id => {
    if (!nodes.has(id)) nodes.set(id, { hidden: true, disabled: true, dataset: {},
      textContent: '', className: '', addEventListener(name, fn) { this[name] = fn; } });
    return nodes.get(id);
  };
  let resolve, calls = 0, stopCalls = 0, listener, tick;
  const state = { busy: false };
  const context = { window: { camera: {
    onProgress(fn) { listener = fn; },
    async stopStability() { stopCalls++; }
  } }, state, byId,
    setText(id, text) { byId(id).dataset.sourceText = text; byId(id).textContent = text; },
    status() {}, connectionCameraModel: () => 'ILCE-7M4', cxd90045StorageModel: () => false,
    setInterval(fn) { tick = fn; return 1; }, clearInterval() { tick = null; },
    run(request, resultId) {
      calls++; state.busy = true;
      assert.deepEqual(JSON.parse(JSON.stringify(request)), { action: 'connection_stability', camera_model: 'ILCE-7M4' });
      assert.equal(resultId, 'stabilityResult');
      for (const id of ['startStability', 'stopStability', 'checkConnection']) byId(id).disabled = true;
      return new Promise(done => { resolve = result => {
        state.busy = false;
        for (const id of ['startStability', 'stopStability', 'checkConnection']) byId(id).disabled = false;
        done(result);
      }; });
    }
  };
  vm.runInNewContext(script, context);
  return { api: context.window.connectionStability, byId, state,
    event(event) { listener({ stage: 'connection_stability', ...event }); },
    finish(result) { resolve(result); }, calls: () => calls, stops: () => stopCalls, tick: () => tick };
}
(async () => {
  const f = fixture();
  assert.equal(f.calls(), 0, 'loading the page never starts a test');
  const pending = f.api.start();
  assert.equal(f.calls(), 1);
  assert.equal(f.byId('stopStability').disabled, false);
  assert.equal(f.byId('checkConnection').disabled, true);
  await f.api.start();
  assert.equal(f.calls(), 1, 'repeated starts cannot run concurrent workers');
  f.event({ phase: 'session_rebuild', elapsed_seconds: 256, samples_count: 51,
    usb1_failures: 0, data_failures: 0, expected_rebuilds: 1, last_control: true, last_data: true });
  assert.match(f.byId('stabilityTimer').textContent, /04:16/);
  assert.match(f.byId('stabilityPhase').textContent, /重建/);
  assert.match(f.byId('stabilityCounts').textContent, /检查次数：51/);
  f.finish({ status: 'VERIFIED', elapsed_seconds: 300 });
  await pending;
  assert.match(f.byId('stabilityResult').className, /stability-success/);
  assert.equal(f.byId('stabilityTimer').textContent, '已用时间 05:00 / 05:00');
  assert.equal(f.byId('stopStability').hidden, true);
  assert.equal(f.tick(), null);

  const cancelled = f.api.start();
  await f.api.stop();
  assert.equal(f.stops(), 1);
  assert.equal(f.byId('stopStability').disabled, true);
  assert.match(f.byId('stabilityPhase').textContent, /正在停止/);
  f.finish({ status: 'CANCELLED', elapsed_seconds: 5 });
  await cancelled;
  assert.match(f.byId('stabilityResult').textContent, /未完成稳定性验证/);
  assert.match(f.byId('stabilityResult').className, /stability-warning/);

  const failure = f.api.start();
  f.event({ phase: 'sampling', elapsed_seconds: 10, usb1_failures: 1, data_failures: 2 });
  f.finish({ status: 'INCOMPLETE', elapsed_seconds: 11, summary: 'fixture disconnect' });
  await failure;
  assert.match(f.byId('stabilityResult').className, /stability-error/);
  assert.match(f.byId('stabilityResult').textContent, /fixture disconnect/);
  assert.match(f.byId('stabilityCounts').textContent, /RP2040 异常：1/);
  assert.match(f.byId('stabilityCounts').textContent, /DATA 异常：2/);
  console.log('stability UI: start/exclusivity, progress, success, stop and failure passed');
})().catch(error => { console.error(error); process.exitCode = 1; });
