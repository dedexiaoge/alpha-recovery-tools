from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from recovery_tool import m3_storage as m


class Device:
    def __init__(self, blocks):
        self.blocks=blocks;self.reads=[];self.writes=[];self.fail_read=None;self.fail_write=False
    def close(self):pass
    def region_size(self,name):return len(self.blocks[name])
    def read_region(self,name,path,offset=0,length=None):
        self.reads.append((name,offset,length))
        if self.fail_read and self.fail_read(self,name,offset):raise OSError(5,'USB interrupted')
        data=self.blocks[name][offset:offset+length];Path(path).write_bytes(data);return len(data)
    def write_raw_fragment(self,name,offset,data):
        self.writes.append((name,offset,bytes(data)))
        self.blocks[name][offset:offset+len(data)]=data
        if self.fail_write:
            self.fail_write=False;raise OSError(5,'confirmation lost')


class M3StorageTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.snapshot=self.root/'snapshot'
        self.device=Device({n:bytearray(bytes([i+1])*2048) for i,n in enumerate(m.REGIONS)})
        self.connects=[]
        def connect(reason):self.connects.append(reason);return self.device
        self.connect=connect
        a=patch.object(m,'BACKUP_CHUNK',1024);a.start();self.addCleanup(a.stop)
        a=patch.object(m,'WRITE_CHUNK',1024);a.start();self.addCleanup(a.stop)
    def backup(self):return m.backup(self.snapshot,self.connect)
    def test_double_verified_resume_preserves_completed_segments(self):
        self.backup();before=list(self.device.reads)
        result=self.backup();self.assertEqual(self.device.reads,before)
        self.assertEqual(result['status'],'VERIFIED');self.assertEqual(m.resolve_snapshot(self.root)['camera_model'],m.MODEL)
    def test_second_read_disconnect_retries_second_only(self):
        calls=0
        def fail(dev,name,offset):
            nonlocal calls
            if name=='nflasha' and offset==0:
                calls+=1;return calls==2
            return False
        self.device.fail_read=fail;self.backup()
        self.assertEqual(calls,3);self.assertEqual(len(self.connects),2)
    def test_restore_unknown_write_reads_then_skips(self):
        self.backup();self.device.blocks['nflasha'][512:1024]=b'Z'*512
        self.device.fail_write=True
        result=m.restore(self.snapshot,self.root/'restore',self.connect)
        self.assertEqual(result['status'],'VERIFIED');self.assertEqual(result['nor_status'],'NOT_REQUIRED')
        self.assertEqual(len(self.device.writes),1)
        self.assertEqual(self.device.writes[0][:2],('nflasha',512))
    def test_equal_sectors_between_differences_are_not_written(self):
        self.backup();self.device.blocks['nflasha'][0]=99;self.device.blocks['nflasha'][1024]=99
        m.restore(self.snapshot,self.root/'restore',self.connect)
        self.assertEqual([(n,o,len(d)) for n,o,d in self.device.writes],[('nflasha',0,512),('nflasha',1024,512)])
    def test_tampered_backup_fails_before_connect(self):
        self.backup();next(self.snapshot.glob('*.bin')).write_bytes(b'x'*1024)
        calls=len(self.connects)
        with self.assertRaisesRegex(ValueError,'checksum'):m.restore(self.snapshot,self.root/'restore',self.connect)
        self.assertEqual(len(self.connects),calls)
    def test_boot_areas_are_included_and_restored_after_user(self):
        self.backup()
        for name in m.REGIONS:self.device.blocks[name][0]=99
        m.restore(self.snapshot,self.root/'restore',self.connect)
        self.assertEqual([x[0] for x in self.device.writes],['nflasha','nflashaB1','nflashaB0'])
    def test_failed_read_budget_is_bounded(self):
        self.device.fail_read=lambda *a:True
        with self.assertRaises(OSError):self.backup()
        self.assertEqual(len(self.connects),4)

    def test_uncommitted_first_read_restarts_only_that_pair(self):
        self.snapshot.mkdir()
        (self.snapshot/'nflashaB0-00000000.first').write_bytes(b'partial')
        self.backup()
        self.assertEqual(m.validate_snapshot(self.snapshot)[1]['complete'],True)
    def test_failed_reconnects_consume_the_same_three_attempt_budget(self):
        n=0
        def connect(reason):
            nonlocal n
            n+=1
            if n < 4:raise OSError(19,'not yet enumerated')
            return self.device
        result=m.backup(self.snapshot,connect)
        self.assertEqual(result['status'],'VERIFIED');self.assertEqual(n,4)
    def test_local_disk_failure_does_not_reconnect_camera(self):
        from recovery_tool.transport import DestinationIOError
        self.device.read_region=lambda *a,**kw:(_ for _ in ()).throw(DestinationIOError(28,'disk full'))
        with self.assertRaises(DestinationIOError):self.backup()
        self.assertEqual(len(self.connects),1)

if __name__=='__main__':unittest.main()
