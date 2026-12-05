"""Wall-clock ACK progress, separate from immutable measurement event timestamps."""
import json
from pathlib import Path
import re

from kpi_schema import epoch_ms

DEFAULT_CHECKPOINT = '/telemetry/.kpi-checkpoints-v3-pc2.json'


def advance_progress(previous, points, ingested_at_ms):
    """Only advancing source time earns new progress; polls/replays do not."""
    progress = dict(previous)
    for point in points:
        name, timestamp = point['measurement'], point['time']
        old = progress.get(name)
        if old is None or timestamp > old['source_timestamp_ms']:
            progress[name] = {'source_timestamp_ms': timestamp,
                              'ingested_at_ms': ingested_at_ms}
    return progress


def read_progress(path):
    """A missing/legacy/corrupt checkpoint cannot certify a fresh value."""
    try:
        state = json.loads(Path(path).read_text())
        if not isinstance(state, dict):
            return {}
        progress = {}
        for source in state.values():
            for name, record in source.get('progress', {}).items():
                if record.get('ingested_at_ms') is None:
                    continue  # Unverified legacy replay baseline, not an ACK clock.
                timestamp = epoch_ms(record['source_timestamp_ms'])
                ingested_at = epoch_ms(record['ingested_at_ms'])
                key = (name, timestamp)
                progress[key] = max(progress.get(key, ingested_at), ingested_at)
        return progress
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return {}


def unsupported_measurement(name):
    # These cell aggregates have no producer value in this portable pipeline.
    # Explicit numeric points, if present, are still evaluated normally.
    return bool(re.fullmatch(
        r'cu-up-cell-\d+_(?:drb\.pdcpsdudelaydl \(cellaveragelatency\)|'
        r'm_pdcpbytesdl \(celldltxvolume\))|cu-cp-cell-\d+_l3 serving sinr', name))
