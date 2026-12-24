from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from recovery_tool.task_backend import Backend
from recovery_tool import write_transaction as tx

class M3BackendStorageTests(unittest.TestCase):
    def test_backup_routes_to_raw_without_decryption(self):
        with tempfile.TemporaryDirectory() as tmp:
            job = Path(tmp)/'backup'
            backend = Backend()
            result = backend.prepare('full_backup', {'camera_model':'ILCE-7M3'}, job)
            self.assertEqual(result['status'], 'READY')
            with patch('recovery_tool.m3_storage.backup', return_value={
                    'status':'VERIFIED','camera_model':'ILCE-7M3','message':'done'}) as backup, \
                 patch('recovery_tool.snapshot.capture', side_effect=AssertionError('M4 route used')):
                result = backend.apply(job)
                self.assertEqual(result['status'], 'VERIFIED')
                self.assertTrue(result['normal_return_handled'])
                self.assertEqual(backup.call_args.args[0], (job/'snapshot').resolve())

    def test_restore_preparation_never_uses_m4_format(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp)/'snapshot';target.mkdir()
            tx.durable_json(target/'snapshot.json', {'camera_model':'ILCE-7M3'})
            backend = Backend()
            with patch('recovery_tool.m3_storage.validate_snapshot', return_value=(target, {})), \
                 patch('recovery_tool.decrypt_snapshot.verify_snapshot', side_effect=AssertionError('M4 verifier used')):
                result = backend.prepare('scoped_restore', {'camera_model':'ILCE-7M3',
                    'target_snapshot':str(target)}, Path(tmp)/'restore')
                self.assertEqual(result['status'], 'READY')

    def test_changed_target_stops_restore_before_hardware(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp)/'snapshot';target.mkdir()
            tx.durable_json(target/'snapshot.json', {'camera_model':'ILCE-7M3'})
            backend = Backend();job = Path(tmp)/'restore'
            with patch('recovery_tool.m3_storage.validate_snapshot', return_value=(target, {})):
                backend.prepare('scoped_restore', {'camera_model':'ILCE-7M3',
                    'target_snapshot':str(target)}, job)
            (target/'snapshot.json').write_text('{}')
            with patch('recovery_tool.m3_storage.restore', side_effect=AssertionError('must not write')):
                result = backend.restore_run(job)
                self.assertEqual(result['status'], 'INCOMPLETE')
                self.assertIn('changed', result['summary'])

    def test_raw_progress_fields_match_frontend_contract(self):
        output=[]
        Backend._m3_progress(output.append)({'stage':'restore_write','processed':2,'total':4,'verified':2,'failed':0})
        self.assertEqual(output[0]['fraction'], .5)
        self.assertEqual(output[0]['planned_fragments'], 4)

    def test_reboot_cleanup_failure_preserves_verified_and_never_reboots_twice(self):
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as tmp:
            backend = Backend(); transport = Mock()
            transport.close.side_effect = OSError('device disappeared during cleanup')
            with patch.object(backend, '_transport', return_value=transport) as connect:
                result = backend._m3_finish_storage(Path(tmp), {}, {'status':'VERIFIED'}, None)
                self.assertEqual(result['status'], 'VERIFIED')
                self.assertEqual(result['normal_mode_status'], 'REBOOT_ACKNOWLEDGED')
                self.assertIn('cleanup', result['normal_return_cleanup_error'])
                backend._m3_finish_storage(Path(tmp), {}, {'status':'VERIFIED'}, None)
                self.assertEqual(connect.call_count, 1)
                transport.reboot.assert_called_once()

    def test_backup_resume_rejects_restore_task(self):
        with tempfile.TemporaryDirectory() as tmp:
            job = Path(tmp)
            tx.durable_json(job/'task.json', {'kind':'scoped_restore','inputs':{'camera_model':'ILCE-7M3'}})
            with self.assertRaisesRegex(ValueError, 'full backup'):
                Backend().backup_resume_status(job)

    def test_m3_ready_probe_retains_ram_and_worker_never_calls_legacy_exit(self):
        import io
        from contextlib import redirect_stdout
        from unittest.mock import Mock
        from recovery_tool.task_worker import handle
        backend = Backend(); transport = Mock()
        transport.__enter__ = Mock(return_value=transport)
        transport.__exit__ = Mock(return_value=False)
        transport.verify_product.return_value = 'A7R3'
        def read(region, path, **kwargs):
            path.write_bytes(bytes(512)); return 512
        transport.read_region.side_effect = read
        with patch('recovery_tool.task_backend.list_ports', return_value=[]), \
             patch('recovery_tool.task_backend.board_install.bootsel_volumes', return_value=[]), \
             patch.object(backend, '_camera_transport', return_value=transport):
            result = backend.connection_probe(camera_model='ILCE-7M3')
        self.assertTrue(result['normal_return_handled'])
        self.assertEqual(result['current_mode'], 'FASTBOOT')
        # Already-present RAM returns before control-board entry, retaining flags.
        with patch.object(backend, 'connection_probe', return_value=result), \
             patch('recovery_tool.task_worker.return_normal', side_effect=AssertionError('legacy exit used')), \
             redirect_stdout(io.StringIO()):
            handle({'action':'connection_enter_ram','confirmed':True,'camera_model':'ILCE-7M3'}, backend)
