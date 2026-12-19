"""Run-scoped acknowledged KPI archive. Never changes live freshness or Influx data."""
import json
import hashlib
import math
import os
from pathlib import Path
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta

DEFAULT = '/telemetry/kpi-history.sqlite3'


def _connect(path=None, readonly=False):
    target = Path(path or os.getenv('KPI_HISTORY_PATH', DEFAULT)).resolve()
    if readonly:
        return sqlite3.connect(target.as_uri() + '?mode=ro', uri=True, timeout=5)
    db = sqlite3.connect(str(target), timeout=5)
    db.execute('CREATE TABLE IF NOT EXISTS runs (id TEXT PRIMARY KEY, metadata TEXT NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS samples (run TEXT, cell TEXT, name TEXT, timestamp INTEGER, value REAL, ack INTEGER, PRIMARY KEY(run,cell,name,timestamp))')
    return db


@contextmanager
def connect(path=None, readonly=False):
    db = _connect(path, readonly)
    try:
        with db:
            yield db
    finally:
        db.close()


def context(directory=Path('/telemetry'), config=Path('/runtime-config/simulation.env'), lifecycle=Path('/runtime-lifecycle/ns3-status.json')):
    try:
        clock = json.loads((directory / 'workload-clock.json').read_text())
        run = str(clock['run_id'])
        if not re.fullmatch(r'[0-9]{13}', run):
            return None
        start = int(run)
        elapsed = float(clock['sim_time'])
        duration = float(clock['end_time'])
        if not math.isfinite(duration) or duration < 0 or not math.isfinite(elapsed) or not 0 <= elapsed <= duration:
            return None
        data = dict(id=run, start_ms=start, observed_end_ms=start + round(elapsed * 1000),
                    configured_end_ms=start + round(float(clock['end_time']) * 1000),
                    state=clock['state'], boundary_basis='workload-clock', configuration=None,
                    lifecycle_id=None)
        # Only capture configuration/lifecycle written before this clock epoch.
        if config.exists() and config.stat().st_mtime_ns // 1000000 <= start:
            raw = config.read_text()
            data['configuration_sha256'] = hashlib.sha256(raw.encode()).hexdigest()
            data['configuration'] = dict(line.split('=', 1) for line in raw.splitlines()
                                         if '=' in line and not line.lstrip().startswith('#'))
        if lifecycle.exists():
            record = json.loads(lifecycle.read_text())
            requested = record.get('requested_at')
            if config.exists() and requested is not None and config.stat().st_mtime_ns // 1000000 <= requested * 1000 <= start:
                data['lifecycle_id'] = record.get('run_id')
        return data
    except (OSError, ValueError, KeyError, TypeError):
        return None


def archive(points, stem, run, acknowledged_at, path=None):
    if not run:
        return
    artifact_run = re.search(r'-run-([0-9]{13})$', stem)
    if artifact_run and artifact_run[1] != run['id']:
        return
    match = re.fullmatch(r'(?:du|cu-up|cu-cp|cell-kpi|cell-radio)-cell-([0-9]+)(?:-run-[0-9]{13})?', stem)
    cell = match[1] if match else None
    with connect(path) as db:
        old = db.execute('SELECT metadata FROM runs WHERE id=?', (run['id'],)).fetchone()
        metadata = json.loads(old[0]) if old else dict(run)
        # The scheduler may create a placeholder before the first KPI batch.
        for key in ('configuration','configuration_sha256','configured_end_ms','lifecycle_id','boundary_basis'):
            if run.get(key) is not None: metadata[key]=run[key]
        metadata['observed_end_ms'] = max(metadata['observed_end_ms'], run['observed_end_ms'])
        metadata['state'] = run['state']
        if cell is not None:
            metadata['telemetry_sources'] = sorted(set(metadata.get('telemetry_sources', [])) | {stem + '.txt'})
        db.execute('INSERT OR REPLACE INTO runs VALUES (?,?)', (run['id'], json.dumps(metadata)))
        if cell is None:
            return  # Record manifest only; no energy/topology timestamp inference.
        for point in points:
            t = point['time']
            value = point['fields']['value']
            if run['start_ms'] <= t <= run['configured_end_ms'] and isinstance(value, (int, float)) and math.isfinite(value):
                db.execute('INSERT INTO samples VALUES (?,?,?,?,?,?) ON CONFLICT(run,cell,name,timestamp) DO UPDATE SET value=excluded.value, ack=COALESCE(excluded.ack,samples.ack)',
                           (run['id'], cell, point['measurement'][len('kpi_v3_'):], t, value, acknowledged_at))


