"""Validate simulator-observed positions; no coordinate synthesis or clock-age conflation."""
import json
import math
import os
import re
from pathlib import Path
import time

PATH = Path('/telemetry/mobility-state.json')


def read_snapshot(configuration, run_id, lifecycle_run_id, path=PATH, now_ms=None, max_age_ms=10000, allow_completed=False):
    now_ms = time.time_ns() // 1000000 if now_ms is None else now_ms
    def unavailable(status, reason):
        return dict(status=status, reason=reason, frame=None)
    try:
        with Path(path).open() as stream:
            raw = json.load(stream)
            written_ms = os.fstat(stream.fileno()).st_mtime_ns // 1000000
    except FileNotFoundError:
        return unavailable('missing', 'Simulator mobility snapshot not recorded')
    except (OSError, ValueError):
        return unavailable('unavailable', 'Simulator mobility snapshot unreadable')
    try:
        if not isinstance(raw, dict) or type(raw.get('schema')) is not int or raw.get('schema') != 1 or not configuration:
            raise ValueError('schema/configuration')
        if (not isinstance(run_id,str) or not re.fullmatch(r'[0-9]{13}',run_id)
                or not isinstance(lifecycle_run_id,str) or not re.fullmatch(r'[a-f0-9]{32}',lifecycle_run_id)
                or not isinstance(configuration.get('config_sha256'),str)
                or not re.fullmatch(r'[a-f0-9]{64}',configuration['config_sha256'])):
            raise ValueError('run/configuration identity')
        if (not run_id or not lifecycle_run_id or raw.get('run_id') != run_id
                or raw.get('lifecycle_run_id') != lifecycle_run_id
                or raw.get('configuration_sha256') != configuration.get('config_sha256')):
            return unavailable('previous_run', 'Position run/launch/configuration does not match')
        historical = raw.get('state') == 'completed' and allow_completed
        if raw.get('state') != 'running' and not historical:
            return unavailable('historical', 'Simulator position producer is no longer running')
        elapsed, end = raw['sim_time_ns'], raw['end_time']
        if (type(elapsed) is not int or elapsed < 0 or type(end) not in (int,float)
                or not math.isfinite(end) or not 0 <= elapsed <= end * 1e9
                or type(raw['source_timestamp_ms']) is not int
                or raw['source_timestamp_ms'] != int(run_id) + elapsed // 1000000):
            raise ValueError('source time')
        def positions(items, id_key, expected):
            if not isinstance(items,list): raise ValueError('positions')
            ids=[]
            for item in items:
                if not isinstance(item,dict) or type(item.get(id_key)) is not int: raise ValueError('identity')
                ids.append(str(item[id_key]))
                if any(type(item.get(k)) not in (int,float) or not math.isfinite(item[k]) for k in ('x','y','z')):
                    raise ValueError('coordinates')
                if not (-1e-6 <= item['x'] <= 4000+1e-6 and -1e-6 <= item['y'] <= 4000+1e-6):
                    raise ValueError('bounds')
            if len(ids)!=len(set(ids)) or set(ids)!=set(expected): raise ValueError('scope')
        positions(raw['ues'],'ue_id',configuration['ues'])
        positions(raw['cells'],'cell_id',configuration['cells'])
        imsis=[]
        for ue in raw['ues']:
            if (type(ue.get('imsi')) is not int or ue['imsi'] <= 0 or type(ue.get('rnti')) is not int
                    or ue['rnti'] < 0 or type(ue.get('cell_id')) is not int
                    or (ue['cell_id'] != 0 and str(ue['cell_id']) not in configuration['cells'])):
                raise ValueError('RRC attribution')
            imsis.append(ue['imsi'])
        if len(imsis)!=len(set(imsis)): raise ValueError('IMSI scope')
    except (KeyError, TypeError, ValueError, OverflowError):
        return unavailable('invalid', 'Malformed or incompatible simulator position evidence')
    age = now_ms - written_ms
    if historical:
        return dict(status='historical', reason='Final simulator snapshot (not live)', frame=raw,
                    observed_wall_ms=written_ms, source_timestamp_ms=raw['source_timestamp_ms'], age_wall_ms=age)
    if age < -5000: return unavailable('unavailable', 'Position ingestion clock skew')
    if age > max_age_ms: return unavailable('stale', 'No recent simulator position publication')
    return dict(status='recorded', reason='Simulator MobilityModel/RRC snapshot', frame=raw,
                observed_wall_ms=written_ms, source_timestamp_ms=raw['source_timestamp_ms'], age_wall_ms=age)
