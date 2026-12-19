from topology_config import configured_topology, read_sidecar
from runtime_status import snapshot as runtime_snapshot, invalidate as invalidate_runtime
import pc2_lifecycle
import threading

_lifecycle_lock = threading.Lock()
import os
import subprocess
from dataclasses import asdict

import requests
import json
import re
from datetime import datetime, timezone
import docker

import paramiko
from fastapi import APIRouter, Request, Depends
from fastapi.responses import JSONResponse
from fastapi.templating import Jinja2Templates

from src.simulation_objects.simulation import Simulation
from src.simulation_objects.simulation_manager import SimulationManager

influx_data_router = APIRouter()
templates = Jinja2Templates(directory="src/templates")


def get_simulation() -> Simulation:
    return SimulationManager.get_simulation()


@influx_data_router.get("/")
async def root(request: Request, simulation: Simulation = Depends(get_simulation)):
    host_ns3 = os.getenv('NS3_HOST')
    return templates.TemplateResponse(
        "chart.html",
        {
            "request": request,
            "ues": simulation.ues,
            "cells": simulation.cells,
            "sim_id": simulation.sim_id,
            "chart_dimensions": (simulation.max_x, simulation.max_y),
            "host_ns3": host_ns3,
        },
    )

@influx_data_router.get("/scenarios")
async def scenarios(request: Request):
    if os.getenv("NS3_CONTAINER"):
        return {"0": "scratch/scenario-zero-slicing.cc"}
    remote_host = os.getenv("NS3_HOST")

    files = {}

    # Original behavior:
    # obtain the complete ns-3 scenario list from the old
    # host-side GUI trigger server.
    if remote_host:
        try:
            response = requests.get(
                f"http://{remote_host}:38866",
                timeout=3,
            )

            if response.status_code == 200:
                payload = response.json()

                if isinstance(payload, dict):
                    files = dict(payload)

                elif isinstance(payload, list):
                    files = {
                        str(i): value
                        for i, value in enumerate(payload)
                    }

        except Exception as exc:
            print(
                f"[SCENARIOS] Legacy scenario server "
                f"unavailable: {exc}"
            )

    # Preserve the original fallback scenarios.
    if not files:
        files = {
            "0": "scratch/scenario-zero-with_parallel_loging.cc",
            "1": "scratch/scenario-one.cc",
            "2": "scratch/scenario-zero.cc",
            "3": "scratch/scenario-zero-energy.cc",
        }

    # Add slicing without removing or replacing anything.
    slicing = "scratch/scenario-zero-slicing.cc"

    if slicing not in files.values():
        numeric_keys = []

        for key in files:
            try:
                numeric_keys.append(int(key))
            except Exception:
                pass

        next_key = (
            str(max(numeric_keys) + 1)
            if numeric_keys
            else str(len(files))
        )

        files[next_key] = slicing

    return files


