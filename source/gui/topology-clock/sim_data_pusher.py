"""Bounded, acknowledged incremental CSV ingestion; never edits producer files."""
import csv
import hashlib
import json
import os
import re
from pathlib import Path
import time

from kpi_schema import epoch_ms, make_point, normalize, row_points, CELL_REPORT_STEM
from slicing_history import collect as collect_slicing_history
from kpi_freshness import advance_progress
from run_history import context as history_context, archive

MAX_BYTES = 1024 * 1024
MAX_ROW_BYTES = 65536
CORE = {'gnbs', 'enbs', 'ue_position'}


def error_reason(exc):
    # Only fixed parser messages are safe to expose; never print raw records or
    # database responses. Distinguish malformed rows from timestamp failures.
    allowed = {'oversized header', 'incompatible header', 'oversized CSV row',
               'incomplete or oversized topology snapshot',
               'CSV column count mismatch', 'invalid timestamp',
               'expected epoch milliseconds', 'non-finite numeric value',
               'negative entity id', 'invalid UE id'}
    return str(exc) if isinstance(exc, ValueError) and str(exc) in allowed else type(exc).__name__


class Ingester:
    def __init__(self, client, checkpoint_path):
        self.client = client
        self.checkpoint_path = Path(checkpoint_path)
        try:
            self.state = json.loads(self.checkpoint_path.read_text())
            if not isinstance(self.state, dict):
                raise ValueError('checkpoint must be an object')
        except FileNotFoundError:
            self.state = {}
        # Corrupt state fails closed: do not silently replay into a live database.

    @staticmethod
    def anchor(stream, offset):
        stream.seek(max(0, offset - 128))
        return hashlib.sha256(stream.read(min(offset, 128))).hexdigest()

    def commit(self, key, value):
        state = dict(self.state)
        state[key] = value
        temporary = self.checkpoint_path.with_suffix('.tmp')
        with temporary.open('w') as f:
            json.dump(state, f, sort_keys=True)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temporary, self.checkpoint_path)
        self.state = state

    def archive_history(self, path, headers, run, state, old, header_end, end, replay):
        if not run:
            return
        cursor = (old.get('history_offset', header_end)
                  if not replay and old.get('history_run') == run['id'] else header_end)
        cursor = max(header_end, min(cursor, end))
        batch = []
        # Bound upgrade/recovery work independently of file size. Only read
        # bytes already covered by the acknowledged checkpoint.
        with path.open('rb') as source:
            source.seek(cursor)
            for _ in range(128):
                if source.tell() >= end:
                    break
                raw = source.readline(MAX_ROW_BYTES + 1)
                if not raw or not raw.endswith(b'\n') or len(raw) > MAX_ROW_BYTES:
                    raise ValueError('incomplete or oversized topology snapshot')
                fields = next(csv.reader([raw.decode('utf-8')], strict=True))
                if fields:
                    batch.extend(row_points(path.stem, headers, fields))
            cursor = source.tell()
        # Backfilled samples have unknown original ACK time; COALESCE preserves
        # any known ACK already archived for this sample.
        archive(batch, path.stem, run, None)
        self.commit(str(path.resolve()), dict(state, history_run=run['id'], history_offset=cursor))

    def ingest(self, path):
        path = Path(path)
        key = str(path.resolve())
        artifact = re.fullmatch(CELL_REPORT_STEM, path.stem)
        if artifact and artifact[3]:
            active = history_context(path.parent)
            if not active or artifact[3] != active['id']:
                return 0  # Preserve old files; never replay them into the live run.
        with path.open('rb') as f:
            stat = os.fstat(f.fileno())
            header_raw = f.readline(MAX_ROW_BYTES + 1)
            if not header_raw.endswith(b'\n'):
                return 0
            if len(header_raw) > MAX_ROW_BYTES:
                raise ValueError('oversized header')
            headers = [normalize(h) for h in next(csv.reader([header_raw.decode('utf-8-sig')], strict=True))]
            if 'timestamp' not in headers or len(set(headers)) != len(headers):
                raise ValueError('incompatible header')
            header_end = f.tell()
            first_row = f.readline(MAX_ROW_BYTES + 1)
            first_hash = hashlib.sha256(first_row).hexdigest() if first_row.endswith(b'\n') else None
            old = self.state.get(key, {})
            identity = [stat.st_dev, stat.st_ino]
            offset = old.get('offset', header_end)
            header_hash = hashlib.sha256(header_raw).hexdigest()
            replay = (old.get('identity') != identity or old.get('header') != header_hash
                    or old.get('first_row') != first_hash
                    or not header_end <= offset <= stat.st_size
                    or self.anchor(f, offset) != old.get('anchor'))
            if replay:
                offset = header_end
            f.seek(offset)
            points = []
            counts = {}
            # Core files are atomic snapshots, so keep their complete count group
            # together. They are bounded independently of growing DU/CU files.
            limit = 4096 if path.stem in CORE else 128
            consumed = 0
            for _ in range(limit):
                start = f.tell()
                line = f.readline(MAX_ROW_BYTES + 1)
                if len(line) > MAX_ROW_BYTES:
                    raise ValueError('oversized CSV row')
                if not line or not line.endswith(b'\n'):
                    f.seek(start)
                    break
                if consumed + len(line) > MAX_BYTES:
                    f.seek(start)
                    break
                consumed += len(line)
                if not line.strip():
                    continue
                fields = next(csv.reader([line.decode('utf-8')], strict=True))
                points.extend(row_points(path.stem, headers, fields))
                if path.stem in CORE:
                    row = dict(zip(headers, fields))
                    if int(row['id']) > 0:
                        counts.setdefault(epoch_ms(row['timestamp']), set()).add(int(row['id']))
            end = f.tell()
            if path.stem in CORE and f.read(1):
                # A partial final row is retried without publishing a partial count.
                raise ValueError('incomplete or oversized topology snapshot')
            for timestamp, entities in counts.items():
                points.append(make_point(f'{path.stem}_count', float(len(entities)), timestamp))
            next_state = {'identity': identity, 'header': header_hash,
                          'first_row': first_hash,
                          'offset': end, 'anchor': self.anchor(f, end)}
        run = history_context(path.parent)
        # A retained file from a previous generation must never be assigned to
        # the new clock merely because one of its timestamps overlaps.
        if run and first_row:
            try:
                first_fields = next(csv.reader([first_row.decode('utf-8')], strict=True))
                if epoch_ms(first_fields[headers.index('timestamp')]) < run['start_ms'] or stat.st_mtime_ns // 1000000 < run['start_ms']:
                    run = None
            except (ValueError, IndexError, UnicodeError):
                run = None
        if end == offset:
            self.archive_history(path, headers, run, old, old, header_end, end, replay)
            return 0
        # Identical measurement + timestamp overwrites on ambiguous/retried writes.
        # A false return, exception or failed checkpoint leaves this batch retryable.
        if points and self.client.write_points(points, time_precision='ms') is not True:
            raise RuntimeError('database did not acknowledge batch')
        # Publish progress atomically with its acknowledged checkpoint offset.
        # Retain high-water marks across replacement/replay, including bridge
        # snapshots whose refresh metadata changes without source advancement.
        # A legacy checkpoint has offsets but no timestamp high-water marks.
        # Replayed snapshots must first establish an unverified baseline rather
        # than certifying an old source as newly progressing on upgrade.
        acknowledged_at = (None if old and replay and 'progress' not in old else
                           epoch_ms(int(time.time() * 1000)))
        next_state['progress'] = advance_progress(
            old.get('progress', {}), points, acknowledged_at)
        self.commit(key, next_state)
        if run:
            archive(points, path.stem, run, acknowledged_at)
            self.archive_history(path, headers, run, next_state, old, header_end, end, replay)
        return len(points)


