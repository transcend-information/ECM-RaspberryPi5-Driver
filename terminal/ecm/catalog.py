"""Select a verified kernel/runtime pair without losing catalog integrity."""
import copy
import hashlib
import json

NEW_PREFIX = '/usr/local/lib/transcend-ecm/libcamera-0.7.2'
NEW_LDCONF = '/etc/ld.so.conf.d/00-transcend-ecm-libcamera-0.7.conf'


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class SelectedManifest(dict):
    """The public mapping is a deployment view; catalog is its immutable source."""
    def __init__(self, view, catalog):
        super().__init__(view)
        self.catalog = copy.deepcopy(catalog)


def select_target(manifest, kernel, choice=None, *, sensor=None):
    catalog = manifest.catalog if isinstance(manifest, SelectedManifest) else manifest
    if not catalog.get('kernel_targets'):
        return manifest
    data = copy.deepcopy(catalog)
    targets = data.pop('kernel_targets')
    default_kernel = data['baseline']['kernel']
    if kernel in targets:
        data.update(targets[kernel])
    if choice is None and isinstance(manifest, SelectedManifest) and manifest['selection']['requested_kernel'] == kernel:
        choice = manifest['selection'].get('choice')
        sensor = sensor or manifest['selection'].get('runtime_sensor')
    if choice:
        option = next((row for row in data['manager']['runtimes']
                       if row['id'] == choice and kernel in row['kernels']), None)
        if option is None:
            raise ValueError('Runtime selection unavailable for this kernel: ' + str(choice))
        if option.get('linear4'):
            driver = data['manager']['linear4'].get(kernel)
            if not driver:
                raise ValueError('No four-mode driver delivered for ' + kernel)
            data['profiles']['gc2093'] = driver
        data['profiles'].update(option.get('driver_profiles', {}).get(kernel, {}))
        if option.get('host'):
            data['baseline']['app_version'] = option['host']['app_version']
            data['runtime'] = {**option['host'], 'stack_id': choice,
                               'files': [option['official_tuning']] if 'official_tuning' in option else [],
                               'supported_profiles': option['sensors'], 'available': True}
        if sensor == 'gc2093' and option.get('official_gc2093'):
            data['runtime']['files'] = option['official_gc2093']
    selected = data['baseline']['kernel']
    data['selection'] = {'requested_kernel': kernel, 'target_kernel': selected,
                         'supported': kernel == default_kernel or kernel in targets,
                         'catalog_sha256': digest(catalog)}
    if choice:
        data['selection']['choice'] = choice
        if sensor and option.get('official_gc2093') and sensor == 'gc2093':
            data['selection']['runtime_sensor'] = sensor
    return SelectedManifest(data, catalog)


def catalog_entries(manifest):
    catalog = manifest.catalog if isinstance(manifest, SelectedManifest) else manifest
    result = []
    for target in [catalog, *catalog.get('kernel_targets', {}).values()]:
        result.extend(entry for profile in target['profiles'].values() for entry in profile.get('files', []))
        result.extend(target.get('runtime', {}).get('files', []))
    for driver in catalog.get('manager', {}).get('linear4', {}).values():
        result.extend(driver['files'])
    for option in catalog.get('manager', {}).get('runtimes', []):
        result.extend(option.get('official_gc2093', []))
        if 'official_tuning' in option:
            result.append(option['official_tuning'])
        for profiles in option.get('driver_profiles', {}).values():
            for profile in profiles.values():
                result.extend(profile['files'])
    return result


def package_view(catalog, kernel, choice, sensor):
    option = next((row for row in catalog['manager']['runtimes']
                   if row['id'] == choice and kernel in row['kernels'] and sensor in row['sensors']), None)
    if option is None:
        raise ValueError('No such target package for ' + sensor)
    view = select_target(catalog, kernel, choice, sensor=sensor)
    view['selection']['package_target'] = sensor
    return view


def runtime_paths(runtime):
    layout = runtime.get('layout', 'legacy-0.5')
    if layout == 'legacy-0.5':
        prefix, version, abi = '/usr/local', '0.5.2', '0.5'
    elif layout == 'isolated-0.7':
        prefix, version, abi = NEW_PREFIX, '0.7.2', '0.7'
    else:
        raise ValueError('Unknown runtime layout')
    if runtime.get('app_soname', 'libcamera.so.0.5') != 'libcamera.so.' + abi:
        raise ValueError('Runtime ABI differs from its layout')
    libdir = prefix + '/lib/aarch64-linux-gnu'
    return {'prefix': prefix, 'version': version, 'abi': abi, 'libdir': libdir,
            'ipa_dir': libdir + '/libcamera/ipa', 'proxy_dir': prefix + '/libexec/libcamera',
            'tuning_dir': prefix + '/share/libcamera/ipa/rpi/pisp',
            'ldconf': NEW_LDCONF if layout == 'isolated-0.7' else None}
