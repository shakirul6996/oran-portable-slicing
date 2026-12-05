/* -*-  Mode: C++; c-file-style: "gnu"; indent-tabs-mode:nil; -*- */
/*
 *   Copyright (c) 2011 Centre Tecnologic de Telecomunicacions de Catalunya (CTTC)
 *   Copyright (c) 2015, NYU WIRELESS, Tandon School of Engineering, New York University
 *
 *   This program is free software; you can redistribute it and/or modify
 *   it under the terms of the GNU General Public License version 2 as
 *   published by the Free Software Foundation;
 *
 *   This program is distributed in the hope that it will be useful,
 *   but WITHOUT ANY WARRANTY; without even the implied warranty of
 *   MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 *   GNU General Public License for more details.
 *
 *   You should have received a copy of the GNU General Public License
 *   along with this program; if not, write to the Free Software
 *   Foundation, Inc., 59 Temple Place, Suite 330, Boston, MA  02111-1307  USA
 *
 *   Author: Marco Miozzo <marco.miozzo@cttc.es>
 *           Nicola Baldo  <nbaldo@cttc.es>
 *
 *   Modified by: Marco Mezzavilla < mezzavilla@nyu.edu>
 *                         Sourjya Dutta <sdutta@nyu.edu>
 *                         Russell Ford <russell.ford@nyu.edu>
 *                         Menglei Zhang <menglei@nyu.edu>
 */

#ifndef SRC_MMWAVE_MODEL_MMWAVE_RR_MAC_SCHEDULER_H_
#define SRC_MMWAVE_MODEL_MMWAVE_RR_MAC_SCHEDULER_H_

#include "mmwave-amc.h"
#include "mmwave-mac-csched-sap.h"
#include "mmwave-mac-sched-sap.h"
#include "mmwave-mac-scheduler.h"
#include "string"

#include <set>
#include <vector>

#include "mmwave-slice-manager.h"

namespace ns3
{

namespace mmwave
{

class MmWaveFlexTtiMacScheduler : public MmWaveMacScheduler
{
  public:
    void RecordResourceWindow(const MmWaveMacSchedSapUser::SchedConfigIndParameters& ret);
    void SetTelemetryCellId(uint16_t cell) { m_telemetryCellId = cell; }
    uint16_t m_telemetryCellId = 0;
    uint64_t m_telemetryRunId = 0;
    void SetTelemetryRunId(uint64_t run) { m_telemetryRunId = run; }
    typedef std::vector<uint8_t> DlHarqProcessesStatus_t;
    typedef std::vector<uint8_t> DlHarqProcessesTimer_t;
    typedef std::vector<DciInfoElementTdma> DlHarqProcessesDciInfoList_t;
    typedef std::vector<std::vector<struct RlcPduInfo>>
        DlHarqRlcPduList_t; // vector of the LCs per per UE HARQ process
    //  typedef std::vector < RlcPduElement > DlHarqRlcPduList_t; // vector of the 8 HARQ processes
    //per UE

    typedef std::vector<uint8_t> UlHarqProcessesTimer_t;
    typedef std::vector<DciInfoElementTdma> UlHarqProcessesDciInfoList_t;
    typedef std::vector<uint8_t> UlHarqProcessesStatus_t;

    MmWaveFlexTtiMacScheduler();

    virtual ~MmWaveFlexTtiMacScheduler();
    virtual void DoDispose(void) override;
    static TypeId GetTypeId(void);

    virtual void SetMacSchedSapUser(MmWaveMacSchedSapUser* sap) override;
    virtual void SetMacCschedSapUser(MmWaveMacCschedSapUser* s) override;

    virtual MmWaveMacSchedSapProvider* GetMacSchedSapProvider() override;
    virtual MmWaveMacCschedSapProvider* GetMacCschedSapProvider() override;

    virtual void ConfigureCommonParameters(Ptr<MmWavePhyMacCommon> config) override;

    static bool SortRlcBufferReq(MmWaveMacSchedSapProvider::SchedDlRlcBufferReqParameters i,
                                 MmWaveMacSchedSapProvider::SchedDlRlcBufferReqParameters j);

    void RefreshDlCqiMaps(void);
    void RefreshUlCqiMaps(void);

    void UpdateDlRlcBufferInfo(uint16_t rnti, uint8_t lcid, uint16_t size);
    void UpdateUlRlcBufferInfo(uint16_t rnti, uint16_t size);

