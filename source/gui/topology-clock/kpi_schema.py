"""Standard KPI wire contract. Historical measurements are never rewritten."""
import math
import re
from decimal import Decimal, InvalidOperation

PREFIX = 'kpi_v3_'


def normalize(header):
    header = re.sub(r'\s+', ' ', header.strip().lower())
    header = re.sub(r'\s*\(\s*', '(', header)
    return re.sub(r'\s*\)', ')', header)


def epoch_ms(value):
    try:
        number = Decimal(str(value))
        if not number.is_finite() or number != number.to_integral_value():
            raise ValueError('invalid timestamp')
        result = int(number)
    except (InvalidOperation, OverflowError):
        raise ValueError('invalid timestamp') from None
    # Never reinterpret simulation-relative time as wall time.
    if not 946684800000 <= result <= 7258118400000:
        raise ValueError('expected epoch milliseconds')
    return result


def numeric(value):
    result = float(value)
    if not math.isfinite(result):
        raise ValueError('non-finite numeric value')
    return result


# Actual CSV column -> stable GUI suffix. UE metrics never use cell aggregates.
UE_FIELDS = {
    'rru.prbuseddl.ueid': 'rru.prbuseddl',
    'tb.totnbrdlinitial.ueid': 'tb.totnbrdlinitial',
    'tb.totnbrdlinitial.16qam.ueid': 'tb.totnbrdlinitial.16qam',
    'tb.totnbrdlinitial.64qam.ueid': 'tb.totnbrdlinitial.64qam',
    'tb.totnbrdlinitial.qpsk.ueid': 'tb.totnbrdlinitial.qpsk.ueid',
    'qosflow.pdcppduvolumedl_filter.ueid': 'qosflow.pdcppduvolumedl_filter',
    'drb.estabsucc.5qi.ueid(numdrb)': 'drb.estabsucc.5qi.ueid',
    'drb.pdcpsdubitratedl.ueid(pdcpthroughput)': 'drb.pdcpsdubitratedl.ueid(pdcpthroughput)_v2',
    'drb.pdcpsdudelaydl.ueid(pdcplatency)': 'drb.pdcpsdudelaydl.ueid(pdcp latency)',
    'qosflow.pdcppduvolumedl_filter.ueid(txpdcppdubytesnrrlc)': 'qosflow_pdcppduvolumedl_filter_ueid(txpdcppdubytesnrrlc)',
    'drb.pdcppdunbrdl.qos.ueid(txpdcppdunrrlc)': 'drb_pdcppdunbrdl_qos_ueid(txpdcppdunrrlc)',
    'tot.pdcpsdunbrdl.ueid(txdlpackets)': 'tot_pdcpsdunbrdl_ueid(txdlpackets)',
}
for name in ('tb.errtotalnbrdl.1.ueid', 'drb.buffersize.qos.ueid',
             'drb.uethpdl.ueid', 'drb.uethpdlpdcpbased.ueid',
             'tb.totnbrdl.1.ueid', 'drb.pdcpsduvolumedl_filter.ueid(txbytes)',
             'l3 serving sinr'):
    UE_FIELDS[name] = name
for i in range(1, 9):
    UE_FIELDS[f'l3 neigh sinr {i}'] = f'l3 neigh sinr {i}'
    UE_FIELDS[f'l3 neigh id {i}(cellid)'] = f'l3 neigh id {i} (cellid)'

CELL_FIELDS = {
    'tb.errtotalnbrdl.1': 'tb.errtotalnbrdl.1.ueid',
    'drb.buffersize.qos': 'drb.buffersize.qos.ueid',
    'tb.totnbrdl.1': 'tb.totnbrdl.1.ueid',
    'tb.totnbrdlinitial.qpsk': 'tb.totnbrdlinitial.qpsk.ueid',
    'drb.pdcpsdudelaydl(cellaveragelatency)': 'drb.pdcpsdudelaydl (cellaveragelatency)',
    'm_pdcpbytesdl(celldltxvolume)': 'm_pdcpbytesdl (celldltxvolume)',
}
for name in ('rru.prbuseddl', 'drb.meanactiveuedl', 'dlprbusage',
             'qosflow.pdcppduvolumedl_filter', 'tb.totnbrdlinitial',
             'tb.totnbrdlinitial.16qam', 'tb.totnbrdlinitial.64qam'):
    CELL_FIELDS[name] = name


