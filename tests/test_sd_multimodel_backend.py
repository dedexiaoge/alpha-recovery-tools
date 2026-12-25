"""Offline guided SD tasks: real PE images, simulated storage and durable transactions."""
import hashlib
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from recovery_tool.task_backend import Backend, _check_manifest_pin
from recovery_tool.sd_models import SUPPORTED_GUIDED_MODELS, get_sd_model
from recovery_tool.stock_fat import Fat
from recovery_tool.stock_sd import all_files
from recovery_tool.test_stock_sd import settings_fixture
from recovery_tool import stock_trigger, write_transaction as tx
from recovery_tool.updater_restore import Fragment, replay
from test_sd_models import RESEARCH, P1_FIXTURES


class MemoryCamera:
    def __init__(self, p1, p2, sector0):
        self.images = {'nflasha1': p1, 'nflasha2': p2, 'nflasha': sector0}
        self.events = []
        self.reboots = 0
        self.lose_ack = False

    def __enter__(self): return self
    def __exit__(self, *_): pass
    def close(self): pass
    def region_size(self, name): return len(self.images[name])
    def read_region(self, name, path, *, offset=0, length=None):
        data = self.images[name]
        path = Path(path)
        if path.exists(): raise FileExistsError(path)
        path.write_bytes(data[offset:] if length is None else data[offset:offset + length])
        self.events.append(('read', name))
    def flash(self, _transport, name, payload, sectors, **_):
        self.images[name] = replay(self.images[name], [Fragment(0, sectors, payload)])
        self.events.append(('write', name))
        if self.lose_ack:
            self.lose_ack = False
            raise OSError(5, 'simulated USB ACK lost after write')
    def _send(self, command):
        if command != 'reboot': raise AssertionError(command)
        self.events.append(('reboot', None));self.reboots += 1
    def _reply(self, *_): return b'OKAY', b''


def source_fixture(model_id):
    path = (Path('.local/r5-backups-inspection/nflasha1.logical.A.img')
            if model_id == 'ILCE-7RM5' else RESEARCH / P1_FIXTURES[model_id])
    if not path.is_file(): raise unittest.SkipTest('Local P1 reference unavailable: ' + str(path))
    return path.read_bytes().ljust(get_sd_model(model_id).updater_size, b'\xa5')


