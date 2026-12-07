#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Compare portable/target FIT admission using independent dtc-built fixtures."""
import argparse
import gzip
import json
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'installer'))
from fit import inspect_file, capacities, MIB


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--reader', type=Path, required=True)
    p.add_argument('--dtc', type=Path, required=True)
    p.add_argument('--board', type=Path, required=True)
    args = p.parse_args()
    reader, dtc = str(args.reader.resolve()), str(args.dtc.resolve())
    with tempfile.TemporaryDirectory(prefix='air6-fit-profile-') as temporary:
        work = Path(temporary)
        kernel = bytearray(64)
        kernel[56:60] = b'ARM\x64'
        struct.pack_into('<Q', kernel, 16, 64)
        (work / 'Image').write_bytes(kernel)
        packed=gzip.compress(bytes(kernel),mtime=0)
        (work / 'Image.gz').write_bytes(packed)
        broken=bytearray(packed);broken[-8]^=1
        (work / 'crc-error.gz').write_bytes(broken)
        (work / 'truncated.gz').write_bytes(packed[:-3])
        (work / 'trailing.gz').write_bytes(packed+b'junk')
        (work / 'concatenated.gz').write_bytes(packed+packed)
        (work / 'invalid-Image').write_bytes(bytes(64))
        (work / 'invalid-Image.gz').write_bytes(gzip.compress(bytes(64),mtime=0))
        huge_memory=bytearray(kernel);struct.pack_into('<Q',huge_memory,16,256*1024*1024+4096)
        (work / 'huge-memory').write_bytes(huge_memory)
        (work / 'huge-memory.gz').write_bytes(gzip.compress(bytes(huge_memory),mtime=0))
        (work / 'board.dtb').write_bytes(args.board.read_bytes())
        def make(name, **change):
            values = dict(arch='arm64', compression='none', reference='kernel-z',
                          default='chosen-b', extra='', config_extra='', configs='',
                          kernel='Image', board='board.dtb', fdt_reference='board-q')
            values.update(change)
            source = f'''/dts-v1/;
/ {{ description="synthetic FIT"; #address-cells=<1>;
 images {{
  board-q {{ data=/incbin/({json.dumps(str(work/values['board']))}); type="flat_dt"; arch="arm64"; compression="none"; }};
  kernel-z {{ data=/incbin/({json.dumps(str(work/values['kernel']))}); type="kernel"; arch="{values['arch']}"; os="linux"; compression="{values['compression']}";
   {values['extra']} hash-1 {{ algo="crc32"; value=<0>; }};
  }};
 }};
 configurations {{ default="{values['default']}";
  chosen-b {{ kernel="{values['reference']}"; fdt="{values['fdt_reference']}"; {values['config_extra']} }};
  {values['configs']}
 }};
}};
'''
            its = work / (name + '.dts')
            its.write_text(source)
            output = work / (name + '.fit')
            subprocess.run([dtc, '-q', '-I', 'dts', '-O', 'dtb', '-o', str(output), str(its)], check=True)
            return output
        count = 0
        def check(path, accepted):
            nonlocal count
            try:
                info = inspect_file(path)
                host = True
            except ValueError:
                host = False
            native = subprocess.run([reader, str(path), str(path.stat().st_size)], capture_output=True)
            if host != accepted or (native.returncode == 0) != accepted:
                raise AssertionError((path.name, host, native.returncode, native.stderr.decode()))
            if accepted:
                assert int(native.stdout) == info['fit_bytes']
            count += 1
        baseline = make('reordered-with-unchecked-hash')
        check(baseline, True)
        output = work / 'extracted'
        output.mkdir()
        subprocess.run([reader, str(baseline), str(baseline.stat().st_size), str(output)], check=True)
        assert (output / 'Image').read_bytes() == bytes(kernel)
        assert (output / 'board.dtb').read_bytes() == args.board.read_bytes()
        compressed=make('gzip',compression='gzip',kernel='Image.gz')
        check(compressed,True)
        gzip_output=work/'gzip-extracted';gzip_output.mkdir()
        subprocess.run([reader,str(compressed),str(compressed.stat().st_size),str(gzip_output)],check=True)
        assert (gzip_output/'Image').read_bytes()==bytes(kernel)
        assert (gzip_output/'board.dtb').read_bytes()==args.board.read_bytes()
        check(make('gzip-invalid-Image',compression='gzip',kernel='invalid-Image.gz'),False)
        check(make('none-huge-memory',kernel='huge-memory'),False)
        check(make('gzip-huge-memory',compression='gzip',kernel='huge-memory.gz'),False)
        for filename in ('crc-error.gz','truncated.gz','trailing.gz','concatenated.gz'):
            check(make(filename,compression='gzip',kernel=filename),False)
        for extra in (0,1):
            name='expanded-limit-'+str(extra)
            with gzip.GzipFile(filename=str(work/(name+'.gz')),mode='wb',mtime=0) as stream:
                stream.write(bytes(kernel))
                remaining=256*1024*1024+extra-len(kernel)
                chunk=bytes(1024*1024)
                while remaining:
                    n=min(remaining,len(chunk));stream.write(chunk[:n]);remaining-=n
            check(make(name,compression='gzip',kernel=name+'.gz'),extra==0)
        for name, change in {
            'missing-reference': {'reference': 'absent'},
            'missing-default': {'default': 'absent'},
            'kernel-reference-list': {'reference': 'kernel-z","other'},
            'default-list': {'default': 'chosen-b","other'},
            'missing-dtb': {'fdt_reference': 'absent'},
            'compression': {'compression': 'gzip'},
            'wrong-arch': {'arch': 'arm'},
            'wrong-Image': {'kernel': 'invalid-Image'},
            'external-data': {'extra': 'data-offset=<0>;'},
            'external-position': {'extra': 'data-position=<0>;'},
            'multiple-configs': {'configs': 'other {kernel="kernel-z";fdt="board-q";};'},
            'ramdisk': {'config_extra': 'ramdisk="kernel-z";'},
            'loadables': {'config_extra': 'loadables="kernel-z";'},
        }.items():
            check(make(name, **change), False)
        for name, compatible in [('unterminated-compatible', b'softbank,air-terminal-6'),
                                 ('wrong-compatible', b'synthetic,other-board\0')]:
            source = work / (name + '.dts')
            source.write_text('/dts-v1/; / { compatible = [' + compatible.hex(' ') + ']; };')
            board = work / (name + '.dtb')
            subprocess.run([dtc, '-q', '-I', 'dts', '-O', 'dtb', '-o', str(board), str(source)], check=True)
            check(make(name, board=board.name), False)
        raw = baseline.read_bytes()
        for name, data in [('short-header', raw[:20]), ('truncated', raw[:-1]), ('trailing', raw+b'\0'),
                           ('magic', b'\0\0\0\0'+raw[4:])]:
            file = work / (name+'.fit')
            file.write_bytes(data)
            check(file, False)
        for name, offset, value in [('overflow',4,0xffffffff), ('structure-outside',8,len(raw)+4),
                                    ('strings-outside',12,len(raw)+4), ('strings-overflow',32,0xffffffff)]:
            data = bytearray(raw)
            struct.pack_into('>I', data, offset, value)
            file=work/(name+'.fit');file.write_bytes(data);check(file,False)
        data=baseline.read_bytes()
        streamed=subprocess.run([reader,'-',str(len(data))],input=data,capture_output=True)
        assert streamed.returncode==0 and int(streamed.stdout)==len(data)
        assert subprocess.run([reader,'-',str(len(data)-1)],input=data,capture_output=True).returncode!=0
        size=baseline.stat().st_size
        assert subprocess.run([reader,str(baseline),str(size-1)],capture_output=True).returncode != 0
        assert subprocess.run([reader,str(baseline),str(size)],capture_output=True).returncode == 0
        assert subprocess.run([reader,str(baseline),str(size+4096)],capture_output=True).returncode == 0
        for fit_size, expected in ((20,64),(40,64),(50,76),(80,120)):
            info=capacities(fit_size*MIB)
            assert info['recommended_bytes']==expected*MIB
            assert info['minimum_bytes']==fit_size*MIB
        assert capacities(64*MIB+1)['minimum_bytes']==64*MIB+4096
        print(f'PASS {count} paired FIT cases; exact extraction, capacity boundaries and integer recommendations')


if __name__ == '__main__':
    main()
