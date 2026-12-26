// Device-free test: the Windows connection check shows an animated spinner
// throughout the long M3 paired RAM entry and hides it when the check ends.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const renderer = fs.readFileSync(path.join(__dirname, '../app/renderer.js'), 'utf8');
const html = fs.readFileSync(path.join(__dirname, '../app/index.html'), 'utf8');

assert.match(html, /id="connectionProgress" class="restore-stage" role="status" hidden><span class="spinner" aria-hidden="true"><\/span><span id="connectionProgressText">正在检查连接…<\/span><\/div>/);
assert.ok(fs.readFileSync(path.join(__dirname, '../app/i18n.js'), 'utf8').includes("'正在检查连接…': 'Checking connection…'"), 'the new progress text has an English translation');

(async () => {
  const nodes = new Map();
  const node = id => {
    if (!nodes.has(id)) nodes.set(id, { id, hidden: false, disabled: false, dataset: {}, textContent: '' });
    return nodes.get(id);
  };
  const requests = [];
  let resolveRun;
  const context = vm.createContext({
    console, Promise, setTimeout, clearTimeout,
    state: { busy: false, controlVerified: false, boot0: null },
    byId: node,
    setText(id, text) { const element = node(id); element.dataset.sourceText = text == null ? '' : String(text); element.textContent = element.dataset.sourceText; },
    taskText: () => '连接检查结果',
    connectionCameraModel: () => 'ILCE-7M3',
    cxd90045StorageModel: () => true,
    window: {
      camera: { fastbootDriverStatus: async () => 'absent' },
      localization: { translate: text => text }
    },
    run(request) {
      requests.push(request);
      return new Promise(resolve => { resolveRun = resolve; });
    }
  });
  const start = renderer.indexOf('async function checkConnection(');
  const end = renderer.indexOf("bind('checkConnection'", start);
  vm.runInContext(renderer.slice(start, end), context);

  node('connectionProgress').hidden = true; // as in the HTML: initially hidden
  assert.equal(node('connectionProgress').hidden, true);
  const pending = context.checkConnection(false);
  await new Promise(r => setTimeout(r, 0));
  assert.equal(node('connectionProgress').hidden, false, 'spinner is visible while the check is pending');
  assert.match(node('connectionProgressText').textContent, /正在检查连接/);
  assert.deepEqual(JSON.parse(JSON.stringify(requests)), [
    { action: 'connection_enter_ram', confirmed: true, camera_model: 'ILCE-7M3' }
  ], 'the spinner wraps the M3 paired RAM entry request');
  resolveRun({ status: 'READY', control: { status: 'READY' }, data: { status: 'READY' }, current_mode: 'FASTBOOT' });
  await pending;
  assert.equal(node('connectionProgress').hidden, true, 'spinner hides when the check completes');
  console.log('Connection spinner: visible during M3 check, hidden on completion');
})().catch(error => { console.error(error); process.exitCode = 1; });
