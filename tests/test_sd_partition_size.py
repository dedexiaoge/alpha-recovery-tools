"""Explicit legacy partition geometry; the default App route remains 20 MiB."""
import struct
import unittest
from recovery_tool.stock_sd import make_trigger, SETTINGS_SIZE
from recovery_tool.stock_fat import Fat
from recovery_tool.stock_common import StockRecoveryError


def legacy_settings():
    size=13*1024*1024
    data=bytearray(size)
    struct.pack_into('<HBHBHHBHH',data,11,512,32,1,2,512,size//512,0xf8,4,32)
    data[510:512]=b'\x55\xaa'
    for base in (512,2560):data[base:base+9]=b'\xf8'+b'\xff'*8
    root=4608;start=root+32*512
    def entry(off,name,cluster,size,attr=32):
        struct.pack_into('<11sB14xHI',data,off,name,attr,cluster,size)
    entry(root,b'BACKUP  BIN',2,7)
    entry(root+32,b'UPDATER    ',3,0,16)
    data[start:start+7]=b'keep-me'
    entry(start+16384,b'DAT4       ',4,2)
    entry(start+16384+32,b'MODE4      ',0,0)
    entry(start+16384+64,b'DAT5       ',5,4)
    data[start+32768:start+32770]=b'\x10\x01'
    data[start+49152:start+49156]=b'stay'
    return bytes(data)


class ExplicitSettingsSize(unittest.TestCase):
    def test_legacy_13mib_preserves_files_and_allocation(self):
        original=legacy_settings()
        target,report=make_trigger(original,expected_size=len(original))
        before,after=Fat(original),Fat(target)
        self.assertEqual(len(target),13*1024*1024)
        self.assertEqual(after.read('Backup.bin'),b'keep-me')
        self.assertEqual(after.read('updater/dat5'),b'stay')
        self.assertEqual(after.read('updater/dat4'),b'\0\0')
        self.assertEqual(after.read('updater/mode'),b'')
        self.assertEqual(after.read('updater/mode5'),b'')
        self.assertNotIn('MODE4',after.entries(3))
        self.assertEqual(original[before.fat_start:before.data_start],target[after.fat_start:after.data_start])
        self.assertTrue(report['FAT_unchanged'])
        self.assertEqual(make_trigger(target,expected_size=len(target))[0],target)
        self.assertFalse(make_trigger(target,expected_size=len(target))[1]['changed_sectors'])

    def test_default_does_not_silently_admit_legacy_geometry(self):
        original=legacy_settings()
        self.assertEqual(SETTINGS_SIZE,20*1024*1024)
        with self.assertRaisesRegex(StockRecoveryError,'selected partition layout'):
            make_trigger(original)
        for size in (True,0,-512,len(original)+512,len(original)-1):
            with self.subTest(size=size),self.assertRaises(StockRecoveryError):
                make_trigger(original,expected_size=size)
