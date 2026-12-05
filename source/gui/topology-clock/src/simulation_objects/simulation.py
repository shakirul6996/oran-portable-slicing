from __future__ import annotations

import os
import time
import re
import math
from datetime import datetime, timezone
from kpi_schema import PREFIX
from kpi_freshness import DEFAULT_CHECKPOINT, read_progress, unsupported_measurement
from topology_config import configured_topology, read_sidecar

from influxdb import InfluxDBClient

from src.simulation_objects.cell import Cell
from src.simulation_objects.ue import Ue


class Simulation:

    def __init__(self, number_of_ues: int, number_of_cells: int, sim_id: int = None):
        self.db_client = InfluxDBClient(
            host=os.getenv("INFLUXDB_HOST"),
            port=int(os.getenv("INFLUXDB_PORT")),
            username=os.getenv("INFLUXDB_USERNAME"),
            password=os.getenv("INFLUXDB_PASSWORD"),
            database=os.getenv("INFLUXDB_DATABASE"),
            timeout=5,
        )
        # Source run bounds replace GUI object-creation time filtering.
        self.simulation_start_time = None
        self._snapshot = {}
        self._ingestion_progress = {}
        self._progress_path = os.getenv('KPI_CHECKPOINT_PATH', DEFAULT_CHECKPOINT)
        self._cache_deadline = 0.0
        self._run_floor_ms = 0
        self.freshness = {}
        self.telemetry_error = None
        self.stale_seconds = float(os.getenv('KPI_STALE_SECONDS', '10'))
        self.number_of_ues = number_of_ues
        self.number_of_cells = number_of_cells
        self.temp_number_of_ues = 0
        self.temp_number_of_cells = 0
        self.temp_count_different = 0
        self.temp_timestamp = ""
        self.ue_history = []
        self.cell_history = []
        self.starting_power = 0
        self.current_power = 0
        self.maxec = 0
        self.totalcurrec = 0
        self.simulation_status = 'on'
        if number_of_ues > 0 and number_of_cells > 0:
            self.max_x, self.max_y = self.get_charts_max_axis_value()
            self.ues, self.cells, sim_id_from_ue = self.get_simulation_data(self.number_of_ues, self.number_of_cells)
            self.ue_history.append(self.ues)
            self.cell_history.append(self.cells)
            if sim_id is not None:
                self.sim_id = sim_id
            else:
                self.sim_id = sim_id_from_ue
            
        else:
            self.max_x = 6000
            self.max_y = 6000
            self.ues = []
            self.cells = []
            self.sim_id = None



    def get_charts_max_axis_value(self):
        max_x = self.get_last_value_from_measurement('gnbs_x_0')
        if not max_x:
            max_x = 6000
        max_y = self.get_last_value_from_measurement('gnbs_y_0')
        if not max_y:
            max_y = 6000
        return (int(max_x), int(max_y))

    def get_simulation_data(self, number_of_ues: int, number_of_cells: int) -> (list[Ue], list[Cell], int):
        ues = []
        cells = []
        ue_ids = self.discover_ue_ids()
        self.number_of_ues = len(ue_ids)
        for ue_id in ue_ids:
            neighbor_sinr, neighbor_cell = self.get_best_neighbor(ue_id)
            ue = Ue(
                ue_id=ue_id,
                x_position=self._value(f'ue_position_x_{ue_id}'),
                y_position=self._value(f'ue_position_y_{ue_id}'),
                type=self.get_last_value_from_measurement(f'ue_position_type_{ue_id}') or 'mmwave',
                MMWave_Cell=self.get_last_value_from_measurement(f'ue_position_cell_{ue_id}'),
                LTE_Cell=None,  # No LTE telemetry exists in this portable pipeline.
                ErrTotalNbrDl=self.get_last_value_from_measurement(f'ue_{ue_id}_tb.errtotalnbrdl.1.ueid'),
                DRB_BufferSize_Qos=self.get_last_value_from_measurement(f'ue_{ue_id}_drb.buffersize.qos.ueid'),
                RRU_PrbUsedDl=self.get_last_value_from_measurement(f'ue_{ue_id}_rru.prbuseddl'),
                TP_Combined_PDCP_ENDC_kbps=self.get_last_value_from_measurement(f'ue_{ue_id}_drb.uethpdlpdcpbased.ueid'),
                TP_Combined_RLC_ENDC_kbps=self.get_last_value_from_measurement(f'ue_{ue_id}_drb.uethpdl.ueid'),
                QosFlow_PdcpPduVolumeDl=self.get_last_value_from_measurement(
                    f'ue_{ue_id}_qosflow.pdcppduvolumedl_filter'),
                TotNbrDlInitial=self.get_last_value_from_measurement(f'ue_{ue_id}_tb.totnbrdlinitial'),
                TotNbrDlInitial_16Qam=self.get_last_value_from_measurement(f'ue_{ue_id}_tb.totnbrdlinitial.16qam'),
                TotNbrDlInitial_64Qam=self.get_last_value_from_measurement(f'ue_{ue_id}_tb.totnbrdlinitial.64qam'),
                TotNbrDlInitial_Qpsk=self.get_last_value_from_measurement(f'ue_{ue_id}_tb.totnbrdlinitial.qpsk.ueid'),
                TotNbrDl=self.get_last_value_from_measurement(f'ue_{ue_id}_tb.totnbrdl.1.ueid'),
                PDCP_PDU_Volume=self.get_last_value_from_measurement(
                    f'ue_{ue_id}_qosflow_pdcppduvolumedl_filter_ueid(txpdcppdubytesnrrlc)'),
                PdcpSduDelayDl_ms_x_0_1=self.get_last_value_from_measurement(
                    f'ue_{ue_id}_drb.pdcpsdudelaydl.ueid(pdcp latency)'),
                Qos_PDCP_PDU=self.get_last_value_from_measurement(
                    f'ue_{ue_id}_drb_pdcppdunbrdl_qos_ueid(txpdcppdunrrlc)'),
                PDCP_PDU=self.get_last_value_from_measurement(f'ue_{ue_id}_tot_pdcpsdunbrdl_ueid(txdlpackets)'),
                PDCP_Throughput_kbps=self.get_last_value_from_measurement(
                    f'ue_{ue_id}_drb.pdcpsdubitratedl.ueid(pdcpthroughput)_v2'),
                Tx_Bytes=self.get_last_value_from_measurement(f'ue_{ue_id}_drb.pdcpsduvolumedl_filter.ueid(txbytes)'),
                L3servingSINR_dB=self.get_last_value_from_measurement(f'ue_{ue_id}_l3 serving sinr'),
                L3servingSINR_CellID=self.get_last_value_from_measurement(f'ue_position_cell_{ue_id}'),
                L3neighSINR_dB=neighbor_sinr,
                L3neighSINR_CellId=neighbor_cell,
                DRB_Estab_Succ_5QI=self.get_last_value_from_measurement(f'ue_{ue_id}_drb.estabsucc.5qi.ueid')
            )
            config = configured_topology()
            # Moving UE coordinates come only from simulator-generated observations.
            ue.topology_origin = 'simulator_mobility_model' if ue.x_position is not None and ue.y_position is not None else 'unavailable'
            if ue.MMWave_Cell is not None:
                key = f'ue_position_cell_{ue_id}'
                status = self.freshness.get(key, {}).get('status', 'unknown')
                ue.association_status = 'observed_' + status if ue.MMWave_Cell > 0 else 'unverified'
                ue.association_origin = 'simulator_rrc'
                if ue.MMWave_Cell <= 0:
                    ue.MMWave_Cell = None
            else:
                evidence = read_sidecar(config).get('associations', {}).get(str(ue_id), {})
                if config and str(evidence.get('cell_id')) in config['cells']:
                    ue.MMWave_Cell = evidence['cell_id']
                    ue.L3servingSINR_CellID = evidence['cell_id']
                    ue.association_status = 'last_observed'
                    ue.association_origin = 'runtime_log'
            ue.kpi_freshness = {key: value for key, value in self.freshness.items()
                                if key.startswith(f'ue_{ue_id}_') or
                                (key.startswith('ue_position_') and key.endswith(f'_{ue_id}'))}
            ues.append(ue)
        cell_ids = self.discover_cell_ids()
        self.number_of_cells = len(cell_ids)
        sim_id = self.get_last_value_from_measurement('ue_position_simid_1') or 'configured'
        for cell_id in cell_ids:
            cell_x, cell_y, cell_type = self.get_cell_position_and_type(cell_id)
            es_state, es_power, maxec,  totalcurrec= self.get_cell_es_state_and_power(cell_id)
            cell = Cell(
                cell_id=cell_id,
                x_position=cell_x,
                y_position=cell_y,
                type=cell_type,
                es_state=es_state,
                es_power=es_power,
                maxec = maxec,
                totalcurrec = totalcurrec,
                serving_sinr=self.get_last_value_from_measurement(f'cu-cp-cell-{cell_id}_l3 serving sinr'),
                ErrTotalNbrDl=self.get_last_value_from_measurement(f'du-cell-{cell_id}_tb.errtotalnbrdl.1.ueid'),
                MeanActiveUEsDownlink=self.get_last_value_from_measurement(f'du-cell-{cell_id}_drb.meanactiveuedl'),
                DRB_BufferSize_Qos=self.get_last_value_from_measurement(f'du-cell-{cell_id}_drb.buffersize.qos.ueid'),
                RRU_PrbUsedDl=self.get_last_value_from_measurement(f'du-cell-{cell_id}_rru.prbuseddl'),
                QosFlow_PdcpPduVolumeDl=self.get_last_value_from_measurement(
                    f'du-cell-{cell_id}_qosflow.pdcppduvolumedl_filter'),
                TotNbrDlInitial=self.get_last_value_from_measurement(f'du-cell-{cell_id}_tb.totnbrdlinitial'),
                TotNbrDlInitial_16Qam=self.get_last_value_from_measurement(
                    f'du-cell-{cell_id}_tb.totnbrdlinitial.16qam'),
                TotNbrDlInitial_64Qam=self.get_last_value_from_measurement(
                    f'du-cell-{cell_id}_tb.totnbrdlinitial.64qam'),
                TotNbrDlInitial_Qpsk=self.get_last_value_from_measurement(
                    f'du-cell-{cell_id}_tb.totnbrdlinitial.qpsk.ueid'),
                TotNbrDl=self.get_last_value_from_measurement(f'du-cell-{cell_id}_tb.totnbrdl.1.ueid'),
                dlPrbUsage_percentage=self.get_last_value_from_measurement(f'du-cell-{cell_id}_dlprbusage'),
                Cell_Average_Latency_ms_x_0_1=self.get_last_value_from_measurement(
                    f'cu-up-cell-{cell_id}_drb.pdcpsdudelaydl (cellaveragelatency)'),
                LTE_Cell_PDCP_Volume=self.get_last_value_from_measurement(
                    f'cu-up-cell-{cell_id}_m_pdcpbytesdl (celldltxvolume)'),
            )
            cell.Cell_PDCP_Tx_Bytes = self.get_last_value_from_measurement(f'cell-kpi-cell-{cell_id}_pdcp_tx_bytes')
            cell.Cell_PDCP_Tx_Kbps = self.get_last_value_from_measurement(f'cell-kpi-cell-{cell_id}_pdcp_tx_kbps')
            cell.Cell_PDCP_Tx_Packets = self.get_last_value_from_measurement(f'cell-kpi-cell-{cell_id}_pdcp_tx_packets')
            cell.Cell_PDCP_Rx_Packets = self.get_last_value_from_measurement(f'cell-kpi-cell-{cell_id}_pdcp_rx_packets')
            cell.Cell_PDCP_Delay_01ms = self.get_last_value_from_measurement(f'cell-kpi-cell-{cell_id}_pdcp_delay_01ms')
            cell.Cell_PDCP_Delay_Sum_ns = self.get_last_value_from_measurement(f'cell-kpi-cell-{cell_id}_pdcp_delay_sum_ns')
            cell.Cell_PDCP_Window_Start_ns = self.get_last_value_from_measurement(f'cell-kpi-cell-{cell_id}_window_start_ns')
            cell.Cell_PDCP_Window_End_ns = self.get_last_value_from_measurement(f'cell-kpi-cell-{cell_id}_window_end_ns')
            cell.Cell_PDCP_Tx_Trace_Seen = self.get_last_value_from_measurement(f'cell-kpi-cell-{cell_id}_pdcp_tx_trace_seen')
            cell.Cell_PDCP_Rx_Trace_Seen = self.get_last_value_from_measurement(f'cell-kpi-cell-{cell_id}_pdcp_rx_trace_seen')
            cell.Cell_PDCP_Observed_Bearers = self.get_last_value_from_measurement(f'cell-kpi-cell-{cell_id}_observed_data_bearers')
            cell.Serving_UE_SINR_Median_dB = self.get_last_value_from_measurement(f'cell-radio-cell-{cell_id}_serving_ue_sinr_median_db')
            cell.Serving_UE_SINR_Population = self.get_last_value_from_measurement(f'cell-radio-cell-{cell_id}_serving_ue_sinr_population')
            cell.Serving_UE_SINR_Window_Start_ns = self.get_last_value_from_measurement(f'cell-radio-cell-{cell_id}_window_start_ns')
            cell.Serving_UE_SINR_Window_End_ns = self.get_last_value_from_measurement(f'cell-radio-cell-{cell_id}_window_end_ns')
            cell.RRC_Context_Count = self.get_last_value_from_measurement(f'cell-radio-cell-{cell_id}_rrc_context_count')
            cell.energy_j = self.get_last_value_from_measurement(f'gnbs_energy_j_{cell_id}')
            cell.power_w = self.get_last_value_from_measurement(f'gnbs_power_w_{cell_id}')
            cell.kpi_freshness = {key: value for key, value in self.freshness.items()
                                  if key.startswith((f'du-cell-{cell_id}_', f'cu-up-cell-{cell_id}_',
                                                     f'cu-cp-cell-{cell_id}_', f'cell-kpi-cell-{cell_id}_', f'cell-radio-cell-{cell_id}_')) or
                                  (key.startswith('gnbs_') and key.endswith(f'_{cell_id}'))}
            cells.append(cell)
        return ues, cells, sim_id
    
    @staticmethod
    def timestamp_ms(value):
        if isinstance(value, (int, float)):
            return int(value)
        # Python 3.8 accepts microseconds, while InfluxDB may return nanoseconds.
        iso = re.sub(r'(\.\d{6})\d+(?=Z|[+-]|$)', r'\1', value)
        parsed = datetime.fromisoformat(iso.replace('Z', '+00:00'))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        elapsed = parsed - datetime(1970, 1, 1, tzinfo=timezone.utc)
        return elapsed.days * 86400000 + elapsed.seconds * 1000 + elapsed.microseconds // 1000

    def _ensure_snapshot(self):
        if time.monotonic() < self._cache_deadline:
            return
        # One bounded-history query per refresh, independent of metric/UE count.
        try:
            result = self.db_client.query(
                'SELECT LAST("value") FROM /^' + PREFIX + '/ WHERE time >= now() - 24h')
            self.telemetry_error = None
        except Exception:
            # Database availability must not erase configured geometry.
            self._snapshot, self.freshness, self._ingestion_progress = {}, {}, {}
            self.telemetry_error = 'database_unavailable'
            self._cache_deadline = time.monotonic() + 2.0
            return
        snapshot = {}
        for (measurement, _tags), rows in result.items():
            for point in rows:
                snapshot[measurement[len(PREFIX):]] = point
        self._snapshot = snapshot
        self._ingestion_progress = read_progress(self._progress_path)
        floors = [float(point['last']) for key, point in snapshot.items()
                  if '_source_run_start_ms_' in key and point.get('last') is not None]
        self._run_floor_ms = max(floors, default=0)
        config = configured_topology()
        if config:
            # GUI Start atomically rewrites configuration before setup. Do not
            # borrow observed telemetry from the preceding configuration/run.
            self._run_floor_ms = max(self._run_floor_ms, config['config_mtime_ms'])
        self.freshness = {}
        self._cache_deadline = time.monotonic() + 1.0

    def _value(self, name, retain_stale=False):
        self._ensure_snapshot()
        point = self._snapshot.get(name)
        if not point or point.get('last') is None:
            status = ('unavailable' if self.telemetry_error else
                      'unsupported' if unsupported_measurement(name) else 'missing')
            self.freshness[name] = {'status': status, 'source_timestamp_ms': None,
                                    'ingested_at_ms': None, 'age_seconds': None,
                                    'age_basis': 'ingestion_progress'}
            return None
        timestamp = self.timestamp_ms(point['time'])
        now = time.time()
        ingested_at = self._ingestion_progress.get((PREFIX + name, timestamp))
        age = None if ingested_at is None else now - ingested_at / 1000
        status = ('previous_run' if timestamp < self._run_floor_ms else
                  'unknown' if age is None else
                  'clock_skew' if age < -5 else
                  'stale' if age > self.stale_seconds else 'fresh')
        self.freshness[name] = {'status': status, 'source_timestamp_ms': timestamp,
                                'ingested_at_ms': ingested_at,
                                'age_seconds': None if age is None else round(age, 3),
                                'age_basis': 'ingestion_progress',
                                'source_age_seconds': round(now - timestamp / 1000, 3)}
        if ingested_at is None:
            self.freshness[name]['reason'] = 'ingestion_progress_unavailable'
        if status != 'fresh' and not (retain_stale and status in ('stale', 'unknown')):
            return None
        value = point['last']
        return int(value) if isinstance(value, float) and value.is_integer() else value

    def get_last_value_from_measurement(self, measurement_name):
        # Positions and cumulative energy may be displayed with explicit stale
        # metadata. Rates, PRBs, delays and bytes never masquerade as fresh.
        topology = measurement_name.startswith(('gnbs_', 'enbs_', 'ue_position_'))
        retain = topology and '_power_w_' not in measurement_name
        return self._value(measurement_name, retain_stale=retain)

    def get_last_count_from_measurement(self, measurement_name):
        value = self._value(measurement_name, retain_stale=True)
        point = self._snapshot.get(measurement_name, {})
        return value, point.get('time')

    def get_first_value_from_measurement(self, measurement_name):
        # The portable bridge has no matched baseline; do not manufacture one.
        return None

    def discover_cell_ids(self):
        config = configured_topology()
        if config:
            ids = {int(key) for key in config['cells']}
            self._ensure_snapshot()
            for name in self._snapshot:
                match = re.fullmatch(r'cell-kpi-cell-([0-9]+)_pdcp_tx_trace_seen', name)
                if match and self._value(name, retain_stale=True) == 1:
                    ids.add(int(match[1]))
            return sorted(ids)
        self._ensure_snapshot()
        ids = set()
        for name in self._snapshot:
            match = re.fullmatch(r'(?:gnbs|enbs)_x_(\d+)', name)
            if match and int(match[1]) > 0 and self._value(name, retain_stale=True) is not None:
                ids.add(int(match[1]))
        return sorted(ids)

    def set_ue_cell_number(self):
        self._ensure_snapshot()
        self.number_of_cells = len(self.discover_cell_ids())
        self.number_of_ues = len(self.discover_ue_ids())
        if self.number_of_cells and self.number_of_ues:
            self.max_x, self.max_y = self.get_charts_max_axis_value()
            self.ues, self.cells, self.sim_id = self.get_simulation_data(
                self.number_of_ues, self.number_of_cells)

    def discover_ue_ids(self):
        config = configured_topology()
        if config:
            return sorted(int(key) for key in config['ues'])
        self._ensure_snapshot()
        ids = []
        for name in self._snapshot:
            match = re.fullmatch(r'ue_position_x_([1-9]\d*)', name)
            if match and self._value(name, retain_stale=True) is not None:
                ids.append(int(match[1]))
        return sorted(ids)

    def get_max_value_from_multiple_measurements(self, measurement_name, ids, suffix=''):
        values = []
        for i in range(1, ids + 1):
            name = f'{measurement_name}{i}' + (f' {suffix}' if suffix else '')
            value = self.get_last_value_from_measurement(name)
            if isinstance(value, (int, float)) and math.isfinite(value):
                values.append(value)
        return max(values) if values else None

    def get_best_neighbor(self, ue_id):
        pairs = []
        for index in range(1, 9):
            sinr = self.get_last_value_from_measurement(f'ue_{ue_id}_l3 neigh sinr {index}')
            cell = self.get_last_value_from_measurement(f'ue_{ue_id}_l3 neigh id {index} (cellid)')
            if isinstance(sinr, (int, float)) and isinstance(cell, (int, float)) and cell > 0:
                pairs.append((sinr, cell))
        return max(pairs, key=lambda pair: pair[0]) if pairs else (None, None)

    def get_cell_position_and_type(self, cell_id):
        config = configured_topology()
        if config and str(cell_id) in config['cells']:
            geometry = config['cells'][str(cell_id)]
            return geometry['x'], geometry['y'], 'mmwave'
        x = self.get_last_value_from_measurement(f'enbs_x_{cell_id}')
        if x is not None:
            return x, self.get_last_value_from_measurement(f'enbs_y_{cell_id}'), 'lte'
        if config and str(cell_id) not in config['cells']:
            return None, None, 'pdcp-trace-cell (anchor/context ownership)'
        return (self.get_last_value_from_measurement(f'gnbs_x_{cell_id}'),
                self.get_last_value_from_measurement(f'gnbs_y_{cell_id}'), 'mmwave')

    def get_cell_es_state_and_power(self, cell_id):
        # OFF state and a matched baseline cannot be inferred from trace age.
        return None, self.get_last_value_from_measurement(f'gnbs_power_w_{cell_id}'), None, None
