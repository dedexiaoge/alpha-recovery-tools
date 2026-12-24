"""Opt-in, read-only connection sampling using the existing guarded RAM route."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import time
import traceback

from .write_transaction import durable_json
from .task_backend import CONNECTION_PAYLOAD_SHA256
from . import ram_payloads as ram

DURATION_SECONDS = 300
INTERVAL_SECONDS = 5
EXPECTED_EXPIRY_WINDOW = (230, 280)
MAX_UNEXPECTED_RECOVERIES = 2


def _error(exc):
    return {'type': type(exc).__name__, 'message': str(exc),
            'errno': getattr(exc, 'errno', None), 'winerror': getattr(exc, 'winerror', None),
            'traceback': ''.join(traceback.format_exception(type(exc), exc, exc.__traceback__))}


def run(backend, receipt_path: Path, *, stop_requested=lambda: False, progress=None,
        camera_model='ILCE-7M4', boot0=None, monotonic=time.monotonic, sleep=time.sleep,
        duration_seconds=DURATION_SECONDS, interval_seconds=INTERVAL_SECONDS):
    """Never write storage or reboot to ordinary mode; close handles between probes.

    A fresh guarded entry gives session age. Only a loss in its expiry window,
    with healthy control and successful guarded reentry plus short-read probe,
    is expected. USB1 failures always count, independently of DATA failures.
    """
    if duration_seconds <= 0 or interval_seconds <= 0:
        raise ValueError('Positive stability duration and sample interval required')
    paired = ram.uses_pair(camera_model)
    start = monotonic()
    receipt_path = Path(receipt_path)
    report = {'schema': 'connection-stability-v1', 'kind': 'connection_stability',
              'started_utc': datetime.now(timezone.utc).isoformat(),
              'duration_seconds': duration_seconds, 'interval_seconds': interval_seconds,
              'camera_model': camera_model, 'status': 'RUNNING', 'samples': [], 'steps': [],
              'samples_count': 0, 'usb1_failures': 0, 'data_failures': 0,
              'expected_rebuilds': 0, 'unexpected_recovery_attempts': 0,
              'last_control': None, 'last_data': None, 'errors': [], 'warnings': [],
              'normal_return_handled': True, 'current_mode': 'UNKNOWN',
              'receipt_path': str(receipt_path)}
    session_started = None
    cancelled = False
    last_expected_attempt_session = None
    session_had_unexpected_data_failure = False

    def elapsed():
        return max(0, monotonic() - start)

    def stopped():
        nonlocal cancelled
        cancelled = bool(stop_requested())
        return cancelled

    def publish(phase, message):
        report['phase'] = phase
        report['elapsed_seconds'] = round(elapsed(), 3)
        report['message'] = message
        durable_json(receipt_path, report)
        if progress is not None:
            event = {key: report[key] for key in (
                'phase', 'elapsed_seconds', 'duration_seconds', 'samples_count',
                'usb1_failures', 'data_failures', 'expected_rebuilds',
                'last_control', 'last_data', 'message', 'errors')}
            event['stage'] = 'connection_stability'
            try:
                progress(event)
            except Exception:
                pass  # A disconnected UI must not interrupt a guarded upload.

    def probe(phase):
        try:
            result = backend.connection_probe(camera_model=camera_model)
        except Exception as exc:
            detail = _error(exc)
            report['errors'].append({'phase': phase, **detail})
            # An unseparated probe exception cannot prove either channel ready.
            result = {'control': {'status': 'ERROR', 'message': str(exc)},
                      'data': {'status': 'ERROR', 'message': 'Probe did not complete'}}
        control, data = result.get('control', {}), result.get('data', {})
        report['last_control'], report['last_data'] = control, data
        report['current_mode'] = 'FASTBOOT' if data.get('status') == 'READY' else 'UNKNOWN'
        step = {'phase': phase, 'elapsed_seconds': round(elapsed(), 3),
                'control': control, 'data': data}
        report['steps'].append(step)
        if control.get('status') != 'READY':
            report['usb1_failures'] += 1
            report['errors'].append({'phase': phase, 'channel': 'USB1',
                                     'status': control.get('status'), 'message': control.get('message')})
        return control, data, step

    def enter(phase):
        nonlocal session_started, session_had_unexpected_data_failure
        if stopped():
            return False
        entry_started = monotonic()  # Age measured from start of the reset/upload.
        publish(phase, 'Entering a fresh guarded RAM Fastboot session')
        report['current_mode'] = 'UNKNOWN'
        pins = ram.pair_metadata(camera_model) if paired else {'payload_sha256': CONNECTION_PAYLOAD_SHA256}
        task = {'inputs': {'camera_model': camera_model}, **pins}
        if boot0:
            task['inputs']['boot0'] = boot0
        port = (report['last_control'] or {}).get('port')
        if port:
            task['inputs']['port'] = port
        def entry_progress(event):
            report['steps'].append({'phase': phase, 'elapsed_seconds': round(elapsed(), 3),
                                    'operation': event})
            try:
                publish(phase, event.get('message', 'Guarded RAM entry in progress'))
            except Exception as exc:
                # Diagnostic disk/UI failure must not stop a partially uploaded
                # RAM payload. Report it at the next safe boundary instead.
                report['warnings'].append({'phase': phase, **_error(exc)})

        try:
            # _transport enforces the native-writer blockers before any reset.
            with backend._transport(task, entry_progress, force_bridge=True) as transport:
                transport.verify_product()
        except Exception as exc:
            report['errors'].append({'phase': phase, **_error(exc)})
            report['current_mode'] = 'UNKNOWN'
            return False
        if stopped():
            return False
        control, data, _ = probe(phase + '_probe')
        ready = control.get('status') == data.get('status') == 'READY'
        if ready:
            session_started = entry_started
            session_had_unexpected_data_failure = False
        return ready

    def finish():
        report['elapsed_seconds'] = round(elapsed(), 3)
        completed = elapsed() >= duration_seconds
        report['status'] = ('CANCELLED' if cancelled else 'VERIFIED' if completed and
                            report['usb1_failures'] == report['data_failures'] == 0 else 'INCOMPLETE')
        report['finished_utc'] = datetime.now(timezone.utc).isoformat()
        report['next_action'] = ('Connection check stopped at a safe boundary; RAM mode was not exited.'
                                 if cancelled else 'RAM mode was left active; choose a camera operation.'
                                 if report['current_mode'] == 'FASTBOOT' else
                                 'Check the recorded USB1/DATA failures and camera connections before another operation.')
        publish('finished', 'Connection stability check ' + report['status'].lower())
        return report

    publish('starting', 'Checking RP2040 control before guarded RAM entry')
    if stopped():
        return finish()
    control, _, _ = probe('initial_control')
    if stopped():
        return finish()
    if control.get('status') != 'READY':
        return finish()
    if not enter('initial_entry'):
        if not cancelled:
            report['data_failures'] += 1
        return finish()
    # Include a zero-age sample, then sample on the five-second cadence. Time
    # spent in probes/upload counts toward the five-minute wall-clock duration.
    next_sample = monotonic()
    while True:
        if stopped():
            return finish()
        if monotonic() < next_sample:
            sleep(min(next_sample - monotonic(), 0.25))
            continue
        control, data, step = probe('sampling')
        report['samples_count'] += 1
        step['session_age_seconds'] = round(monotonic() - session_started, 3)
        report['samples'].append(step)
        if stopped():
            return finish()
        if data.get('status') != 'READY':
            age = monotonic() - session_started
            # Paired stage2 runs its own keepalive at entry. Do not classify a
            # loss as the historical ARM64 watchdog expiry on that route.
            expected_candidate = (not paired and control.get('status') == 'READY' and
                                  EXPECTED_EXPIRY_WINDOW[0] <= age <= EXPECTED_EXPIRY_WINDOW[1] and
                                  last_expected_attempt_session != session_started and
                                  not session_had_unexpected_data_failure)
            can_recover = control.get('status') == 'READY' and (
                expected_candidate or report['unexpected_recovery_attempts'] < MAX_UNEXPECTED_RECOVERIES)
            if can_recover:
                if expected_candidate:
                    last_expected_attempt_session = session_started
                else:
                    report['unexpected_recovery_attempts'] += 1
                recovered = enter('expected_reentry' if expected_candidate else 'unexpected_reentry')
                if cancelled:
                    return finish()
                step['recovery_succeeded'] = recovered
                if recovered and expected_candidate:
                    report['expected_rebuilds'] += 1
                    step['classification'] = 'expected_session_rebuild'
                else:
                    report['data_failures'] += 1
                    step['classification'] = 'unexpected_data_failure'
            else:
                report['data_failures'] += 1
                step['classification'] = 'unexpected_data_failure'
            if step['classification'] == 'unexpected_data_failure':
                if not step.get('recovery_succeeded'):
                    session_had_unexpected_data_failure = True
                report['errors'].append({'phase': 'sampling', 'channel': 'DATA',
                                         'session_age_seconds': round(age, 3),
                                         'message': data.get('message'),
                                         'recovery_succeeded': step.get('recovery_succeeded')})
        else:
            step['classification'] = 'ready'
        publish('sampling', 'Sampled independent RP2040 PING and Fastboot 512-byte read')
        if elapsed() >= duration_seconds:
            return finish()
        # Keep scheduled probe starts on their original cadence. Slow probes or
        # a guarded upload skip missed ticks rather than adding their duration
        # to every interval or issuing a burst of catch-up probes.
        next_sample += interval_seconds
        while next_sample <= monotonic():
            next_sample += interval_seconds
        next_sample = min(next_sample, start + duration_seconds)