@influx_data_router.get("/refresh-data")
async def refresh_data(request: Request, simulation: Simulation = Depends(get_simulation)):
    SimulationManager.refresh_simulation()
    updated_simulation = SimulationManager.get_simulation()
    if (updated_simulation.number_of_ues == 0 or updated_simulation.number_of_cells == 0) and updated_simulation.simulation_status == 'on':
        updated_simulation.set_ue_cell_number()
    es_state = {}
    sinr = {}
    retx = {}
    prb = {}
    for cell in updated_simulation.cells:
        es_state[cell.cell_id] = cell.es_state
        prb[cell.cell_id] = cell.dlPrbUsage_percentage
    for ue in updated_simulation.ues:
        sinr[ue.ue_id] = ue.L3servingSINR_dB
        retx[ue.ue_id] = ue.ErrTotalNbrDl
    # Do not log per-UE telemetry on every refresh.
    runtime = runtime_snapshot()
    lifecycle = SimulationManager.update_lifecycle(runtime)
    from scheduler_accounting import snapshot as scheduler_snapshot
    scheduler = scheduler_snapshot()
    # Old DU symbol-only estimator cannot account for frequency multiplexing.
    # Use final DCI RB-symbol occupancy and expose its measurement window.
    for cell in updated_simulation.cells:
        window = scheduler.get('cells', {}).get(str(cell.cell_id), {}).get('window', {})
        value = window.get('scheduled_occupancy_percent')
        fresh = lifecycle == 'running' and window.get('fresh', False)
        prb[cell.cell_id] = value if fresh else None
        cell.dlPrbUsage_percentage = prb[cell.cell_id]
        cell.RRU_PrbUsedDl = None
    configured = configured_topology()
    evidence = read_sidecar(configured)
    from run_grid import snapshot as grid_snapshot
    grid_ran = runtime.get('ran', {})
    if grid_ran.get('run_id') != SimulationManager.lifecycle_id:
        grid_ran = {}  # A late runtime snapshot cannot supply a different run's positions.
    grid = grid_snapshot(lifecycle, grid_ran, configured, updated_simulation.ues, updated_simulation.cells)
    return {
        "lifecycle": SimulationManager.lifecycle_snapshot(),
        "grid": grid,
        "scheduler_accounting": scheduler,
        "view_mode": "historical_snapshot" if lifecycle == 'completed' else "live" if lifecycle == 'running' else "inactive",
        "last_recorded_measurements": {
            name: {'value': point.get('last'), 'source_time': point.get('time')}
            for name, point in updated_simulation._snapshot.items()
            if updated_simulation.timestamp_ms(point['time']) >= updated_simulation._run_floor_ms
        },
        "runtime_status": runtime,
        "simulation_state": lifecycle,
        "topology_origin": "configured" if configured else "telemetry",
        "telemetry_status": updated_simulation.telemetry_error or evidence.get("source_status", "unknown"),
        "topology_configuration": configured,
        "kpi_freshness": updated_simulation.freshness,
        "metric_support": {
            "ue_pdcp_throughput": "kbps; LCID 3 only; not all PDU sessions",
            "ue_pdcp_delay": "0.1 ms units; LCID 3; not end-to-end latency",
            "cell_average_latency": "legacy field not emitted; Cell_PDCP_Delay_01ms uses independent RX trace sum/count",
            "cell_pdcp_volume": "Cell_PDCP_Tx_Bytes: independent PDCP TX trace bytes; all observed data LCIDs >=3; trace-cell ownership, not inferred mmWave service",
            "cell_pdcp_rate": "8*TX trace bytes / actual simulation interval / 1000; kbit/s, not application goodput",
            "cell_sinr": "median dB of latest valid serving-UE samples received within the recorded window; one sample per current UE",
            "dl_prb": "scheduled DL RB-symbol occupancy / configured cell RB-symbol capacity (%); actual PHY utilization unsupported",
            "energy": "model cumulative J; power estimated from trace differences",
            "energy_saving": "unsupported without matched baseline and cell-state telemetry",
            "slice_budget": "atomic per-cell decision; windows include HARQ under slice 0 when unattributed",
        },
        "energy_units": {"energy_j": "J", "power_w": "W"},
        "energy_baseline_available": False,
        "energy_state_available": False,
        "energy_power_is_estimated": True,
        "energy_timestamp_basis": "trace_file_mtime",
        "ues": [asdict(ue) for ue in updated_simulation.ues],
        "cells": [asdict(cell) for cell in updated_simulation.cells],
        "max_x_max_y": (updated_simulation.max_x, updated_simulation.max_y),
        "sim_id": updated_simulation.sim_id if updated_simulation.sim_id else 'off',
        "es_state": es_state,
        "sinr": sinr,
        "retx": retx,
        "prb": prb,
        "starting_power": updated_simulation.starting_power,
        "current_power": updated_simulation.current_power,
        "maxec": updated_simulation.maxec,
        "totalcurrec": updated_simulation.totalcurrec,
        "simulation_status": updated_simulation.simulation_status,
    }


