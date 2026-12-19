"""Real UPF-side UDP workload paced by published ns-3 event time."""
import argparse
import json
from pathlib import Path
import re
import signal
import socket
import struct
import time


STOP = False
STATUS = Path('/telemetry/workload-status.json')


def stop_requested(*_):
    global STOP
    STOP = True


def write_status(**value):
    temporary = STATUS.with_suffix('.tmp')
    temporary.write_text(json.dumps(value) + '\n')
    temporary.replace(STATUS)


def destinations(ues):
    # UE1's additional PSI=6 PDU session receives the distinct 10.45.1.102 address.
    return [(f'10.45.1.{i + 2}', 5000) for i in range(ues)] + [('10.45.1.102', 6000)]


def packet(sequence, size=1200, sim_ns=0):
    return struct.pack('!IQ', sequence & 0xffffffff, sim_ns) + bytes(size - 12)


def clock_marker(path):
    try:
        return re.findall(rb'\[RUN-CLOCK\] epoch_ms=(\d+)', path.read_bytes())[-1:]
    except FileNotFoundError:
        return []


def wait_for_run(path, timeout=900, ues=5):
    previous = clock_marker(path)
    deadline = time.monotonic() + timeout
    print('Waiting for a NEW RUN-CLOCK; start ns3-ran now', flush=True)
    while time.monotonic() < deadline and not STOP:
        marker = clock_marker(path)
        if marker and marker != previous:
            raw = path.read_bytes()
            sessions = {(int(ran), int(psi)) for ran, psi in re.findall(
                rb'PDU Session Resource Setup Response sent successfully AMF-UE-NGAP-ID=\d+ RAN-UE-NGAP-ID=(\d+) PSI=(\d+)', raw)}
            expected_sessions = {(i + 1, 5) for i in range(ues)} | {(1, 6)}
            # Search only the new run; cached routes never arm a new workload.
            raw = raw[raw.rfind(b'[RUN-CLOCK]'):]
            routes = {(ip.decode(), int(psi)) for ip, psi in re.findall(
                rb'UE/PSI radio route learned UE=([\d.]+) PSI=(\d+)', raw)}
            required = {(address, 6 if port == 6000 else 5)
                        for address, port in destinations(ues)}
            if required <= routes and expected_sessions <= sessions:
                return marker[0].decode()
        time.sleep(0.05)
    if STOP:
        write_status(state='stopped')
        raise SystemExit(0)
    raise TimeoutError('new run / required UE PDU radio routes not ready')


def read_clock(path, run_id):
    try:
        clock = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return clock if clock.get('run_id') == run_id else None


def due_packets(elapsed, kbps, size):
    return max(0, int((elapsed * kbps * 1000) / (size * 8) + 1e-9))


