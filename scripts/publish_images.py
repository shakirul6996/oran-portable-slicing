#!/usr/bin/env python3
"""PC2 terminal only. Tag/push approved EXISTING images; never builds or changes containers."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
CONTAINERS = {'gui':['oran-portable-gui','oran-portable-gui-pusher'],
              'bridge':['oran-portable-gui-bridge'], 'ns3':['oran-portable-ns3'],
              'open5gs':['oran-portable-open5gs'], 'flexric':['oran-portable-flexric']}

def run(args):
    return subprocess.run(args,check=True,text=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE).stdout.strip()

def require_absent(ref):
    result=subprocess.run(['docker','manifest','inspect',ref],text=True,capture_output=True)
    if result.returncode==0:
        raise RuntimeError('Target already exists; WILL NOT overwrite: '+ref)
    text=(result.stdout+'\n'+result.stderr).lower()
    if not ('manifest unknown' in text or 'no such manifest:' in text):
        raise RuntimeError('Cannot establish tag absence (network/auth/registry failure): '+ref+'\n'+text)

def preflight(data):
    if data['repository'] != 'shakirulewu/oran-portable' or set(data['images']) != set(CONTAINERS):
        raise RuntimeError('Unexpected publishing repository/component set')
    for component,value in data['images'].items():
        if value['tag'] != data['repository']+':'+component+'-v2':
            raise RuntimeError('Refusing non-v2 target: '+value['tag'])
    run(['docker','buildx','version'])
    # A known existing public tag must resolve first; errors never mean "absent".
    run(['docker','manifest','inspect',data['repository']+':gui-final'])
    for component,value in data['images'].items():
        expected=value['local_id']
        for container in CONTAINERS[component]:
            actual=run(['docker','inspect','-f','{{.Image}}',container])
            if actual!=expected:raise RuntimeError('Deployed identity mismatch: '+container)
        local=run(['docker','image','inspect','-f','{{.Id}}',expected])
        if local!=expected:raise RuntimeError('Local image identity mismatch: '+component)
        require_absent(value['tag'])
        local_tag=subprocess.run(['docker','image','inspect','-f','{{.Id}}',value['tag']],text=True,capture_output=True)
        if local_tag.returncode==0 and local_tag.stdout.strip()!=expected:
            raise RuntimeError('Conflicting local v2 tag exists; refusing to retag: '+value['tag'])

def publish(data):
    preflight(data)  # ALL FIVE checked before any tag/push.
    published={}
    for component,value in data['images'].items():
        require_absent(value['tag'])  # Recheck immediately before the write.
        run(['docker','tag',value['local_id'],value['tag']])
        result=subprocess.run(['docker','push',value['tag']],text=True,capture_output=True)
        print(result.stdout,end='');print(result.stderr,end='',file=sys.stderr)
        if result.returncode:raise RuntimeError('Push failed. Keep partial release evidence; do not overwrite tags on retry.')
        matches=re.findall(r'digest:\s*(sha256:[a-f0-9]{64})',result.stdout+'\n'+result.stderr)
        if not matches:raise RuntimeError('Push did not report a digest: '+component)
        inspect=run(['docker','buildx','imagetools','inspect',value['tag']])
        remote=re.search(r'^Digest:\s*(sha256:[a-f0-9]{64})\s*$',inspect,re.M)
        if not remote or remote.group(1)!=matches[-1]:raise RuntimeError('Registry digest verification failed: '+component)
        published[component]=dict(value,registry_digest=matches[-1])
        # Keep a public receipt after every successful image for partial-failure review.
        (ROOT/'release/images.published.json').write_text(json.dumps(published,indent=2)+'\n')
    for component,value in published.items():
        inspect=run(['docker','buildx','imagetools','inspect',value['tag']])
        if not re.search(r'^Digest:\s*'+re.escape(value['registry_digest'])+r'\s*$',inspect,re.M):
            raise RuntimeError('Final registry identity changed: '+component)
    (ROOT/'release/images.published.env').write_text(''.join(
        key.upper()+'_RELEASE_IMAGE='+value['tag']+'@'+value['registry_digest']+'\n'
        for key,value in published.items()))
    print('PASS: all five v2 images published and digests verified; GUI/Pusher use the same GUI reference.')

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--publish',action='store_true',help='Actually tag and push. Default performs read-only preflight.')
    args=parser.parse_args()
    try:
        data=json.loads((ROOT/'release/images.expected.json').read_text())
        if args.publish:publish(data)
        else:preflight(data);print('PASS: exact deployed/local IDs and all five absent v2 targets verified. No writes performed.')
    except Exception as exc:
        print('STOP: '+str(exc),file=sys.stderr);sys.exit(1)
