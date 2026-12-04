"""Read-only startup capabilities for the general ECM Manager."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

TOOLS = {'v4l-utils': ('v4l2-ctl', 'media-ctl'), 'psmisc': ('fuser',)}
IMPACT = {'v4l-utils': 'Mode enumeration or media topology is unavailable.',
          'psmisc': 'Camera ownership and release cannot be verified.'}
SUPPORTED = ('6.12.25+rpt-rpi-2712','6.18.60+rpt-rpi-2712')


def command(args, timeout=15):
    try:
        r = subprocess.run(args, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           timeout=timeout, env={**os.environ,'LC_ALL':'C','LANGUAGE':'en'})
        return r.returncode, r.stdout[-150000:]
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, str(exc)


def version(package, run):
    rc, text = run(['/usr/bin/dpkg-query','-W','-f=${db:Status-Status} ${Version}',package])
    status, _, value = text.strip().partition(' ')
    return value if not rc and status=='installed' else None


def policy(package, run):
    rc, text = run(['/usr/bin/apt-cache','policy',package])
    match = re.search(r'^\s*Candidate:\s+(\S+)',text,re.M)
    return (match[1] if not rc and match and match[1]!='(none)' else None, text.strip())


def inspect_tools(run=command, which=shutil.which):
    rows=[]
    for pkg, names in TOOLS.items():
        paths={name:which(name) for name in names}
        installed=version(pkg,run)
        candidate, sources=policy(pkg,run)
        missing=[n for n,p in paths.items() if not p]
        status='Missing' if missing else 'Available'
        details=[]
        capabilities={name:bool(path) for name,path in paths.items()}
        if pkg=='v4l-utils':
            for name, flag, required in [('v4l2-ctl','--help-subdev',['--list-subdev-mbus-codes','--list-subdev-framesizes','--list-subdev-frameintervals']),
                                         ('media-ctl','--help',['--print-topology'])]:
                if not paths[name]:
                    continue
                rc,out=run([paths[name],flag])
                if rc or any(v not in out for v in required):
                    capabilities[name]=False
                    details.append(name+' lacks a required enumeration option')
        elif paths['fuser']:
            with Path(__file__).open('rb') as stream:
                rc,out=run([paths['fuser'],stream.name])
            if rc or str(os.getpid()) not in re.findall(r'\b\d+\b',out):
                capabilities['fuser']=False
                details.append('fuser did not identify the known read-only file owner')
        if not missing and not all(capabilities.values()):
            status='Capability unavailable'
        rows.append(dict(package=pkg, installed=installed, candidate=candidate, sources=sources,
                         status=status, missing=missing, details=details,capabilities=capabilities,
                         impact=IMPACT[pkg]))
    return rows


def inspect(report, runtime, inventory, *, run=command, which=shutil.which):
    actual=report['actual']; kernel=actual['kernel']
    target=(actual.get('model') or '').startswith('Raspberry Pi 5') and actual.get('architecture')=='aarch64' and kernel in SUPPORTED
    tools=inspect_tools(run,which)
    package_rc, package_status = run(['/usr/bin/dpkg-query','-W','-f=${db:Status-Status} ${Version}','transcend-ecm-terminal'])
    package_status = package_status.strip() if not package_rc else 'Not registered'
    return dict(platform=actual.get('model'),architecture=actual.get('architecture'),kernel=kernel,
                exact_target=target,supported=list(SUPPORTED),os=actual.get('os_name'),glibc=actual.get('glibc'),
                python='.'.join(map(str,sys.version_info[:3])),python_ok=sys.version_info>=(3,9),
                manager_package=package_status,driver_version=report['module'].get('loaded_version'),
                driver_srcversion=report['module'].get('loaded_srcversion'),driver_matches=report['module'].get('loaded_identity_matches'),
                installed_stack=actual.get('libcamera_version'),app_version=actual.get('app_version'),
                runtime=runtime['label'] if runtime else None,tools=tools,
                desktop=bool(os.environ.get('WAYLAND_DISPLAY') or os.environ.get('DISPLAY')),
                mode_count=len(inventory.get('raw_modes',[])),mode_reason=inventory.get('reason'),
                ready=bool(package_status.startswith("installed ") and target and report['module'].get('loaded_identity_matches') and runtime and inventory.get('raw_modes') and all(r['status']=='Available' for r in tools)))