def list_runs(path=None):
    if not Path(path or os.getenv('KPI_HISTORY_PATH', DEFAULT)).exists():
        return []
    with connect(path, readonly=True) as db:
        runs = [json.loads(row[0]) for row in db.execute('SELECT metadata FROM runs')]
    for run in runs:
        stamp = datetime.fromtimestamp(run['start_ms']/1000, timezone(timedelta(hours=9)))
        run['start_kst'] = stamp.strftime('%d %b %Y, %H:%M:%S KST')
    return sorted(runs, key=lambda run: run['start_ms'], reverse=True)


def history(run_id, path=None):
    run = next((r for r in list_runs(path) if r['id'] == run_id), None)
    if run is None:
        return {'state': 'unavailable', 'reason': 'No verified archived run boundaries', 'metrics': []}
    groups = {}
    with connect(path, readonly=True) as db:
        # Run and verified time interval constrain samples BEFORE aggregation.
        rows = db.execute('SELECT cell,name,timestamp,value,ack FROM samples WHERE run=? AND timestamp>=? AND timestamp<=? ORDER BY timestamp',
                          (run_id, run['start_ms'], run['observed_end_ms']))
        for cell, name, timestamp, value, ack in rows:
            groups.setdefault((cell, name), []).append(dict(source_timestamp_ms=timestamp, value=value, ingested_at_ms=ack))
    metrics = []
    for (cell, name), series in groups.items():
        peak = max(series, key=lambda point: point['value'])
        metrics.append(dict(cell_id=cell, measurement=name, state='recorded', last=series[-1]['value'],
                            source_timestamp_ms=series[-1]['source_timestamp_ms'], peak=peak['value'],
                            peak_source_timestamp_ms=peak['source_timestamp_ms'],
                            average=sum(p['value'] for p in series)/len(series),
                            average_basis='arithmetic mean of recorded reports', series=series))
    from kpi_schema import UE_FIELDS, CELL_FIELDS, CELL_REPORT_FIELDS
    config = run.get('configuration') or {}
    cells = set(cell for cell, name in groups)
    if config.get('N_GNBS', '').isdigit():
        cells.update(str(cell) for cell in range(2, min(255, int(config['N_GNBS']))+2))
    ues = set(re.match(r'ue_([0-9]+)_', name).group(1) for cell, name in groups if name.startswith('ue_'))
    expected = []
    for cell in sorted(cells, key=int):
        for ue in sorted(ues, key=int):
            # Do not assign configured UEs to a historical cell. Only observed pairs.
            if any(c == cell and name.startswith('ue_' + ue + '_') for c, name in groups):
                expected.extend((cell, 'ue_' + ue + '_' + suffix, 'missing') for suffix in sorted(set(UE_FIELDS.values())))
        expected.extend((cell, 'du-cell-' + cell + '_' + suffix, 'missing') for suffix in
                        sorted(set(CELL_FIELDS.values())) if 'cellaverage' not in suffix and 'celldltxvolume' not in suffix)
        expected.extend([(cell, 'cu-up-cell-' + cell + '_drb.pdcpsdudelaydl (cellaveragelatency)', 'unsupported'),
                         (cell, 'cu-up-cell-' + cell + '_m_pdcpbytesdl (celldltxvolume)', 'unsupported'),
                         (cell, 'cu-cp-cell-' + cell + '_l3 serving sinr', 'unsupported')])
    if config.get('N_UES', '').isdigit():
        for ue in range(1, min(1000, int(config['N_UES'])) + 1):
            if str(ue) not in ues:
                expected.extend((None, 'ue_' + str(ue) + '_' + suffix, 'missing')
                                for suffix in sorted(set(UE_FIELDS.values())))
    for cell in sorted(cells, key=int):
        for kind, fields in CELL_REPORT_FIELDS.items():
            expected.extend((cell, f'{kind}-cell-{cell}_{field}', 'missing') for field in fields)
    for cell, name, state in expected:
        if (cell, name) not in groups:
            metrics.append(dict(cell_id=cell, measurement=name, state=state, last=None, peak=None,
                                average=None, source_timestamp_ms=None, series=[]))
    coverage = []
    # Only expose application counters from the matching completed run.
    if re.fullmatch(r'[0-9]{13}', run_id):
        log = Path('/runtime-logs/runtime-slice.log')
        if log.is_file():
            text = log.read_text(errors='replace')
            if re.findall(r'\[RUN-CLOCK\] epoch_ms=(\d+)', text) == [run_id]:
                radio = {}
                for ue, nr, lte in re.findall(r'\[SLICE-STATE\] IMSI=(\d+) mmCell=(\d+) mmRNTI=\d+ lteCell=(\d+)', text):
                    radio[ue] = (nr,lte)
                for ue, port, count in re.findall(r'\[UE-DL-RX\] IMSI=(\d+) port=(\d+) appIndex=\d+ packets=(\d+)', text):
                    nr,lte = radio.get(ue, (None,None))
                    coverage.append(dict(ue=ue,port=port,packets=int(count),nr=nr,lte=lte))
    return dict(state='recorded', run=run, metrics=metrics, application_rx=coverage)
