"""Device-free desired-state normalization and preserved non-SD admission."""
import struct
import unittest
from unittest.mock import patch
from recovery_tool import stock_sd, updater_restore
from recovery_tool.stock_fat import Fat
from recovery_tool.stock_common import StockRecoveryError
from recovery_tool.test_stock_sd import settings_fixture


def set_fat(image, cluster, value=0xfff):
    for base in (512,1024):
        off=base+cluster*3//2
        old=int.from_bytes(image[off:off+2],'little')
        word=(old&0xf)|(value<<4) if cluster&1 else (old&0xf000)|value
        image[off:off+2]=word.to_bytes(2,'little')


def row(image, offset, name, cluster=0, data=b'', attr=0x20):
    image[offset:offset+32]=bytes(32)
    image[offset:offset+11]=name.encode().ljust(11,b' ')
    image[offset+11]=attr
    struct.pack_into('<HI',image,offset+26,cluster,len(data))
    if cluster:
        set_fat(image,cluster)
        start=3584+(cluster-2)*512
        image[start:start+len(data)]=data


class SdDesiredState(unittest.TestCase):
    def normalize(self, data):
        with patch.object(stock_sd,'SETTINGS_SIZE',len(data)):
            return stock_sd.make_trigger(bytes(data))

    def test_allocated_and_conflicting_flags_release_only_owned_clusters(self):
        data=bytearray(settings_fixture(b'\xff\xff'))
        row(data,1600,'BACKUP  BAK',5,b'backup-bak')
        names=['MODE','MODE5','MODE1','MODE2','MODE3','MODE4','MODE6','MODE7','UINCOMP']
        for i,name in enumerate(names): row(data,4128+i*32,name,6+i,('old-'+name).encode())
        keep_offset=4128+len(names)*32
        row(data,keep_offset,'KEEP    BIN',20,b'preserve-tail-file')
        original=Fat(data)
        out, report=self.normalize(data)
        fs=Fat(out)
        self.assertIsNone(report['current'])
        self.assertEqual(report['current_raw'],'ffff')
        self.assertEqual(report['normalized_flags'],['MODE','MODE5'])
        self.assertEqual(set(report['removed_flags']),set(names)-{'MODE','MODE5'})
        self.assertFalse(report['FAT_unchanged'])
        self.assertEqual(out[512:1024],out[1024:1536])
        for name in ('Backup.bin','Backup.bak','updater/KEEP.BIN'):
            self.assertEqual(fs.read(name),original.read(name))
        self.assertEqual(out[keep_offset:keep_offset+32],data[keep_offset:keep_offset+32])
        for cluster in range(6,15):
            off=512+cluster*3//2
            value=int.from_bytes(out[off:off+2],'little')
            self.assertEqual((value>>4 if cluster&1 else value)&0xfff,0)
        for name in ('MODE','MODE5'): self.assertEqual(fs.locate('updater/'+name)[1:3],(0,0))
        for name in set(names)-{'MODE','MODE5'}: self.assertNotIn(name,fs.entries(3))
        again, second=self.normalize(out)
        self.assertEqual(again,out)
        self.assertEqual(second['changed_sectors'],[])
        self.assertEqual(second['changed_bytes'],0)

    def test_deleted_slots_are_reused_without_truncating_later_files(self):
        data=bytearray(settings_fixture())
        data[4128]=data[4160]=0xe5
        row(data,4192,'KEEP    BIN',5,b'later')
        out,report=self.normalize(data)
        self.assertEqual(report['created_flags'],['MODE','MODE5'])
        self.assertEqual(Fat(out).read('updater/KEEP.BIN'),b'later')
        self.assertEqual(out[4192:4224],data[4192:4224])

    def test_flag_long_name_is_removed_before_slot_reuse(self):
        data=bytearray(settings_fixture())
        short=b'MODE1      '
        checksum=0
        for byte in short: checksum=(((checksum&1)<<7)+(checksum>>1)+byte)&255
        lfn=bytearray(32);lfn[0]=0x41;lfn[11]=0x0f;lfn[13]=checksum
        data[4128:4160]=lfn
        row(data,4160,'MODE1')
        row(data,4192,'KEEP    BIN',5,b'later')
        out,_=self.normalize(data)
        self.assertEqual(Fat(out).read('updater/KEEP.BIN'),b'later')
        self.assertNotEqual(out[4128+11],0x0f)
        self.assertEqual(Fat(out).locate('updater/MODE')[0],4128)
        data[4128+13]^=1
        with self.assertRaisesRegex(StockRecoveryError,'Malformed long-name'):
            self.normalize(data)

    def test_orphan_lfn_before_end_marker_has_explicit_structural_error(self):
        data=bytearray(settings_fixture())
        data[4128]=0x41;data[4128+11]=0x0f
        with self.assertRaisesRegex(StockRecoveryError,'Orphan long-name chain'):
            self.normalize(data)

    def test_structural_directory_and_crosslinked_flags_still_fail(self):
        data=bytearray(settings_fixture())
        row(data,4128,'MODE5',5,b'',attr=0x10)
        with self.assertRaisesRegex(StockRecoveryError,'regular file'): self.normalize(data)
        data=bytearray(settings_fixture())
        row(data,4128,'MODE5',2,b'crosslinked')
        with self.assertRaisesRegex(StockRecoveryError,'Cross-linked'): self.normalize(data)

    def test_only_sd_validator_accepts_pending_flags_and_bad_bcd(self):
        data=bytearray(settings_fixture(b'\xff\xff'))
        row(data,4128,'MODE5',5,b'pending')
        original=bytes(data)
        kwargs={'expected_sha':updater_restore.sha256(original),'expected_versions':None}
        with patch.object(updater_restore,'SETTINGS_SIZE',len(data)):
            with self.assertRaises(StockRecoveryError):
                updater_restore.validate_settings(original,original,**kwargs)
            result=updater_restore.validate_settings(original,original,allow_pending_update=True,**kwargs)
        self.assertFalse(result['no_update_mode'])
        self.assertEqual(result['version_raw'],'ffff')
        self.assertIsNone(result['version'])
        data[4608:4610]=b'\0\0';original=bytes(data);kwargs['expected_sha']=updater_restore.sha256(original)
        with patch.object(updater_restore,'SETTINGS_SIZE',len(data)):
            with self.assertRaisesRegex(updater_restore.RestoreError,'pending update mode'):
                updater_restore.validate_settings(original,original,**kwargs)