# Explicit one-row cell reports; never sum copies from legacy UE rows.
CELL_REPORT_FIELDS = {
 'cell-kpi': ('window_start_ns','window_end_ns','pdcp_tx_bytes','pdcp_tx_packets',
              'pdcp_rx_packets','pdcp_delay_sum_ns','pdcp_delay_01ms','pdcp_tx_kbps',
              'pdcp_tx_trace_seen','pdcp_rx_trace_seen','observed_data_bearers'),
 'cell-radio': ('window_start_ns','window_end_ns','serving_ue_sinr_median_db',
                'serving_ue_sinr_population','rrc_context_count'),
}
CELL_REPORT_STEM = r'(cell-kpi|cell-radio)-cell-([0-9]+)(?:-run-([0-9]{13}))?'

def make_point(name, value, timestamp):
    return {'measurement': PREFIX + name, 'time': timestamp,
            'fields': {'value': value}}


def row_points(stem, headers, fields):
    if len(headers) != len(fields):
        raise ValueError('CSV column count mismatch')
    row = dict(zip(headers, (value.strip() for value in fields)))
    timestamp = epoch_ms(row['timestamp'])
    points = []
    if stem in ('gnbs', 'enbs', 'ue_position'):
        entity = int(row['id'])
        if entity < 0:
            raise ValueError('negative entity id')
        for key, raw in row.items():
            if key in ('timestamp', 'id') or not raw:
                continue
            value = raw if key in ('type', 'simid') else numeric(raw)
            point_time = timestamp
            if key in ('energy_j', 'power_w', 'totalcurrec'):
                if not row.get('energy_source_timestamp_ms'):
                    continue
                point_time = epoch_ms(row['energy_source_timestamp_ms'])
            points.append(make_point(f'{stem}_{key}_{entity}', value, point_time))
        return points
    report = re.fullmatch(CELL_REPORT_STEM, stem)
    if report:
        kind, cell, run = report.groups()
        if int(row['cell_id']) != int(cell):
            raise ValueError('cell report identity mismatch')
        start, end = numeric(row['window_start_ns']), numeric(row['window_end_ns'])
        if not 0 <= start < end or start != int(start) or end != int(end):
            raise ValueError('invalid cell measurement window')
        if run and timestamp != int(run) + int(end) // 1000000:
            raise ValueError('cell report timestamp mismatch')
        for key in CELL_REPORT_FIELDS[kind]:
            if row.get(key) and key != 'serving_ue_sinr_median_db' and numeric(row[key]) < 0:
                raise ValueError('negative cell counter')
        if kind == 'cell-kpi':
            for key in ('pdcp_tx_bytes','pdcp_tx_packets','pdcp_tx_kbps'):
                if row.get(key) and row.get('pdcp_tx_trace_seen') != '1':
                    raise ValueError('unverified PDCP TX measurement')
            if row.get('pdcp_tx_kbps') and row.get('pdcp_tx_bytes') and not math.isclose(numeric(row['pdcp_tx_kbps']), numeric(row['pdcp_tx_bytes']) * 8000000 / (end-start), rel_tol=1e-9, abs_tol=1e-9):
                raise ValueError('inconsistent measured throughput')
            if row.get('pdcp_delay_01ms') and numeric(row.get('pdcp_rx_packets') or '0') <= 0:
                raise ValueError('delay without received packets')
            if row.get('pdcp_delay_01ms') and row.get('pdcp_delay_sum_ns') and not math.isclose(numeric(row['pdcp_delay_01ms']), numeric(row['pdcp_delay_sum_ns']) / numeric(row['pdcp_rx_packets']) / 100000, rel_tol=1e-9, abs_tol=1e-9):
                raise ValueError('inconsistent weighted delay')
        return [make_point(f'{kind}-cell-{cell}_{key}', numeric(row[key]), timestamp)
                for key in CELL_REPORT_FIELDS[kind] if row.get(key, '') != '']
    entity = int(row['ueimsicomplete'])
    if entity <= 0:
        raise ValueError('invalid UE id')
    for key, raw in row.items():
        if not raw:
            continue
        if key in UE_FIELDS:
            points.append(make_point(f'ue_{entity}_{UE_FIELDS[key]}', numeric(raw), timestamp))
        if key in CELL_FIELDS:
            points.append(make_point(f'{stem}_{CELL_FIELDS[key]}', numeric(raw), timestamp))
    return points
