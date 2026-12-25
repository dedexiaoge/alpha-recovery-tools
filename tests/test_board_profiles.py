import hashlib
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
from recovery_tool import board_install as b

class BoardProfilesTests(unittest.TestCase):
    def test_model_specific_firmware_identity(self):
        self.assertEqual(b.expected_pings('ILCE-7M3'), (b'zve10_uart_pp 16',))
        self.assertNotEqual(b.default_uf2('ILCE-7M3'), b.default_uf2('ILCE-7M4'))
        self.assertEqual(b.default_uf2('ILCE-7RM5'), b.default_uf2('ILCE-7M4'))

    def test_m3_hash_never_accepted_as_m4(self):
        block = bytearray(512)
        struct.pack_into('<8I', block, 0, 0x0A324655, 0x9E5D5157, 0x2000,
                         0x10000000, 256, 0, 1, b.UF2_FAMILY_RP2040)
        struct.pack_into('<I', block, 508, 0x0AB16F30)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'bridge.uf2'
            path.write_bytes(block)
            with patch.object(b, 'M3_UF2_SHA256', hashlib.sha256(block).hexdigest()):
                self.assertEqual(b.validate_uf2(path, camera_model='ILCE-7M3')['blocks'], 1)
                with self.assertRaises(b.BoardInstallError):
                    b.validate_uf2(path)

    def test_selected_model_ping_is_required(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(b, 'validate_uf2', return_value={'path': 'unused', 'sha256': 'unused'}), \
                 patch.object(b, '_ports', return_value=['test-port']), \
                 patch.object(b, '_ping', return_value=b'zve10_uart_pp 16'), \
                 patch.object(b, 'bootsel_volumes', side_effect=AssertionError('must not flash matching firmware')):
                result = b.install(camera_model='ILCE-7M3', evidence_dir=Path(tmp))
                self.assertEqual(result['status'], 'already_installed')
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(b, 'validate_uf2', return_value={'path': 'unused', 'sha256': 'unused'}), \
                 patch.object(b, '_ports', return_value=['test-port']), \
                 patch.object(b, '_ping', return_value=b' uart_boot 1'), \
                 patch.object(b, 'bootsel_volumes', return_value=[]):
                with self.assertRaises(b.BoardInstallError):
                    b.install(camera_model='ILCE-7M3', evidence_dir=Path(tmp))
