#!/usr/bin/env python3
"""Start one bounded basic KPM xApp for each verified running ns-3 lifecycle."""
from __future__ import annotations
import argparse, json, os, re, signal, subprocess, time
from pathlib import Path
STOP=False
def _stop(*_):
    global STOP; STOP=True
def eligible(state, requested_at, log_mtime, log_bytes, ngnbs, seen):
    rid=state.get('run_id')
    return (isinstance(rid,str) and re.fullmatch(r'[0-9a-f]{32}',rid) is not None
            and rid not in seen and state.get('state')=='running'
            and isinstance(requested_at,(int,float)) and log_mtime >= requested_at
            and log_bytes.count(b'Received SETUP-RESPONSE-SUCCESS') >= ngnbs+1)
def main(root:Path):
    global STOP
    signal.signal(signal.SIGTERM,_stop); signal.signal(signal.SIGINT,_stop)
    life=root/'runtime-lifecycle'; logdir=root/'logs'; cfg=root/'runtime-config/simulation.env'
    status_path=life/'ns3-status.json'; runtime_log=logdir/'runtime-slice.log'
    settings=dict(line.split('=',1) for line in cfg.read_text().splitlines() if '=' in line and not line.lstrip().startswith('#'))
    ngnbs=int(settings['N_GNBS']); seen=set()
    base=['docker','compose','--env-file','.env.v2.1.1','-f','compose.portable-v2.1.1.yaml','exec','-T','-e','XAPP_DURATION=100','flexric','stdbuf','-o0','-e0','/opt/flexric/build/examples/xApp/c/monitor/xapp_kpm_moni']
    while not STOP:
        try:
            state=json.loads(status_path.read_text()); raw=runtime_log.read_bytes(); mt=runtime_log.stat().st_mtime
            if eligible(state,float(state.get('requested_at',-1)),mt,raw,ngnbs,seen):
                rid=state['run_id']; seen.add(rid); out=logdir/f'kpm-{rid}.log'
                with out.open('x') as stream:
                    print(f'[KPM-START] run_id={rid}',flush=True)
                    child=subprocess.Popen(base,stdout=stream,stderr=subprocess.STDOUT,start_new_session=True,cwd=root)
                    while child.poll() is None and not STOP: time.sleep(.25)
                    if STOP and child.poll() is None:
                        os.killpg(child.pid,signal.SIGTERM)
                    code=child.wait(timeout=10)
                    print(f'[KPM-END] run_id={rid} exit_code={code}',flush=True)
        except FileNotFoundError: pass
        except Exception as exc:
            # Keep the cause short; do not echo config, environment, or credential data.
            print('[KPM-MONITOR] iteration failed: '+type(exc).__name__,flush=True)
        for _ in range(4):
            if STOP: break
            time.sleep(.25)
if __name__=='__main__':
    ap=argparse.ArgumentParser(); ap.add_argument('--root',type=Path,default=Path.cwd()); a=ap.parse_args(); main(a.root.resolve())