    // Slice-policy API. Independent of RC/CCC transport.
    bool SetSlicePolicy(const MmWaveSlicePolicy& policy)
    {
        return m_sliceManager.AddOrUpdatePolicy(policy);
    }

    bool SetSliceTargetRatio(uint32_t sliceId, uint8_t ratio)
    {
        return m_sliceManager.SetTargetRatio(sliceId, ratio);
    }

    uint8_t GetSliceTargetRatio(uint32_t sliceId) const
    {
        return m_sliceManager.GetTargetRatio(sliceId);
    }

    bool AssociateUeToSlice(uint16_t rnti, uint32_t sliceId)
    {
        return m_sliceManager.AssociateUe(rnti, sliceId);
    }

    bool AssociateFlowToSlice(
        uint16_t rnti,
        uint8_t lcid,
        uint32_t sliceId)
    {
        return m_sliceManager.AssociateFlow(rnti, lcid, sliceId);
    }

    const MmWaveSlicePolicy* GetSlicePolicyForUe(uint16_t rnti) const
    {
        return m_sliceManager.GetPolicyForUe(rnti);
    }

    uint32_t GetSliceIdForUe(uint16_t rnti) const
    {
        return m_sliceManager.GetSliceIdForUe(rnti);
    }

    uint32_t GetSliceIdForFlow(
        uint16_t rnti,
        uint8_t lcid) const
    {
        return m_sliceManager.GetSliceIdForFlow(rnti, lcid);
    }

    const MmWaveSlicePolicy* GetSlicePolicyForFlow(
        uint16_t rnti,
        uint8_t lcid) const
    {
        return m_sliceManager.GetPolicyForFlow(rnti, lcid);
    }

    uint32_t ResolveSliceIdBySnssai(uint8_t sst, uint32_t sd) const
    {
        return m_sliceManager.ResolveSliceIdBySnssai(sst, sd);
    }

    friend class MmWaveFlexTtiMacSchedSapProvider;
    friend class MmWaveFlexTtiMacCschedSapProvider;

  private:
    struct UeSchedInfo
    {
        UeSchedInfo()
            : m_dlMcs(0),
              m_ulMcs(0),
              m_maxDlBufSize(0),
              m_maxUlBufSize(0),
              m_maxDlSymbols(0),
              m_maxUlSymbols(0),
              m_dlSymbols(0),
              m_ulSymbols(0),
              m_dlSymbolsRetx(0),
              m_ulSymbolsRetx(0),
              m_dlTbSize(0),
              m_ulTbSize(0),
              m_dlAllocDone(false),
              m_ulAllocDone(false)
        {
        }

        uint8_t m_dlMcs;         // DL MCS
        uint8_t m_ulMcs;         // UL MCS
        uint32_t m_maxDlBufSize; // DL TB size needed to encode the DL buffer (this parameter is
                                 // also used to temporarily store the DL buffer size)
        uint32_t m_maxUlBufSize; // UL TB size needed to encode the UL buffer (this parameter is
                                 // also used to temporarily store the UL buffer size)
        uint8_t m_maxDlSymbols; // Number of symbols needed to encode the DL buffer given the DL MCS
        uint8_t m_maxUlSymbols; // Number of symbols needed to encode the UL buffer given the UL MCS
        uint8_t m_dlSymbols;
        uint8_t m_ulSymbols;
        uint8_t m_dlSymbolsRetx;
        uint8_t m_ulSymbolsRetx;
        uint32_t m_dlTbSize;
        uint32_t m_ulTbSize;
        std::vector<struct RlcPduInfo> m_rlcPduInfo;
        bool m_dlAllocDone;
        bool m_ulAllocDone;
    };

    unsigned CalcMinTbSizeNumSym(unsigned mcs, unsigned bufSize, unsigned& tbSize);

    uint32_t BsrId2BufferSize(uint8_t val)
    {
        NS_ABORT_MSG_UNLESS(val < 64, "val = " << val << " is out of range");
        return BufferSizeLevelBsrTable[val];
    }

    uint8_t BufferSize2BsrId(uint32_t val)
    {
        int index = 0;
        if (BufferSizeLevelBsrTable[63] < val)
        {
            index = 63;
        }
        else
        {
            while (BufferSizeLevelBsrTable[index] < val)
            {
                NS_ASSERT(index < 64);
                index++;
            }
        }

        return (index);
    }

    uint8_t UpdateDlHarqProcessId(uint16_t rnti);
    uint8_t UpdateUlHarqProcessId(uint16_t rnti);

