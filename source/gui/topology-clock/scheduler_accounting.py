"""Read atomic scheduler observations; never stitch legacy per-slice log lines."""
import json
from pathlib import Path
import time

LOG = Path('/runtime-logs/runtime-slice.log')


def validate_record(value, kind):
    """Validate coordinates/counts without changing recorded null measurements."""
    value = dict(value)
    issues = []
    def integer(key, minimum=0):
        v = value.get(key)
        if type(v) is not int or v < minimum:
            issues.append('invalid_' + key)
            return None
        return v
    capacity = integer('total_rb', 1)
    if kind == 'decision':
        integer('sim_time_ns')
        slices = value.get('slices')
        if not isinstance(slices, dict):
            issues.append('missing_slices')
        else:
            budgets = []
            for sid, entry in slices.items():
                if not isinstance(entry, dict):
                    issues.append('invalid_slice'); continue
                budget, target = entry.get('budget_rb'), entry.get('target')
                if type(budget) is not int or budget < 0:
                    issues.append('invalid_budget_rb')
                else:
                    budgets.append(budget)
                if type(target) not in (int, float) or not 0 <= target <= 100:
                    issues.append('invalid_target')
            if capacity is not None and sum(budgets) > capacity:
                issues.append('budgets_exceed_capacity')
    else:
        start, end = integer('start_ns'), integer('end_ns')
        if start is not None and end is not None and end <= start:
            issues.append('invalid_window_interval')
        slots = integer('slots', 1)
        cap, data = integer('capacity_rb_symbols', 1), integer('data_budget_rb_symbols')
        allocated, harq = integer('allocated_rb_symbols'), integer('harq_rb_symbols')
        unknown, overlap = integer('unknown_grants'), integer('overlap_rb_symbols')
        slices = value.get('slice_allocated_rb_symbols')
        if not isinstance(slices, dict) or any(type(n) is not int or n < 0 for n in slices.values()):
            issues.append('invalid_slice_allocations')
        elif allocated is not None and sum(slices.values()) != allocated:
            issues.append('slice_sum_mismatch')
        if allocated is not None and cap is not None and allocated > cap:
            issues.append('allocation_exceeds_capacity')
        if allocated is not None and data is not None and allocated > data:
            issues.append('allocation_exceeds_data_budget')
        if data is not None and cap is not None and data > cap:
            issues.append('data_capacity_exceeds_total')
        if isinstance(slices, dict) and type(slices.get('0',0)) is int and harq is not None and harq > slices.get('0',0):
            issues.append('harq_exceeds_unattributed_share')
        if harq is not None and allocated is not None and harq > allocated:
            issues.append('harq_exceeds_allocation')
        if slots and capacity and cap and cap % (slots * capacity):
            issues.append('nonintegral_symbols_per_slot')
        if unknown:
            issues.append('unknown_grants')
        if overlap:
            issues.append('overlapping_grants')
        value['scheduled_occupancy_percent'] = None if issues or not cap else allocated * 100 / cap
        value['data_budget_occupancy_percent'] = None if issues or not data else allocated * 100 / data
        value['slice_occupancy_percent'] = ({sid: count * 100 / cap for sid, count in slices.items()}
                                             if not issues else {})
    value['accounting_valid'] = not issues
    value['accounting_issues'] = issues
    return value


def structured_records(text, run_id=None):
    for line in text.splitlines():
        for marker, kind in (('[SLICE-SNAPSHOT] ', 'decision'), ('[SLICE-WINDOW] ', 'window')):
            if marker not in line:
                continue
            try:
                raw = json.loads(line.split(marker, 1)[1])
                if not isinstance(raw, dict) or (run_id is not None and raw.get('run_id') != run_id):
                    continue
                if type(raw['cell_id']) is not int or raw['cell_id'] <= 0:
                    continue
                yield kind, validate_record(raw, kind)
            except (ValueError, KeyError, TypeError, OverflowError):
                continue


def parse_records(text, run_id=None):
    cells = {}
    for kind, value in structured_records(text, run_id):
        if kind == 'decision' and not value['accounting_valid']:
            continue
        # Keep invalid windows visible with null occupancy and diagnostics.
        cells.setdefault(str(value['cell_id']), {})[kind] = value
    return cells


def snapshot(path=LOG):
    try:
        with path.open('rb') as stream:
            # Bounded tail includes recent complete windows without rereading huge logs.
            stream.seek(0, 2)
            size = stream.tell()
            stream.seek(max(0, size - 4 * 1024 * 1024))
            if stream.tell():
                stream.readline()
            text = stream.read().decode(errors='replace')
        age = max(0, time.time() - path.stat().st_mtime)
    except OSError:
        return {'cells': {}, 'status': 'unavailable', 'total_rb': None, 'slices': {}}
    try:
        clock_path = Path('/telemetry/workload-clock.json')
        clock = json.loads(clock_path.read_text())
        clock_age = max(0, time.time() - clock_path.stat().st_mtime)
    except (OSError, ValueError):
        clock, clock_age = {}, float('inf')
    cells = parse_records(text, clock.get('run_id')) if clock else {}
    n3 = None
    for line in text.splitlines():
        if '[N3-WINDOW] ' in line:
            try:
                n3 = json.loads(line.split('[N3-WINDOW] ', 1)[1])
            except ValueError:
                pass
    try:
        workload = json.loads(Path('/telemetry/workload-status.json').read_text())
    except (OSError, ValueError):
        workload = {}
    if workload.get('run_id') != clock.get('run_id'):
        workload = {}
    n3_fresh = bool(n3 and clock.get('state') == 'running' and clock_age < 10 and
                    0 <= clock['sim_time'] - n3['end_ns'] / 1e9 < 0.25)
    if clock.get('state') == 'completed':
        activity = 'run_completed_historical'
    elif workload.get('state') in ('traffic_interval_complete', 'stopped', 'completed'):
        activity = 'workload_inactive'
    elif workload.get('state') == 'failed':
        activity = 'workload_failed_tunnel_unverified'
    elif not n3_fresh:
        activity = 'measurement_window_expired_or_unavailable'
    elif n3['udp_packets'] > 0:
        activity = 'validated_n3_udp_observed'
    elif workload.get('state') == 'active':
        activity = 'active_workload_no_n3_udp_observed'
    else:
        activity = 'workload_not_verified'
    network = {'activity': activity, 'tunnel_connectivity': 'unknown',
               'window': n3, 'window_fresh': n3_fresh, 'workload': workload}
    for cell in cells.values():
        decision = cell.get('decision', {})
        decision['fresh'] = (clock.get('state') == 'running' and clock_age < 10 and
                             'sim_time_ns' in decision and
                             0 <= clock['sim_time'] - decision['sim_time_ns'] / 1e9 < 0.25)
        window = cell.get('window', {})
        window['fresh'] = (clock.get('state') == 'running' and clock_age < 10 and
                           0 <= clock['sim_time'] - window.get('end_ns', 0) / 1e9 < 0.25)
    # Legacy fields describe ONE explicitly identified cell/decision only.
    selected = next(iter(sorted(cells, key=int)), None)
    decision = cells.get(selected, {}).get('decision', {})
    return {'network': network, 'cells': cells, 'selected_cell_id': selected,
            'status': 'recorded' if cells else 'waiting_for_scoped_telemetry',
            'log_age_wall_seconds': age,
            'observation_scope': 'per-cell decision budgets and per-cell scheduler windows; slice 0 = unattributed/HARQ',
            'total_rb': decision.get('total_rb'), 'slices': decision.get('slices', {}),
            'policy_budget_is_estimated': False,
            'actual_utilization_supported': False}
