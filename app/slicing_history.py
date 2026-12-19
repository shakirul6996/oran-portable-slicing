"""Structured slicing evidence in the Phase 2A archive; no scheduling/control effects."""
import hashlib
import json
import os
from pathlib import Path
import time
import uuid

from run_history import connect, context, list_runs, DEFAULT
from scheduler_accounting import structured_records

LOG = Path('/runtime-logs/runtime-slice.log')
JOURNAL = Path('/runtime-lifecycle/slice-policy-events.jsonl')
SPOOLS = Path('/runtime-lifecycle/scheduler-spools')


def schema(db):
    db.execute('CREATE TABLE IF NOT EXISTS scheduler_records (run TEXT, cell INTEGER, kind TEXT, t INTEGER, digest TEXT PRIMARY KEY, raw TEXT, observed_ms INTEGER)')
    db.execute('CREATE INDEX IF NOT EXISTS scheduler_run_cell ON scheduler_records(run,cell,t)')
    db.execute('CREATE TABLE IF NOT EXISTS policy_events (id TEXT, kind TEXT, run TEXT, wall_ms INTEGER, raw TEXT, PRIMARY KEY(id,kind))')
    db.execute('CREATE TABLE IF NOT EXISTS slicing_offsets (path TEXT PRIMARY KEY, identity TEXT, offset INTEGER, anchor TEXT)')


def event(kind, run, request_id=None, targets=None, result=None, path=JOURNAL):
    """Wall time observes this handler, not the unrecorded E2 ACK arrival time."""
    if not run:
        return None
    value = dict(id=request_id or uuid.uuid4().hex, kind=kind, run_id=run['id'],
                 wall_ms=time.time_ns() // 1000000, targets=targets,
                 submission_clock_reference_ms=run['observed_end_ms'],
                 ack_arrival_wall_ms=None, result=result)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a') as stream:
        stream.write(json.dumps(value, sort_keys=True) + '\n')
        stream.flush(); os.fsync(stream.fileno())
    return value['id']


def preserve_before_start(log=LOG, directory=SPOOLS):
    """Durably spool complete structured lines before the launcher truncates its log.

    GUI can write lifecycle storage, not the read-only telemetry mount. Spools
    are consumed idempotently by the existing pusher into the common archive.
    """
    if not log.exists():
        return
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / (uuid.uuid4().hex + '.jsonl')
    with log.open('rb') as source, target.open('xb') as output:
        run = context()
        if run:
            output.write((json.dumps({'kind':'run_manifest','run':run})+'\n').encode())
        for line in source:
            if line.endswith(b'\n') and any(marker in line for marker in (b'[SLICE-WINDOW] ',b'[SLICE-SNAPSHOT] ',b'[SLICE-ENFORCE]',b'[SLICE-INTRA-PF]')):
                output.write(line)
        output.flush(); os.fsync(output.fileno())
    directory_fd = os.open(str(directory), os.O_RDONLY)
    try:
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)


