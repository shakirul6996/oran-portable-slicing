#!/usr/bin/env python3
"""Bridge actual source timestamps into GUI topology and energy metadata."""
import csv
import io
import json
import math
import os
from pathlib import Path
import re
import time
from kpi_schema import epoch_ms, numeric
from topology_config import configured_topology, LogObservations

SIM_ID = os.getenv('GUI_SIM_ID', 'open5gs-slicing-demo')
RUNTIME_CONFIG = Path('/runtime-config/simulation.env')
STALE_SECONDS = float(os.getenv('KPI_STALE_SECONDS', '10'))


def get_runtime_settings():
    try:
        return dict(line.split('=', 1) for line in RUNTIME_CONFIG.read_text().splitlines()
                    if '=' in line and not line.startswith('#'))
    except OSError:
        return {}


def get_topology(settings):
    n_gnbs = max(1, int(settings.get("N_GNBS", 3)))
    distance = float(settings.get("CELL_DISTANCE", 1000))

    topology = {2: (2000.0, 2000.0)}
    for index in range(1, n_gnbs):
        angle = 2 * math.pi * (index - 1) / max(1, n_gnbs - 1)
        topology[index + 2] = (
            2000 + distance * math.cos(angle),
            2000 + distance * math.sin(angle)
        )
    return topology


def atomic_write(filename, content):
    target = Path(filename)
    # Do not replace an unchanged source snapshot just to refresh its mtime.
    if target.exists() and target.read_text() == content:
        return
    temporary = target.with_suffix(target.suffix + '.bridge.tmp')
    temporary.write_text(content)
    os.replace(temporary, target)


class SourceTracker:
    def __init__(self):
        self.files = {}

    def scan(self, directory=Path('.')):
        paths = sorted(p for p in directory.glob('*-cell-*.txt')
                       if p.name.startswith(('du-cell-', 'cu-up-cell-', 'cu-cp-cell-')))
        present = set(paths)
        self.files = {p: s for p, s in self.files.items() if p in present}
        for path in paths:
            stat = path.stat()
            state = self.files.get(path)
            with path.open('rb') as f:
                header = f.readline(65537)
                if not header.endswith(b'\n'):
                    continue
                first_row = f.readline(65537)
                first_record = first_row if first_row.endswith(b'\n') else b''
                if state:
                    f.seek(max(0, state['offset'] - 128))
                    anchor = f.read(min(state['offset'], 128))
                if (not state or state['identity'] != (stat.st_dev, stat.st_ino)
                        or state['offset'] > stat.st_size or state['header'] != header
                        or state['first_record'] != first_record
                        or anchor != state['anchor']):
                    state = {'identity': (stat.st_dev, stat.st_ino), 'header': header,
                             'first_record': first_record,
                             'offset': len(header), 'first': None, 'latest': None,
                             'ues': {}}
                f.seek(state['offset'])
                for _ in range(4096):
                    start = f.tell()
                    raw = f.readline(65537)
                    if len(raw) > 65536:
                        raise ValueError('oversized source row')
                    if not raw or not raw.endswith(b'\n'):
                        f.seek(start)
                        break
                    row = next(csv.reader([raw.decode()], strict=True))
                    if len(row) < 2:
                        raise ValueError('incomplete source row')
                    timestamp = epoch_ms(row[0])
                    state['first'] = timestamp if state['first'] is None else min(state['first'], timestamp)
                    state['latest'] = timestamp if state['latest'] is None else max(state['latest'], timestamp)
                    if path.name.startswith('cu-cp-'):
                        state['ues'][int(row[1])] = timestamp
                state['offset'] = f.tell()
                f.seek(max(0, state['offset'] - 128))
                state['anchor'] = f.read(min(state['offset'], 128))
                self.files[path] = state
        active = [s for s in self.files.values() if s['latest'] is not None]
        if not active:
            return None, None, {}
        run_start = min(s['first'] for s in active)
        latest = max(s['latest'] for s in active)
        associations = {}
        for path, state in self.files.items():
            cell = int(re.search(r'cell-(\d+)', path.name).group(1))
            for ue, timestamp in state['ues'].items():
                if ue not in associations or timestamp > associations[ue][0]:
                    associations[ue] = (timestamp, cell)
        return run_start, latest, associations