@influx_data_router.post("/start_simulation")
async def start_simulation(request: Request):
    form_data = await request.json()
    remote_host = os.getenv('NS3_HOST')
    if not remote_host:
        print("NS3_HOST environment variable is not set.")
        return
    fields = [
        "e2TermIp",
        "hoSinrDifference",
        "indicationPeriodicity",
        "simTime",
        "KPM_E2functionID",
        "RC_E2functionID",
        "N_MmWaveEnbNodes",
        #"N_LteEnbNodes",
        "N_Ues",
        "CenterFrequency",
        "Bandwidth",
        "N_AntennasMcUe",
        "N_AntennasMmWave",
        "IntersideDistanceUEs",
        "IntersideDistanceCells"
    ]
    scenario = form_data.get('scenario')
    if not scenario:
        return JSONResponse(status_code=400, content={"status": "error", "message": "Select a scenario"})
    if os.getenv("NS3_CONTAINER") and scenario != "scratch/scenario-zero-slicing.cc":
        return JSONResponse(status_code=400, content={"status": "error", "message": "Scenario is not available in the portable runtime"})

    flags = False
    if form_data.get('flags') == 'true':
        flags = True

    try:
        number_of_ues = int(form_data.get('N_Ues', 5))
        sim_time = float(form_data.get('simTime', 10))
    except (ValueError, TypeError):
        return JSONResponse(status_code=400, content={"status": "error", "message": "Invalid UE count or duration"})

    # =========================================================
    # PORTABLE SLICING LIFECYCLE
    # Only scenario-zero-slicing uses Docker lifecycle here.
    # Existing scenarios continue through the original workflow.
    # =========================================================
    if scenario.endswith('scenario-zero-slicing.cc'):
        client = None
        locked = False
        started_senders = []
        simulation_launched = False
        try:
            # Pass GUI-selected settings to the portable ns-3 runtime.
            import math
            from pathlib import Path

            if not (1 <= number_of_ues <= 10):
                raise ValueError("N_Ues must be between 1 and 10")
            if not (math.isfinite(sim_time) and 0 < sim_time <= 86400):
                raise ValueError("simTime must be between 0 and 86400 seconds")

            config_dir = Path(os.getenv("PC2_RUNTIME_CONFIG_DIR", "/runtime-config"))
            config_file = config_dir / "simulation.env"
            temp_file = config_dir / "simulation.env.tmp"
            settings = {
                "N_UES": number_of_ues,
                "SIM_TIME": sim_time,
                "N_GNBS": int(form_data.get("N_MmWaveEnbNodes", 3)),
                "BANDWIDTH": float(form_data.get("Bandwidth", 20e6)),
                "FREQUENCY": float(form_data.get("CenterFrequency", 3.5e9)),
                "CELL_DISTANCE": float(form_data.get("IntersideDistanceCells", 600)),
                "UE_DISTANCE": float(form_data.get("IntersideDistanceUEs", 500)),
                "UE_ANTENNAS": int(form_data.get("N_AntennasMcUe", 1)),
                "GNB_ANTENNAS": int(form_data.get("N_AntennasMmWave", 1)),
                "HO_SINR": float(form_data.get("hoSinrDifference", 3)),
                "E2_PERIOD": float(form_data.get("indicationPeriodicity", 0.1)),
            }
            from topology_config import validate_demo
            if form_data.get('UeDistributionProfile') not in (None, ''):
                raise ValueError('Demo now uses original random-disc mobility only; reload the GUI')
            settings['UE_MOBILITY'] = 'original-disc-walk'
            for field, key in [('RngSeed', 'RNG_SEED'), ('RngRun', 'RNG_RUN')]:
                raw = form_data.get(field)
                if raw not in (None, ''):
                    number = float(raw)
                    if not number.is_integer():
                        raise ValueError('Invalid ' + field)
                    settings[key] = int(number)
            validate_demo(settings)
            # Preserve explicit workload settings across GUI runs; blank fields
            # use simulator defaults (N+1 flows, interval to final receiver sample).
            prior = {}
            if config_file.exists():
                prior = dict(line.split('=', 1) for line in config_file.read_text().splitlines()
                             if '=' in line and not line.startswith('#'))
            for key in ('DL_KBPS', 'DL_PACKET_SIZE', 'DL_FLOW_COUNT', 'DL_DURATION', 'DL_OFFERED_LOAD_KBPS'):
                raw = form_data.get(key, prior.get(key))
                if raw not in (None, ''):
                    value = float(raw)
                    if not math.isfinite(value):
                        raise ValueError(f'Invalid {key}')
                    if key in ('DL_PACKET_SIZE', 'DL_FLOW_COUNT'):
                        if not value.is_integer():
                            raise ValueError(f'{key} must be an integer')
                        value = int(value)
                    settings[key] = value
            if not 12 <= settings.get('DL_PACKET_SIZE', 1200) <= 1400:
                raise ValueError('DL_PACKET_SIZE must be 12..1400 UDP payload bytes')
            flows = settings.get('DL_FLOW_COUNT', number_of_ues + 1)
            if not 2 <= flows <= number_of_ues + 1:
                raise ValueError('DL_FLOW_COUNT must be 2..N_UES+1')
            if not 0 < settings.get('DL_DURATION', sim_time) <= 1000:
                raise ValueError('DL_DURATION must be 0..1000 simulation seconds')
            per_flow = settings.get('DL_OFFERED_LOAD_KBPS', settings.get('DL_KBPS', 256) * flows) / flows
            if not 0 < per_flow <= 10000:
                raise ValueError('UDP per-flow rate must be 0..10000 kbit/s')
            for key, value in settings.items():
                if key == 'UE_MOBILITY':
                    continue
                if not math.isfinite(value) or value <= 0:
                    raise ValueError(f"Invalid {key}: {value}")
            if not 1 <= settings["N_GNBS"] <= 255:
                raise ValueError("Invalid gNB count")
            if not 0.01 <= settings["E2_PERIOD"] <= 2:
                raise ValueError("Invalid E2 periodicity")
            if not 0.1 <= settings["SIM_TIME"] <= 1000:
                raise ValueError("Invalid simulation time")

            if not 1 <= number_of_ues <= 10:
                raise ValueError("Integrated demo supports 1-10 UEs")

            locked = _lifecycle_lock.acquire(blocking=False)
            if not locked:
                return JSONResponse(status_code=409, content={"status": "error", "message": "Lifecycle operation in progress"})
            client = docker.from_env(timeout=10)
            ns3_container = client.containers.get("oran-portable-ns3")
            ns3_container.reload()
            if ns3_container.status == "running":
                return JSONResponse(status_code=409, content={"status": "error", "message": "Simulation already active; Stop it before Start new"})

            # Core services should normally already be running.
            for name in (
                "oran-portable-open5gs",
                "oran-portable-flexric",
                "oran-portable-influxdb",
            ):
                container = client.containers.get(name)
                container.reload()
                if container.status != "running":
                    container.start()

            # Infrastructure workers stay alive across every run.
            for name in ("oran-portable-gui-pusher", "oran-portable-gui-bridge"):
                worker = client.containers.get(name)
                worker.reload()
                if worker.status != "running":
                    worker.start()

            # Preserve scoped scheduler evidence before the existing launcher
            # truncates its single runtime log. No scheduling/lifecycle command changes.
            from slicing_history import preserve_before_start
            preserve_before_start()
            temp_file.write_text(
                "".join(f"{key}={value}\n" for key, value in settings.items())
            )
            os.replace(temp_file, config_file)
            import uuid
            import time
            import hashlib
            launch_request = dict(container_id=ns3_container.id[:12], run_id=uuid.uuid4().hex,
                requested_at=time.time(), configuration_sha256=hashlib.sha256(config_file.read_bytes()).hexdigest())
            pc2_lifecycle.write('ns3', dict(launch_request, state='armed'))
            SimulationManager.set_lifecycle('starting', launch_request['run_id'], requested_at=launch_request['requested_at'])
            invalidate_runtime()


            # Generate and provision selected UEs inside Open5GS.
            if not 1 <= number_of_ues <= 10:
                raise ValueError("Integrated demo supports 1-10 UEs")
            open5gs_container = client.containers.get(
                "oran-portable-open5gs"
            )
            provision_code = '\nimport csv\nimport subprocess\nimport sys\n\ncount = int(sys.argv[1])\nsource = "/open5gs/subscriber_db.csv"\ntarget = "/tmp/portable-subscribers.csv"\n\nif not 1 <= count <= 10:\n    raise ValueError("Integrated demo supports 1-10 UEs")\n\nwith open(source, newline="") as f:\n    rows = list(csv.reader(f))\n\nheader, existing = rows[0], rows[1:]\nif len(header) != 11 or not existing:\n    raise ValueError("Invalid subscriber CSV")\n\ntemplate = next((r for r in existing if r[0] == "UE1"), existing[0])\nbase_imsi = int(template[1])\n\nby_imsi = {r[1]: r for r in existing}\nselected = []\n\nfor index in range(count):\n    imsi = str(base_imsi + index).zfill(15)\n    if imsi in by_imsi:\n        row = by_imsi[imsi]\n    else:\n        row = template.copy()\n        row[0] = f"UE{index + 1}"\n        row[1] = imsi\n        row[7] = f"10.45.1.{index + 2}"\n        slice_id = index % 3 + 1\n        row[8] = str(slice_id)\n        row[9] = f"{slice_id:06d}"\n        row[10] = ""\n    selected.append(row)\n\nwith open(target, "w", newline="") as f:\n    writer = csv.writer(f)\n    writer.writerow(header)\n    writer.writerows(selected)\n\nsubprocess.run([\n    "python3", "/open5gs/add_users.py",\n    "--mongodb", "127.0.0.1",\n    "--subscriber_data", target,\n], check=True)\n\nprint(f"[PORTABLE] Provisioned {count} UE records", flush=True)\n'
            result = open5gs_container.exec_run(
                ["python3", "-c", provision_code, str(number_of_ues)]
            )
            if result.exit_code != 0:
                raise RuntimeError(
                    "Open5GS provisioning failed: "
                    + result.output.decode(errors="replace")[-2000:]
                )
            print(
                f"[PORTABLE] Auto-provision PASS: {number_of_ues} UEs",
                flush=True,
            )

            # Re-arm an already-created optional workload for every GUI run.
            # Never create a container or pull an image from this endpoint.
            import time
            senders = client.containers.list(all=True, filters={"label": [
                "com.docker.compose.project=oran-portable-v211",
                "com.docker.compose.service=demo-traffic",
            ]}) if os.getenv('PC2_ENABLE_TRAFFIC', '1') == '1' else []
            if len(senders) > 1:
                raise RuntimeError('Expected one demo-traffic container; refusing duplicate workloads')
            for sender in senders:
                sender.reload()
                if sender.status == "running":
                    sender.stop(timeout=3)
                armed_at = int(time.time())
                # A container:<id> network inherits its owner's hostname on Start.
                # The existing gate validates socket.gethostname(), not sender.id.
                gate_identity = sender.id
                network_mode = sender.attrs.get('HostConfig', {}).get('NetworkMode', '')
                if network_mode.startswith('container:'):
                    network_owner = client.containers.get(network_mode.split(':', 1)[1])
                    network_owner.reload()
                    gate_identity = network_owner.attrs['Config']['Hostname']
                traffic_request = pc2_lifecycle.arm('traffic', gate_identity)
                sender.start()
                started_senders.append(sender)
                for attempt in range(50):
                    output = sender.logs(since=armed_at)
                    marker = f"[LIFECYCLE] GUI Start kind=traffic run_id={traffic_request['run_id']}".encode()
                    if marker in output and b"Waiting for a NEW RUN-CLOCK" in output.split(marker, 1)[1]:
                        break
                    time.sleep(0.1)
                else:
                    raise RuntimeError("Demo traffic did not arm before simulator start")

            import hashlib
            launch_request = pc2_lifecycle.arm('ns3', ns3_container.id,
                configuration_sha256=hashlib.sha256(config_file.read_bytes()).hexdigest(), run_id=launch_request['run_id'])
            SimulationManager.set_lifecycle('starting', launch_request['run_id'], requested_at=launch_request['requested_at'])
            ns3_container.start()
            simulation_launched = True
            invalidate_runtime()

            SimulationManager._simulation = Simulation(0, 0)
            SimulationManager.start_simulation("scenario-zero-slicing")
            SimulationManager._simulation.simulation_status = "off"

            print("[PORTABLE] GUI Start authorized ns3; infrastructure retained")

            return {
                "status": "started",
                "lifecycle": SimulationManager.lifecycle_snapshot(),
                "scenario": "scenario-zero-slicing",
                "runtime": "portable",
            }

        except Exception as e:
            if locked:
                pc2_lifecycle.disarm('ns3')
                pc2_lifecycle.disarm('traffic')
                for sender in started_senders:
                    sender.stop(timeout=3)
                if simulation_launched:
                    ns3_container.stop(timeout=3)
                SimulationManager.set_lifecycle('failed', launch_request['run_id'] if 'launch_request' in locals() else None, requested_at=__import__('time').time())
                if 'launch_request' in locals():
                    pc2_lifecycle.write('ns3', dict(launch_request, state='failed'))
                invalidate_runtime()
            print(f"[PORTABLE SLICING] start failed: {e}")
            return JSONResponse(status_code=400 if isinstance(e, ValueError) else 503,
                                content={"status": "error", "message": str(e)})
        finally:
            if client is not None:
                client.close()
            if locked:
                _lifecycle_lock.release()


    # ---------------------------------------------------------
    # Open5GS + Energy Saving integrated experiment
    # ---------------------------------------------------------
    if scenario.endswith('scenario-zero-energy.cc'):
        number_of_cells = 3

        launch_command = (
            f'./run-open5gs-energy-gui.sh '
            f'--ues={number_of_ues} '
            f'--simTime={sim_time}'
        )

        command = (
            f"curl -X POST -d '{launch_command}' "
            f"http://{remote_host}:38866"
        )

        print(
            f'[OPEN5GS GUI] Launching energy experiment: '
            f'{launch_command}'
        )

    # ---------------------------------------------------------
    # Original ns-O-RAN GUI workflow
    # ---------------------------------------------------------
    else:
        if form_data.get('flexric') == 'true':
            arguments = ' '
        else:
            arguments = '--enableE2FileLogging=1 '

        for field in fields:
            value = form_data.get(field)

            if value is not None:
                arguments += f"--{field}={value} "
            elif value is None and field == 'simTime':
                arguments += f"--simTime=100 "

        if flags:
            launch_command = (
                f'./ns3 run --no-build '
                f'"{scenario} {arguments}"'
            )
        else:
            launch_command = (
                f'./ns3 run --no-build '
                f'"{scenario}"'
            )

        command = (
            f"curl -X POST -d '{launch_command}' "
            f"http://{remote_host}:38866"
        )

        number_of_cells = (
            int(form_data.get('N_LteEnbNodes', 1))
            + int(form_data.get('N_MmWaveEnbNodes', 4))
        )

        if not flags:
            number_of_ues = 0
            number_of_cells = 0

    # Measurements will populate the actual UE/cell state.
    SimulationManager._simulation = Simulation(0, 0)

    try:
        print(f'Sending start command: {command}')
        result = subprocess.run(command, shell=True, capture_output=True, text=True)
        print("Response from server:")
        print(result.stdout)
        scenario = os.path.split(scenario)[1].split(".")[0]
        SimulationManager.start_simulation(scenario)
    except Exception as e:
        print(f"An error occurred: {e}")



