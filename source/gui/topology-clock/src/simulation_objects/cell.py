from dataclasses import dataclass, field
from typing import Optional


@dataclass
class Cell:
    cell_id: int
    x_position: float
    y_position: float
    type: str
    es_state: int
    es_power: int
    maxec: int
    totalcurrec: int
    serving_sinr: float
    ErrTotalNbrDl: Optional[int] = None
    MeanActiveUEsDownlink: Optional[int] = None
    DRB_BufferSize_Qos: Optional[float] = None
    RRU_PrbUsedDl: Optional[float] = None
    QosFlow_PdcpPduVolumeDl: Optional[float] = None
    TotNbrDlInitial: Optional[int] = None
    TotNbrDlInitial_16Qam: Optional[int] = None
    TotNbrDlInitial_64Qam: Optional[int] = None
    TotNbrDlInitial_Qpsk: Optional[int] = None
    TotNbrDl: Optional[int] = None
    dlPrbUsage_percentage: Optional[float] = None
    Cell_Average_Latency_ms_x_0_1: Optional[float] = None
    LTE_Cell_PDCP_Volume: Optional[float] = None

    kpi_freshness: dict = field(default_factory=dict)
    energy_j: Optional[float] = None
    power_w: Optional[float] = None
    topology_origin: str = "configured"

    Cell_PDCP_Tx_Bytes: Optional[float] = None
    Cell_PDCP_Tx_Kbps: Optional[float] = None
    Cell_PDCP_Tx_Packets: Optional[float] = None
    Cell_PDCP_Rx_Packets: Optional[float] = None
    Cell_PDCP_Delay_01ms: Optional[float] = None
    Cell_PDCP_Delay_Sum_ns: Optional[float] = None
    Cell_PDCP_Window_Start_ns: Optional[float] = None
    Cell_PDCP_Window_End_ns: Optional[float] = None
    Cell_PDCP_Tx_Trace_Seen: Optional[float] = None
    Cell_PDCP_Rx_Trace_Seen: Optional[float] = None
    Cell_PDCP_Observed_Bearers: Optional[float] = None
    Serving_UE_SINR_Median_dB: Optional[float] = None
    Serving_UE_SINR_Population: Optional[float] = None
    Serving_UE_SINR_Window_Start_ns: Optional[float] = None
    Serving_UE_SINR_Window_End_ns: Optional[float] = None
    RRC_Context_Count: Optional[float] = None
