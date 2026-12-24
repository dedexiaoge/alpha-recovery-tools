// This opt-in test shares the normal exclusive worker route; it never starts on navigation.
(() => {
  const test = { active: false, stopping: false, started: 0, elapsed: 0, updated: 0,
    samples_count: 0, usb1_failures: 0, data_failures: 0, expected_rebuilds: 0 };
  const number = value => Number.isFinite(Number(value)) ? Math.max(0, Number(value)) : 0;
  const time = seconds => `${Math.floor(seconds / 60).toString().padStart(2, '0')}:${Math.floor(seconds % 60).toString().padStart(2, '0')}`;
  const phaseText = phase => ({
    starting: '正在建立临时 RAM 恢复连接…',
    initial_entry: '正在建立临时 RAM 恢复连接…',
    expected_reentry: '正在重建正常到期的 Fastboot 会话…',
    unexpected_reentry: '正在重连并检查连接状态…',
    connecting: '正在建立临时 RAM 恢复连接…',
    session_entry: '正在建立临时 RAM 恢复连接…',
    session_rebuild: '正在重建正常到期的 Fastboot 会话…',
    reconnecting: '正在重连并检查连接状态…',
    sampling: '正在检查 RP2040 和 DATA 连接…'
  }[phase] || '正在检查 RP2040 和 DATA 连接…');
  function render() {
    const elapsed = test.elapsed + (test.active && test.updated ? (Date.now() - test.updated) / 1000 : 0);
    setText('stabilityTimer', `已用时间 ${time(elapsed)} / 05:00`);
    byId('stabilityProgress').value = Math.min(300, elapsed);
    setText('stabilityCounts', `检查次数：${test.samples_count} · RP2040 异常：${test.usb1_failures}\nDATA 异常：${test.data_failures} · 正常 Fastboot 重建：${test.expected_rebuilds}`);
  }
  function merge(event) {
    for (const key of ['samples_count', 'usb1_failures', 'data_failures', 'expected_rebuilds'])
      if (event[key] != null) test[key] = number(event[key]);
    if (event.elapsed_seconds != null) {
      test.elapsed = number(event.elapsed_seconds);
      test.updated = Date.now();
    }
  }
  function lastCheck(name, result) {
    if (result == null) return `${name}：尚未检查`;
    const code = typeof result === 'object' ? result.status : result;
    const healthy = result === true || result?.ok === true ||
      ['READY', 'VERIFIED', 'ALREADY_INSTALLED', 'present', 'healthy', 'ok', 'fastboot'].includes(code);
    return `${name}：${healthy ? '正常' : '异常'}`;
  }
  function handleProgress(event) {
    if (!test.active || event.stage !== 'connection_stability') return;
    merge(event);
    setText('stabilityPhase', test.stopping ? '正在停止测试，等待当前检查结束…' : phaseText(event.phase));
    if ('last_control' in event || 'last_data' in event)
      setText('stabilityLast', `最近检查：${lastCheck('RP2040', event.last_control)} · ${lastCheck('DATA', event.last_data)}`);
    render();
    status(test.stopping ? '正在停止测试，等待当前检查结束…' : '连接稳定性测试运行中');
  }
  async function start() {
    if (state.busy || test.active) return;
    Object.assign(test, { active: true, stopping: false, started: Date.now(), elapsed: 0,
      updated: Date.now(), samples_count: 0, usb1_failures: 0, data_failures: 0, expected_rebuilds: 0 });
    byId('stabilityPanel').hidden = false;
    byId('stabilitySpinner').hidden = false;
    byId('stopStability').hidden = false;
    byId('stabilityResult').className = 'result';
    setText('stabilityResult', '');
    setText('stabilityLast', '');
    setText('stabilityPhase', '正在建立临时 RAM 恢复连接…');
    render();
    const clock = setInterval(render, 1000);
    try {
      // run disables all operation buttons synchronously. Only cancellation is available.
      const stabilityRequest = { action: 'connection_stability', camera_model: connectionCameraModel() };
      if (connectionCameraModel() === 'ILCE-7RM3' && state.boot0) stabilityRequest.boot0 = state.boot0;
      const pending = run(stabilityRequest, 'stabilityResult');
      byId('stopStability').disabled = false;
      const result = await pending;
      merge(result || {});
      if (!result?.elapsed_seconds) test.elapsed += (Date.now() - test.updated) / 1000;
      const passed = result?.status === 'VERIFIED' && !test.usb1_failures && !test.data_failures;
      const cancelled = result?.status === 'CANCELLED';
      const label = cancelled ? '测试已停止，未完成稳定性验证。' : passed ?
        '连接稳定性测试已完成，未发现异常。' : result ?
        '连接稳定性测试未通过，请查看异常计数和日志。' : '测试未完成，请查看日志中的具体原因。';
      // Preserve a worker exception already rendered by run, rather than hiding its cause.
      const detail = result?.summary || (result?.errors || []).slice(-3)
        .map(error => [error.channel || error.phase, error.message || error.error].filter(Boolean).join(': ')).join('\n') ||
        (!result ? byId('stabilityResult').dataset.sourceText : '');
      setText('stabilityResult', label + (passed ? '' : detail ? '\n原因：' + detail : '') +
        (result?.next_action ? '\n' + result.next_action : ''));
      byId('stabilityResult').className = `result ${passed ? 'stability-success' : cancelled ? 'stability-warning' : 'stability-error'}`;
      status(label, passed ? 'success' : cancelled ? 'warning' : 'error');
    } finally {
      test.active = false;
      clearInterval(clock);
      byId('stopStability').disabled = true;
      byId('stopStability').hidden = true;
      byId('stabilitySpinner').hidden = true;
      setText('stabilityPhase', '连接稳定性测试已结束');
      render();
    }
  }
  async function stop() {
    if (!test.active || test.stopping) return;
    test.stopping = true;
    byId('stopStability').disabled = true;
    setText('stabilityPhase', '正在停止测试，等待当前检查结束…');
    try {
      await window.camera.stopStability();
    } catch (error) {
      if (!test.active) return;
      test.stopping = false;
      byId('stopStability').disabled = false;
      setText('stabilityResult', '未完成：' + (error.message || String(error)));
    }
  }
  byId('startStability').addEventListener('click', start);
  byId('stopStability').addEventListener('click', stop);
  window.camera.onProgress(handleProgress);
  window.connectionStability = { start, stop, handleProgress };
})();