def make_camera(model_id):
    spec = get_sd_model(model_id)
    fs = Fat(source_fixture(model_id))
    initrd = fs.read('boot/initrd.img');fs.replace('boot/initrd.img', bytes([initrd[0] ^ 1]) + initrd[1:])
    kernel = fs.read('boot/vmlinux.bin');kernel = kernel[:-1] + bytes([kernel[-1] ^ 1]);fs.replace('boot/vmlinux.bin', kernel)
    p2 = settings_fixture(b'\x99\x99').ljust(spec.settings_size, b'\xa5')
    sector0 = bytearray(512);sector0[:4] = b'8246'
    for offset, start, size in [(32, spec.sdm2_updater_start, spec.updater_size),
                                (48, spec.sdm2_settings_start, spec.settings_size)]:
        struct.pack_into('<4I', sector0, offset, start, size // spec.sdm2_unit_bytes, spec.sdm2_type, 0xffffffff)
    return MemoryCamera(fs.bytes(), p2, bytes(sector0)), kernel


class GuidedBackendTests(unittest.TestCase):
    def run_model(self, model_id, *, interrupted=False):
        camera, kernel = make_camera(model_id)
        before = all_files(Fat(camera.images['nflasha1']))
        backup = Fat(camera.images['nflasha2']).read('Backup.bin')
        with tempfile.TemporaryDirectory() as folder:
            job = Path(folder) / 'task';backend = Backend(transport_factory=lambda: camera)
            events = []
            # Synthetic sector0 uses the same strict M4 hash policy, with a
            # fixture-specific reviewed hash. No camera API is ever opened.
            with patch.object(Backend, '_transport', return_value=camera), \
                 patch.object(stock_trigger, 'SDM2_SECTOR0_SHA256', hashlib.sha256(camera.images['nflasha']).hexdigest()), \
                 patch.object(tx, '_write_response', side_effect=camera.flash):
                backend.prepare('stock_sd_recovery', {'sd_ready': True, 'camera_model': model_id}, job, events.append)
                ready = backend.stock_plan(job, events.append)
                self.assertEqual(ready['status'], 'READY', ready)
                self.assertEqual(camera.reboots, 0)
                self.assertFalse(any(kind == 'write' for kind, _ in camera.events))
                self.assertEqual(backend.stock_run(job)['status'], 'NO_WRITE')
                self.assertFalse(any(kind == 'write' for kind, _ in camera.events))
                count = len(camera.events)
                # Changing model cannot reuse a pinned authorization, even
                # when the two models share payload, size or initrd bytes.
                task = json.loads((job / 'task.json').read_text())
                task['inputs']['camera_model'] = 'ILCE-1' if model_id != 'ILCE-1' else 'ILCE-7SM3'
                tx.durable_json(job / 'task.json', task)
                rejected = backend.stock_run(job, confirmed_plan_digest=ready['plan_digest'])
                self.assertEqual(rejected['status'], 'NO_WRITE')
                self.assertIn('model', rejected['summary'])
                self.assertFalse((job / 'stock-authorization.json').exists())
                self.assertEqual(len(camera.events), count)
                task['inputs']['camera_model'] = model_id
                tx.durable_json(job / 'task.json', task)
                if interrupted:
                    camera.lose_ack = True
                    failed = backend.stock_run(job, confirmed_plan_digest=ready['plan_digest'])
                    self.assertEqual(failed['status'], 'UNKNOWN_AFTER_WRITE', failed)
                    self.assertEqual(camera.reboots, 0)
                    self.assertNotIn(('write', 'nflasha2'), camera.events)
                    result = backend.stock_run(job, events.append)
                else:
                    result = backend.stock_run(job, events.append, ready['plan_digest'])
                self.assertEqual(result['status'], 'NEEDS_USER_ACTION', result)
                self.assertEqual(camera.reboots, 1)
                fs = Fat(camera.images['nflasha1'])
                self.assertEqual(fs.read('boot/vmlinux.bin'), kernel)
                for name, data in before.items():
                    if name not in ('BOOT/INITRD.IMG', 'P1CHKSUM'):
                        self.assertEqual(fs.read(name), data)
                checks = b''.join(hashlib.md5(fs.read(name)).hexdigest().encode() + b'  ./' + name.encode() + b'\n'
                                  for name in ('boot/vmlinux.bin', 'boot/initrd.img'))
                self.assertEqual(fs.read('p1chksum'), checks)
                p2 = Fat(camera.images['nflasha2'])
                self.assertEqual(p2.read('Backup.bin'), backup)
                self.assertEqual(p2.read('updater/dat4'), b'\0\0')
                self.assertEqual(p2.read('updater/mode5'), b'')
                self.assertEqual(p2.read('updater/mode'), b'')
                p2write = camera.events.index(('write', 'nflasha2'))
                last_p1write = max(i for i, event in enumerate(camera.events) if event == ('write', 'nflasha1'))
                self.assertIn(('read', 'nflasha1'), camera.events[last_p1write + 1:p2write])
                last_p2write = max(i for i, event in enumerate(camera.events) if event == ('write', 'nflasha2'))
                reboot = camera.events.index(('reboot', None))
                self.assertIn(('read', 'nflasha2'), camera.events[last_p2write + 1:reboot])
                count = len(camera.events)
                self.assertEqual(backend.stock_run(job)['status'], 'NEEDS_USER_ACTION')
                self.assertEqual(camera.reboots, 1)
                self.assertEqual(len(camera.events), count)
                metadata = json.loads((job / 'manifest.json').read_text())['metadata']
                self.assertEqual(metadata['card_slot'], get_sd_model(model_id).card_slot)
                self.assertEqual(metadata['sd_slot_1_user_confirmed'], model_id != 'ILME-FX6')

    def test_all_models_repair_then_trigger_then_single_reboot(self):
        for model_id in SUPPORTED_GUIDED_MODELS:
            if get_sd_model(model_id).recovery_transport != "sd":
                continue
            with self.subTest(model=model_id): self.run_model(model_id)

    def test_uncertain_write_reconciles_before_advancing_or_rebooting(self):
        self.run_model('ILCE-7SM3', interrupted=True)

    def test_receipt_model_and_local_dat_pin_are_checked_for_every_model(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder);receipt = root / 'receipt.json'
            base = dict(schema='sd-card-prepare-v1', status='VERIFIED', source_sha256='a'*64,
                        target_sha256='a'*64, source_bytes=123, target_bytes=123, readback_verified=True,
                        volume_identity=dict(device_identifier='disk-fixture', mount_point='/Volumes/Fixture'))
            for model in SUPPORTED_GUIDED_MODELS:
                with self.subTest(model=model):
                    wrong = 'ILCE-7RM5' if model != 'ILCE-7RM5' else 'ILCE-7M4'
                    tx.durable_json(receipt, dict(base, selected_camera_model=wrong))
                    with self.assertRaisesRegex(ValueError, 'does not match'):
                        Backend().prepare('stock_sd_recovery', dict(sd_ready=True, camera_model=model,
                                          sd_preparation_receipt=str(receipt)), root / model)
            dat = root / 'BODYDATA.DAT'
            dat.write_bytes(b'selected DAT differs from prepared card')
            tx.durable_json(receipt, dict(base, selected_camera_model='ILCE-7SM3'))
            with patch('recovery_tool.task_backend.inspect_package', return_value=dict(sha256=tx.digest(dat), model='ILCE-7SM3', version='2.15', bytes=dat.stat().st_size)), \
                 self.assertRaisesRegex(ValueError, 'Selected DAT differs'):
                Backend().prepare('stock_sd_recovery', dict(sd_ready=True, camera_model='ILCE-7SM3',
                                  dat=str(dat), sd_preparation_receipt=str(receipt)), root / 'wrong-dat')
            tx.durable_json(receipt, dict(base, source_sha256='6c261f49a713bc7908a0e1eae60411f6cd4821bd39304c82c9ee9078b8392965',
                               target_sha256='6c261f49a713bc7908a0e1eae60411f6cd4821bd39304c82c9ee9078b8392965',
                               source_bytes=954530216, target_bytes=954530216))
            with self.assertRaisesRegex(ValueError, 'does not match'):
                Backend().prepare('stock_sd_recovery', dict(sd_ready=True, sd_preparation_receipt=str(receipt)), root/'known-r5')

    def test_model_scoped_index_recovery_is_not_m4_package_catalog_dependent(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder);job = root/'job';job.mkdir()
            before = root/'before.bin';after = root/'after.bin';dat = root/'BODYDATA.DAT'
            before.write_bytes(b'A'*512);after.write_bytes(b'B'*512);dat.write_bytes(b'non-M4 fixture')
            tx.prepare(job, kind='stock_sd_recovery', regions=[dict(name='nflasha2', original=before, target=after)],
                       identity=[], input_files=[dat], reboot=True, metadata=dict(camera_model='ILCE-7SM3'))
            task = dict(kind='stock_sd_recovery', inputs=dict(camera_model='ILCE-7SM3', dat=str(dat)), plan_digest=tx.digest(dat))
            _check_manifest_pin(job, task)
            self.assertEqual(task['plan_digest'], tx.digest(job/'manifest.json'))
            task['inputs']['camera_model'] = 'ILCE-7M4'
            with self.assertRaisesRegex(ValueError, 'model differs'):
                _check_manifest_pin(job, task)
