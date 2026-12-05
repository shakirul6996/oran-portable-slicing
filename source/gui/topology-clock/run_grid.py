"""Current-run simulator observations only; never fill missing coordinates from config."""
from mobility_telemetry import read_snapshot


def snapshot(state, ran, configuration, ues, cells, position_path=None):
    result = dict(visible=False, state=state, run_id=None, lifecycle_run_id=None,
                  position_origin='simulator_mobility_model', positions_are_observed=True,
                  position_status='inactive', message='Simulation Grid empty — ' + state, ues=[], cells=[])
    if (state != 'running' or ran.get('clock_state') != 'running' or not ran.get('ready')
            or not ran.get('run_id') or not ran.get('simulation_run_id') or not configuration):
        return result
    kwargs={} if position_path is None else {'path': position_path}
    observation=read_snapshot(configuration,ran['simulation_run_id'],ran['run_id'],**kwargs)
    result['position_status']=observation['status']
    result['message']=observation['reason']+' — no live markers'
    if observation['frame'] is None: return result
    frame=observation['frame']
    result.update(visible=True, run_id=frame['run_id'], lifecycle_run_id=frame['lifecycle_run_id'],
        source_timestamp_ms=frame['source_timestamp_ms'], sim_time_ns=frame['sim_time_ns'],
        observed_wall_ms=observation['observed_wall_ms'],
        message='Active run — simulator-observed positions and RRC associations at %.3f simulated s' % (frame['sim_time_ns']/1e9))
    result['ues']=[dict(ue_id=u['ue_id'],x_position=u['x'],y_position=u['y'],z_position=u['z'],
        type='mmwave',MMWave_Cell=u['cell_id'] if u['cell_id'] and u['rnti'] else None,LTE_Cell=None,
        rnti=u['rnti'],imsi=u['imsi'],association_status='observed_fresh' if u['cell_id'] and u['rnti'] else 'unverified',
        association_origin='simulator_rrc',topology_origin='simulator_mobility_model') for u in frame['ues']]
    result['cells']=[dict(cell_id=c['cell_id'],x_position=c['x'],y_position=c['y'],z_position=c['z'],
        type='mmwave',topology_origin='simulator_mobility_model') for c in frame['cells']]
    return result