def read_energy(cell, run_start, directory=Path('.')):
    path = directory / f'energyfilecell{cell}.csv'
    if not path.exists() or path.stat().st_mtime_ns // 1000000 < run_start - 1000:
        return None
    stat = path.stat()
    # Only the last complete rows are needed, regardless of trace size.
    with path.open('rb') as f:
        start = max(0, stat.st_size - 8192)
        f.seek(start)
        lines = f.read(8192).splitlines(keepends=True)
    if start:
        lines = lines[1:]
    samples = []
    for raw in lines:
        if not raw.endswith(b'\n'):
            continue
        try:
            row = next(csv.reader([raw.decode()]))
            samples.append((numeric(row[0]), numeric(row[1])))
        except (ValueError, IndexError):
            continue
    if not samples:
        return None
    power = None
    if len(samples) >= 2:
        dt = samples[-1][0] - samples[-2][0]
        de = samples[-1][1] - samples[-2][1]
        if dt > 0 and de >= 0:
            power = de / dt
    return stat.st_mtime_ns // 1000000, samples[-1][1], power


def csv_text(headers, rows):
    stream = io.StringIO(newline='')
    writer = csv.writer(stream, lineterminator='\n')
    writer.writerow(headers)
    writer.writerows(rows)
    return stream.getvalue()


def publish(tracker, directory=Path('.'), now_ms=None):
    now_ms = int(time.time() * 1000) if now_ms is None else now_ms
    settings = get_runtime_settings()
    config = configured_topology(RUNTIME_CONFIG)
    if not hasattr(tracker, 'log_observations'):
        tracker.log_observations = LogObservations()
    observations = tracker.log_observations.scan(
        (config['config_sha256'], config['config_mtime_ms']) if config else None)
    source_status = 'available'
    try:
        run_start, source_time, associations = tracker.scan(directory)
        if source_time is None:
            source_status = 'missing'
    except (OSError, ValueError, csv.Error, UnicodeError):
        run_start, source_time, associations = None, None, {}
        source_status = 'invalid_or_unavailable'
    if config:
        sidecar = dict(config, generated_at_ms=now_ms, source_status=source_status,
                       source_timestamp_ms=source_time, associations=observations,
                       simulation_id=SIM_ID)
        atomic_write(directory / 'configured-topology.json', json.dumps(sidecar, sort_keys=True) + '\n')
    # Position frames are generated by ns-3, not by this bridge. Bridge heartbeats
    # must not refresh a stopped or previous run's coordinates.
    from mobility_telemetry import read_snapshot
    try:
        clock = json.loads((directory / 'workload-clock.json').read_text())
    except (OSError, ValueError):
        clock = {}
    if clock.get('state') not in ('running', 'completed') or clock.get('sim_time', 0) <= 0:
        return
    observed = read_snapshot(config,clock.get('run_id'),clock.get('lifecycle_run_id'),
                             directory / 'mobility-state.json',now_ms=now_ms,allow_completed=True)
    frame=observed['frame']
    if frame is None: return
    timestamp=frame['source_timestamp_ms']; run_start=int(frame['run_id'])
    gnbs,ues=[],[]
    for cell in frame['cells']:
        energy = read_energy(cell['cell_id'],run_start,directory)
        energy_time,joules,watts=energy if energy else ('','','')
        gnbs.append([timestamp,cell['cell_id'],cell['x'],cell['y'],SIM_ID,run_start,timestamp,now_ms,
                     energy_time,joules,watts if watts is not None else ''])
    for ue in frame['ues']:
        cell=ue['cell_id'] if ue['cell_id'] and ue['rnti'] else 0
        ues.append([timestamp,ue['ue_id'],ue['x'],ue['y'],'mmwave',cell,SIM_ID,run_start,timestamp,now_ms])
    atomic_write(directory / 'gnbs.txt',csv_text(
        ['timestamp','id','x','y','simid','source_run_start_ms','source_timestamp_ms','bridge_refresh_ms',
         'energy_source_timestamp_ms','energy_j','power_w'],gnbs))
    atomic_write(directory / 'ue_position.txt',csv_text(
        ['timestamp','id','x','y','type','cell','simid','source_run_start_ms','source_timestamp_ms','bridge_refresh_ms'],ues))


def main():
    tracker = SourceTracker()
    last_error = float('-inf')
    while True:
        try:
            publish(tracker)
        except (OSError, ValueError, csv.Error, UnicodeError):
            now = time.monotonic()
            if now - last_error >= 60:
                print('Bridge source unavailable or malformed; retaining source age', flush=True)
                last_error = now
        time.sleep(1)


if __name__ == '__main__':
    main()