def send(targets, duration, kbps, size, clock_path, run_id, stall_timeout=300):
    counts = dict.fromkeys(targets, 0)
    start = end = previous = None
    progress_at = time.monotonic()
    reason = 'completed'
    reported = -1
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, b'ogstun\0')
        sock.bind(('10.45.1.1', 0))
        while True:
            if STOP:
                reason = 'stopped'
                break
            clock = read_clock(clock_path, run_id)
            if clock:
                now = float(clock['sim_time'])
                if clock['state'] == 'completed':
                    break
                if start is None:
                    start = now
                    end = min(now + duration, float(clock['end_time']) - 0.05)
                    if end <= start:
                        raise RuntimeError('routes became ready after traffic interval')
                    print(f'UDP ACTIVE run={run_id} start_sim={start} end_sim={end} '
                          f'flows={len(targets)} payload_bytes={size} per_flow_kbps={kbps}', flush=True)
                if previous is not None and now < previous:
                    raise RuntimeError('simulation clock moved backwards')
                if now != previous:
                    progress_at = time.monotonic()
                    previous = now
                # No wall-time credit: a stalled simulator produces no more UDP.
                due = due_packets(min(now, end) - start, kbps, size)
                for target in targets:
                    while counts[target] < due and not STOP:
                        sock.sendto(packet(counts[target], size, int(now * 1e9)), target)
                        counts[target] += 1
                if now - reported >= 0.1:
                    write_status(run_id=run_id, state='active', sim_time=now,
                                 start_sim=start, end_sim=end, sent_packets=sum(counts.values()),
                                 flows=len(targets), per_flow_kbps=kbps, packet_size=size)
                    reported = now
                if now >= end:
                    reason = 'traffic_interval_complete'
                    break
            if time.monotonic() - progress_at > stall_timeout:
                raise TimeoutError('simulation clock stalled; tunnel connectivity UNKNOWN')
            time.sleep(0.005)
    write_status(run_id=run_id, state=reason, sim_time=previous, sent_packets=sum(counts.values()))
    for (address, port), count in counts.items():
        print(f'UDP sent dst={address}:{port} packets={count} bytes={count * size}', flush=True)
    print(f'UDP STOP reason={reason} last_sim={previous}; transmission only; '
          'verify UE-DL-RX and N3 capture. End-to-end delay is not established.', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, default=Path('/runtime-config/simulation.env'))
    parser.add_argument('--log', type=Path, default=Path('/runtime-logs/runtime-slice.log'))
    parser.add_argument('--clock', type=Path, default=Path('/telemetry/workload-clock.json'))
    rate = parser.add_mutually_exclusive_group()
    rate.add_argument('--kbps', type=float, help='UDP payload kbit/s per flow, simulation time')
    rate.add_argument('--offered-load-kbps', type=float, help='aggregate UDP payload kbit/s')
    parser.add_argument('--packet-size', type=int)
    parser.add_argument('--flow-count', type=int, help='2..N+1, always includes both UE1 sessions')
    parser.add_argument('--duration', type=float, help='simulation seconds after route readiness')
    parser.add_argument('--ready-timeout', type=float, default=900, help='wall seconds for registration/routes')
    parser.add_argument('--stall-timeout', type=float, default=300, help='wall seconds without clock progress')
    args = parser.parse_args()
    settings = dict(line.split('=', 1) for line in args.config.read_text().splitlines()
                    if '=' in line and not line.startswith('#'))
    ues = int(settings['N_UES'])
    flows = args.flow_count if args.flow_count is not None else int(settings.get('DL_FLOW_COUNT', ues + 1))
    size = args.packet_size if args.packet_size is not None else int(settings.get('DL_PACKET_SIZE', 1200))
    duration = args.duration if args.duration is not None else float(settings.get('DL_DURATION', settings['SIM_TIME']))
    kbps = args.kbps if args.kbps is not None else float(settings.get('DL_KBPS', 256))
    offered = args.offered_load_kbps
    if offered is None and args.kbps is None and settings.get('DL_OFFERED_LOAD_KBPS'):
        offered = float(settings['DL_OFFERED_LOAD_KBPS'])
    if offered is not None:
        kbps = offered / flows
    if not (1 <= ues <= 10 and 2 <= flows <= ues + 1 and 12 <= size <= 1400
            and 0 < duration <= 1000 and 0 < kbps <= 10000 and args.stall_timeout > 0 and args.ready_timeout > 0):
        raise ValueError('invalid traffic settings')
    targets = destinations(ues)
    targets = [targets[0], targets[-1]] + targets[1:flows - 1]
    signal.signal(signal.SIGTERM, stop_requested)
    signal.signal(signal.SIGINT, stop_requested)
    write_status(state='waiting')
    run_id = None
    try:
        run_id = wait_for_run(args.log, timeout=args.ready_timeout, ues=ues)
        send(targets, duration, kbps, size, args.clock, run_id, args.stall_timeout)
    except Exception:
        write_status(state='failed', run_id=run_id)
        raise


if __name__ == '__main__':
    main()