    //
    // Implementation of the CSCHED API primitives
    // (See 4.1 for description of the primitives)
    //

    void DoCschedCellConfigReq(
        const struct MmWaveMacCschedSapProvider::CschedCellConfigReqParameters& params);

    void DoCschedUeConfigReq(
        const struct MmWaveMacCschedSapProvider::CschedUeConfigReqParameters& params);

    void DoCschedLcConfigReq(
        const struct MmWaveMacCschedSapProvider::CschedLcConfigReqParameters& params);

    void DoCschedLcReleaseReq(
        const struct MmWaveMacCschedSapProvider::CschedLcReleaseReqParameters& params);

    void DoCschedUeReleaseReq(
        const struct MmWaveMacCschedSapProvider::CschedUeReleaseReqParameters& params);

    //
    // Implementation of the SCHED API primitives
    // (See 4.2 for description of the primitives)
    //

    void DoSchedDlRlcBufferReq(
        const struct MmWaveMacSchedSapProvider::SchedDlRlcBufferReqParameters& params);

    void DoSchedDlCqiInfoReq(
        const MmWaveMacSchedSapProvider::SchedDlCqiInfoReqParameters& params); // Put in UML

    void DoSchedUlCqiInfoReq(
        const struct MmWaveMacSchedSapProvider::SchedUlCqiInfoReqParameters& params);

    void DoSchedUlMacCtrlInfoReq(
        const struct MmWaveMacSchedSapProvider::SchedUlMacCtrlInfoReqParameters& params);

    void DoSchedTriggerReq(
        const struct MmWaveMacSchedSapProvider::SchedTriggerReqParameters& params);

    bool DoSchedDlTriggerReq(
        const struct MmWaveMacSchedSapProvider::SchedTriggerReqParameters& params,
        MmWaveMacSchedSapUser::SchedConfigIndParameters& ret,
        uint32_t frameNum,
        unsigned int sfNum,
        unsigned int islot);

    bool DoSchedUlTriggerReq(
        const struct MmWaveMacSchedSapProvider::SchedTriggerReqParameters& params,
        MmWaveMacSchedSapUser::SchedConfigIndParameters& ret,
        uint32_t frameNum,
        unsigned int sfNum,
        unsigned int islot);

    void DoSchedSetMcs(int mcs);

    /**
     * \brief Refresh HARQ processes according to the timers
     *
     */
    void RefreshHarqProcesses();

    Ptr<MmWaveAmc> m_amc;

    /*
     * Vectors of UE's RLC info
     */
    std::list<MmWaveMacSchedSapProvider::SchedDlRlcBufferReqParameters> m_rlcBufferReq;

    /*
     * Map of UE's DL CQI WB received
     */
    std::map<uint16_t, uint8_t> m_wbCqiRxed;
    /*
     * Map of UE's timers on DL CQI WB received
     */
    std::map<uint16_t, uint32_t> m_wbCqiTimers;

    uint32_t m_cqiTimersThreshold; // # of TTIs for which a CQI can be considered valid

    /*
     * Map of UEs' UL-CQI per RBG
     */
    struct UlCqiMapElem
    {
        UlCqiMapElem(std::vector<double> ulCqi, uint8_t nSym, uint32_t tbs)
            : m_ueUlCqi(ulCqi),
              m_numSym(nSym),
              m_tbSize(tbs)
        {
        }

        std::vector<double> m_ueUlCqi;
        uint8_t m_numSym;
        uint32_t m_tbSize;
    };

    std::map<uint16_t, struct UlCqiMapElem> m_ueUlCqi;
    /*
     * Map of UEs' timers on UL-CQI per RBG
     */
    std::map<uint16_t, uint32_t> m_ueCqiTimers;

    /*
     * Map of UE's buffer status reports received
     */
    std::map<uint16_t, uint32_t> m_ceBsrRxed;

    uint16_t m_nextRnti;
    uint64_t m_nextRntiDl;
    uint64_t m_nextRntiUl;

    uint8_t m_tbUid;
    uint32_t m_numChunks;
    uint32_t m_numDataSymbols;

    MmWaveMacSchedSapProvider* m_macSchedSapProvider;
    MmWaveMacSchedSapUser* m_macSchedSapUser;
    MmWaveMacCschedSapUser* m_macCschedSapUser;
    MmWaveMacCschedSapProvider* m_macCschedSapProvider;

    MmWaveMacCschedSapProvider::CschedCellConfigReqParameters m_cschedCellConfig;

