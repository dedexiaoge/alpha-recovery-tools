// Device-free renderer tests for NOR host-wait timeout and fresh-task recovery.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const renderer = fs.readFileSync(path.join(__dirname, '../app/renderer.js'), 'utf8');
const i18n = fs.readFileSync(path.join(__dirname, '../app/i18n.js'), 'utf8');
const timeout = { status: 'INCOMPLETE', emmc_status: 'VERIFIED', nor_status: 'WAIT_TIMEOUT',
  nor_wait_timeout: true, task_blocker_retired: true, success_with_skips: true,
  skipped_regions: [{ name: 'cp-nor' }], summary: 'fixture wait expired' };
function fixture(language, result = timeout) {
  const nodes = new Map(), requests = [], stages = [];
  const node = id => {
    if (!nodes.has(id)) {
      const value = { id, hidden: false, checked: true, disabled: false,
        dataset: {}, textContent: '', className: '', classList: {
          names: new Set(), add(name) { this.names.add(name); }, remove(name) { this.names.delete(name); },
          contains(name) { return this.names.has(name); } }, addEventListener() {} };
      Object.defineProperty(value, 'innerHTML', {
        get() { return this._html || ''; },
        set(html) { this._html = String(html); this.textContent = this._html.replace(/<[^>]*>/g, ''); },
      });
      nodes.set(id, value);
    }
    return nodes.get(id);
  };
  let progress;
  const context = vm.createContext({ console, Date, Math, Number, String, Set, Promise,
    NodeFilter: { SHOW_TEXT: 4 }, localStorage: { getItem: () => language, setItem() {} },
    document: { body: {}, documentElement: {}, getElementById: node, querySelectorAll: () => [],
      createTreeWalker: () => ({ nextNode: () => false }) },
    updateTimers() {}, window: { camera: {
      onProgress(fn) { progress = fn; }, async readLogs() { return ''; },
      async run(request) {
        requests.push(request);
        if (request.action === 'prepare') {
          assert.equal(node('restoreResult').classList.contains('nor-timeout-guidance'), false);
          return { status: 'READY', summary: 'fixture prepared' };
        }
        if (request.action === 'restore_run') {
          progress({ stage: 'restore_nor_wait', elapsed_seconds: 300 });
          stages.push(node('restoreStageText').textContent);
          assert.equal(node('restoreStage').hidden, false, 'NOR waiting uses phase spinner');
          assert.equal(node('restoreWrite').hidden, true, 'NOR waiting has no invented write progress');
          return result;
        }
        throw new Error('Unexpected device request: ' + request.action);
      }
    } }
  });
  vm.runInContext(i18n, context);
  vm.runInContext(renderer.slice(0, renderer.indexOf('function bind(')) +
    '\nfunction storageModelSupported(){return true} function cxd90045StorageModel(){return false}' +
    '\nfunction connectionCameraModel(){return "ILCE-7M4"} function usbRecovery(){return false}' +
    '\nwindow.test = { state, startRestore, norWaitTimeoutText };', context);
  const api = context.window.test;
  Object.assign(api.state, { page: 'restore', controlVerified: true, restoreTarget: 'C:\\Backup\\snapshot' });
  return { api, node, requests, stages, translate: context.window.localization.translate,
    localization: context.window.localization };
}
(async () => {
  for (const language of ['zh', 'en']) {
    const f = fixture(language);
    await f.api.startRestore();
    const message = f.node('restoreResult').textContent;
    assert.equal(f.api.state.restoreTarget, 'C:\\Backup\\snapshot', 'selected backup survives timeout');
    assert.equal(f.api.state.busy, false);
    assert.equal(f.api.state.restoreFailure, true, 'NOR timeout is never total success');
    assert.equal(f.node('startRestore').disabled, false);
    assert.equal(f.node('restoreResult').classList.contains('nor-timeout-guidance'), true);
    assert.match(f.node('status').className, /warning/);
    assert.equal(f.requests.length, 2, 'timeout display sends no cleanup or device commands');
    const html = f.node('restoreResult').innerHTML;
    assert.match(html, /<strong>.*<\/strong>/);
    assert.ok(!message.includes('**'), 'bold markers are rendered, not literal');
    if (language === 'en') {
      assert.match(message, /eMMC storage restore is complete and verified/);
      assert.match(message, /shows eMMC restored but NOR not restored, that is normal/);
      assert.match(message, /Cold-start the camera \(battery-out boot\)/);
      assert.match(message, /remove the battery, wait 15 seconds/);
      assert.match(message, /check the system software version in the camera menu yourself/);
      assert.match(message, /Only if the system version is still incorrect or the camera behaves abnormally/);
      assert.match(message, /same backup/);
      assert.match(html, /<strong>Cold-start the camera \(battery-out boot\):.*<\/strong>/);
      assert.doesNotMatch(message, /[\u4e00-\u9fff]/);
      assert.match(f.stages[0], /maximum wait is 5 minutes/);
    } else {
      assert.match(message, /eMMC 存储恢复已完成并验证/);
      assert.match(message, /eMMC 已恢复、NOR 未恢复，这是正常现象/);
      assert.match(message, /请冷启动相机（拔电池启动）/);
      assert.match(message, /所有 USB/);
      assert.match(message, /取出电池，等待 15 秒/);
      assert.match(message, /自行在相机菜单中检查系统版本/);
      assert.match(message, /只有冷启动后系统版本仍不正确或功能异常/);
      assert.match(html, /<strong>请冷启动相机（拔电池启动）：.*<\/strong>/);
    }
    f.localization.applyLanguage(language === 'en' ? 'zh' : 'en');
    assert.match(f.node('restoreResult').innerHTML, /<strong>/,
      'language switch keeps the bold paragraph markup');
    const firstJob = f.requests[1].job_dir;
    await f.api.startRestore();
    assert.notEqual(f.requests[3].job_dir, firstJob, 'starting again creates a new restore task');
    assert.equal(f.requests[2].inputs.target_snapshot, 'C:\\Backup\\snapshot');
    assert.deepEqual(f.requests.map(r => r.action), ['prepare', 'restore_run', 'prepare', 'restore_run']);
    for (const key of ['nor_wait_timeout', 'emmc_status', 'nor_status', 'task_blocker_retired']) {
      const missing = { ...timeout }; delete missing[key];
      assert.equal(f.api.norWaitTimeoutText(missing), null, 'no partial-success claim without ' + key);
    }
  }
  for (const norStatus of ['INCOMPLETE', 'UNKNOWN', 'NOT_STARTED']) {
    const norResult = { status: norStatus === 'UNKNOWN' ? 'UNKNOWN_AFTER_WRITE' : 'INCOMPLETE',
      emmc_status: 'VERIFIED', nor_status: norStatus, success_with_skips: true,
      skipped_regions: [{ name: 'cp-nor' }] };
    const f = fixture('en', norResult);
    assert.ok(f.api.norWaitTimeoutText(norResult), 'cold-start guidance for NOR ' + norStatus);
    await f.api.startRestore();
    assert.match(f.node('restoreResult').textContent, /eMMC storage restore is complete and verified/);
    assert.equal(f.node('restoreResult').classList.contains('nor-timeout-guidance'), true);
    assert.match(f.node('status').className, /warning/);
    assert.equal(f.api.state.restoreFailure, true);
  }
  assert.equal(fixture('en').api.norWaitTimeoutText({ ...timeout, emmc_status: 'INCOMPLETE' }), null);
  const failed = fixture('en', { status: 'INCOMPLETE', summary: 'unrelated error' });
  await failed.api.startRestore();
  assert.doesNotMatch(failed.node('restoreResult').textContent, /Part 1|previous task no longer blocks/);
  const success = fixture('en', { status: 'VERIFIED', nor_status: 'VERIFIED', summary: 'verified' });
  await success.api.startRestore();
  assert.match(success.node('restoreResult').textContent, /Storage restore and startup data rebuild verified/);
  assert.equal(success.api.state.restoreFailure, false);
  assert.equal(success.node('restoreResult').classList.contains('nor-timeout-guidance'), false);
  assert.equal(failed.node('restoreResult').classList.contains('nor-timeout-guidance'), false);
  const css = fs.readFileSync(path.join(__dirname, '../app/style.css'), 'utf8');
  assert.match(css, /#restoreResult\.nor-timeout-guidance\{color:#1f2937;font-weight:500;line-height:1\.8/);
  console.log('NOR timeout UI: bilingual guidance, strict qualification, target retained, new-task restart, ordinary failure and success passed');
})().catch(error => { console.error(error); process.exitCode = 1; });
