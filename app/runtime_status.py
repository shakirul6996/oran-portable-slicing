"""Read-only container state for GUI badges; never protocol-connectivity claims."""
import time
import json
import hashlib
from pathlib import Path
from simulation_lifecycle import clock_evidence
import pc2_lifecycle

_deadline = 0.0
_cached = {}


def invalidate():
    global _deadline
    _deadline = 0.0


def snapshot():
    global _deadline, _cached
    if time.monotonic() < _deadline:
        return _cached
    result = {}
    client = None
    try:
        import docker
        client = docker.from_env(timeout=2)
        for key, name in (('core', 'oran-portable-open5gs'), ('ran', 'oran-portable-ns3')):
            container = client.containers.get(name)
            state = container.attrs['State']
            result[key] = {'status': state['Status'],
                           'health': state.get('Health', {}).get('Status'),
                           'exit_code': state.get('ExitCode'),
                           'started_at': state.get('StartedAt'),
                           'finished_at': state.get('FinishedAt')}
            if key == 'ran' and container.attrs.get('Config', {}).get('Labels', {}).get('pc2.lifecycle.gated') == 'true':
                record = pc2_lifecycle.read('ns3')
                matches = record.get('container_id') == container.id[:12]
                result[key]['launch_state'] = record.get('state', 'idle') if matches else 'idle'
                result[key]['run_id'] = record.get('run_id') if matches else None
                result[key]['requested_at'] = record.get('requested_at') if matches else None
                result[key]['container_id'] = container.id[:12]
                try:
                    clock = json.loads(Path('/telemetry/workload-clock.json').read_text())
                    config_hash = hashlib.sha256(Path('/runtime-config/simulation.env').read_bytes()).hexdigest()
                except (OSError, ValueError):
                    clock, config_hash = {}, None
                result[key].update(clock_evidence(record if matches else {}, clock, config_hash))
    except Exception:
        # Do not print credentials, raw Docker errors or claim stopped/down.
        result = {'core': {'status': 'unknown'}, 'ran': {'status': 'unknown'}}
    finally:
        if client is not None:
            client.close()
    _cached, _deadline = result, time.monotonic() + 2
    return result
