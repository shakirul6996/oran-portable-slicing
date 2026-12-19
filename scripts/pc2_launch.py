"""Container entry gate. Infrastructure startup exits inactive; GUI Start authorizes one run."""
import argparse
import os
import signal
import socket
import subprocess
import sys
import time

sys.path.insert(0, '/lifecycle')
from pc2_lifecycle import consume, read, write


def launch(kind, program, container_id=None):
    identity = (container_id or socket.gethostname())[:12]
    request = consume(kind, identity)
    if request is None:
        write(kind, {'container_id': identity, 'state': 'idle'})
        print('[LIFECYCLE] Simulation inactive; no current GUI Start request', flush=True)
        return 0
    value = dict(request, state='running', started_at=time.time())
    write(kind, value)
    print(f"[LIFECYCLE] GUI Start kind={kind} run_id={request['run_id']}", flush=True)
    child = None
    stopped = False

    def stop(signum, _frame):
        nonlocal stopped
        stopped = True
        if child is not None and child.poll() is None:
            try:
                os.killpg(child.pid, signum)
            except ProcessLookupError:
                pass

    previous = {sig: signal.signal(sig, stop) for sig in (signal.SIGTERM, signal.SIGINT)}
    try:
        environment = dict(os.environ, PC2_LIFECYCLE_RUN_ID=request['run_id'],
                           PC2_CONFIGURATION_SHA256=request.get('configuration_sha256', ''))
        child = subprocess.Popen(program, start_new_session=True, env=environment)
        if stopped:
            stop(signal.SIGTERM, None)
        result = child.wait()
        result = result if result >= 0 else 128 - result
        # Explicit GUI Stop is durable across GUI restarts.
        explicit_stop = read(kind).get('state') == 'stopped'
        value.update(state='stopped' if stopped or explicit_stop else 'completed' if result == 0 else 'failed',
                     exit_code=result)
        return result
    except Exception:
        value.update(state='failed', exit_code=1)
        raise
    finally:
        value['finished_at'] = time.time()
        write(kind, value)
        for sig, handler in previous.items():
            signal.signal(sig, handler)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('kind', choices=['ns3', 'traffic'])
    parser.add_argument('program', nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if not args.program:
        parser.error('program required')
    sys.exit(launch(args.kind, args.program))
