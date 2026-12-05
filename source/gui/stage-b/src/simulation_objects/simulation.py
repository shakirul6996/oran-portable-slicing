from __future__ import annotations

import os
import time
import re
import math
from datetime import datetime, timezone
from kpi_schema import PREFIX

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
        self._cache_deadline = 0.0
        self._run_floor_ms = 0
        self.freshness = {}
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
                x_position=self.get_last_value_from_measurement(f'ue_position_x_{ue_id}'),
                y_position=self.get_last_value_from_measurement(f'ue_position_y_{ue_id}'),
                type=self.get_last_value_from_measurement(f'ue_position_type_{ue_id}'),
                MMWave_Cell=int(self.get_last_value_from_measurement(f'ue_position_cell_{ue_id}') or 0),
                LTE_Cell=0,  # No LTE telemetry exists in this portable pipeline.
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
            ue.kpi_freshness = {key: value for key, value in self.freshness.items()
                                if key.startswith(f'ue_{ue_id}_') or
                                (key.startswith('ue_position_') and key.endswith(f'_{ue_id}'))}
            ues.append(ue)
        cell_ids = self.discover_cell_ids()
        self.number_of_cells = len(cell_ids)
        sim_id = self.get_last_value_from_measurement('ue_position_simid_1')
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
            cell.energy_j = self.get_last_value_from_measurement(f'gnbs_energy_j_{cell_id}')
            cell.power_w = self.get_last_value_from_measurement(f'gnbs_power_w_{cell_id}')
            cell.kpi_freshness = {key: value for key, value in self.freshness.items()
                                  if key.startswith((f'du-cell-{cell_id}_', f'cu-up-cell-{cell_id}_',
                                                     f'cu-cp-cell-{cell_id}_')) or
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
        result = self.db_client.query(
            'SELECT LAST("value") FROM /^' + PREFIX + '/ WHERE time >= now() - 24h')
        snapshot = {}
        for (measurement, _tags), rows in result.items():
            for point in rows:
                snapshot[measurement[len(PREFIX):]] = point
        self._snapshot = snapshot
        floors = [float(point['last']) for key, point in snapshot.items()
                  if '_source_run_start_ms_' in key and point.get('last') is not None]
        self._run_floor_ms = max(floors, default=0)
        self.freshness = {}
        self._cache_deadline = time.monotonic() + 1.0

    def _value(self, name, retain_stale=False):
        self._ensure_snapshot()
        point = self._snapshot.get(name)
        if not point or point.get('last') is None:
            self.freshness[name] = {'status': 'missing', 'source_timestamp_ms': None}
            return None
        timestamp = self.timestamp_ms(point['time'])
        age = time.time() - timestamp / 1000
        status = ('previous_run' if timestamp < self._run_floor_ms else
                  'clock_skew' if age < -5 else
                  'stale' if age > self.stale_seconds else 'fresh')
        self.freshness[name] = {'status': status, 'source_timestamp_ms': timestamp,
                                'age_seconds': round(age, 3)}
        if status != 'fresh' and not (retain_stale and status == 'stale'):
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
            if isinstance(sinr, (int, float)) and cell is not None:
                pairs.append((sinr, cell))
        return max(pairs, key=lambda pair: pair[0]) if pairs else (None, None)

    def get_cell_position_and_type(self, cell_id):
        x = self.get_last_value_from_measurement(f'enbs_x_{cell_id}')
        if x is not None:
            return x, self.get_last_value_from_measurement(f'enbs_y_{cell_id}'), 'lte'
        return (self.get_last_value_from_measurement(f'gnbs_x_{cell_id}'),
                self.get_last_value_from_measurement(f'gnbs_y_{cell_id}'), 'mmwave')

    def get_cell_es_state_and_power(self, cell_id):
        # OFF state and a matched baseline cannot be inferred from trace age.
        return None, self.get_last_value_from_measurement(f'gnbs_power_w_{cell_id}'), None, None
