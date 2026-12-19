"""Authoritative portable run evidence. Source event time is not KPI freshness."""
import math
import re

STATES = frozenset(('idle', 'starting', 'running', 'completed', 'stopped', 'failed', 'unknown'))
TERMINAL = frozenset(('completed', 'stopped', 'failed'))


def clock_evidence(record, clock, configuration_sha256):
    """Require this launch token, its config, and positive simulator progress."""
    try:
        identity = record['run_id']
        source = clock['run_id']
        elapsed, end = float(clock['sim_time']), float(clock['end_time'])
        valid = (isinstance(identity, str) and bool(re.fullmatch(r'[a-f0-9]{32}', identity))
                 and clock.get('lifecycle_run_id') == identity
                 and isinstance(source, str) and bool(re.fullmatch(r'[0-9]{13}', source))
                 and int(source) >= float(record['requested_at']) * 1000
                 and record.get('configuration_sha256') == configuration_sha256
                 and isinstance(configuration_sha256, str) and len(configuration_sha256) == 64
                 and math.isfinite(elapsed) and math.isfinite(end) and 0 < elapsed <= end
                 and clock.get('state') in ('running', 'completed'))
    except (KeyError, ValueError, TypeError, OverflowError):
        valid = False
    return {'ready': bool(valid), 'simulation_run_id': source if valid else None,
            'clock_state': clock.get('state') if valid else None}


def portable_state(ran):
    """Normal completion requires the current gated run's completion evidence."""
    launch, process = ran.get('launch_state'), ran.get('status')
    if launch == 'idle':
        return 'idle'
    if launch == 'stopped':
        return 'stopped'
    if launch == 'failed' or process == 'dead':
        return 'failed'
    if process == 'exited':
        if ran.get('exit_code') != 0:
            return 'failed' if ran.get('exit_code') is not None else 'unknown'
        return 'completed' if launch == 'completed' else 'failed'
    if process in ('running', 'created', 'restarting') and launch in ('armed', 'running', 'completed'):
        return 'running' if process == 'running' and ran.get('ready') else 'starting'
    return 'unknown'
