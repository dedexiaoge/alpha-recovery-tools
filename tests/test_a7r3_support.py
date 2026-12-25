"""Offline checks for the A7R3 CXD90045 integration (no camera access)."""
from pathlib import Path
import struct
import tempfile
import unittest
import zlib

from recovery_tool import bridge, decrypt_snapshot, ram_payloads as ram, sd_models, snapshot, transport
from recovery_tool import task_backend


def boot0_bytes(token=0x12345678):
    raw = bytearray(0x1000)
    pair = struct.pack('<I', token)
    pair += struct.pack('<I', zlib.crc32(pair) ^ 0xFFFFFFFF)
    raw[0x200:0x208] = pair
    return bytes(raw)


class A7R3SupportTests(unittest.TestCase):
    def test_boot0_token_round_trip_and_crc_reject(self):
        with tempfile.TemporaryDirectory() as tmp:
            good = Path(tmp) / 'nflashaB0.read1.bin'
            good.write_bytes(boot0_bytes())
            self.assertEqual(bridge.extract_a7r3_token_from_boot0(good), 0x12345678)
            bad = Path(tmp) / 'bad.bin'
            data = bytearray(boot0_bytes())
            data[0x200] ^= 1
            bad.write_bytes(data)
            with self.assertRaises(ValueError):
                bridge.extract_a7r3_token_from_boot0(bad)

    def test_records_use_the_supplied_token(self):
        body = b'x' * 6516
        records = list(bridge.arm32_records(body, 0x12345678))
        self.assertEqual(records[0], bridge.record(0, 0x12345678))
        self.assertEqual(records[-1], bridge.record(0, 0x12345678))
        self.assertEqual(records, bridge.a7r3_boot_records(body, 0x12345678))
        self.assertEqual(len(records), 5)

    def test_sdm2_82461_is_byte_unit_plaintext(self):
        raw = bytearray(0x20000)
        raw[:8] = b'82461.00'
        struct.pack_into('<I', raw, 8, 1)
        struct.pack_into('<4I', raw, 32, 0x10000, 0x1000, 1, 0xFFFFFFFF)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'nflasha.raw.bin'
            path.write_bytes(raw)
            row = decrypt_snapshot.table(path, 'ILCE-7RM3')[0]
        self.assertEqual((row['start_sector'], row['sectors'], row['partition_type']),
                         (0x10000 // 512, 0x1000 // 512, 1))

    def test_regions_and_model_gates(self):
        self.assertEqual(set(snapshot.regions_for('ILCE-7RM3')),
                         {'nflashaB0', 'nflashaB1', 'nflasha'})
        self.assertNotIn('ILCE-7RM3', sd_models.SUPPORTED_GUIDED_MODELS)
        self.assertIn('ILCE-7RM3', sd_models.SUPPORTED_STORAGE_MODELS)
        task_backend._check_model_scope('full_backup', {'camera_model': 'ILCE-7RM3'})
        self.assertTrue(task_backend.Backend._m3_storage_task({'kind': 'full_backup', 'inputs': {'camera_model': 'ILCE-7RM3'}}))
        self.assertTrue(task_backend.Backend._m3_storage_task({'kind': 'scoped_restore', 'inputs': {'camera_model': 'ILCE-7RM3'}}))
        with self.assertRaises(ValueError):
            task_backend._check_model_scope('stock_sd_recovery', {'camera_model': 'ILCE-7RM3', 'payload': 'x'})

    def test_a7r3_paired_profile(self):
        self.assertTrue(ram.uses_pair('ILCE-7RM3'))
        profile = ram.profile('ILCE-7RM3')
        self.assertEqual(profile['product'], 'A7R3')
        self.assertEqual(profile['stage2_version'], b'm3-stage2-raw-20261216')
        self.assertEqual(profile['immutable_size'], 0x1970)
        pins = ram.pair_metadata('ILCE-7RM3')
        self.assertEqual(pins['stage2_sha256'],
                         '33714d3201a7521858820f7a8b517516435dc329cacbfef5dd79f419d20465ec')
        self.assertEqual(transport.fastboot_products('ILCE-7RM3'), ('A7R3',))
        self.assertTrue(transport.valid_region('nflashaB0', 'ILCE-7RM3'))
        self.assertFalse(transport.valid_region('cp-nor', 'ILCE-7RM3'))

    def test_board_model_uses_shared_pp16_bridge(self):
        from recovery_tool import board_install
        self.assertEqual(board_install.expected_pings('ILCE-7RM3'), (b'zve10_uart_pp 16',))
        self.assertEqual(board_install.default_uf2('ILCE-7RM3').name, 'bridge-pp16.uf2')


if __name__ == '__main__':
    unittest.main()
