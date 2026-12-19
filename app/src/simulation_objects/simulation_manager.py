from typing import Optional
import time
from simulation_lifecycle import portable_state, TERMINAL, STATES

from src.simulation_objects.simulation import Simulation


class SimulationManager:
    _simulation: Optional[Simulation] = None
    scenario: str = ''
    _stopped_run = None
    lifecycle_state = 'idle'
    lifecycle_id = None
    simulation_run_id = None
    lifecycle_version = time.time_ns() // 1000000
    lifecycle_requested_at = 0

    @classmethod
    def get_simulation(cls) -> Simulation:
        if cls._simulation is None:
            cls._simulation = Simulation(number_of_ues=0, number_of_cells=0)
        return cls._simulation

    @classmethod
    def refresh_simulation(cls) -> Simulation:
        simulation = cls.get_simulation()
        # Configured geometry is available before telemetry and after Stop/reset.
        # Do not leave a zero-count object permanently uninitialized.
        if simulation.number_of_ues == 0 or simulation.number_of_cells == 0:
            simulation.set_ue_cell_number()
        new_ues, new_cells, sim_id = simulation.get_simulation_data(
            number_of_ues=simulation.number_of_ues,
            number_of_cells=simulation.number_of_cells
        )
        if not simulation.sim_id:
            simulation.sim_id = sim_id
        new_max_x, new_max_y = simulation.get_charts_max_axis_value()
        simulation.ues = new_ues
        simulation.cells = new_cells
        simulation.max_x = new_max_x
        simulation.max_y = new_max_y
        simulation.ue_history.append(new_ues)
        simulation.cell_history.append(new_cells)
        if len(simulation.ue_history) > 50:
            simulation.ue_history.pop(0)
        if len(simulation.cell_history) > 50:
            simulation.cell_history.pop(0)
        # No baseline or OFF inference is available from these energy traces.
        simulation.starting_power = None
        powers = [cell.power_w for cell in simulation.cells if cell.power_w is not None]
        energies = [cell.energy_j for cell in simulation.cells if cell.energy_j is not None]
        simulation.current_power = sum(powers) if powers else None
        simulation.maxec = None
        simulation.totalcurrec = sum(energies) if energies else None

        return simulation

    @classmethod
    def update_lifecycle(cls, runtime):
        """Process state is independent of topology IDs and telemetry freshness."""
        ran = runtime.get('ran', {})
        status = ran.get('status')
        run = ran.get('started_at')
        launch = ran.get('launch_state')
        if 'launch_state' in ran:
            identity = ran.get('run_id')
            state = portable_state(ran)
            requested = ran.get('requested_at')
            if (isinstance(requested, (int, float)) and requested < cls.lifecycle_requested_at):
                cls.get_simulation().simulation_status = 'on' if cls.lifecycle_state == 'running' else 'off'
                return cls.lifecycle_state
            if identity == cls.lifecycle_id and cls.lifecycle_state == 'running' and state == 'starting':
                state = 'running'  # Readiness is latched per run, never a backwards transition.
            if (identity == cls.lifecycle_id and cls.lifecycle_state in TERMINAL
                    and state in ('starting', 'running')):
                state = cls.lifecycle_state
            cls.set_lifecycle(state, identity, ran.get('simulation_run_id') or (cls.simulation_run_id if identity == cls.lifecycle_id else None), requested_at=requested)
            cls.get_simulation().simulation_status = 'on' if state == 'running' else 'off'
            return state
        if launch == 'idle':
            state = 'idle'
        elif launch == 'stopped':
            state = 'stopped'
        elif status == 'running' and launch == 'armed':
            state = 'starting'
        elif status == 'running':
            state = 'running'
            cls._stopped_run = None
        elif status == 'exited':
            if run and run == cls._stopped_run:
                state = 'stopped'
            elif ran.get('exit_code') == 0:
                state = 'completed'
            elif ran.get('exit_code') is not None:
                state = 'failed'
            else:
                state = 'unknown'
        elif status == 'dead':
            state = 'failed'
        elif status == 'created':
            state = 'idle'
        else:
            state = 'unknown'
        cls.lifecycle_state = state
        cls.get_simulation().simulation_status = 'on' if state == 'running' else 'off'
        return state

    @classmethod
    def set_lifecycle(cls, state, identity=None, source_run=None, requested_at=None):
        if state not in STATES:
            raise ValueError('Invalid simulation lifecycle state')
        if (state, identity, source_run) != (cls.lifecycle_state, cls.lifecycle_id, cls.simulation_run_id):
            cls.lifecycle_version = max(time.time_ns() // 1000000, cls.lifecycle_version + 1)
        cls.lifecycle_state, cls.lifecycle_id, cls.simulation_run_id = state, identity, source_run
        if isinstance(requested_at, (int, float)):
            cls.lifecycle_requested_at = max(cls.lifecycle_requested_at, requested_at)
        elif state == 'idle' and identity is None:
            cls.lifecycle_requested_at = time.time()

    @classmethod
    def lifecycle_snapshot(cls):
        return dict(state=cls.lifecycle_state, run_id=cls.lifecycle_id,
                    simulation_run_id=cls.simulation_run_id, version=cls.lifecycle_version)

    @classmethod
    def mark_stopped(cls, started_at):
        # Match the explicit Stop to this container run, never to a future run.
        cls._stopped_run = started_at
        cls.set_lifecycle('stopped', cls.lifecycle_id, cls.simulation_run_id)

    @classmethod
    def reset_simulation(cls):
        if cls._simulation is not None:
            cls._simulation.ues = []
            cls._simulation.cells = []
            cls._simulation.simulation_start_time = None
            cls._simulation.number_of_ues = 0
            cls._simulation.number_of_cells = 0
            cls._simulation.max_x = 6000
            cls._simulation.max_y = 6000
            cls._simulation.sim_id = None
            cls._simulation.cell_history = []
            cls._simulation.ue_history = []
            cls._simulation.starting_power = None
            cls._simulation.current_power = None
            cls._simulation.maxec = None
            cls._simulation.totalcurrec = None
            cls._simulation._snapshot = {}
            cls._simulation._cache_deadline = 0
            cls._simulation.freshness = {}
            cls._simulation.simulation_status = 'off'

    @classmethod
    def delete_simulation(cls):
        cls._simulation = None

    @classmethod
    def start_simulation(cls, scenario):
        cls._simulation.simulation_status = 'on'
        cls.scenario = scenario
        if not scenario:
            raise Exception("Empty scenario")


    @classmethod
    def stop_simulation(cls):
        cls._simulation.simulation_status = 'off'
        cls.scenario = ''

    @classmethod
    def get_scenario(cls):
        return cls.scenario
