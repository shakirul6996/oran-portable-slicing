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