    struct AllocMapElem
    {
        AllocMapElem(std::vector<uint16_t> rntiMap, uint8_t nSym, uint32_t tbs)
            : m_rntiPerChunk(rntiMap),
              m_numSym(nSym),
              m_tbSize(tbs)
        {
        }

        std::vector<uint16_t> m_rntiPerChunk;
        uint8_t m_numSym;
        uint32_t m_tbSize;
    };
    /*
     * Map of previous allocated UE per RBG
     * (used to retrieve info from UL-CQI)
     */
    std::map<uint32_t, struct AllocMapElem> m_ulAllocationMap;

    // HARQ attributes
    /**
     * m_harqOn when false inhibit te HARQ mechanisms (by default active)
     */
    bool m_harqOn;
    uint8_t m_numHarqProcess;
    uint8_t m_harqTimeout;

    std::map<uint16_t, uint8_t> m_dlHarqCurrentProcessId;
    // HARQ status
    //  0: process Id available
    //  x>0: process Id equal to `x` trasmission count
    std::map<uint16_t, DlHarqProcessesStatus_t> m_dlHarqProcessesStatus;
    std::map<uint16_t, DlHarqProcessesTimer_t> m_dlHarqProcessesTimer;
    std::map<uint16_t, DlHarqProcessesDciInfoList_t> m_dlHarqProcessesDciInfoMap;
    std::map<uint16_t, DlHarqRlcPduList_t> m_dlHarqProcessesRlcPduMap;
    std::vector<DlHarqInfo> m_dlHarqInfoList; // HARQ retx buffered
    std::vector<UlHarqInfo> m_ulHarqInfoList; // HARQ retx buffered

    std::map<uint16_t, uint8_t> m_ulHarqCurrentProcessId;
    // HARQ status
    //  0: process Id available
    //  x>0: process Id equal to `x` trasmission count
    std::map<uint16_t, UlHarqProcessesStatus_t> m_ulHarqProcessesStatus;
    std::map<uint16_t, UlHarqProcessesTimer_t> m_ulHarqProcessesTimer;
    std::map<uint16_t, UlHarqProcessesDciInfoList_t> m_ulHarqProcessesDciInfoMap;

    static const unsigned m_macHdrSize;
    static const unsigned m_subHdrSize;
    static const unsigned m_rlcHdrSize;

    static const double m_berDl;
    bool m_fixedMcsDl;
    bool m_fixedMcsUl;
    uint8_t m_mcsDefaultDl;
    uint8_t m_mcsDefaultUl;

    bool m_dlOnly;
    bool m_ulOnly; // for testing

    // Timestamp used only to throttle slicing dry-run logs.
    uint64_t m_lastSliceDryRunLogNs{0};
    uint64_t m_lastSliceEnforceLogNs{0};

    // Persistent fractional DL-symbol credit used to avoid
    // per-slot rounding bias for ratios such as 50/30/20.
    std::map<uint32_t, double> m_sliceDlCredit;

    // Cumulative accounting of the final fresh-DL OFDM-symbol
    // assignments after slice-aware redistribution.
    std::map<uint32_t, uint64_t> m_sliceDlCumulativeSymbols;
    uint64_t m_sliceDlCumulativeTotal{0};
    uint64_t m_lastSliceCumulativeLogNs{0};

    // Persistent state for intra-slice DL proportional-fair scheduling.
    // The regular UeSchedInfo map is rebuilt on each scheduler invocation,
    // therefore PF history must live at scheduler-object scope.
    std::map<uint16_t, double> m_slicePfAvgTputDl;

    // Same EWMA form used by the native Flex-TTI PF scheduler:
    // avg <- (1 - 1/W) * avg + (1/W) * current.
    double m_slicePfTimeWindow{100.0};

    // Per-scheduler-invocation cache.  Every UE of the same slice must
    // observe exactly the same PF allocation decision.
    uint64_t m_slicePfCacheTimeNs{0};
    std::map<uint32_t,
             std::map<uint16_t, std::vector<int>>> m_slicePfRbCache;
    std::map<uint32_t,
             std::map<uint16_t, double>> m_slicePfMetricCache;

    MmWaveSliceManager m_sliceManager;

    bool m_fixedTti;      // one slot per TTI
    uint8_t m_symPerSlot; // symbols per slot
};

} // namespace mmwave

} // namespace ns3

#endif /* SRC_MMWAVE_MODEL_MMWAVE_RR_MAC_SCHEDULER_H_ */
