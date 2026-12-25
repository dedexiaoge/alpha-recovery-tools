"""Run the actual release partition code against host EXT_CSD fixtures."""
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]

class CapacityPayloadTests(unittest.TestCase):
    def test_physical_tail_and_rejected_unrepresentable_capacity(self):
        source=r'''
#include <assert.h>
#include <stdint.h>
#include <string.h>
#define ZVE10_IO_H
 typedef uint8_t u8;typedef uint16_t u16;typedef uint32_t u32;typedef uint64_t u64;typedef int32_t s32;
#define BIT(n) (1u<<(n))
#include "partitions.c"
static unsigned char disk[512];static unsigned sectors;static int csd_error;
int mmc_read_blocks(u32 at,void *buf,u32 count){assert(at==0&&count==1);memcpy(buf,disk,512);return 0;}
u32 mmc_boot_partition_sectors(void){return 8192;}
int mmc_read_ext_csd(u8 *buf){if(csd_error)return -1;memset(buf,0,512);for(int i=0;i<4;i++)buf[212+i]=(sectors>>(8*i))&255;return 0;}
static void put(int at,u32 v){memcpy(disk+at,&v,4);}
int main(void){
 put(0,0x36343238);put(4,0x30302e31);put(8,2);put(0x20,0x10000);put(0x24,0x7f0000);put(0x30,0x800000);put(0x34,0x1400000);
 assert(part_load()==0);sectors=1954545664u/512u;
 assert(part_find("nflasha")->size_bytes==1954545664u);
 assert(part_find("nflasha")->size_bytes>0x1c00000);
 assert(part_find("nflashaB0")->dev==1);assert(part_find("nflashaB1")->dev==2);
 sectors=0;assert(!part_find("nflasha"));
 sectors=1;assert(!part_find("nflasha"));
 sectors=0x800000;assert(!part_find("nflasha"));
 sectors=1954545664u/512u;csd_error=1;assert(!part_find("nflasha"));return 0;
}
'''
        with tempfile.TemporaryDirectory() as tmp:
            src=Path(tmp)/'test.c';exe=Path(tmp)/'test';src.write_text(source)
            base=ROOT/'third_party/m3_fastboot/stage2'
            subprocess.run(['cc','-std=c11','-fsanitize=undefined','-I'+str(base/'src'),'-I'+str(base/'include'),str(src),'-o',str(exe)],check=True,capture_output=True)
            subprocess.run([str(exe)],check=True,capture_output=True)

if __name__=='__main__':unittest.main()