@influx_data_router.get("/slice-allocation")
async def slice_allocation():
    from scheduler_accounting import snapshot
    result = snapshot()
    state = runtime_snapshot().get('ran', {})
    result['container'] = state.get('status', 'unknown')
    result['historical'] = state.get('status') == 'exited'
    result['live'] = (state.get('status') == 'running' and any(
        entry.get('window', {}).get('fresh') or entry.get('decision', {}).get('fresh')
        for entry in result.get('cells', {}).values()))
    return result


@influx_data_router.post("/slice-control")
async def slice_control(request: Request):
    """
    Apply one runtime slicing policy through the one-shot FlexRIC xApp.

    Expected JSON:
      {
        "slice1": 40,
        "slice2": 40,
        "slice3": 20
      }
    """
    try:
        payload = await request.json()
    except Exception:
        return JSONResponse(
            status_code=400,
            content={"status": "Failed", "message": "Invalid JSON payload"},
        )

    values = []

    for field in ("slice1", "slice2", "slice3"):
        raw = payload.get(field)

        if isinstance(raw, bool):
            return JSONResponse(
                status_code=400,
                content={
                    "status": "Failed",
                    "message": f"{field} must be an integer from 0 to 100",
                },
            )

        if isinstance(raw, int):
            value = raw
        elif isinstance(raw, str) and raw.strip().isdigit():
            value = int(raw.strip())
        else:
            return JSONResponse(
                status_code=400,
                content={
                    "status": "Failed",
                    "message": f"{field} must be an integer from 0 to 100",
                },
            )

        if value < 0 or value > 100:
            return JSONResponse(
                status_code=400,
                content={
                    "status": "Failed",
                    "message": f"{field} must be between 0 and 100",
                },
            )

        values.append(value)

    slice1, slice2, slice3 = values

    slice_bounds = {
        "slice1": (30, 70),
        "slice2": (20, 50),
        "slice3": (10, 30),
    }

    for name, value in (
        ("slice1", slice1),
        ("slice2", slice2),
        ("slice3", slice3),
    ):
        minimum, maximum = slice_bounds[name]

        if value < minimum or value > maximum:
            return JSONResponse(
                status_code=400,
                content={
                    "status": "Failed",
                    "message": (
                        f"{name} target must be between "
                        f"{minimum} and {maximum}"
                    ),
                },
            )

    if slice1 + slice2 + slice3 != 100:
        return JSONResponse(
            status_code=400,
            content={
                "status": "Failed",
                "message": "Slice target ratios must sum to 100",
            },
        )

    from slicing_history import event, clock_recent
    from run_history import context as history_context
    control_run = history_context()
    control_runtime = runtime_snapshot().get('ran', {}) if control_run else {}
    if (not clock_recent() or not control_run or control_run['state'] != 'running' or
            payload.get('run_id', control_run['id']) != control_run['id'] or
            control_runtime.get('status') != 'running' or
            (control_runtime.get('run_id') and control_runtime['run_id'] != control_run.get('lifecycle_id'))):
        return JSONResponse(status_code=409, content={"status":"Failed", "message":"Policy controls require the active simulation run; historical controls are disabled"})
    policy_event_id = None

    flexric_container = os.getenv(
        "FLEXRIC_CONTAINER",
        "oran-portable-flexric",
    )

    xapp_path = (
        "/opt/flexric/build/examples/xApp/c/ctrl/"
        "xapp_rc_handover_ctrl"
    )

    client = None

    try:
        client = docker.from_env(timeout=35)

        container = client.containers.get(flexric_container)
        container.reload()

        if container.status != "running":
            return JSONResponse(
                status_code=503,
                content={
                    "status": "Failed",
                    "message": (
                        f"FlexRIC container {flexric_container} "
                        f"is not running"
                    ),
                },
            )

        policy_event_id = event('submitted', control_run, targets={str(i+1):v for i,v in enumerate(values)})
        result = container.exec_run(
            cmd=[
                "stdbuf",
                "-o0",
                "-e0",
                xapp_path,
            ],
            environment={
                "SHAK_SLICE1": str(slice1),
                "SHAK_SLICE2": str(slice2),
                "SHAK_SLICE3": str(slice3),
            },
            stdout=True,
            stderr=True,
        )

        output = result.output

        if isinstance(output, bytes):
            output = output.decode("utf-8", errors="replace")
        else:
            output = str(output)

        node_match = re.search(
            r"Connected E2 nodes\s*=\s*(\d+)",
            output,
        )

        e2_nodes = int(node_match.group(1)) if node_match else 0

        ack_count = output.count(
            "Successfully received CONTROL-ACK"
        )

        expected_acks = e2_nodes * 3

        policy_string = f"{slice1}/{slice2}/{slice3}"

        policy_confirmed = (
            f"requested runtime policy = {policy_string}"
            in output
        )

        applied = (
            result.exit_code == 0
            and e2_nodes > 0
            and ack_count == expected_acks
            and policy_confirmed
        )

        response = {
            "status": "Control acknowledged" if applied else "Failed",
            "scheduling_enforcement_verified": False,
            "policy": {
                "slice1": slice1,
                "slice2": slice2,
                "slice3": slice3,
            },
            "e2_nodes": e2_nodes,
            "ack_count": ack_count,
            "expected_acks": expected_acks,
            "xapp_exit_code": result.exit_code,
            "message": (
                f"Policy {policy_string}: control ACKs received; scheduling enforcement unverified"
                if applied
                else f"Policy {policy_string} was not fully confirmed"
            ),
        }

        observed_result = {key:response[key] for key in ('status','ack_count','expected_acks','e2_nodes','xapp_exit_code')}
        if node_match is None:
            # Preserve legacy response/ACK criteria, but do not archive its
            # parser fallback zero as a measured connected-node count.
            observed_result['e2_nodes'] = None
            observed_result['expected_acks'] = None
        event('result', control_run, request_id=policy_event_id,
              targets={str(i+1):v for i,v in enumerate(values)}, result=observed_result)

        if not applied:
            response["xapp_log_tail"] = output.splitlines()[-25:]

        return JSONResponse(
            status_code=200 if applied else 500,
            content=response,
        )

    except docker.errors.NotFound:
        return JSONResponse(
            status_code=503,
            content={
                "status": "Failed",
                "message": (
                    f"FlexRIC container {flexric_container} "
                    f"was not found"
                ),
            },
        )

    except Exception as exc:
        if policy_event_id:
            try:
                event('result', control_run, request_id=policy_event_id,
                      result={"status":"Not verified", "reason":"control execution or evidence persistence failed"})
            except Exception:
                pass
        return JSONResponse(
            status_code=500,
            content={
                "status": "Failed",
                "message": f"Slice control error: {exc}",
            },
        )

    finally:
        if client is not None:
            client.close()


