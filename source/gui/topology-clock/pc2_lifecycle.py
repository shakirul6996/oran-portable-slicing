"""One-use GUI launch requests and durable lifecycle metadata (no Docker side effects)."""
import json
import os
from pathlib import Path
import time
import uuid

DIRECTORY = Path(os.getenv('PC2_LIFECYCLE_DIR', '/runtime-lifecycle'))


def read(kind, category='status'):
    try:
        return json.loads((DIRECTORY / f'{kind}-{category}.json').read_text())
    except (OSError, ValueError):
        return {}


def write(kind, value, category='status'):
    DIRECTORY.mkdir(parents=True, exist_ok=True)
    target = DIRECTORY / f'{kind}-{category}.json'
    temporary = DIRECTORY / f'.{kind}-{uuid.uuid4().hex}.tmp'
    temporary.write_text(json.dumps(value) + '\n')
    os.replace(temporary, target)


def disarm(kind):
    (DIRECTORY / f'{kind}-request.json').unlink(missing_ok=True)


def arm(kind, container_id, **metadata):
    request = {'container_id': container_id[:12], 'run_id': uuid.uuid4().hex,
               'requested_at': time.time()}
    request.update(metadata)
    write(kind, dict(request, state='armed'))
    write(kind, request, 'request')
    return request


def consume(kind, container_id):
    # Rename consumes the request exactly once, even if two launchers race.
    source = DIRECTORY / f'{kind}-request.json'
    claimed = DIRECTORY / f'.claimed-{uuid.uuid4().hex}.json'
    try:
        os.replace(source, claimed)
    except FileNotFoundError:
        return None
    try:
        request = json.loads(claimed.read_text())
        age = time.time() - request['requested_at']
        if request['container_id'] != container_id[:12] or not 0 <= age <= 30:
            return None
        return request
    except (ValueError, KeyError, TypeError):
        return None
    finally:
        claimed.unlink(missing_ok=True)
