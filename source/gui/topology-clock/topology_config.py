"""Configured geometry and historical observations, never synthetic KPI points."""
import hashlib
import json
import math
import os
from pathlib import Path
import re

CONFIG_PATH = Path('/runtime-config/simulation.env')
SIDECAR_PATH = Path('/telemetry/configured-topology.json')
LOG_PATH = Path('/runtime-logs/runtime-slice.log')


def validate_demo(settings):
    if settings.get('UE_MOBILITY', 'original-disc-walk') != 'original-disc-walk':
        raise ValueError('Demo supports original-disc-walk mobility only')
    distance = float(settings.get('CELL_DISTANCE', 1000))
    radius = float(settings.get('UE_DISTANCE', 500))
    if not math.isfinite(distance) or not 0 < distance <= 2000:
        raise ValueError('Cell constellation radius must be in (0,2000] m')
    if not math.isfinite(radius) or not 0 < radius <= 2000:
        raise ValueError('UE initial disc radius must be in (0,2000] m')
    for key, maximum in [('RNG_SEED', 4294944442), ('RNG_RUN', 2147483647)]:
        if key in settings:
            value = float(settings[key])
            if not math.isfinite(value) or not value.is_integer() or not 1 <= value <= maximum:
                raise ValueError('Invalid ' + key)


def configured_topology(path=None):
    path = CONFIG_PATH if path is None else Path(path)
    try:
        raw = path.read_text()
    except FileNotFoundError:
        return None
    settings = dict(line.split('=', 1) for line in raw.splitlines()
                    if '=' in line and not line.lstrip().startswith('#'))
    cells, ues = int(settings['N_GNBS']), int(settings['N_UES'])
    distance = float(settings.get('CELL_DISTANCE', 1000))
    spacing = float(settings.get('UE_DISTANCE', 500))
    if not (1 <= cells <= 255 and 1 <= ues <= 1000
            and math.isfinite(distance) and distance >= 0
            and math.isfinite(spacing) and spacing >= 0):
        raise ValueError('invalid configured geometry')
    validate_demo(settings)
    positions = {2: (2000., 2000.)}
    for index in range(1, cells):
        angle = 2 * math.pi * (index - 1) / max(1, cells - 1)
        positions[index + 2] = (2000 + distance * math.cos(angle),
                                2000 + distance * math.sin(angle))
    return {'origin': 'configured', 'config_sha256': hashlib.sha256(raw.encode()).hexdigest(),
            'config_mtime_ms': path.stat().st_mtime_ns // 1000000,
            'cells': {str(k): {'x': x, 'y': y} for k, (x, y) in positions.items()},
            'ue_mobility': 'original-disc-walk',
            'ue_distribution': {'shape': 'uniform_disc', 'center': [2000.,2000.], 'radius_m': spacing,
                                'height_m': 1.5, 'speed_mps': [2.,4.], 'bounds_m': [0.,4000.,0.,4000.]},
            'ues': {str(i): {'type': 'mmwave', 'position_origin': 'unavailable_until_simulator_report'}
                    for i in range(1, ues + 1)}}


def read_sidecar(config, path=None):
    path = SIDECAR_PATH if path is None else Path(path)
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    # Never borrow associations from a different configuration generation.
    if not config or data.get('config_sha256') != config['config_sha256'] or data.get('config_mtime_ms') != config['config_mtime_ms']:
        return {}
    return data


class LogObservations:
    """Bounded incremental association scan. Log mtime is NOT an event epoch."""
    def __init__(self):
        self.identity = None
        self.offset = 0
        self.first = b''
        self.associations = {}

    def scan(self, generation, path=None):
        path = LOG_PATH if path is None else Path(path)
        try:
            with path.open('rb') as f:
                stat = os.fstat(f.fileno())
                first = f.read(256)
                identity = (stat.st_dev, stat.st_ino, generation)
                if identity != self.identity or stat.st_size < self.offset or first != self.first:
                    self.offset, self.associations = 0, {}
                self.identity, self.first = identity, first
                f.seek(self.offset)
                raw = f.read(1024 * 1024)
                complete = raw.rfind(b'\n') + 1
                self.offset += complete
                for match in re.finditer(rb'\[SLICE-STATE\] IMSI=(\d+) mmCell=(\d+)', raw[:complete]):
                    ue, cell = int(match[1]), int(match[2])
                    if 1 <= ue <= 1000 and 2 <= cell <= 256:
                        self.associations[str(ue)] = {
                            'cell_id': cell, 'status': 'last_observed',
                            'origin': 'runtime_log', 'source_timestamp_ms': None,
                            'source_file_mtime_ms': stat.st_mtime_ns // 1000000}
            return dict(self.associations)
        except FileNotFoundError:
            self.identity, self.offset, self.associations = None, 0, {}
            return {}