@influx_data_router.post("/reset_simulation")
async def reset_simulation():
    if not _lifecycle_lock.acquire(blocking=False):
        return JSONResponse(status_code=409, content={"status": "error", "message": "Lifecycle operation in progress"})
    client = None
    try:
        if os.getenv('NS3_CONTAINER'):
            client = docker.from_env(timeout=10)
            ran = client.containers.get('oran-portable-ns3')
            ran.reload()
            if ran.status == 'running':
                return JSONResponse(status_code=409, content={"status": "error", "message": "Stop the active simulation before Reset"})
            pc2_lifecycle.disarm('ns3')
            pc2_lifecycle.disarm('traffic')
            pc2_lifecycle.write('ns3', {'container_id': ran.id[:12], 'state': 'idle'})
        SimulationManager.reset_simulation()
        if os.getenv('NS3_CONTAINER'):
            SimulationManager.set_lifecycle('idle')
        invalidate_runtime()
        return {"message": "Simulation reset", "status": "inactive", "lifecycle": SimulationManager.lifecycle_snapshot()}
    except Exception:
        return JSONResponse(status_code=503, content={"status": "error", "message": "Cannot verify simulator state for Reset"})
    finally:
        if client is not None:
            client.close()
        _lifecycle_lock.release()


@influx_data_router.post("/stop_simulation")
async def stop_simulation():
    remote_host = os.getenv("NS3_HOST")
    if not _lifecycle_lock.acquire(blocking=False):
        return JSONResponse(status_code=409, content={"status": "error", "message": "Lifecycle operation in progress"})
    client = None
    try:
        client = docker.from_env(timeout=10)
        ns3_container = client.containers.get("oran-portable-ns3")
        ns3_container.reload()
        was_running = ns3_container.status == 'running'
        pc2_lifecycle.disarm('ns3')
        pc2_lifecycle.disarm('traffic')
        if was_running:
            metadata = pc2_lifecycle.read('ns3')
            metadata.update(container_id=ns3_container.id[:12], state='stopped')
            pc2_lifecycle.write('ns3', metadata)
            ns3_container.stop(timeout=3)
        for sender in client.containers.list(all=True, filters={"label": [
            "com.docker.compose.project=oran-portable",
            "com.docker.compose.service=demo-traffic",
        ]}):
            sender.reload()
            if sender.status == "running":
                sender.stop(timeout=3)
        ns3_container.reload()
        if was_running:
            SimulationManager.mark_stopped(ns3_container.attrs.get("State", {}).get("StartedAt"))
        invalidate_runtime()
        return {"status": "stopped", "scenario": "scenario-zero-slicing", "lifecycle": SimulationManager.lifecycle_snapshot()}

    except docker.errors.NotFound:
        pass
    except Exception as e:
        return JSONResponse(status_code=503, content={"status": "error", "message": "Portable stop failed"})
    finally:
        if client is not None:
            client.close()
        _lifecycle_lock.release()

    scenario = SimulationManager.get_scenario()
    if not scenario:
        return    
    if not remote_host:
        print("NS3_HOST environment variable is not set.")
        return

    command = f"curl -X POST -d '{scenario}' http://{remote_host}:38867"

    try:
        print(f'Sending stop command: {command}')
        result = subprocess.run(command, shell=True, capture_output=True, text=True)
        print("Response from server:")
        print(result.stdout)
        SimulationManager.stop_simulation()
    except Exception as e:
        print(f"An error occurred: {e}")