def main():
    from influxdb import InfluxDBClient
    client = InfluxDBClient(
        host=os.getenv('INFLUXDB_HOST', 'localhost'),
        port=int(os.getenv('INFLUXDB_PORT', '8086')),
        username=os.getenv('INFLUXDB_USERNAME'),
        password=os.getenv('INFLUXDB_PASSWORD'),
        database=os.getenv('INFLUXDB_DATABASE', 'influx'), timeout=5)
    ingester = Ingester(client, os.getenv('KPI_CHECKPOINT_PATH', '.kpi-checkpoints-v3.json'))
    last_errors = {}
    try:
        while True:
            try:
                archive([], 'catalog', history_context(Path('.')), None)
                collect_slicing_history()
            except Exception:
                pass  # Source ingestion remains independent of history availability.
            paths = [Path(name + '.txt') for name in sorted(CORE)]
            paths += sorted(p for p in Path('.').glob('*-cell-*.txt')
                            if p.name.startswith(('du-cell-', 'cu-up-cell-', 'cu-cp-cell-', 'cell-kpi-cell-', 'cell-radio-cell-')))
            for path in paths:
                if not path.exists():
                    continue
                try:
                    # Drain a bounded backlog without letting one file starve
                    # the others (up to 1024 DU/CU rows per three-second poll).
                    for _ in range(8):
                        if not ingester.ingest(path):
                            break
                    last_errors.pop(path.name, None)
                except Exception as exc:
                    # Never log raw records, identities, server responses or credentials.
                    now = time.monotonic()
                    if now - last_errors.get(path.name, float('-inf')) >= 60:
                        print(f'KPI ingestion deferred: {path.name} ({error_reason(exc)})', flush=True)
                        last_errors[path.name] = now
            time.sleep(3)
    finally:
        client.close()


if __name__ == '__main__':
    main()