def collect_file(path, archive_path=None, limit=4*1024*1024):
    path = Path(path)
    if not path.exists():
        return 0
    with connect(archive_path) as db, path.open('rb') as stream:
        schema(db)
        stat = os.fstat(stream.fileno())
        prefix = hashlib.sha256(stream.read(4096)).hexdigest()
        live_clock = context() if path == LOG else None
        identity = json.dumps([stat.st_dev, stat.st_ino,prefix,(live_clock or {}).get('id')])
        prior = db.execute('SELECT identity,offset,anchor FROM slicing_offsets WHERE path=?', (str(path),)).fetchone()
        offset = prior[1] if prior else 0
        stream.seek(max(0, offset-128))
        anchor = hashlib.sha256(stream.read(min(offset,128))).hexdigest()
        if not prior or prior[0] != identity or offset > stat.st_size or anchor != prior[2]:
            offset = 0
        if prior and offset == stat.st_size and prior[0] == identity and anchor == prior[2]:
            return 0
        stream.seek(offset)
        raw = stream.read(limit)
        complete = raw.rfind(b'\n') + 1
        text = raw[:complete].decode(errors='replace')
        count = 0
        for kind, record in structured_records(text):
            run = record.get('run_id')
            if not isinstance(run, str) or len(run) != 13 or not run.isdigit():
                continue
            t = record.get('sim_time_ns' if kind == 'decision' else 'end_ns')
            if type(t) is not int or t < 0:
                t = None  # Preserve invalid scoped evidence without inventing time.
            body = json.dumps(record, sort_keys=True)
            digest = hashlib.sha256((kind+body).encode()).hexdigest()
            db.execute('INSERT OR IGNORE INTO scheduler_records VALUES (?,?,?,?,?,?,?)',
                       (run,record['cell_id'],kind,t,digest,body,time.time_ns()//1000000))
            # An explicitly tagged record provides an observed source bound;
            # it does not prove normal completion or historical configuration.
            metadata = dict(id=run,start_ms=int(run),observed_end_ms=int(run)+(t//1000000 if t is not None else 0),
                            configured_end_ms=None,state='unknown',configuration=None,lifecycle_id=None,
                            boundary_basis='explicit scheduler record; run completion unknown')
            if t is not None:
                prior_run = db.execute('SELECT metadata FROM runs WHERE id=?',(run,)).fetchone()
                if prior_run and json.loads(prior_run[0]).get('boundary_basis','').startswith('explicit scheduler record'):
                    metadata['observed_end_ms'] = max(metadata['observed_end_ms'],json.loads(prior_run[0])['observed_end_ms'])
                    db.execute('UPDATE runs SET metadata=? WHERE id=?',(json.dumps(metadata),run))
                else:
                    db.execute('INSERT OR IGNORE INTO runs VALUES (?,?)', (run,json.dumps(metadata)))
            count += 1
        for line in text.splitlines():
            try:
                item = json.loads(line)
                if not isinstance(item, dict):
                    continue
                if item.get('kind') == 'run_manifest':
                    manifest = item['run']
                    if not isinstance(manifest, dict):
                        continue
                    if (str(manifest.get('id','')).isdigit() and len(str(manifest['id']))==13 and
                            manifest.get('boundary_basis')=='workload-clock'):
                        prior = db.execute('SELECT metadata FROM runs WHERE id=?',(manifest['id'],)).fetchone()
                        if not prior or json.loads(prior[0]).get('boundary_basis','').startswith('explicit scheduler record'):
                            if prior:
                                manifest = dict(manifest, observed_end_ms=max(manifest['observed_end_ms'],json.loads(prior[0])['observed_end_ms']))
                            db.execute('INSERT OR REPLACE INTO runs VALUES (?,?)',(manifest['id'],json.dumps(manifest)))
                    continue
                if item.get('kind') not in ('submitted','result') or not str(item.get('run_id','')).isdigit() or len(str(item.get('run_id',''))) != 13:
                    continue
                db.execute('INSERT OR IGNORE INTO policy_events VALUES (?,?,?,?,?)',
                           (item['id'],item['kind'],item['run_id'],item['wall_ms'],json.dumps(item)))
            except (ValueError,TypeError,KeyError):
                continue
        end = offset + complete
        stream.seek(max(0,end-128))
        anchor = hashlib.sha256(stream.read(min(end,128))).hexdigest()
        db.execute('INSERT OR REPLACE INTO slicing_offsets VALUES (?,?,?,?)', (str(path),identity,end,anchor))
    return count


def collect(archive_path=None, log=LOG, journal=JOURNAL, spools=SPOOLS):
    for path in [log,journal,*sorted(spools.glob('*.jsonl'))]:
        collect_file(path,archive_path)


def clock_recent(now_ms=None, path=Path('/telemetry/workload-clock.json')):
    now_ms = time.time_ns()//1000000 if now_ms is None else now_ms
    try:
        return 0 <= now_ms-path.stat().st_mtime_ns//1000000 < 10000
    except OSError:
        return False


def history(run_id, cell_id=None, archive_path=None, clock=None, now_ms=None):
    empty = dict(run_id=run_id,cells={},policies=[],transitions=[],status='missing',
                 limitations=['Legacy SLICE-ENFORCE/SLICE-INTRA-PF lack run/cell identifiers; quotas and UE ranges not verified here.',
                              'ACK arrival timestamps and final partial-window flush are not emitted.',
                              'Scheduled occupancy is not successful payload or PHY utilization.'])
    target = Path(archive_path or os.getenv('KPI_HISTORY_PATH', DEFAULT))
    if not target.exists():
        return empty
    with connect(target,readonly=True) as db:
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if 'scheduler_records' not in tables:
            return empty
        query = 'SELECT cell,kind,raw,observed_ms FROM scheduler_records WHERE run=?'
        args = [run_id]
        if cell_id is not None:
            query += ' AND cell=?'; args.append(int(cell_id))
        query += ' ORDER BY t,digest'
        for cell,kind,raw,observed in db.execute(query,args):
            record = json.loads(raw)
            record['observed_wall_ms'] = observed
            entry = empty['cells'].setdefault(str(cell),dict(decisions=[],windows=[]))
            entry['decisions' if kind=='decision' else 'windows'].append(record)
        empty['policies'] = [json.loads(row[0]) for row in db.execute('SELECT raw FROM policy_events WHERE run=? ORDER BY wall_ms,id,kind',(run_id,))]
    now_ms = time.time_ns()//1000000 if now_ms is None else now_ms
    clock = context() if clock is None else clock
    recent_clock = clock_recent(now_ms)
    for cell,entry in empty['cells'].items():
        windows = entry['windows']
        intervals = [w for w in windows if type(w.get('start_ns')) is int and type(w.get('end_ns')) is int and 0 <= w['start_ns'] < w['end_ns']]
        entry['coverage'] = {'first_start_ns':intervals[0]['start_ns'] if intervals else None,
                             'last_end_ns':intervals[-1]['end_ns'] if intervals else None,
                             'gaps':[[a['end_ns'],b['start_ns']] for a,b in zip(intervals,intervals[1:]) if a['end_ns']<b['start_ns']],
                             'complete_run_coverage_verified':False}
        for previous,current in zip(windows,windows[1:]):
            if (type(current.get('start_ns')) is int and type(previous.get('end_ns')) is int and
                    current['start_ns'] < previous['end_ns']):
                for record in (previous,current):
                    record['accounting_valid'] = False
                    record['accounting_issues'] = list(set(record['accounting_issues']+['overlapping_windows_or_conflicting_records']))
                    record['scheduled_occupancy_percent'] = None
                    record['data_budget_occupancy_percent'] = None
                    record['slice_occupancy_percent'] = {}
        for record in entry['decisions']+windows:
            t = record.get('sim_time_ns', record.get('end_ns'))
            # Wall archive observation is separate from measurement time. A
            # fresh live claim also needs a recent workload-clock acknowledgment.
            record['fresh'] = bool(type(t) is int and clock and clock['id']==run_id and clock['state']=='running' and recent_clock and
                                   0 <= (clock['observed_end_ms']-clock['start_ms'])*1000000-t < 250000000 and
                                   0 <= now_ms-record['observed_wall_ms'] < 10000)
        last_targets = None
        for decision in entry['decisions']:
            if not decision['accounting_valid']:
                continue
            targets = {sid:v['target'] for sid,v in decision['slices'].items()}
            if last_targets is not None and targets != last_targets:
                t = decision['sim_time_ns']
                before = next((w for w in reversed(windows) if w['accounting_valid'] and w['end_ns']<=previous_decision['sim_time_ns']),None)
                after = next((w for w in windows if w['accounting_valid'] and w['start_ns']>=t),None)
                empty['transitions'].append(dict(cell_id=cell,previous_observed_ns=previous_decision['sim_time_ns'],
                    first_observed_ns=t,before_targets=last_targets,after_targets=targets,before=before,after=after,
                    causal_enforcement='Not verified',note='Observational comparison; intermediate target changes may occur between snapshots.'))
            last_targets = targets
            previous_decision = decision
    for cell in empty['cells']:
        transitions = [t for t in empty['transitions'] if t['cell_id']==cell]
        for previous,current in zip(transitions,transitions[1:]):
            if previous['after'] and previous['after']['end_ns'] > current['first_observed_ns']:
                previous['after'] = None
            if current['before'] and current['before']['start_ns'] < previous['first_observed_ns']:
                current['before'] = None
    empty['status'] = 'recorded' if empty['cells'] else 'missing'
    empty['live_control_allowed'] = bool(recent_clock and clock and clock['id']==run_id and clock['state']=='running')
    empty['units'] = dict(budget_rb='RB',allocated_rb_symbols='RB-symbols',scheduled_occupancy_percent='% of total window capacity',
                          data_budget_occupancy_percent='% of data-symbol capacity',allocSymbols='OFDM symbols (intermediate quota)',
                          utilized_rb_symbols='unsupported/null')
    return empty