@influx_data_router.get("/kpi-runs")
async def kpi_runs():
    from run_history import list_runs, context
    try:
        return {"runs": list_runs(), "current": context()}
    except Exception:
        return JSONResponse(status_code=503, content={"state": "unavailable", "runs": []})


@influx_data_router.get("/kpi-history")
async def kpi_history(run_id: str):
    from run_history import history
    try:
        return history(run_id)
    except Exception:
        return JSONResponse(status_code=503, content={"state": "unavailable", "metrics": []})


@influx_data_router.get("/slicing-history")
async def slicing_history(run_id: str, cell_id: int = None):
    from slicing_history import history
    try:
        data = history(run_id,cell_id)
        runtime = runtime_snapshot().get('ran',{}) if data.get('live_control_allowed') else {}
        from run_history import context
        clock = context() if data.get('live_control_allowed') else {}
        if data.get('live_control_allowed') and (runtime.get('status') != 'running' or
                (runtime.get('run_id') and runtime['run_id'] != (clock or {}).get('lifecycle_id'))):
            data['live_control_allowed'] = False
            for entry in data['cells'].values():
                for record in entry['decisions']+entry['windows']:
                    record['fresh'] = False
        return data
    except Exception:
        return JSONResponse(status_code=503, content={"status":"unavailable", "cells":{}, "policies":[], "transitions":[]})
