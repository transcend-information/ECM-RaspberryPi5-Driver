"""Import one driver team's sealed per-kernel handoff without rebuilding its payloads."""
import argparse
import hashlib
import json
import lzma
from pathlib import Path


def import_driver(source, bundle):
    meta = json.loads((source / 'package-input.json').read_text(encoding='utf8'))
    kernel = meta['kernel']
    data = json.loads((bundle / 'manifest.json').read_text(encoding='utf8'))
    if kernel not in [data['baseline']['kernel'], *data['kernel_targets']] or source.name != kernel:
        raise ValueError('Unrecognized kernel handoff')
    if [(m['id'], m['width'], m['height'], m['fps']) for m in meta['modes']] != [
            (0, 1920, 1080, 60), (1, 1920, 1080, 30), (2, 1280, 720, 60), (3, 1280, 720, 30)]:
        raise ValueError('Unexpected product mode contract')
    if meta['sensor'] != 'gc2093' or meta['architecture'] != 'aarch64' or meta['sensor_hdr']:
        raise ValueError('Invalid sensor contract')
    expected = {'gc2093.ko.xz': '/lib/modules/' + kernel + '/updates/transcend/gc2093.ko.xz',
                'gc2093_transcend.dtbo': '/boot/firmware/overlays/gc2093_transcend.dtbo'}
    if len(meta['files']) != len(expected) or set(e['target'] for e in meta['files']) != set(expected.values()):
        raise ValueError('Incomplete driver handoff')
    payload = []
    for entry in meta['files']:
        filename = Path(entry['target']).name
        content = (source / 'payload' / filename).read_bytes()
        if hashlib.sha256(content).hexdigest() != entry['sha256']:
            raise ValueError('Handoff digest mismatch: ' + filename)
        if filename.endswith('.xz'):
            elf = lzma.decompress(content)
            for key, value in [('vermagic', meta['vermagic']), ('srcversion', meta['module_srcversion']),
                               ('version', meta['module_version'])]:
                if (key + '=' + value).encode() + b'\0' not in elf:
                    raise ValueError('ELF identity mismatch: ' + key)
            if meta['vermagic'].split()[0] != kernel or hashlib.sha256(elf).hexdigest() != meta['uncompressed_sha256']:
                raise ValueError('Kernel identity mismatch')
        entry['source'] = 'payload/linear4/' + kernel + '/' + filename
        payload.append((bundle / entry['source'], content))
    meta.update(available=True, hardware_validated=False, terminal_validated=False, mode='Four linear RAW10 modes')
    data['manager']['linear4'][kernel] = meta
    for target, content in payload:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    (bundle / 'manifest.json').write_text(json.dumps(data, indent=2, ensure_ascii=False) + '\n', encoding='utf8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('handoff', type=Path)
    args = parser.parse_args()
    import_driver(args.handoff, Path(__file__).resolve().parents[1])
