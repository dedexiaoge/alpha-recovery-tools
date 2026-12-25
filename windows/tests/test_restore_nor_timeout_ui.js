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
    if (!nodes.has(id)) nodes.set(id, { id, hidden: false, checked: true, disabled: false,
      dataset: {}, textContent: '', className: '', classList: {
        names: new Set(), add(name) { this.names.add(name); }, remove(name) { this.names.delete(name); },
        contains(name) { return this.names.has(name); } }, addEventListener() {} });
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
    '\nwindow.test = { state, startRestore, norWaitTimeoutText };', context);
  const api = context.window.test;
  Object.assign(api.state, { page: 'restore', controlVerified: true, restoreTarget: 'C:\\Backup\\snapshot' });
  return { api, node, requests, stages, translate: context.window.localization.translate };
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
    if (language === 'en') {
      assert.match(message, /Part 1: Storage restore is complete and verified/);
      assert.match(message, /result remains unconfirmed/);
      assert.match(message, /check its functions and body firmware version/);
      assert.match(message, /the recovery was successful/);
      assert.match(message, /If the functions or body firmware version are not correct/);
      assert.match(message, /\n\nTurn the camera on/);
      assert.match(message, /Disconnect all USB/);
      assert.match(message, /remove the battery, and wait 1 minute/);
      assert.match(message, /immediately click/);
      assert.match(message, /same backup selected/);
      assert.match(message, /backup and the logs from this attempt have been retained/);
      assert.doesNotMatch(message, /[\u4e00-\u9fff]/);
      assert.match(f.stages[0], /maximum wait is 5 minutes/);
    } else {
      assert.match(message, /第一部分：存储恢复已完成并验证/);
      assert.match(message, /结果尚未确认/);
      assert.match(message, /请开机检查相机功能和机身版本/);
      assert.match(message, /就表示恢复成功/);
      assert.match(message, /如果功能或机身版本不正常/);
      assert.match(message, /\n\n请开机检查/);
      assert.match(message, /所有 USB/);
      assert.match(message, /取出电池，等待 1 分钟/);
      assert.match(message, /立即点击/);
      assert.match(message, /旧任务已解除阻塞/);
      assert.match(message, /备份和本次日志均已保留/);
    }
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
  assert.match(css, /#restoreResult\.nor-timeout-guidance\{color:#b91c1c;font-weight:600;line-height:1\.8/);
  console.log('NOR timeout UI: bilingual guidance, strict qualification, target retained, new-task restart, ordinary failure and success passed');
})().catch(error => { console.error(error); process.exitCode = 1; });
