#!/usr/bin/env python3
"""Static checks only. Compose config resolution does not contact the Docker daemon."""
import ast
import hashlib
import json
from pathlib import Path
import subprocess
import sys
ROOT=Path(__file__).resolve().parents[1]
def validate():
    model=json.loads(subprocess.check_output([str(ROOT/'scripts/compose.sh'),'--profile','simulation','--profile','demo-traffic','config','--format','json'],text=True))
    services=model['services']
    expected=json.loads((ROOT/'release/images.expected.json').read_text())
    mapping={'gui':'gui','gui-pusher':'gui','gui-bridge':'bridge','ns3-ran':'ns3','open5gs':'open5gs','demo-traffic':'open5gs','flexric':'flexric'}
    for name,key in mapping.items():
        assert services[name]['image'].split('@')[0]==expected['images'][key]['tag'],name
    assert services['gui']['image']==services['gui-pusher']['image']
    assert services['gui-bridge']['image']!=services['gui']['image']
    assert all('build' not in value for value in services.values())
    assert services['influxdb']['image']==expected['influxdb']
    assert services['ns3-ran']['profiles']==['simulation']
    assert services['demo-traffic']['profiles']==['demo-traffic']
    for name in ['ns3-ran','demo-traffic']:
        s=services[name];assert s['restart']=='no'
        assert '/lifecycle/pc2_launch.py' in s.get('entrypoint',[])+s['command']
    for service in services.values():
        for volume in service.get('volumes',[]):
            if volume['type']=='bind' and volume['source']!='/var/run/docker.sock':
                assert Path(volume['source']).resolve().is_relative_to(ROOT),volume
    assert hashlib.sha256((ROOT/'scripts/pc2_run_scenario.sh').read_bytes()).hexdigest()==expected['baseline_launcher_sha256']
    for folder in ['scripts','repairs']:
        for p in (ROOT/folder).rglob('*.py'):ast.parse(p.read_text())
    for p in [ROOT/'start.sh',*(ROOT/'scripts').glob('*.sh')]:subprocess.run(['bash','-n',str(p)],check=True)
    for p in [ROOT/'compose.yaml',ROOT/'runtime-config/simulation.env.example',ROOT/'scripts/pc2_run_scenario.sh']:
        assert 'static-221' not in p.read_text() and 'profileRng' not in p.read_text()
    defaults=subprocess.check_output([str(ROOT/'scripts/compose.sh'),'config','--services'],text=True).splitlines()
    assert set(defaults)=={'open5gs','flexric','influxdb','gui','gui-bridge','gui-pusher'}
    print('PASS: pull-only Compose, approved image tags, shared GUI/Pusher, separate Bridge, gated workers, baseline launcher, script syntax.')
if __name__=='__main__':validate()
