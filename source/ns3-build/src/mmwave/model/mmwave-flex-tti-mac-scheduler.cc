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

#include "mmwave-flex-tti-mac-scheduler.h"
#include <ns3/simulator.h>

#include "mmwave-mac-pdu-header.h"
#include "mmwave-mac-pdu-tag.h"
#include "mmwave-spectrum-value-helper.h"

#include <ns3/abort.h>
#include <ns3/boolean.h>
#include <ns3/log.h>
#include <ns3/lte-common.h>

#include <algorithm>
#include <iterator>
#include <set>
#include <sstream>
#include <string>
#include <cmath>
#include <tuple>
#include <stdlib.h> /* abs */

namespace ns3
{

namespace mmwave
{

NS_LOG_COMPONENT_DEFINE("MmWaveFlexTtiMacScheduler");

NS_OBJECT_ENSURE_REGISTERED(MmWaveFlexTtiMacScheduler);

// DL_RLC_FEASIBILITY_BEGIN
// Preserve the existing equal-share split, but validate a copy before committing
// HARQ, queue debits, or a final grant. All sizes include the MAC subheader.
// A short queued control PDU must fit in full; data needs RLC header + one byte.
enum class DlRlcGrantRejectReason
{
    NONE,
    EMPTY_ENTRIES,
    NO_PAYLOAD_AFTER_MAC_SUBHEADER,
    TB_BELOW_MINIMUM_RLC_PDU,
    RLC_BYTES_EXCEED_TB,
    NO_RB_ALLOCATION
};

static const char*
DlRlcGrantRejectReasonName(DlRlcGrantRejectReason reason)
{
    switch (reason)
    {
    case DlRlcGrantRejectReason::NONE: return "none";
    case DlRlcGrantRejectReason::EMPTY_ENTRIES: return "empty_rlc_entries";
    case DlRlcGrantRejectReason::NO_PAYLOAD_AFTER_MAC_SUBHEADER:
        return "no_payload_after_mac_subheader";
    case DlRlcGrantRejectReason::TB_BELOW_MINIMUM_RLC_PDU:
        return "tb_below_minimum_rlc_pdu";
    case DlRlcGrantRejectReason::RLC_BYTES_EXCEED_TB:
        return "rlc_bytes_exceed_tb";
    case DlRlcGrantRejectReason::NO_RB_ALLOCATION:
        return "no_rb_assigned";
    }
    return "unknown";
}

struct DlRlcFeasibilityTrace
{
    uint16_t sharedSymbols{0};
    uint32_t policyMinRb{0};
    uint32_t policyMaxRb{0};
    uint32_t budgetRb{0};
    uint32_t rangeStartRb{0};
    uint32_t rangeEndRb{0};
    uint32_t minimumFeasibleRb{0};
    uint32_t usefulMaximumRb{0};
    uint64_t queuedBytes{0};
    std::string candidates;
};

template <typename Entries>
static bool
PrepareDlRlcGrant(uint32_t tbBytes, unsigned subheader, unsigned rlcHeader,
                  Entries& entries,
                  DlRlcGrantRejectReason* rejectReason = nullptr)
{
    if (rejectReason) *rejectReason = DlRlcGrantRejectReason::NONE;
    if (entries.empty())
    {
        if (rejectReason) *rejectReason = DlRlcGrantRejectReason::EMPTY_ENTRIES;
        return false;
    }
    auto planned = entries;
    uint32_t remaining = tbBytes;
    unsigned fulfilled = 0;
    uint32_t average = remaining / planned.size();
    for (const auto& entry : planned)
    {
        if (entry.m_size <= subheader)
        {
            if (rejectReason)
                *rejectReason = DlRlcGrantRejectReason::NO_PAYLOAD_AFTER_MAC_SUBHEADER;
            return false;
        }
        if (entry.m_size < average)
        {
            remaining -= entry.m_size;
            ++fulfilled;
        }
    }
    if (fulfilled < planned.size())
        average = remaining / (planned.size() - fulfilled);
    uint64_t total = 0;
    for (auto& entry : planned)
    {
        const uint32_t minimum = std::min<uint32_t>(entry.m_size, subheader + rlcHeader + 1);
        entry.m_size = std::min<uint32_t>(entry.m_size, average);
        if (entry.m_size < minimum)
        {
            if (rejectReason)
                *rejectReason = DlRlcGrantRejectReason::TB_BELOW_MINIMUM_RLC_PDU;
            return false;
        }
        total += entry.m_size;
    }
    if (total > tbBytes)
    {
        if (rejectReason) *rejectReason = DlRlcGrantRejectReason::RLC_BYTES_EXCEED_TB;
        return false;
    }
    entries = planned;
    return true;
}
// DL_RLC_FEASIBILITY_END

// DL_PF_ORDER_BEGIN
// Both the shared-symbol planner and final per-slice allocator must apply the
// same rotating RNTI order before PF ties and scarcity admission are resolved.
static std::vector<uint16_t>
RotateDlPfRntiOrder(const std::vector<uint16_t>& orderedRntis,
                    uint16_t firstRnti)
{
    std::vector<uint16_t> result = orderedRntis;
    const auto first = std::find(result.begin(), result.end(), firstRnti);
    if (first != result.end())
    {
        std::rotate(result.begin(), first, result.end());
    }
    return result;
}

static std::vector<uint16_t>
FilterDlPfSliceCandidates(
    const std::vector<uint16_t>& rotatingOrder,
    const std::map<uint16_t, uint32_t>& selectedSliceByRnti,
    uint32_t sliceId)
{
    std::vector<uint16_t> result;
    for (const auto rnti : rotatingOrder)
    {
        const auto selected = selectedSliceByRnti.find(rnti);
        if (selected != selectedSliceByRnti.end() &&
            selected->second == sliceId)
        {
            result.push_back(rnti);
        }
    }
    return result;
}
// DL_PF_ORDER_END

// DL_SYMBOL_FEASIBILITY_BEGIN
// Find the first larger common DL span that can carry at least one valid RLC
// grant inside the existing slice RB cap.  The caller supplies PC2's actual
// AMC/RLC feasibility check; this helper does not assume an NR TBS table.
template <typename GrantFeasible>
static uint16_t
FindFeasibleDlSymbolSpan(uint16_t currentSymbols,
                         uint16_t maximumSymbols,
                         uint32_t maximumRb,
                         GrantFeasible grantFeasible)
{
    if (currentSymbols == 0 || maximumRb == 0)
    {
        return 0;
    }

    for (uint32_t rb = 1; rb <= maximumRb; ++rb)
    {
        if (grantFeasible(currentSymbols, rb))
        {
            return currentSymbols;
        }
    }

    for (uint16_t symbols = currentSymbols + 1;
         symbols <= maximumSymbols;
         ++symbols)
    {
        for (uint32_t rb = 1; rb <= maximumRb; ++rb)
        {
            if (grantFeasible(symbols, rb))
            {
                return symbols;
            }
        }
    }
    return 0;
}

static uint16_t
RemainingFreshDlSymbolSlack(int availableAfterReservations,
                            uint16_t dlSymbols,
                            uint16_t ulSymbols)
{
    const int requested = static_cast<int>(dlSymbols) +
                          static_cast<int>(ulSymbols);
    return availableAfterReservations > requested
               ? static_cast<uint16_t>(availableAfterReservations - requested)
               : 0;
}

static uint16_t
BoundedDlSymbolUplift(uint16_t currentSpan,
                      uint16_t requiredSpan,
                      uint16_t availableSlack)
{
    if (requiredSpan <= currentSpan ||
        requiredSpan - currentSpan > availableSlack)
    {
        return currentSpan;
    }
    return requiredSpan;
}

static uint32_t
ActiveSliceRbCap(uint32_t totalRb,
                 uint8_t maximumRatio,
                 uint32_t idleDedicatedRb)
{
    if (idleDedicatedRb >= totalRb)
    {
        return 0;
    }
    const uint32_t policyMaximum =
        (totalRb * static_cast<uint32_t>(maximumRatio)) / 100;
    return std::min(policyMaximum, totalRb - idleDedicatedRb);
}

template <typename SliceScore>
static uint16_t
SelectSharedDlSymbolSpan(uint16_t currentSpan,
                         uint16_t maximumSpan,
                         const std::set<uint32_t>& activeSlices,
                         SliceScore score)
{
    std::map<uint32_t, double> baseline;
    double bestTotal = 0.0;
    for (const auto sid : activeSlices)
    {
        baseline[sid] = score(sid, currentSpan);
        bestTotal += baseline[sid];
    }
    uint16_t bestSpan = currentSpan;
    for (uint16_t span = currentSpan + 1; span <= maximumSpan; ++span)
    {
        double total = 0.0;
        bool preservesEachSlice = true;
        for (const auto sid : activeSlices)
        {
            const double value = score(sid, span);
            if (value + 1e-12 < baseline[sid]) preservesEachSlice = false;
            total += value;
        }
        if (preservesEachSlice && total > bestTotal + 1e-12)
        {
            bestTotal = total;
            bestSpan = span;
        }
    }
    return bestSpan;
}
// DL_SYMBOL_FEASIBILITY_END

// DL_RB_REPAIR_BEGIN
// Allocate only inside one already-enforced slice range. minimum==0 means
// that the selected RLC entries cannot be served anywhere in this range;
// usefulMaximum is capped at complete queued demand when that fits the range.
// The caller supplies AMC/RLC-derived marginal PF utility for each extra RB.
template <typename MarginalUtility>
static void
AllocateFeasibleDlRbShares(const std::vector<uint16_t>& order,
                           const std::map<uint16_t, uint32_t>& minimum,
                           const std::map<uint16_t, uint32_t>& usefulMaximum,
                           const std::map<uint16_t, double>& weight,
                           uint32_t budget,
                           std::map<uint16_t, uint32_t>& shares,
                           MarginalUtility marginalUtility)
{
    auto priority = order;
    std::stable_sort(priority.begin(), priority.end(),
        [&weight](uint16_t a, uint16_t b) { return weight.at(a) > weight.at(b); });

    uint32_t used = 0;
    for (const auto rnti : order)
    {
        const uint32_t minRb = minimum.at(rnti);
        const uint32_t maxRb = usefulMaximum.at(rnti);
        uint32_t& share = shares[rnti];
        share = (minRb && maxRb >= minRb) ? std::min(share, maxRb) : 0;
        if (share < minRb) share = 0;
        used += share;
    }
    // Malformed proposals cannot make the helper exceed the cell/slice budget.
    if (used > budget)
    {
        for (auto it = priority.rbegin(); it != priority.rend() && used > budget; ++it)
        {
            const uint16_t rnti = *it;
            const uint32_t surplus = shares[rnti] > minimum.at(rnti)
                ? shares[rnti] - minimum.at(rnti) : 0;
            const uint32_t take = std::min(surplus, used - budget);
            shares[rnti] -= take;
            used -= take;
        }
        // If feasible minima themselves exceed a malformed proposal budget,
        // defer the lowest-priority complete grants rather than trim below min.
        for (auto it = priority.rbegin(); it != priority.rend() && used > budget; ++it)
        {
            const uint16_t rnti = *it;
            if (!shares[rnti]) continue;
            used -= shares[rnti];
            shares[rnti] = 0;
        }
    }
    uint32_t pool = budget - used;

    // Admit waiting UEs only as complete feasible minima. When candidates
    // outnumber RBs, rotating input order breaks equal-PF ties deterministically.
    for (const auto rnti : priority)
    {
        const uint32_t need = minimum.at(rnti);
        if (shares[rnti] || !need || usefulMaximum.at(rnti) < need) continue;
        uint32_t donorSurplus = 0;
        for (const auto donor : order)
        {
            if (shares[donor] && weight.at(donor) <= weight.at(rnti))
                donorSurplus += shares[donor] - minimum.at(donor);
        }
        if (pool + donorSurplus < need) continue;
        for (auto it = priority.rbegin(); it != priority.rend() && pool < need; ++it)
        {
            const uint16_t donor = *it;
            if (!shares[donor] || weight.at(donor) > weight.at(rnti)) continue;
            const uint32_t surplus = shares[donor] - minimum.at(donor);
            const uint32_t take = std::min(need - pool, surplus);
            shares[donor] -= take;
            pool += take;
        }
        if (pool >= need)
        {
            shares[rnti] = need;
            pool -= need;
        }
    }

    // Reconsider the best marginal PF gain after every RB. A candidate is
    // eligible only while it has feasible, unserved selected-slice demand.
    while (pool)
    {
        bool found = false;
        uint16_t best = 0;
        double bestUtility = 0.0;
        for (const auto rnti : priority)
        {
            if (!shares[rnti] || shares[rnti] >= usefulMaximum.at(rnti)) continue;
            const double utility = marginalUtility(rnti, shares[rnti]);
            if (!found || utility > bestUtility)
            {
                found = true;
                best = rnti;
                bestUtility = utility;
            }
        }
        if (!found) break;
        ++shares[best];
        --pool;
    }
}
static double
DlPfAverage(double previous, double scheduledRate, double window)
{
    return previous <= 1e-9 ? scheduledRate :
        (1.0 - 1.0 / window) * previous + scheduledRate / window;
}
static void
UpdateDlPfAverages(std::map<uint16_t, double>& averages,
                   const std::set<uint16_t>& eligible,
                   const std::map<uint16_t, uint64_t>& servedBytes,
                   double slotSeconds,
                   double window)
{
    std::set<uint16_t> update = eligible;
    for (const auto& item : averages) update.insert(item.first);
    for (const auto rnti : update)
    {
        const auto served = servedBytes.find(rnti);
        const double rate = served == servedBytes.end() || slotSeconds <= 0.0
            ? 0.0 : served->second * 8.0 / slotSeconds;
        averages[rnti] = DlPfAverage(averages[rnti], rate, window);
    }
}
// DL_RB_REPAIR_END



class MmWaveFlexTtiMacCschedSapProvider : public MmWaveMacCschedSapProvider
{
  public:
    MmWaveFlexTtiMacCschedSapProvider(MmWaveFlexTtiMacScheduler* scheduler);

    // inherited from MmWaveMacCschedSapProvider
    virtual void CschedCellConfigReq(
        const struct MmWaveMacCschedSapProvider::CschedCellConfigReqParameters& params);
    virtual void CschedUeConfigReq(
        const struct MmWaveMacCschedSapProvider::CschedUeConfigReqParameters& params);
    virtual void CschedLcConfigReq(
        const struct MmWaveMacCschedSapProvider::CschedLcConfigReqParameters& params);
    virtual void CschedLcReleaseReq(
        const struct MmWaveMacCschedSapProvider::CschedLcReleaseReqParameters& params);
    virtual void CschedUeReleaseReq(
        const struct MmWaveMacCschedSapProvider::CschedUeReleaseReqParameters& params);

  private:
    MmWaveFlexTtiMacCschedSapProvider();
    MmWaveFlexTtiMacScheduler* m_scheduler;
};

MmWaveFlexTtiMacCschedSapProvider::MmWaveFlexTtiMacCschedSapProvider()
{
}

MmWaveFlexTtiMacCschedSapProvider::MmWaveFlexTtiMacCschedSapProvider(
    MmWaveFlexTtiMacScheduler* scheduler)
    : m_scheduler(scheduler)
{
}

void
MmWaveFlexTtiMacCschedSapProvider::CschedCellConfigReq(
    const struct MmWaveMacCschedSapProvider::CschedCellConfigReqParameters& params)
{
    m_scheduler->DoCschedCellConfigReq(params);
}

void
MmWaveFlexTtiMacCschedSapProvider::CschedUeConfigReq(
    const struct MmWaveMacCschedSapProvider::CschedUeConfigReqParameters& params)
{
    m_scheduler->DoCschedUeConfigReq(params);
}

void
MmWaveFlexTtiMacCschedSapProvider::CschedLcConfigReq(
    const struct MmWaveMacCschedSapProvider::CschedLcConfigReqParameters& params)
{
    m_scheduler->DoCschedLcConfigReq(params);
}

void
MmWaveFlexTtiMacCschedSapProvider::CschedLcReleaseReq(
    const struct MmWaveMacCschedSapProvider::CschedLcReleaseReqParameters& params)
{
    m_scheduler->DoCschedLcReleaseReq(params);
}

void
MmWaveFlexTtiMacCschedSapProvider::CschedUeReleaseReq(
    const struct MmWaveMacCschedSapProvider::CschedUeReleaseReqParameters& params)
{
    m_scheduler->DoCschedUeReleaseReq(params);
}

class MmWaveFlexTtiMacSchedSapProvider : public MmWaveMacSchedSapProvider
{
  public:
    MmWaveFlexTtiMacSchedSapProvider(MmWaveFlexTtiMacScheduler* sched);

    virtual void SchedDlRlcBufferReq(
        const struct MmWaveMacSchedSapProvider::SchedDlRlcBufferReqParameters& params);
    virtual void SchedTriggerReq(
        const struct MmWaveMacSchedSapProvider::SchedTriggerReqParameters& params);
    virtual void SchedDlCqiInfoReq(
        const struct MmWaveMacSchedSapProvider::SchedDlCqiInfoReqParameters& params);
    virtual void SchedUlCqiInfoReq(
        const struct MmWaveMacSchedSapProvider::SchedUlCqiInfoReqParameters& params);
    virtual void SchedUlMacCtrlInfoReq(
        const struct MmWaveMacSchedSapProvider::SchedUlMacCtrlInfoReqParameters& params);
    virtual void SchedSetMcs(int mcs);

  private:
    MmWaveFlexTtiMacSchedSapProvider();
    MmWaveFlexTtiMacScheduler* m_scheduler;
};

MmWaveFlexTtiMacSchedSapProvider::MmWaveFlexTtiMacSchedSapProvider()
{
}

MmWaveFlexTtiMacSchedSapProvider::MmWaveFlexTtiMacSchedSapProvider(MmWaveFlexTtiMacScheduler* sched)
    : m_scheduler(sched)
{
}

void
MmWaveFlexTtiMacSchedSapProvider::SchedDlRlcBufferReq(
    const struct MmWaveMacSchedSapProvider::SchedDlRlcBufferReqParameters& params)
{
    m_scheduler->DoSchedDlRlcBufferReq(params);
}

void
MmWaveFlexTtiMacSchedSapProvider::SchedTriggerReq(
    const struct MmWaveMacSchedSapProvider::SchedTriggerReqParameters& params)
{
    m_scheduler->DoSchedTriggerReq(params);
}

void
MmWaveFlexTtiMacSchedSapProvider::SchedDlCqiInfoReq(
    const struct MmWaveMacSchedSapProvider::SchedDlCqiInfoReqParameters& params)
{
    m_scheduler->DoSchedDlCqiInfoReq(params);
}

void
MmWaveFlexTtiMacSchedSapProvider::SchedUlCqiInfoReq(
    const struct MmWaveMacSchedSapProvider::SchedUlCqiInfoReqParameters& params)
{
    m_scheduler->DoSchedUlCqiInfoReq(params);
}

void
MmWaveFlexTtiMacSchedSapProvider::SchedUlMacCtrlInfoReq(
    const struct MmWaveMacSchedSapProvider::SchedUlMacCtrlInfoReqParameters& params)
{
    m_scheduler->DoSchedUlMacCtrlInfoReq(params);
}

void
MmWaveFlexTtiMacSchedSapProvider::SchedSetMcs(int mcs)
{
    m_scheduler->DoSchedSetMcs(mcs);
}

const unsigned MmWaveFlexTtiMacScheduler::m_macHdrSize = 0;
const unsigned MmWaveFlexTtiMacScheduler::m_subHdrSize = 4;
const unsigned MmWaveFlexTtiMacScheduler::m_rlcHdrSize = 3;

const double MmWaveFlexTtiMacScheduler::m_berDl = 0.001;

MmWaveFlexTtiMacScheduler::MmWaveFlexTtiMacScheduler()
    : m_nextRnti(0),
      m_tbUid(0),
      m_macSchedSapUser(0),
      m_macCschedSapUser(0)
{
    NS_LOG_FUNCTION(this);
    m_macSchedSapProvider = new MmWaveFlexTtiMacSchedSapProvider(this);
    m_macCschedSapProvider = new MmWaveFlexTtiMacCschedSapProvider(this);
}

MmWaveFlexTtiMacScheduler::~MmWaveFlexTtiMacScheduler()
{
    NS_LOG_FUNCTION(this);
}

void
MmWaveFlexTtiMacScheduler::DoDispose(void)
{
    NS_LOG_FUNCTION(this);
    m_wbCqiRxed.clear();
    m_dlHarqProcessesDciInfoMap.clear();
    m_dlHarqProcessesTimer.clear();
    m_dlHarqProcessesRlcPduMap.clear();
    m_dlHarqInfoList.clear();
    m_ulHarqCurrentProcessId.clear();
    m_ulHarqProcessesStatus.clear();
    m_ulHarqProcessesTimer.clear();
    m_ulHarqProcessesDciInfoMap.clear();
    delete m_macCschedSapProvider;
    delete m_macSchedSapProvider;
}

TypeId
MmWaveFlexTtiMacScheduler::GetTypeId(void)
{
    static TypeId tid =
        TypeId("ns3::MmWaveFlexTtiMacScheduler")
            .SetParent<MmWaveMacScheduler>()
            .AddConstructor<MmWaveFlexTtiMacScheduler>()
            .AddAttribute("CqiTimerThreshold",
                          "The number of TTIs a CQI is valid (default 1000 - 1 sec.)",
                          UintegerValue(100),
                          MakeUintegerAccessor(&MmWaveFlexTtiMacScheduler::m_cqiTimersThreshold),
                          MakeUintegerChecker<uint32_t>())
            .AddAttribute("HarqEnabled",
                          "Activate/Deactivate the HARQ [by default is active].",
                          BooleanValue(true),
                          MakeBooleanAccessor(&MmWaveFlexTtiMacScheduler::m_harqOn),
                          MakeBooleanChecker())
            .AddAttribute("FixedMcsDl",
                          "Fix MCS to value set in McsDlDefault (for testing)",
                          BooleanValue(false),
                          MakeBooleanAccessor(&MmWaveFlexTtiMacScheduler::m_fixedMcsDl),
                          MakeBooleanChecker())
            .AddAttribute("McsDefaultDl",
                          "Fixed DL MCS (for testing)",
                          UintegerValue(1),
                          MakeUintegerAccessor(&MmWaveFlexTtiMacScheduler::m_mcsDefaultDl),
                          MakeUintegerChecker<uint8_t>())
            .AddAttribute("FixedMcsUl",
                          "Fix MCS to value set in McsUlDefault (for testing)",
                          BooleanValue(false),
                          MakeBooleanAccessor(&MmWaveFlexTtiMacScheduler::m_fixedMcsUl),
                          MakeBooleanChecker())
            .AddAttribute("McsDefaultUl",
                          "Fixed UL MCS (for testing)",
                          UintegerValue(1),
                          MakeUintegerAccessor(&MmWaveFlexTtiMacScheduler::m_mcsDefaultUl),
                          MakeUintegerChecker<uint8_t>())
            .AddAttribute("DlSchedOnly",
                          "Only schedule downlink traffic (for testing)",
                          BooleanValue(false),
                          MakeBooleanAccessor(&MmWaveFlexTtiMacScheduler::m_dlOnly),
                          MakeBooleanChecker())
            .AddAttribute("UlSchedOnly",
                          "Only schedule uplink traffic (for testing)",
                          BooleanValue(false),
                          MakeBooleanAccessor(&MmWaveFlexTtiMacScheduler::m_ulOnly),
                          MakeBooleanChecker())
            .AddAttribute("FixedTti",
                          "Fix slot size",
                          BooleanValue(false),
                          MakeBooleanAccessor(&MmWaveFlexTtiMacScheduler::m_fixedTti),
                          MakeBooleanChecker())
            .AddAttribute("SymPerSlot",
                          "Number of symbols per slot in Fixed TTI mode",
                          UintegerValue(6),
                          MakeUintegerAccessor(&MmWaveFlexTtiMacScheduler::m_symPerSlot),
                          MakeUintegerChecker<uint8_t>());

    return tid;
}

void
MmWaveFlexTtiMacScheduler::SetMacSchedSapUser(MmWaveMacSchedSapUser* sap)
{
    m_macSchedSapUser = sap;
}

void
MmWaveFlexTtiMacScheduler::SetMacCschedSapUser(MmWaveMacCschedSapUser* sap)
{
    m_macCschedSapUser = sap;
}

MmWaveMacSchedSapProvider*
MmWaveFlexTtiMacScheduler::GetMacSchedSapProvider()
{
    return m_macSchedSapProvider;
}

MmWaveMacCschedSapProvider*
MmWaveFlexTtiMacScheduler::GetMacCschedSapProvider()
{
    return m_macCschedSapProvider;
}

void
MmWaveFlexTtiMacScheduler::ConfigureCommonParameters(Ptr<MmWavePhyMacCommon> config)
{
    m_phyMacConfig = config;
    m_amc = CreateObject<MmWaveAmc>(m_phyMacConfig);
    m_numHarqProcess = m_phyMacConfig->GetNumHarqProcess();
    m_harqTimeout = m_phyMacConfig->GetHarqTimeout();
    m_numDataSymbols = m_phyMacConfig->GetSymbPerSlot() - m_phyMacConfig->GetDlCtrlSymbols() -
                       m_phyMacConfig->GetUlCtrlSymbols();
}

void
MmWaveFlexTtiMacScheduler::DoSchedDlRlcBufferReq(
    const struct MmWaveMacSchedSapProvider::SchedDlRlcBufferReqParameters& params)
{
    NS_LOG_FUNCTION(this << params.m_rnti << (uint32_t)params.m_logicalChannelIdentity);

    // API generated by RLC for updating RLC parameters on a LC (tx and retx queues)
    std::list<MmWaveMacSchedSapProvider::SchedDlRlcBufferReqParameters>::iterator it =
        m_rlcBufferReq.begin();
    bool newLc = true;
    while (it != m_rlcBufferReq.end())
    {
        // remove old entries of this UE-LC
        if (((*it).m_rnti == params.m_rnti) &&
            ((*it).m_logicalChannelIdentity == params.m_logicalChannelIdentity))
        {
            it = m_rlcBufferReq.erase(it);
            newLc = false;
        }
        else
        {
            ++it;
        }
    }
    // add the new parameters
    m_rlcBufferReq.insert(it, params);
    NS_LOG_INFO("BSR for RNTI " << params.m_rnti << " LC "
                                << (uint16_t)params.m_logicalChannelIdentity << " RLC tx size "
                                << params.m_rlcTransmissionQueueSize << " RLC retx size "
                                << params.m_rlcRetransmissionQueueSize << " RLC stat size "
                                << params.m_rlcStatusPduSize);
    // initialize statistics of the flow in case of new flows
    if (newLc == true)
    {
        m_wbCqiRxed.insert(
            std::pair<uint16_t, uint8_t>(params.m_rnti, 1)); // only codeword 0 at this stage (SISO)
        // initialized to 1 (i.e., the lowest value for transmitting a signal)
        m_wbCqiTimers.insert(std::pair<uint16_t, uint32_t>(params.m_rnti, m_cqiTimersThreshold));
    }
}

void
MmWaveFlexTtiMacScheduler::DoSchedDlCqiInfoReq(
    const struct MmWaveMacSchedSapProvider::SchedDlCqiInfoReqParameters& params)
{
    NS_LOG_FUNCTION(this);

    std::map<uint16_t, uint8_t>::iterator it;
    for (unsigned int i = 0; i < params.m_cqiList.size(); i++)
    {
        if (params.m_cqiList.at(i).m_cqiType == DlCqiInfo::WB)
        {
            // wideband CQI reporting
            std::map<uint16_t, uint8_t>::iterator it;
            uint16_t rnti = params.m_cqiList.at(i).m_rnti;
            it = m_wbCqiRxed.find(rnti);
            if (it == m_wbCqiRxed.end())
            {
                // create the new entry
                m_wbCqiRxed.insert(std::pair<uint16_t, uint8_t>(
                    rnti,
                    params.m_cqiList.at(i).m_wbCqi)); // only codeword 0 at this stage (SISO)
                // generate correspondent timer
                m_wbCqiTimers.insert(std::pair<uint16_t, uint32_t>(rnti, m_cqiTimersThreshold));
            }
            else
            {
                // update the CQI value
                (*it).second = params.m_cqiList.at(i).m_wbCqi;
                // update correspondent timer
                std::map<uint16_t, uint32_t>::iterator itTimers;
                itTimers = m_wbCqiTimers.find(rnti);
                (*itTimers).second = m_cqiTimersThreshold;
            }
        }
        else if (params.m_cqiList.at(i).m_cqiType == DlCqiInfo::SB)
        {
            // subband CQI reporting high layer configured
            // Not used by RR Scheduler
        }
        else
        {
            NS_LOG_ERROR(this << " CQI type unknown");
        }
    }
}

void
MmWaveFlexTtiMacScheduler::DoSchedUlCqiInfoReq(
    const struct MmWaveMacSchedSapProvider::SchedUlCqiInfoReqParameters& params)
{
    NS_LOG_FUNCTION(this);

    uint32_t frameNum = params.m_sfnSf.m_frameNum;
    uint8_t subframeNum = params.m_sfnSf.m_sfNum;
    uint8_t slotNum = params.m_sfnSf.m_slotNum;
    uint8_t symNum = params.m_sfnSf.m_symStart;

    switch (params.m_ulCqi.m_type)
    {
    case UlCqiInfo::PUSCH: {
        std::map<uint32_t, struct AllocMapElem>::iterator itMap;
        std::map<uint16_t, struct UlCqiMapElem>::iterator itCqi;
        itMap = m_ulAllocationMap.find(params.m_sfnSf.Encode());
        if (itMap == m_ulAllocationMap.end())
        {
            NS_LOG_INFO(this << " Does not find info on allocation, size : "
                             << m_ulAllocationMap.size());
            return;
        }
        NS_ASSERT_MSG(itMap->second.m_rntiPerChunk.size() == m_phyMacConfig->GetNumRb(),
                      "SINR chunk map must cover full BW in TDMA mode");
        for (unsigned i = 0; i < itMap->second.m_rntiPerChunk.size(); i++)
        {
            // convert from fixed point notation Sxxxxxxxxxxx.xxx to double
            // double sinr = LteFfConverter::fpS11dot3toDouble (params.m_ulCqi.m_sinr.at (i));
            itCqi = m_ueUlCqi.find(itMap->second.m_rntiPerChunk.at(i));
            if (itCqi == m_ueUlCqi.end())
            {
                // create a new entry
                std::vector<double> newCqi;
                for (uint32_t j = 0; j < m_phyMacConfig->GetNumRb(); j++)
                {
                    unsigned chunkInd = i;
                    if (chunkInd == j)
                    {
                        newCqi.push_back(params.m_ulCqi.m_sinr.at(i));
                        NS_LOG_INFO("UL CQI report for RNTI "
                                    << itMap->second.m_rntiPerChunk.at(i) << " chunk " << i
                                    << " SINR " << params.m_ulCqi.m_sinr.at(i) << " frame "
                                    << frameNum << " subframe " << +subframeNum << " slot "
                                    << +slotNum << " startSym " << +symNum);
                    }
                    else
                    {
                        // initialize with NO_SINR value.
                        newCqi.push_back(30.0);
                    }
                }
                m_ueUlCqi.insert(std::pair<uint16_t, struct UlCqiMapElem>(
                    itMap->second.m_rntiPerChunk.at(i),
                    UlCqiMapElem(newCqi, itMap->second.m_numSym, itMap->second.m_tbSize)));
                // generate correspondent timer
                m_ueCqiTimers.insert(
                    std::pair<uint16_t, uint32_t>(itMap->second.m_rntiPerChunk.at(i),
                                                  m_cqiTimersThreshold));
            }
            else
            {
                // update the value
                (*itCqi).second.m_ueUlCqi.at(i) = params.m_ulCqi.m_sinr.at(i);
                (*itCqi).second.m_numSym = itMap->second.m_numSym;
                (*itCqi).second.m_tbSize = itMap->second.m_tbSize;
                // update correspondent timer
                std::map<uint16_t, uint32_t>::iterator itTimers;
                itTimers = m_ueCqiTimers.find(itMap->second.m_rntiPerChunk.at(i));
                (*itTimers).second = m_cqiTimersThreshold;

                NS_LOG_INFO("UL CQI report for RNTI "
                            << itMap->second.m_rntiPerChunk.at(i) << " chunk " << i << " SINR "
                            << params.m_ulCqi.m_sinr.at(i) << " frame " << frameNum << " subframe "
                            << +subframeNum << " slot " << +slotNum << " startSym " << +symNum);
            }
        }
        // remove obsolete info on allocation
        m_ulAllocationMap.erase(itMap);
    }
    break;
    default:
        NS_FATAL_ERROR("Unknown type of UL-CQI");
    }
    return;
}

void
MmWaveFlexTtiMacScheduler::RefreshHarqProcesses()
{
    NS_LOG_FUNCTION(this);

    std::map<uint16_t, DlHarqProcessesTimer_t>::iterator itTimers;
    for (itTimers = m_dlHarqProcessesTimer.begin(); itTimers != m_dlHarqProcessesTimer.end();
         itTimers++)
    {
        for (uint16_t i = 0; i < m_phyMacConfig->GetNumHarqProcess(); i++)
        {
            if ((*itTimers).second.at(i) == m_phyMacConfig->GetHarqTimeout())
            { // reset HARQ process
                NS_LOG_INFO(this << " Reset HARQ proc " << i << " for RNTI " << (*itTimers).first);
                std::map<uint16_t, DlHarqProcessesStatus_t>::iterator itStat =
                    m_dlHarqProcessesStatus.find((*itTimers).first);
                if (itStat == m_dlHarqProcessesStatus.end())
                {
                    NS_FATAL_ERROR("No Process Id Status found for this RNTI "
                                   << (*itTimers).first);
                }
                (*itStat).second.at(i) = 0;
                (*itTimers).second.at(i) = 0;
            }
            else
            {
                (*itTimers).second.at(i)++;
            }
        }
    }

    std::map<uint16_t, UlHarqProcessesTimer_t>::iterator itTimers2;
    for (itTimers2 = m_ulHarqProcessesTimer.begin(); itTimers2 != m_ulHarqProcessesTimer.end();
         itTimers2++)
    {
        for (uint16_t i = 0; i < m_phyMacConfig->GetNumHarqProcess(); i++)
        {
            if ((*itTimers2).second.at(i) == m_phyMacConfig->GetHarqTimeout())
            { // reset HARQ process
                NS_LOG_INFO(this << " Reset HARQ proc " << i << " for RNTI " << (*itTimers2).first);
                std::map<uint16_t, UlHarqProcessesStatus_t>::iterator itStat =
                    m_ulHarqProcessesStatus.find((*itTimers2).first);
                if (itStat == m_ulHarqProcessesStatus.end())
                {
                    NS_FATAL_ERROR("No Process Id Status found for this RNTI "
                                   << (*itTimers2).first);
                }
                (*itStat).second.at(i) = 0;
                (*itTimers2).second.at(i) = 0;
            }
            else
            {
                (*itTimers2).second.at(i)++;
            }
        }
    }
}

uint8_t
MmWaveFlexTtiMacScheduler::UpdateDlHarqProcessId(uint16_t rnti)
{
    NS_LOG_FUNCTION(this << rnti);

    if (m_harqOn == false)
    {
        uint8_t tbUid = m_tbUid;
        m_tbUid = (m_tbUid + 1) % m_phyMacConfig->GetNumHarqProcess();
        return tbUid;
    }

    //  std::map <uint16_t, uint8_t>::iterator it = m_dlHarqCurrentProcessId.find (rnti);
    //  if (it == m_dlHarqCurrentProcessId.end ())
    //  {
    //      NS_FATAL_ERROR ("No Process Id found for this RNTI " << rnti);
    //  }
    std::map<uint16_t, DlHarqProcessesStatus_t>::iterator itStat =
        m_dlHarqProcessesStatus.find(rnti);
    if (itStat == m_dlHarqProcessesStatus.end())
    {
        NS_FATAL_ERROR("No Process Id Statusfound for this RNTI " << rnti);
    }

    // search for available process ID, if none available return numHarqProcess
    uint8_t harqId = m_phyMacConfig->GetNumHarqProcess();
    for (unsigned i = 0; i < m_phyMacConfig->GetNumHarqProcess(); i++)
    {
        if (itStat->second[i] == 0)
        {
            itStat->second[i] = 1;
            harqId = i;
            break;
        }
    }
    return harqId;

    //  uint8_t i = (*it).second;
    //  do
    //  {
    //      i = (i + 1) % m_phyMacConfig->GetNumHarqProcess ();
    //  }
    //  while ( ((*itStat).second.at (i) != 0)&&(i != (*it).second));
    //  if ((*itStat).second.at (i) == 0)
    //  {
    //      (*it).second = i;
    //      (*itStat).second.at (i) = 1;
    //  }
    //  else
    //  {
    //      return (m_phyMacConfig->GetNumHarqProcess () + 1); // return a not valid harq proc id
    //  }
    //
    //  return ((*it).second);
}

uint8_t
MmWaveFlexTtiMacScheduler::UpdateUlHarqProcessId(uint16_t rnti)
{
    NS_LOG_FUNCTION(this << rnti);

    if (m_harqOn == false)
    {
        uint8_t tbUid = m_tbUid;
        m_tbUid = (m_tbUid + 1) % m_phyMacConfig->GetNumHarqProcess();
        return tbUid;
    }

    //  std::map <uint16_t, uint8_t>::iterator it = m_ulHarqCurrentProcessId.find (rnti);
    //  if (it == m_ulHarqCurrentProcessId.end ())
    //  {
    //      NS_FATAL_ERROR ("No Process Id found for this RNTI " << rnti);
    //  }
    std::map<uint16_t, UlHarqProcessesStatus_t>::iterator itStat =
        m_ulHarqProcessesStatus.find(rnti);
    if (itStat == m_ulHarqProcessesStatus.end())
    {
        NS_FATAL_ERROR("No Process Id Statusfound for this RNTI " << rnti);
    }

    // search for available process ID, if none available return numHarqProcess+1
    uint8_t harqId = m_phyMacConfig->GetNumHarqProcess();
    for (unsigned i = 0; i < m_phyMacConfig->GetNumHarqProcess(); i++)
    {
        if (itStat->second[i] == 0)
        {
            itStat->second[i] = 1;
            harqId = i;
            break;
        }
    }
    return harqId;
}

unsigned
MmWaveFlexTtiMacScheduler::CalcMinTbSizeNumSym(unsigned mcs, unsigned bufSize, unsigned& tbSize)
{
    // Bisection line search is used to find the minimum number of slots (OFDM symbols)
    // needed to encode entire buffer.
    MmWaveMacPduHeader dummyMacHeader;
    // unsigned macHdrSize = 10; //dummyMacHeader.GetSerializedSize ();
    int numSymLow = 0;
    int numSymHigh = m_phyMacConfig->GetSymbPerSlot();

    int diff = 0;
    tbSize = m_amc->CalculateTbSize(mcs, numSymHigh); // start with max value, in number of bytes
    while ((unsigned)tbSize > bufSize)
    {
        diff = abs(numSymHigh - numSymLow) / 2;
        if (diff == 0)
        {
            tbSize = m_amc->CalculateTbSize(mcs, numSymHigh);
            return numSymHigh;
        }
        tbSize = m_amc->CalculateTbSize(mcs, numSymHigh - diff);
        if ((unsigned)tbSize >= bufSize)
        {
            numSymHigh -= diff;
        }
        if ((unsigned)tbSize == bufSize)
        {
            return numSymHigh;
        }
        while ((unsigned)tbSize < bufSize)
        {
            diff = abs(numSymHigh - numSymLow) / 2;
            if (diff == 0)
            {
                tbSize = m_amc->CalculateTbSize(mcs, numSymHigh);
                return numSymHigh;
            }
            tbSize = m_amc->CalculateTbSize(mcs, numSymLow + diff);
            if ((unsigned)tbSize <= bufSize)
            {
                numSymLow += diff;
            }
            if ((unsigned)tbSize == bufSize)
            {
                return numSymLow;
            }
        }
    }
    tbSize = m_amc->CalculateTbSize(mcs, numSymHigh);
    return (unsigned)numSymHigh;
}

void
MmWaveFlexTtiMacScheduler::DoSchedTriggerReq(
    const struct MmWaveMacSchedSapProvider::SchedTriggerReqParameters& params)
{
    NS_LOG_FUNCTION(this);

    uint32_t frameNum = params.m_snfSf.m_frameNum;
    uint8_t sfNum = params.m_snfSf.m_sfNum;
    uint8_t slotNum = params.m_snfSf.m_slotNum;

    MmWaveMacSchedSapUser::SchedConfigIndParameters ret;
    ret.m_sfnSf = params.m_snfSf;
    ret.m_slotAllocInfo.m_sfnSf = ret.m_sfnSf;

    NS_LOG_DEBUG("Creating scheduling allocation info for: frame "
                 << frameNum << " subframe " << +sfNum << " slot " << +slotNum);

    // Add TTI for DL control at the beginning of the slot
    TtiAllocInfo dlCtrlSlot(0, TtiAllocInfo::DL_slotAllocInfo, TtiAllocInfo::CTRL, 0);
    dlCtrlSlot.m_dci.m_numSym = 1;
    dlCtrlSlot.m_dci.m_symStart = 0;
    ret.m_slotAllocInfo.m_ttiAllocInfo.push_back(dlCtrlSlot);
    int resvCtrl = m_phyMacConfig->GetDlCtrlSymbols() + m_phyMacConfig->GetUlCtrlSymbols();
    int symAvail = m_phyMacConfig->GetSymbPerSlot() - resvCtrl;
    uint8_t ttiIdx = 1;
    uint8_t symIdx =
        m_phyMacConfig->GetDlCtrlSymbols(); // symbols reserved for control at beginning of subframe

    // process received CQIs
    RefreshDlCqiMaps();
    RefreshUlCqiMaps();

    // Process DL HARQ feedback
    RefreshHarqProcesses();

    // m_rlcBufferReq.sort (SortRlcBufferReq);     // sort list by RNTI
    //  number of DL/UL flows for new transmissions (not HARQ RETX)
    int nFlowsDl = 0;
    int nFlowsUl = 0;
    std::map<uint16_t, struct UeSchedInfo> ueInfo;
    std::map<uint16_t, struct UeSchedInfo>::iterator itUeInfo;
    std::list<MmWaveMacSchedSapProvider::SchedDlRlcBufferReqParameters>::iterator itRlcBuf;

    // retrieve past HARQ retx buffered
    if (m_dlHarqInfoList.size() > 0 && params.m_dlHarqInfoList.size() > 0)
    {
        m_dlHarqInfoList.insert(m_dlHarqInfoList.end(),
                                params.m_dlHarqInfoList.begin(),
                                params.m_dlHarqInfoList.end());
    }
    else if (params.m_dlHarqInfoList.size() > 0)
    {
        m_dlHarqInfoList = params.m_dlHarqInfoList;
    }
    if (m_ulHarqInfoList.size() > 0 && params.m_ulHarqInfoList.size() > 0)
    {
        m_ulHarqInfoList.insert(m_ulHarqInfoList.end(),
                                params.m_ulHarqInfoList.begin(),
                                params.m_ulHarqInfoList.end());
    }
    else if (params.m_ulHarqInfoList.size() > 0)
    {
        m_ulHarqInfoList = params.m_ulHarqInfoList;
    }

    if (m_harqOn == false) // Ignore HARQ feedback
    {
        m_dlHarqInfoList.clear();
    }
    else
    {
        // Process DL HARQ feedback and assign slots for RETX if resources available
        std::vector<struct DlHarqInfo>
            dlInfoListUntxed; // TBs not able to be retransmitted in this sf
        std::vector<struct UlHarqInfo> ulInfoListUntxed;

        for (unsigned i = 0; i < m_dlHarqInfoList.size(); i++)
        {
            if (symAvail == 0)
            {
                break; // no symbols left to allocate
            }
            uint8_t harqId = m_dlHarqInfoList.at(i).m_harqProcessId;
            uint16_t rnti = m_dlHarqInfoList.at(i).m_rnti;
            itUeInfo = ueInfo.find(rnti);
            std::map<uint16_t, UlHarqProcessesStatus_t>::iterator itStat =
                m_dlHarqProcessesStatus.find(rnti);
            if (itStat == m_dlHarqProcessesStatus.end())
            {
                NS_FATAL_ERROR("No HARQ status info found for UE " << rnti);
            }
            std::map<uint16_t, DlHarqRlcPduList_t>::iterator itRlcPdu =
                m_dlHarqProcessesRlcPduMap.find(rnti);
            if (itRlcPdu == m_dlHarqProcessesRlcPduMap.end())
            {
                NS_FATAL_ERROR("Unable to find RlcPdcList in HARQ buffer for RNTI "
                               << m_dlHarqInfoList.at(i).m_rnti);
            }
            if (m_dlHarqInfoList.at(i).m_harqStatus == DlHarqInfo::ACK ||
                itStat->second.at(harqId) == 0)
            { // acknowledgment or process timeout, reset process
                // NS_LOG_DEBUG ("UE" << rnti << " DL harqId " << +harqId << " HARQ-ACK received");
                itStat->second.at(harqId) = 0;                         // release process ID
                for (uint16_t k = 0; k < itRlcPdu->second.size(); k++) // clear RLC buffers
                {
                    itRlcPdu->second.at(harqId).clear();
                }
                continue;
            }
            else if (m_dlHarqInfoList.at(i).m_harqStatus == DlHarqInfo::NACK)
            {
                std::map<uint16_t, DlHarqProcessesDciInfoList_t>::iterator itHarq =
                    m_dlHarqProcessesDciInfoMap.find(rnti);
                if (itHarq == m_dlHarqProcessesDciInfoMap.end())
                {
                    NS_FATAL_ERROR("No DCI/HARQ buffer entry found for UE " << rnti);
                }
                DciInfoElementTdma dciInfoReTx = itHarq->second.at(harqId);
                // NS_LOG_DEBUG ("UE" << rnti << " DL harqId " << +harqId << " HARQ-NACK received,
                // rv " << +dciInfoReTx.m_rv);
                NS_ASSERT(harqId == dciInfoReTx.m_harqProcess);
                // NS_ASSERT(itStat->second.at (harqId) > 0);
                NS_ASSERT(itStat->second.at(harqId) - 1 == dciInfoReTx.m_rv);
                if (dciInfoReTx.m_rv == 3) // maximum number of retx reached -> drop process
                {
                    NS_LOG_INFO("Max number of retransmissions reached -> drop process");
                    itStat->second.at(harqId) = 0;
                    for (uint16_t k = 0; k < (*itRlcPdu).second.size(); k++)
                    {
                        itRlcPdu->second.at(harqId).clear();
                    }
                    continue;
                }

                // (1) Check if the CQI has decreased. If no updated value available, use the same
                // MCS minus 1.
                //                        If CQI is below min threshold, drop process.
                // (2) Calculate new number of symbols it will take to encode at lower MCS.
                //          If this exceeds the total number of symbols, reTX with original
                //parameters.
                //                        If exceeds remaining symbols available in this subframe
                //                        (but not total symbols in SF),
                //          update DCI info and try scheduling in next SF.

                /*std::map <uint16_t,uint8_t>::iterator itCqi = m_wbCqiRxed.find (itRlcBuf->m_rnti);
                int cqi;
                int mcsNew;
                if (itCqi != m_wbCqiRxed.end ())
                {
                        cqi = itCqi->second;
                        if (cqi == 0)
                        {
                                NS_LOG_INFO ("CQI for reTX is below threshhold. Drop process");
                                itStat->second.at (harqId) = 0;
                                for (uint16_t k = 0; k < (*itRlcPdu).second.size (); k++)
                                {
                                        itRlcPdu->second.at (harqId).clear ();
                                }
                                continue;
                        }
                        else
                        {
                                mcsNew = m_amc->GetMcsFromCqi (cqi);  // get MCS
                        }
                }
                else
                {
                        if(dciInfoReTx.m_mcs > 0)
                        {
                                mcsNew = dciInfoReTx.m_mcs - 1;
                        }
                        else
                        {
                                mcsNew = dciInfoReTx.m_mcs;
                        }
                }
                // compute number of symbols required
                unsigned numSymReq;
                if (mcsNew < dciInfoReTx.m_mcs)
                {
                        numSymReq = m_amc->GetNumSymbolsFromTbsMcs (dciInfoReTx.m_tbSize, mcsNew);
                        while (numSymReq < symAvail && mcsNew < dciInfoReTx.m_mcs);
                        {
                                mcsNew++;
                                numSymReq = m_amc->GetNumSymbolsFromTbsMcs (dciInfoReTx.m_tbSize,
                mcsNew);
                        }
                        mcsNew--;
                        numSymReq = m_amc->GetNumSymbolsFromTbsMcs (dciInfoReTx.m_tbSize, mcsNew);
                }
                if (numSymReq <= (m_phyMacConfig->GetSymbolsPerSubframe () - resvCtrl))
                {   // not enough symbols to encode TB at required MCS, attempt in later SF
                        dlInfoListUntxed.push_back (m_dlHarqInfoList.at (i));
                        continue;
                }*/

                // allocate retx if enough symbols are available
                if (symAvail >= dciInfoReTx.m_numSym)
                {
                    symAvail -= dciInfoReTx.m_numSym;
                    dciInfoReTx.m_symStart = symIdx;
                    symIdx += dciInfoReTx.m_numSym;
                    NS_ASSERT(symIdx <= m_phyMacConfig->GetSymbPerSlot() -
                                            m_phyMacConfig->GetUlCtrlSymbols());
                    dciInfoReTx.m_rv++;
                    dciInfoReTx.m_ndi = 0;
                    itHarq->second.at(harqId) = dciInfoReTx;
                    itStat->second.at(harqId) = itStat->second.at(harqId) + 1;
                    TtiAllocInfo ttiInfo(ttiIdx++,
                                         TtiAllocInfo::DL_slotAllocInfo,
                                         TtiAllocInfo::CTRL_DATA,
                                         itUeInfo->first);
                    ttiInfo.m_dci = dciInfoReTx;
                    NS_LOG_DEBUG("UE" << dciInfoReTx.m_rnti << " gets DL OFDM symbols "
                                      << +dciInfoReTx.m_symStart << "-"
                                      << +(dciInfoReTx.m_symStart + dciInfoReTx.m_numSym - 1)
                                      << " tbs " << dciInfoReTx.m_tbSize << " harqId "
                                      << +dciInfoReTx.m_harqProcess << " harqId "
                                      << +dciInfoReTx.m_harqProcess << " rv " << +dciInfoReTx.m_rv
                                      << " in frame " << ret.m_sfnSf.m_frameNum << " subframe "
                                      << +ret.m_sfnSf.m_sfNum << " slot " << +ret.m_sfnSf.m_slotNum
                                      << " RETX");

                    std::map<uint16_t, DlHarqRlcPduList_t>::iterator itRlcList =
                        m_dlHarqProcessesRlcPduMap.find(rnti);
                    if (itRlcList == m_dlHarqProcessesRlcPduMap.end())
                    {
                        NS_FATAL_ERROR("Unable to find RlcPdcList in HARQ buffer for RNTI "
                                       << rnti);
                    }
                    for (uint16_t k = 0;
                         k < (*itRlcList).second.at(dciInfoReTx.m_harqProcess).size();
                         k++)
                    {
                        ttiInfo.m_rlcPduInfo.push_back(
                            (*itRlcList).second.at(dciInfoReTx.m_harqProcess).at(k));
                    }
                    ret.m_slotAllocInfo.m_ttiAllocInfo.push_back(ttiInfo);
                    ret.m_slotAllocInfo.m_numSymAlloc += dciInfoReTx.m_numSym;
                    if (itUeInfo == ueInfo.end())
                    {
                        itUeInfo =
                            ueInfo
                                .insert(
                                    std::pair<uint16_t, struct UeSchedInfo>(rnti, UeSchedInfo()))
                                .first;
                    }
                    itUeInfo->second.m_dlSymbolsRetx = dciInfoReTx.m_numSym;
                }
                else
                {
                    NS_LOG_INFO("No resource for this retx -> buffer it");
                    dlInfoListUntxed.push_back(m_dlHarqInfoList.at(i));
                }
            }
        }

        m_dlHarqInfoList.clear();
        m_dlHarqInfoList = dlInfoListUntxed;

        // Process UL HARQ feedback
        for (uint16_t i = 0; i < m_ulHarqInfoList.size(); i++)
        {
            if (symAvail == 0)
            {
                break; // no symbols left to allocate
            }
            UlHarqInfo harqInfo = m_ulHarqInfoList.at(i);
            uint8_t harqId = harqInfo.m_harqProcessId;
            uint16_t rnti = harqInfo.m_rnti;
            itUeInfo = ueInfo.find(rnti);
            std::map<uint16_t, UlHarqProcessesStatus_t>::iterator itStat =
                m_ulHarqProcessesStatus.find(rnti);
            if (itStat == m_ulHarqProcessesStatus.end())
            {
                NS_LOG_ERROR("No info found in HARQ buffer for UE (might have changed eNB) "
                             << rnti);
            }
            if (harqInfo.m_receptionStatus == UlHarqInfo::Ok || itStat->second.at(harqId) == 0)
            {
                // NS_LOG_DEBUG ("UE" << rnti << " UL harqId " << +harqInfo.m_harqProcessId << "
                // HARQ-ACK received");
                if (itStat != m_ulHarqProcessesStatus.end())
                {
                    itStat->second.at(harqId) = 0; // release process ID
                }
            }
            else if (harqInfo.m_receptionStatus == UlHarqInfo::NotOk)
            {
                std::map<uint16_t, UlHarqProcessesDciInfoList_t>::iterator itHarq =
                    m_ulHarqProcessesDciInfoMap.find(rnti);
                if (itHarq == m_ulHarqProcessesDciInfoMap.end())
                {
                    NS_LOG_ERROR("No info found in UL-HARQ buffer for UE (might have changed eNB) "
                                 << rnti);
                }
                // retx correspondent block: retrieve the UL-DCI
                DciInfoElementTdma dciInfoReTx = itHarq->second.at(harqId);
                // NS_LOG_DEBUG ("UE" << rnti << " UL harqId " << +harqInfo.m_harqProcessId << "
                // HARQ-NACK received, rv " << +dciInfoReTx.m_rv);
                NS_ASSERT(harqId == dciInfoReTx.m_harqProcess);
                NS_ASSERT(itStat->second.at(harqId) > 0);
                NS_ASSERT(itStat->second.at(harqId) - 1 == dciInfoReTx.m_rv);
                if (dciInfoReTx.m_rv == 3)
                {
                    NS_LOG_INFO("Max number of retransmissions reached (UL)-> drop process");
                    itStat->second.at(harqId) = 0;
                    continue;
                }

                if (symAvail >= dciInfoReTx.m_numSym)
                {
                    symAvail -= dciInfoReTx.m_numSym;
                    dciInfoReTx.m_symStart = symIdx;
                    symIdx += dciInfoReTx.m_numSym;
                    NS_ASSERT(symIdx <= m_phyMacConfig->GetSymbPerSlot() -
                                            m_phyMacConfig->GetUlCtrlSymbols());
                    dciInfoReTx.m_rv++;
                    dciInfoReTx.m_ndi = 0;
                    itStat->second.at(harqId) = itStat->second.at(harqId) + 1;
                    itHarq->second.at(harqId) = dciInfoReTx;
                    TtiAllocInfo ttiInfo(ttiIdx++,
                                         TtiAllocInfo::UL_slotAllocInfo,
                                         TtiAllocInfo::CTRL_DATA,
                                         rnti);
                    ttiInfo.m_dci = dciInfoReTx;
                    NS_LOG_DEBUG("UE" << dciInfoReTx.m_rnti << " gets UL OFDM symbols "
                                      << +dciInfoReTx.m_symStart << "-"
                                      << +(dciInfoReTx.m_symStart + dciInfoReTx.m_numSym - 1)
                                      << " tbs " << dciInfoReTx.m_tbSize << " harqId "
                                      << +dciInfoReTx.m_harqProcess << " rv " << +dciInfoReTx.m_rv
                                      << " in frame " << ret.m_sfnSf.m_frameNum << " subframe "
                                      << +ret.m_sfnSf.m_sfNum << " slot " << +ret.m_sfnSf.m_slotNum
                                      << " RETX");
                    ret.m_slotAllocInfo.m_ttiAllocInfo.push_back(ttiInfo);
                    ret.m_slotAllocInfo.m_numSymAlloc += dciInfoReTx.m_numSym;
                    if (itUeInfo == ueInfo.end())
                    {
                        itUeInfo =
                            ueInfo
                                .insert(
                                    std::pair<uint16_t, struct UeSchedInfo>(rnti, UeSchedInfo()))
                                .first;
                    }
                    itUeInfo->second.m_ulSymbolsRetx = dciInfoReTx.m_numSym;
                }
                else
                {
                    ulInfoListUntxed.push_back(m_ulHarqInfoList.at(i));
                }
            }
        }

        m_ulHarqInfoList.clear();
        m_ulHarqInfoList = ulInfoListUntxed;
    }

    // ********************* END OF HARQ SECTION, START OF NEW DATA SCHEDULING *********************
    // //

    // get info on active DL flows
    if (symAvail > 0 && !m_ulOnly) // remaining symbols in current subframe after HARQ retx sched
    {
        for (itRlcBuf = m_rlcBufferReq.begin(); itRlcBuf != m_rlcBufferReq.end(); itRlcBuf++)
        {
            itUeInfo = ueInfo.find(itRlcBuf->m_rnti);

            const uint64_t dbgNowNs =
                static_cast<uint64_t> (Simulator::Now ().GetNanoSeconds ());

            const bool sliceRlcDebug =
                dbgNowNs >= 100000000ULL &&
                dbgNowNs - m_lastSliceDryRunLogNs >= 100000000ULL;

            if (sliceRlcDebug)
              {
                auto dbgCqiIt = m_wbCqiRxed.find (itRlcBuf->m_rnti);

                int dbgCqi = -1;
                if (dbgCqiIt != m_wbCqiRxed.end ())
                  {
                    dbgCqi = dbgCqiIt->second;
                  }

                NS_LOG_UNCOND (
                    "[SLICE-RLC] t=" << Simulator::Now ().GetSeconds ()
                    << " RNTI=" << itRlcBuf->m_rnti
                    << " LC=" << unsigned (itRlcBuf->m_logicalChannelIdentity)
                    << " tx=" << itRlcBuf->m_rlcTransmissionQueueSize
                    << " retx=" << itRlcBuf->m_rlcRetransmissionQueueSize
                    << " status=" << itRlcBuf->m_rlcStatusPduSize
                    << " cqi=" << dbgCqi
                    << " slice=" << m_sliceManager.GetSliceIdForFlow (
                        itRlcBuf->m_rnti,
                        itRlcBuf->m_logicalChannelIdentity));
              }
            //      if (itUeInfo != ueInfo.end () && itUeInfo->second.m_dlSymbols > 0)
            //      {
            //          continue;
            //      }

            if ((((*itRlcBuf).m_rlcTransmissionQueueSize > 0) ||
                 ((*itRlcBuf).m_rlcRetransmissionQueueSize > 0) ||
                 ((*itRlcBuf).m_rlcStatusPduSize > 0)))
            {
                NS_LOG_INFO(this << " User " << itRlcBuf->m_rnti << " LC "
                                 << (uint16_t)itRlcBuf->m_logicalChannelIdentity
                                 << " is active, status  " << (*itRlcBuf).m_rlcStatusPduSize
                                 << " retx " << (*itRlcBuf).m_rlcRetransmissionQueueSize << " tx "
                                 << (*itRlcBuf).m_rlcTransmissionQueueSize);
                std::map<uint16_t, uint8_t>::iterator itCqi = m_wbCqiRxed.find(itRlcBuf->m_rnti);
                uint8_t cqi = 0;
                if (itCqi != m_wbCqiRxed.end())
                {
                    cqi = itCqi->second;
                }
                else // no CQI available
                {
                    NS_LOG_INFO(this << " UE " << itRlcBuf->m_rnti << " does not have DL-CQI");
                    cqi = 1; // lowest value for trying a transmission
                }
                if (cqi != 0 ||
                    m_fixedMcsDl) // CQI == 0 means "out of range" (see table 7.2.3-1 of 36.213)
                {
                    if (itUeInfo == ueInfo.end())
                    {
                        nFlowsDl++; // for simplicity, all RLC LCs are considered as a single flow
                        itUeInfo =
                            ueInfo
                                .insert(std::pair<uint16_t, struct UeSchedInfo>(itRlcBuf->m_rnti,
                                                                                UeSchedInfo()))
                                .first;
                    }
                    else if (itUeInfo->second.m_maxDlBufSize == 0)
                    {
                        nFlowsDl++;
                    }

                    if (m_fixedMcsDl)
                    {
                        itUeInfo->second.m_dlMcs = m_mcsDefaultDl;
                    }
                    else
                    {
                        itUeInfo->second.m_dlMcs = m_amc->GetMcsFromCqi(cqi); // get MCS
                    }

                    // temporarily store the TX queue size
                    if (itRlcBuf->m_rlcStatusPduSize > 0)
                    {
                        RlcPduInfo newRlcStatusPdu;
                        newRlcStatusPdu.m_lcid = itRlcBuf->m_logicalChannelIdentity;
                        newRlcStatusPdu.m_size += itRlcBuf->m_rlcStatusPduSize + m_subHdrSize;
                        itUeInfo->second.m_rlcPduInfo.push_back(newRlcStatusPdu);
                        itUeInfo->second.m_maxDlBufSize +=
                            newRlcStatusPdu.m_size; // add to total DL buffer size
                    }

                    RlcPduInfo newRlcEl;
                    newRlcEl.m_lcid = itRlcBuf->m_logicalChannelIdentity;
                    if (itRlcBuf->m_rlcRetransmissionQueueSize > 0)
                    {
                        newRlcEl.m_size = itRlcBuf->m_rlcRetransmissionQueueSize;
                    }
                    else if (itRlcBuf->m_rlcTransmissionQueueSize > 0)
                    {
                        newRlcEl.m_size = itRlcBuf->m_rlcTransmissionQueueSize;
                    }

                    if (newRlcEl.m_size > 0)
                    {
                        if (newRlcEl.m_size < 8)
                        {
                            newRlcEl.m_size = 8;
                        }
                        newRlcEl.m_size += m_rlcHdrSize + m_subHdrSize + 10;
                        itUeInfo->second.m_rlcPduInfo.push_back(newRlcEl);
                        itUeInfo->second.m_maxDlBufSize +=
                            newRlcEl.m_size; // add to total DL buffer size
                    }
                }
                else
                { // SINR out of range, don't schedule for DL
                    NS_LOG_INFO("*** RNTI " << itRlcBuf->m_rnti
                                            << " DL-CQI out of range, skipping allocation");
                }
            }
        }
    }

    // get info on active UL flows
    if (symAvail > 0 && !m_dlOnly) // remaining symbols in future UL subframe after HARQ retx sched
    {
        std::map<uint16_t, uint32_t>::iterator ceBsrIt;
        for (ceBsrIt = m_ceBsrRxed.begin(); ceBsrIt != m_ceBsrRxed.end(); ceBsrIt++)
        {
            if (ceBsrIt->second > 0) // UL buffer size > 0
            {
                std::map<uint16_t, struct UlCqiMapElem>::iterator itCqi =
                    m_ueUlCqi.find(ceBsrIt->first);
                int cqi = 0;
                uint8_t mcs{0};
                if (itCqi == m_ueUlCqi.end()) // no cqi info for this UE
                {
                    NS_LOG_INFO(this << " UE " << ceBsrIt->first << " does not have UL-CQI");
                    cqi = 1;
                    mcs = 0;
                }
                else
                {
                    cqi = 0;
                    SpectrumValue specVals(
                        MmWaveSpectrumValueHelper::GetSpectrumModel(m_phyMacConfig));
                    Values::iterator specIt = specVals.ValuesBegin();
                    for (uint32_t ichunk = 0; ichunk < m_phyMacConfig->GetNumRb(); ichunk++)
                    {
                        NS_ASSERT(specIt != specVals.ValuesEnd());
                        *specIt = itCqi->second.m_ueUlCqi.at(ichunk); // sinrLin;
                        specIt++;
                    }

                    cqi = m_amc->CreateCqiFeedbackWbTdma(specVals, mcs);

                    if (cqi == 0 && !m_fixedMcsUl) // out of range (SINR too low)
                    {
                        NS_LOG_INFO("*** RNTI "
                                    << ceBsrIt->first
                                    << " UL-CQI out of range, skipping allocation in UL");
                        continue; // do not allocate UE in uplink
                    }
                }
                itUeInfo = ueInfo.find(ceBsrIt->first);
                if (itUeInfo == ueInfo.end())
                {
                    itUeInfo = ueInfo
                                   .insert(std::pair<uint16_t, struct UeSchedInfo>(ceBsrIt->first,
                                                                                   UeSchedInfo()))
                                   .first;
                    nFlowsUl++;
                }
                else if (itUeInfo->second.m_maxUlBufSize == 0)
                {
                    nFlowsUl++;
                }
                if (m_fixedMcsUl)
                {
                    itUeInfo->second.m_ulMcs = m_mcsDefaultUl;
                }
                else
                {
                    itUeInfo->second.m_ulMcs = mcs; // m_amc->GetMcsFromCqi (cqi);  // get MCS
                }
              itUeInfo->second.m_maxUlBufSize = ceBsrIt->second + m_rlcHdrSize + m_subHdrSize + 8;
            }
        }
    }

    int nFlowsTot = nFlowsDl + nFlowsUl;
    // PF history advances exactly once per scheduler invocation, whether this
    // invocation produces a new-data grant or every candidate waits.
    std::set<uint16_t> pfEligibleUes;
    std::map<uint16_t, uint64_t> pfScheduledServiceBytes;
    for (const auto& buffer : m_rlcBufferReq)
    {
        if (buffer.m_rlcTransmissionQueueSize > 0 ||
            buffer.m_rlcRetransmissionQueueSize > 0 ||
            buffer.m_rlcStatusPduSize > 0)
        {
            pfEligibleUes.insert(buffer.m_rnti);
            m_slicePfAvgTputDl.emplace(buffer.m_rnti, 0.0);
        }
    }
    for (const auto& average : m_slicePfAvgTputDl)
        pfEligibleUes.insert(average.first);
    if (ueInfo.size() == 0) // No new data to schedule: only UL CTRL left to schedule, then
                            // scheduling operations are over
    {
        // Add TTI for UL control at the end of the slot
        TtiAllocInfo ulCtrlTti(ttiIdx, TtiAllocInfo::UL_slotAllocInfo, TtiAllocInfo::CTRL, 0);
        ulCtrlTti.m_dci.m_numSym = 1;
        ulCtrlTti.m_dci.m_symStart = m_phyMacConfig->GetSymbPerSlot() - 1;
        ret.m_slotAllocInfo.m_ttiAllocInfo.push_back(ulCtrlTti);
        UpdateDlPfAverages(m_slicePfAvgTputDl,
                           pfEligibleUes,
                           pfScheduledServiceBytes,
                           m_phyMacConfig->GetSlotPeriod().GetSeconds(),
                           m_slicePfTimeWindow);
        RecordResourceWindow(ret);
        m_macSchedSapUser->SchedConfigInd(ret);
        return;
    }

    // compute requested num slots and TB size based on MCS and DL buffer size
    // final allocated slots may be less
    int totDlSymReq = 0;
    int totUlSymReq = 0;
    for (itUeInfo = ueInfo.begin(); itUeInfo != ueInfo.end(); itUeInfo++)
    {
        unsigned dlTbSize = 0;
        unsigned ulTbSize = 0;
        if (itUeInfo->second.m_maxDlBufSize > 0)
        {
            itUeInfo->second.m_maxDlSymbols = CalcMinTbSizeNumSym(itUeInfo->second.m_dlMcs,
                                                                  itUeInfo->second.m_maxDlBufSize,
                                                                  dlTbSize);
            itUeInfo->second.m_maxDlBufSize = dlTbSize;
            if (m_fixedTti)
            {
                itUeInfo->second.m_maxDlSymbols =
                    ceil((double)itUeInfo->second.m_maxDlSymbols / (double)m_symPerSlot) *
                    m_symPerSlot; // round up to nearest sym per TTI
            }
            totDlSymReq += itUeInfo->second.m_maxDlSymbols;
        }
        if (itUeInfo->second.m_maxUlBufSize > 0)
        {
            itUeInfo->second.m_maxUlSymbols =
                CalcMinTbSizeNumSym(itUeInfo->second.m_ulMcs,
                                    itUeInfo->second.m_maxUlBufSize + 10,
                                    ulTbSize);
            itUeInfo->second.m_maxUlBufSize = ulTbSize;
            if (m_fixedTti)
            {
                itUeInfo->second.m_maxUlSymbols =
                    ceil((double)itUeInfo->second.m_maxUlSymbols / (double)m_symPerSlot) *
                    m_symPerSlot; // round up to nearest sym per TTI
            }
            totUlSymReq += itUeInfo->second.m_maxUlSymbols;
        }
    }


    // --------------------------------------------------------------
    // Slice resource dry-run.
    //
    // No scheduling behaviour is changed here.
    // We estimate the DL symbol pool according to the scheduler's
    // existing DL/UL flow split, then calculate the ideal slice share.
    // --------------------------------------------------------------
    const uint64_t nowNs =
        static_cast<uint64_t> (Simulator::Now ().GetNanoSeconds ());

    if (nFlowsDl > 0 &&
        nFlowsTot > 0 &&
        nowNs >= 100000000ULL &&
        nowNs - m_lastSliceDryRunLogNs >= 100000000ULL)
      {
        std::map<uint32_t, uint32_t> sliceDlDemand;

        for (const auto &ueEntry : ueInfo)
          {
            const uint32_t sliceId =
                m_sliceManager.GetSliceIdForUe (ueEntry.first);

            if (sliceId != 0 &&
                ueEntry.second.m_maxDlSymbols > 0)
              {
                sliceDlDemand[sliceId] +=
                    ueEntry.second.m_maxDlSymbols;
              }
          }

        if (!sliceDlDemand.empty ())
          {
            const double dlPoolIdeal =
                static_cast<double> (symAvail) *
                static_cast<double> (nFlowsDl) /
                static_cast<double> (nFlowsTot);

            NS_LOG_UNCOND (
                "[SLICE-DRYRUN] t="
                << Simulator::Now ().GetSeconds ()
                << " symAvail=" << symAvail
                << " dlFlows=" << nFlowsDl
                << " ulFlows=" << nFlowsUl
                << " dlPoolIdeal=" << dlPoolIdeal);

            for (const auto &entry : sliceDlDemand)
              {
                const uint32_t sliceId = entry.first;
                const uint8_t target =
                    m_sliceManager.GetTargetRatio (sliceId);

                const double idealSymbols =
                    dlPoolIdeal *
                    static_cast<double> (target) / 100.0;

                NS_LOG_UNCOND (
                    "[SLICE-DRYRUN] Slice="
                    << sliceId
                    << " target=" << unsigned (target)
                    << "%"
                    << " idealSymbols=" << idealSymbols
                    << " demandSymbols=" << entry.second);
              }

            m_lastSliceDryRunLogNs = nowNs;
          }
      }

    std::map<uint16_t, struct UeSchedInfo>::iterator itUeInfoStart;
    if (m_nextRnti != 0) // start with RNTI at which the scheduler left off
    {
        itUeInfoStart = ueInfo.find(m_nextRnti);
        if (itUeInfoStart == ueInfo.end())
        {
            itUeInfoStart = ueInfo.begin();
        }
    }
    else // start with first active RNTI
    {
        itUeInfoStart = ueInfo.begin();
    }
    itUeInfo = itUeInfoStart;

    // divide OFDM symbols evenly between active UEs, which are then evenly divided between DL and
    // UL flows
    if (nFlowsTot > 0)
    {
        int remSym = totDlSymReq + totUlSymReq;
        if (remSym > symAvail)
        {
            remSym = symAvail;
        }

        int nSymPerFlow0 = remSym / nFlowsTot; // initial average symbols per non-retx flow
        if (nSymPerFlow0 == 0)                 // minimum of 1
        {
            nSymPerFlow0 = 1;
        }
        if (m_fixedTti)
        {
            nSymPerFlow0 = ceil((double)nSymPerFlow0 / (double)m_symPerSlot) *
                           m_symPerSlot; // round up to nearest sym per TTI
        }
        bool allocated = true; // someone got allocated
        while (remSym > 0 && allocated)
        {
            allocated = false; // additional symbols allocated to this RNTI in this iteration
            int nRemSymPerFlow = remSym / nFlowsTot;
            if (nRemSymPerFlow == 0)
            {
                nRemSymPerFlow = 1;
            }
            if (m_fixedTti)
            {
                nRemSymPerFlow = ceil((double)nRemSymPerFlow / (double)m_symPerSlot) *
                                 m_symPerSlot; // round up to nearest sym per TTI
            }
            while (remSym > 0)
            {
                int addSym = 0;
                // deficit = difference between requested and allocated symbols
                int deficit = itUeInfo->second.m_maxDlSymbols - itUeInfo->second.m_dlSymbols;
                NS_ASSERT(deficit >= 0);
                if (m_fixedTti)
                {
                    deficit = ceil((double)deficit / (double)m_symPerSlot) *
                              m_symPerSlot; // round up to nearest sym per TTI
                }
                if (deficit > 0 && ((itUeInfo->second.m_dlSymbols +
                                     itUeInfo->second.m_dlSymbolsRetx) <= nSymPerFlow0))
                {
                    if (deficit < nRemSymPerFlow)
                    {
                        if (deficit > remSym)
                        {
                            addSym = remSym;
                        }
                        else
                        {
                            addSym = deficit;
                            // add remaining symbols to average
                            nFlowsTot--;
                            int extra = (nRemSymPerFlow - addSym) / nFlowsTot;
                            nSymPerFlow0 += extra;   // add extra to average symbols
                            nRemSymPerFlow += extra; // add extra to average symbols
                        }
                    }
                    else
                    {
                        if (nRemSymPerFlow > remSym)
                        {
                            addSym = remSym;
                        }
                        else
                        {
                            addSym = nRemSymPerFlow;
                        }
                    }
                    allocated = true;
                }
                itUeInfo->second.m_dlSymbols += addSym;
                remSym -= addSym;
                NS_ASSERT(remSym >= 0);

                addSym = 0;
                // deficit = difference between requested and allocated symbols
                deficit = itUeInfo->second.m_maxUlSymbols - itUeInfo->second.m_ulSymbols;
                NS_ASSERT(deficit >= 0);
                if (m_fixedTti)
                {
                    deficit = ceil((double)deficit / (double)m_symPerSlot) *
                              m_symPerSlot; // round up to nearest sym per TTI
                }
                if (m_fixedTti)
                {
                    nRemSymPerFlow = ceil((double)nRemSymPerFlow / (double)m_symPerSlot) *
                                     m_symPerSlot; // round up to nearest sym per TTI
                }
                if (remSym > 0 && deficit > 0 &&
                    ((itUeInfo->second.m_ulSymbols + itUeInfo->second.m_ulSymbolsRetx) <=
                     nSymPerFlow0))
                {
                    if (deficit < nRemSymPerFlow)
                    {
                        // add remaining symbols to average
                        if (deficit > remSym)
                        {
                            addSym = remSym;
                        }
                        else
                        {
                            addSym = deficit;
                            // add remaining symbols to average
                            nFlowsTot--;
                            int extra = (nRemSymPerFlow - addSym) / nFlowsTot;
                            nSymPerFlow0 += extra;   // add extra to average symbols
                            nRemSymPerFlow += extra; // add extra to average symbols
                        }
                    }
                    else
                    {
                        if (nRemSymPerFlow > remSym)
                        {
                            addSym = remSym;
                        }
                        else
                        {
                            addSym = nRemSymPerFlow;
                        }
                        allocated = true;
                    }
                }
                itUeInfo->second.m_ulSymbols += addSym;
                remSym -= addSym;
                NS_ASSERT(remSym >= 0);

                itUeInfo++;
                if (itUeInfo == ueInfo.end())
                { // loop around to first RNTI in map
                    itUeInfo = ueInfo.begin();
                }
                if (itUeInfo == itUeInfoStart)
                { // break when looped back to initial RNTI or no symbols remain
                    break;
                }
            }
        }
    }

    // --------------------------------------------------------------
    // Slice-aware DL enforcement.
    //
    // The original scheduler has already decided how many total fresh
    // DL symbols this slot receives relative to UL traffic.  Preserve
    // that total and only redistribute the fresh DL symbols among
    // slices according to their runtime target ratios.
    //
    // HARQ retransmissions are intentionally untouched.
    // --------------------------------------------------------------
    if (!m_fixedTti && nFlowsDl > 0)
      {
        int totalDlAllocated = 0;
        bool allDlFlowsMapped = true;

        std::map<uint32_t, uint32_t> sliceDemand;
        std::map<uint32_t, uint8_t> sliceTarget;

        for (const auto &ueEntry : ueInfo)
          {
            totalDlAllocated += ueEntry.second.m_dlSymbols;

            if (ueEntry.second.m_maxDlSymbols <= 0)
              {
                continue;
              }

            const uint32_t sliceId =
                m_sliceManager.GetSliceIdForUe (ueEntry.first);
            const uint8_t target =
                m_sliceManager.GetTargetRatio (sliceId);

            if (sliceId == 0 || target == 0)
              {
                allDlFlowsMapped = false;
                continue;
              }

            sliceDemand[sliceId] +=
                ueEntry.second.m_maxDlSymbols;
            sliceTarget[sliceId] = target;
          }

        if (allDlFlowsMapped &&
            totalDlAllocated > 0 &&
            !sliceDemand.empty ())
          {
            uint32_t activeTargetSum = 0;

            for (const auto &entry : sliceDemand)
              {
                activeTargetSum += sliceTarget[entry.first];
              }

            if (activeTargetSum > 0)
              {
                // Do not bank entitlement while a slice is inactive.
                for (auto &credit : m_sliceDlCredit)
                  {
                    if (sliceDemand.find (credit.first) ==
                        sliceDemand.end ())
                      {
                        credit.second = 0.0;
                      }
                  }

                std::map<uint32_t, uint32_t> remainingDemand =
                    sliceDemand;
                std::map<uint32_t, uint32_t> sliceQuota;

                // Add this slot's ideal fractional entitlement.
                for (const auto &entry : sliceDemand)
                  {
                    const uint32_t sliceId = entry.first;

                    m_sliceDlCredit[sliceId] +=
                        static_cast<double> (totalDlAllocated) *
                        static_cast<double> (sliceTarget[sliceId]) /
                        static_cast<double> (activeTargetSum);
                  }

                // Allocate each available fresh-DL symbol to the slice
                // with the largest accumulated credit.
                for (int symbol = 0;
                     symbol < totalDlAllocated;
                     ++symbol)
                  {
                    bool found = false;
                    uint32_t bestSlice = 0;
                    double bestCredit = -1.0e30;

                    for (const auto &entry : remainingDemand)
                      {
                        const uint32_t sliceId = entry.first;

                        if (entry.second == 0)
                          {
                            continue;
                          }

                        const double credit =
                            m_sliceDlCredit[sliceId];

                        if (!found ||
                            credit > bestCredit ||
                            (credit == bestCredit &&
                             sliceId < bestSlice))
                          {
                            found = true;
                            bestSlice = sliceId;
                            bestCredit = credit;
                          }
                      }

                    if (!found)
                      {
                        break;
                      }

                    sliceQuota[bestSlice]++;
                    remainingDemand[bestSlice]--;
                    m_sliceDlCredit[bestSlice] -= 1.0;
                  }

                // If a slice could not use its entitlement, do not
                // accumulate a large future catch-up credit.
                for (const auto &entry : remainingDemand)
                  {
                    if (entry.second == 0)
                      {
                        m_sliceDlCredit[entry.first] = 0.0;
                      }
                  }

                // Remove the original per-UE fresh-DL assignment.
                for (auto &ueEntry : ueInfo)
                  {
                    if (ueEntry.second.m_maxDlSymbols > 0)
                      {
                        ueEntry.second.m_dlSymbols = 0;
                      }
                  }

                // Redistribute each slice quota among its UEs.
                // Start from the scheduler's normal rotating RNTI so
                // multiple UEs within one slice remain round-robin.
                for (auto &quotaEntry : sliceQuota)
                  {
                    const uint32_t sliceId = quotaEntry.first;
                    uint32_t symbolsLeft = quotaEntry.second;

                    while (symbolsLeft > 0)
                      {
                        bool progress = false;
                        auto cursor = itUeInfoStart;

                        do
                          {
                            if (m_sliceManager.GetSliceIdForUe (
                                    cursor->first) == sliceId &&
                                cursor->second.m_maxDlSymbols > 0 &&
                                cursor->second.m_dlSymbols <
                                    cursor->second.m_maxDlSymbols)
                              {
                                cursor->second.m_dlSymbols++;
                                symbolsLeft--;
                                progress = true;

                                if (symbolsLeft == 0)
                                  {
                                    break;
                                  }
                              }

                            ++cursor;
                            if (cursor == ueInfo.end ())
                              {
                                cursor = ueInfo.begin ();
                              }
                          }
                        while (cursor != itUeInfoStart);

                        if (!progress)
                          {
                            break;
                          }
                      }
                  }

                // Count the actual final fresh-DL OFDM symbols after
                // slice-aware redistribution. HARQ allocations are not
                // represented by these per-UE fresh-DL assignments.
                uint64_t cumulativeThisSlot = 0;

                for (const auto &ueEntry : ueInfo)
                  {
                    if (ueEntry.second.m_dlSymbols == 0)
                      {
                        continue;
                      }

                    const uint32_t sliceId =
                        m_sliceManager.GetSliceIdForUe (ueEntry.first);

                    if (sliceId == 0)
                      {
                        continue;
                      }

                    m_sliceDlCumulativeSymbols[sliceId] +=
                        ueEntry.second.m_dlSymbols;
                    cumulativeThisSlot +=
                        ueEntry.second.m_dlSymbols;
                  }

                m_sliceDlCumulativeTotal += cumulativeThisSlot;

                const uint64_t cumulativeNowNs =
                    static_cast<uint64_t> (
                        Simulator::Now ().GetNanoSeconds ());

                if (cumulativeNowNs >= 100000000ULL &&
                    cumulativeNowNs - m_lastSliceCumulativeLogNs >=
                        100000000ULL &&
                    m_sliceDlCumulativeTotal > 0)
                  {
                    NS_LOG_UNCOND (
                        "[SLICE-CUMULATIVE] t="
                        << Simulator::Now ().GetSeconds ()
                        << " totalSymbols="
                        << m_sliceDlCumulativeTotal);

                    for (const auto &entry :
                         m_sliceDlCumulativeSymbols)
                      {
                        const double share =
                            100.0 *
                            static_cast<double> (entry.second) /
                            static_cast<double> (
                                m_sliceDlCumulativeTotal);

                        NS_LOG_UNCOND (
                            "[SLICE-CUMULATIVE] Slice="
                            << entry.first
                            << " symbols="
                            << entry.second
                            << " share="
                            << share
                            << "%");
                      }

                    m_lastSliceCumulativeLogNs =
                        cumulativeNowNs;
                  }

                const uint64_t enforceNowNs =
                    static_cast<uint64_t> (
                        Simulator::Now ().GetNanoSeconds ());

                if (enforceNowNs >= 100000000ULL &&
                    enforceNowNs - m_lastSliceEnforceLogNs >=
                        100000000ULL)
                  {
                    uint32_t enforcedTotal = 0;

                    for (const auto &entry : sliceQuota)
                      {
                        enforcedTotal += entry.second;
                      }

                    NS_LOG_UNCOND (
                        "[SLICE-ENFORCE] t="
                        << Simulator::Now ().GetSeconds ()
                        << " totalDl=" << enforcedTotal
                        << " activeTargetSum=" << activeTargetSum);

                    for (const auto &entry : sliceQuota)
                      {
                        NS_LOG_UNCOND (
                            "[SLICE-ENFORCE] Slice="
                            << entry.first
                            << " target="
                            << unsigned (
                                   sliceTarget[entry.first])
                            << "%"
                            << " allocSymbols="
                            << entry.second
                            << " credit="
                            << m_sliceDlCredit[entry.first]);
                      }

                    m_lastSliceEnforceLogNs = enforceNowNs;
                  }
              }
          }
      }

    m_nextRnti = itUeInfo->first;

    std::vector<uint16_t> orderedDlRntis;
    orderedDlRntis.reserve(ueInfo.size());
    for (const auto& entry : ueInfo)
    {
        orderedDlRntis.push_back(entry.first);
    }
    const std::vector<uint16_t> rotatingDlPfOrder =
        RotateDlPfRntiOrder(orderedDlRntis, itUeInfoStart->first);

    // STAGE_C_LAYOUT_BEGIN
    // HARQ occupies time before fresh traffic. A common OFDMA DL span must
    // follow DL retransmissions, rather than restarting at the DL CTRL end.
    uint16_t sharedDlSymbols = 0;
    for (const auto& entry : ueInfo)
    {
        sharedDlSymbols += entry.second.m_dlSymbols;
    }

    // Bounded multi-slice symbol feasibility pass.  This pass is read-only
    // with respect to queues, PF history and HARQ: it evaluates exactly the
    // UE session group selected by Step 6, using existing per-slice RB budgets
    // and the production AMC/RLC validator.  It can extend the shared span only
    // into fresh symbols left after control, HARQ and fresh-UL reservations.
    // The normal per-slice PF allocator then performs the actual RB assignment.
    const uint16_t initialSharedDlSymbols = sharedDlSymbols;
    uint16_t freshDlSymbolSlack = 0;
    uint16_t sharedSymbolUplift = 0;
    bool symbolUpliftAttempted = false;
    bool symbolUpliftAccepted = false;
    std::string symbolUpliftReason = "not_evaluated";
    std::map<uint32_t, std::map<uint16_t, uint32_t>>
        plannedDlRbShares;
    if (!m_fixedTti && sharedDlSymbols > 0)
    {
        uint16_t freshUlSymbols = 0;
        for (const auto& entry : ueInfo)
        {
            freshUlSymbols += entry.second.m_ulSymbols;
        }
        const uint16_t idleFreshSymbols = RemainingFreshDlSymbolSlack(
            symAvail, sharedDlSymbols, freshUlSymbols);
        freshDlSymbolSlack = idleFreshSymbols;
        if (idleFreshSymbols > 0)
        {
            const uint64_t slotNs = static_cast<uint64_t>(
                m_phyMacConfig->GetSlotPeriod().GetNanoSeconds());
            if (slotNs > 0)
            {
                const uint64_t epoch = static_cast<uint64_t>(
                    Simulator::Now().GetNanoSeconds()) / slotNs;
                std::map<uint16_t, std::map<uint32_t, std::vector<RlcPduInfo>>>
                    sessionGroups;
                std::map<uint16_t, std::pair<uint32_t, std::vector<RlcPduInfo>>>
                    selectedSessions;
                std::map<uint16_t, uint32_t> selectedSliceByRnti;
                std::set<uint32_t> activeSlices;

                for (const auto& entry : ueInfo)
                {
                    if (entry.second.m_maxDlSymbols == 0 ||
                        entry.second.m_rlcPduInfo.empty())
                    {
                        continue;
                    }
                    for (const auto& pdu : entry.second.m_rlcPduInfo)
                    {
                        uint32_t sid = m_sliceManager.GetSliceIdForFlow(
                            entry.first, pdu.m_lcid);
                        if (sid == 0)
                        {
                            sid = m_sliceManager.GetSliceIdForUe(entry.first);
                        }
                        sessionGroups[entry.first][sid].push_back(pdu);
                        // Match the production RRM's activity definition:
                        // any queued flow with a nonzero target makes its
                        // slice active for the frequency-budget calculation,
                        // even if UE rotation selects another session group
                        // for this particular DCI.
                        if (sid != 0 && GetSliceTargetRatio(sid) != 0)
                        {
                            activeSlices.insert(sid);
                        }
                    }
                    // The grant score below considers only UEs that received
                    // first-pass fresh-DL symbols. A UE with no DCI candidate
                    // still affects active-slice budgets above, as it does in
                    // the actual RRM path.
                    if (entry.second.m_dlSymbols == 0)
                    {
                        continue;
                    }
                    const auto& groups = sessionGroups.at(entry.first);
                    auto selected = groups.begin();
                    std::advance(selected,
                        (epoch + entry.first - 1) % groups.size());
                    if (selected->first == 0 ||
                        GetSliceTargetRatio(selected->first) == 0)
                    {
                        continue;
                    }
                    selectedSessions[entry.first] =
                        {selected->first, selected->second};
                    selectedSliceByRnti[entry.first] = selected->first;
                }

                // Reproduce the existing budget formula for the selected
                // session groups. Dedicated reservations remain unavailable;
                // active minimums are protected and target weights distribute
                // only the remaining pool, never beyond maxRatio.
                std::map<uint32_t, uint32_t> budgets;
                std::map<uint32_t, uint32_t> maximums;
                std::map<uint32_t, double> ideals;
                const uint32_t totalRb = m_phyMacConfig->GetNumRb();
                uint32_t idleDedicated = 0;
                uint32_t activeTargetSum = 0;
                for (const auto sid : activeSlices)
                {
                    activeTargetSum += m_sliceManager.GetTargetRatio(sid);
                }
                for (const auto& item : m_sliceManager.GetPolicies())
                {
                    const uint32_t sid = item.first;
                    const auto& policy = item.second;
                    const uint32_t dedicated =
                        totalRb * static_cast<uint32_t>(policy.dedicatedRatio) / 100;
                    const uint32_t minimum =
                        totalRb * static_cast<uint32_t>(policy.minRatio) / 100;
                    maximums[sid] =
                        totalRb * static_cast<uint32_t>(policy.maxRatio) / 100;
                    if (activeSlices.count(sid))
                    {
                        budgets[sid] = minimum;
                    }
                    else
                    {
                        budgets[sid] = dedicated;
                        idleDedicated += dedicated;
                    }
                }
                uint32_t activeMinimum = 0;
                const uint32_t activePool = idleDedicated <= totalRb
                    ? totalRb - idleDedicated : 0;
                for (const auto sid : activeSlices)
                {
                    activeMinimum += budgets[sid];
                    ideals[sid] = activeTargetSum
                        ? static_cast<double>(activePool) *
                              m_sliceManager.GetTargetRatio(sid) /
                              activeTargetSum
                        : 0.0;
                }
                if (activeSlices.empty() || selectedSessions.empty())
                {
                    symbolUpliftReason = "no_selected_active_slice_ue";
                }
                else if (idleDedicated > totalRb || activeMinimum > activePool)
                {
                    symbolUpliftReason = "slice_minima_exceed_available_pool";
                }
                else
                {
                    uint32_t used = idleDedicated + activeMinimum;
                    while (used < totalRb)
                    {
                        bool found = false;
                        uint32_t best = 0;
                        double deficit = -1.0e30;
                        for (const auto sid : activeSlices)
                        {
                            if (budgets[sid] >= maximums[sid]) continue;
                            const double candidate = ideals[sid] - budgets[sid];
                            if (!found || candidate > deficit ||
                                (candidate == deficit && sid < best))
                            {
                                found = true;
                                best = sid;
                                deficit = candidate;
                            }
                        }
                        if (!found) break;
                        ++budgets[best];
                        ++used;
                    }

                    // Score a candidate span using the same per-slice steps as
                    // the final allocator: exact AMC/RLC minima and demand
                    // caps, rotating candidate order, weighted proposal, then
                    // PF-ranked feasible residual RB recovery. This makes the
                    // shared-span choice account for competing UEs rather
                    // than allowing one UE to stand in for its whole slice.
                    // A given candidate tuple is inspected repeatedly by the
                    // minimum, demand-cap and PF-marginal calculations. Cache
                    // the pure AMC/RLC result for this scheduler invocation.
                    std::map<std::tuple<uint16_t, uint16_t, uint32_t>, uint64_t>
                        candidateServiceBytes;
                    std::map<std::pair<uint16_t, uint32_t>,
                             std::map<uint16_t, uint32_t>>
                        sharesBySpanAndSlice;
                    auto preparedBytes = [&](uint16_t rnti,
                                             uint16_t span,
                                             uint32_t rb) -> uint64_t
                    {
                        if (rb == 0) return 0;
                        const auto key = std::make_tuple(rnti, span, rb);
                        auto cached = candidateServiceBytes.find(key);
                        if (cached != candidateServiceBytes.end())
                            return cached->second;
                        auto planned = selectedSessions.at(rnti).second;
                        const uint32_t tb = m_amc->CalculateTbSize(
                            ueInfo.at(rnti).m_dlMcs, span, rb);
                        if (!PrepareDlRlcGrant(tb, m_subHdrSize,
                                               m_rlcHdrSize, planned))
                        {
                            candidateServiceBytes.emplace(key, 0);
                            return 0;
                        }
                        uint64_t bytes = 0;
                        for (const auto& pdu : planned) bytes += pdu.m_size;
                        candidateServiceBytes.emplace(key, bytes);
                        return bytes;
                    };

                    auto sliceService = [&](uint32_t sid, uint16_t span)
                    {
                        std::vector<uint16_t> candidates;
                        std::map<uint16_t, uint32_t> minimumRb;
                        std::map<uint16_t, uint32_t> usefulMaximumRb;
                        std::map<uint16_t, double> weights;
                        std::map<uint16_t, double> referenceRates;
                        std::map<uint16_t, uint32_t> shares;
                        const double slotSeconds =
                            m_phyMacConfig->GetSlotPeriod().GetSeconds();
                        if (slotSeconds <= 0.0 || budgets[sid] == 0)
                            return 0.0;

                        candidates = FilterDlPfSliceCandidates(
                            rotatingDlPfOrder, selectedSliceByRnti, sid);
                        for (const auto rnti : candidates)
                        {
                            const auto& candidate = selectedSessions.at(rnti);
                            minimumRb[rnti] = 0;
                            usefulMaximumRb[rnti] = 0;
                            shares[rnti] = 0;
                            uint64_t queued = 0;
                            for (const auto& pdu : candidate.second)
                                queued += pdu.m_size;
                            for (uint32_t rb = 1; rb <= budgets[sid]; ++rb)
                            {
                                const uint64_t served =
                                    preparedBytes(rnti, span, rb);
                                if (!served) continue;
                                if (!minimumRb[rnti]) minimumRb[rnti] = rb;
                                usefulMaximumRb[rnti] = rb;
                                if (served >= queued) break;
                            }
                            const uint64_t minBytes = minimumRb[rnti]
                                ? preparedBytes(rnti, span, minimumRb[rnti]) : 0;
                            const double minimumRate =
                                static_cast<double>(minBytes) * 8.0 / slotSeconds;
                            const double history = m_slicePfAvgTputDl[rnti];
                            referenceRates[rnti] = minimumRate;
                            weights[rnti] = history > 1e-9
                                ? std::max(minimumRate / history, 1e-9) : 1.0;
                        }
                        if (candidates.empty()) return 0.0;

                        const uint32_t baseRb =
                            budgets[sid] >= candidates.size() ? 1 : 0;
                        const uint32_t proposalRb =
                            budgets[sid] - baseRb * candidates.size();
                        double weightSum = 0.0;
                        for (const auto rnti : candidates) weightSum += weights[rnti];
                        uint32_t assignedExtra = 0;
                        std::vector<std::pair<double, uint16_t>> fractional;
                        for (const auto rnti : candidates)
                        {
                            const double exact = weightSum > 0.0
                                ? proposalRb * weights[rnti] / weightSum : 0.0;
                            const uint32_t whole =
                                static_cast<uint32_t>(std::floor(exact));
                            shares[rnti] = baseRb + whole;
                            assignedExtra += whole;
                            fractional.push_back({exact - whole, rnti});
                        }
                        std::stable_sort(fractional.begin(), fractional.end(),
                            [](const auto& a, const auto& b) {
                                return a.first > b.first;
                            });
                        for (uint32_t i = 0; i < proposalRb - assignedExtra; ++i)
                            shares[fractional[i % fractional.size()].second]++;

                        auto marginal = [&](uint16_t rnti, uint32_t currentRb) {
                            const uint64_t current = preparedBytes(rnti, span, currentRb);
                            const uint64_t next = preparedBytes(rnti, span, currentRb + 1);
                            if (!next || next <= current) return 0.0;
                            const double deltaRate =
                                (next - current) * 8.0 / slotSeconds;
                            const double history = m_slicePfAvgTputDl[rnti];
                            return deltaRate / std::max(
                                std::max(history, referenceRates[rnti]), 1e-9);
                        };
                        AllocateFeasibleDlRbShares(candidates, minimumRb,
                            usefulMaximumRb, weights, budgets[sid], shares, marginal);

                        sharesBySpanAndSlice[{span, sid}] = shares;

                        double pfService = 0.0;
                        for (const auto rnti : candidates)
                        {
                            const uint64_t served =
                                preparedBytes(rnti, span, shares[rnti]);
                            if (!served) continue;
                            const double rate = served * 8.0 / slotSeconds;
                            const double history = m_slicePfAvgTputDl[rnti];
                            pfService += rate / std::max(
                                std::max(history, referenceRates[rnti]), 1e-9);
                        }
                        return pfService;
                    };
                    const uint16_t maxSpan = sharedDlSymbols + idleFreshSymbols;
                    symbolUpliftAttempted = true;
                    const uint16_t bestSpan = SelectSharedDlSymbolSpan(
                        sharedDlSymbols, maxSpan, activeSlices, sliceService);
                    sharedSymbolUplift = bestSpan - sharedDlSymbols;
                    symbolUpliftAccepted = sharedSymbolUplift > 0;
                    symbolUpliftReason = symbolUpliftAccepted
                        ? "pf_score_improved_without_slice_regression"
                        : "no_feasible_pf_score_gain_without_slice_regression";
                    for (const auto sid : activeSlices)
                    {
                        const auto shares = sharesBySpanAndSlice.find(
                            {bestSpan, sid});
                        if (shares != sharesBySpanAndSlice.end())
                        {
                            plannedDlRbShares[sid] = shares->second;
                        }
                    }
                }
            }
            else
            {
                symbolUpliftReason = "invalid_slot_period";
            }
        }
        else
        {
            symbolUpliftReason = "no_fresh_dl_symbol_slack";
        }
    }
    else if (m_fixedTti)
    {
        symbolUpliftReason = "fixed_tti_mode";
    }
    else
    {
        symbolUpliftReason = "no_initial_shared_dl_symbols";
    }

    // Emit bounded planner decisions, plus a small number of state transitions
    // so a rare accepted uplift is visible without logging every scheduler tick.
    {
        static std::map<std::string, uint64_t> decisionCounts;
        static std::map<std::string, uint32_t> transitionCounts;
        static std::map<std::string, std::string> lastStates;
        const std::string key = std::to_string(m_telemetryRunId) + ":" +
            std::to_string(m_telemetryCellId);
        const uint64_t count = ++decisionCounts[key];
        const std::string state =
            std::to_string(symbolUpliftAttempted) + ":" +
            std::to_string(symbolUpliftAccepted) + ":" + symbolUpliftReason;
        const bool changed = lastStates[key] != state;
        bool logDecision = count <= 8 || count % 1000 == 0;
        if (changed && transitionCounts[key] < 8)
        {
            logDecision = true;
            ++transitionCounts[key];
        }
        lastStates[key] = state;
        if (logDecision)
        {
            std::ostringstream shares;
            bool firstSlice = true;
            for (const auto& slice : plannedDlRbShares)
            {
                if (!firstSlice) shares << ";";
                firstSlice = false;
                shares << slice.first << ":";
                bool firstUe = true;
                for (const auto& ue : slice.second)
                {
                    if (!firstUe) shares << ",";
                    firstUe = false;
                    shares << ue.first << "=" << ue.second;
                }
            }
            NS_LOG_UNCOND("[DL-SYMBOL-PLAN] run_id=" << m_telemetryRunId
                << " cell_id=" << m_telemetryCellId
                << " sim_time_ns=" << Simulator::Now().GetNanoSeconds()
                << " initial_shared_dl_symbols=" << initialSharedDlSymbols
                << " fresh_dl_slack_symbols=" << freshDlSymbolSlack
                << " selected_shared_dl_symbols="
                << (initialSharedDlSymbols + sharedSymbolUplift)
                << " uplift_attempted=" << symbolUpliftAttempted
                << " uplift_accepted=" << symbolUpliftAccepted
                << " rejection_reason=" << symbolUpliftReason
                << " planned_rb_shares=" << shares.str()
                << " decision_count=" << count);
        }
    }
    sharedDlSymbols += sharedSymbolUplift;

    uint16_t freshDlStart = m_phyMacConfig->GetDlCtrlSymbols();
    for (const auto& alloc : ret.m_slotAllocInfo.m_ttiAllocInfo)
    {
        if (alloc.m_ttiType != TtiAllocInfo::CTRL &&
            alloc.m_tddMode == TtiAllocInfo::DL_slotAllocInfo)
        {
            freshDlStart = std::max<uint16_t>(freshDlStart,
                alloc.m_dci.m_symStart + alloc.m_dci.m_numSym);
        }
    }
    // Keep DL before UL: move the already reserved UL HARQ span once, not
    // once per frequency-multiplexed DL grant. Keep the HARQ DCI in sync.
    for (auto& alloc : ret.m_slotAllocInfo.m_ttiAllocInfo)
    {
        if (alloc.m_ttiType != TtiAllocInfo::CTRL &&
            alloc.m_tddMode == TtiAllocInfo::UL_slotAllocInfo)
        {
            const uint16_t shiftedStart = alloc.m_dci.m_symStart + sharedDlSymbols;
            NS_ABORT_MSG_IF(shiftedStart + alloc.m_dci.m_numSym >
                m_phyMacConfig->GetSymbPerSlot() - m_phyMacConfig->GetUlCtrlSymbols(),
                "UL HARQ plus fresh DL exceeds slot");
            alloc.m_dci.m_symStart = shiftedStart;
            m_ulHarqProcessesDciInfoMap.at(alloc.m_dci.m_rnti)
                .at(alloc.m_dci.m_harqProcess) = alloc.m_dci;
        }
    }
    const uint16_t freshUlStart = symIdx + sharedDlSymbols;
    NS_ABORT_MSG_IF(freshUlStart >
        m_phyMacConfig->GetSymbPerSlot() - m_phyMacConfig->GetUlCtrlSymbols(),
        "HARQ plus fresh DL exceeds slot");
    symIdx = freshUlStart;
    // STAGE_C_LAYOUT_END

    if (sharedDlSymbols && freshDlStart > m_phyMacConfig->GetDlCtrlSymbols())
    {
        static uint32_t layoutLogs = 0;
        if (layoutLogs++ < 10)
        {
            NS_LOG_UNCOND("[SLOT-LAYOUT] t=" << Simulator::Now().GetSeconds()
                << " freshDlStart=" << freshDlStart
                << " sharedDlSymbols=" << sharedDlSymbols
                << " freshUlStart=" << freshUlStart);
        }
    }

    // create DCI elements and assign symbol indices
    // such that all DL slots are contiguous (at beginning of subframe)
    // and all UL slots are contiguous (at end of subframe)
    itUeInfo = itUeInfoStart;

    // ulSymIdx -= totUlSymActual; // symbols reserved for control at end of subframe before UL ctrl
    NS_ASSERT(symIdx > 0); // Should be at least 1, as the DL CTRL TTI at the beginning of the slot
                           // should have been scheduled already
    std::map<uint16_t, DlRlcFeasibilityTrace> dlFeasibilityTraces;
    do
    {
        UeSchedInfo& ueSchedInfo = itUeInfo->second;
        if (ueSchedInfo.m_dlSymbols > 0)
        {
            // Step 6 / ORANSlice-style same-UE multi-PDU handling:
            //
            // A UE may have active LCIDs belonging to multiple slices,
            // but only one of those slices is selected for this UE in
            // the current scheduling slot.  Active slices are rotated
            // across successive slots.  This preserves one DCI/TB per
            // RNTI while keeping all PDU-session queues active.
            const std::vector<RlcPduInfo> originalDlRlcPduInfo =
                ueSchedInfo.m_rlcPduInfo;

            std::map<uint32_t, std::vector<RlcPduInfo>>
                dlSliceGroups;

            for (const auto& rlcPdu : originalDlRlcPduInfo)
            {
                uint32_t flowSlice =
                    m_sliceManager.GetSliceIdForFlow(
                        itUeInfo->first,
                        rlcPdu.m_lcid);

                if (flowSlice == 0)
                {
                    flowSlice =
                        m_sliceManager.GetSliceIdForUe(
                            itUeInfo->first);
                }

                dlSliceGroups[flowSlice].push_back(rlcPdu);
            }

            NS_ABORT_MSG_IF(
                dlSliceGroups.empty(),
                "DL scheduling has symbols but no RLC PDU group");

            const uint64_t slotPeriodNs =
                static_cast<uint64_t>(
                    m_phyMacConfig->GetSlotPeriod().GetNanoSeconds());

            NS_ABORT_MSG_IF(
                slotPeriodNs == 0,
                "Step6 slice selection requires non-zero slot period");

            const uint64_t selectionEpoch =
                static_cast<uint64_t>(
                    Simulator::Now().GetNanoSeconds()) /
                slotPeriodNs;

            const uint32_t selectedGroupIndex =
                static_cast<uint32_t>(
                    (selectionEpoch + itUeInfo->first - 1) %
                    dlSliceGroups.size());

            auto selectedGroupIt = dlSliceGroups.begin();

            for (uint32_t groupIndex = 0;
                 groupIndex < selectedGroupIndex;
                 ++groupIndex)
            {
                ++selectedGroupIt;
            }

            const uint32_t forcedDlSliceId =
                selectedGroupIt->first;

            ueSchedInfo.m_rlcPduInfo =
                selectedGroupIt->second;

            DciInfoElementTdma dci;
            dci.m_rnti = itUeInfo->first;
            dci.m_format = 0;

            // 2D/OFDMA validation:
            // active DL slices use the same OFDM-symbol interval;
            // slice separation is performed in frequency via m_rbBitmap.
            NS_ASSERT(sharedDlSymbols > 0);
            dci.m_symStart = freshDlStart;
            dci.m_numSym = sharedDlSymbols;
            dci.m_ndi = 1;
            dci.m_mcs = ueSchedInfo.m_dlMcs;

            // --------------------------------------------------------------
            // Slice-aware frequency-domain allocation with bounded target
            // semantics.
            //
            // TargetRatio     : desired proportional share among active slices
            // MinRatio        : lower bound while active
            // MaxRatio        : upper bound while active
            // DedicatedRatio  : exclusive reservation even while idle
            // --------------------------------------------------------------
            dci.m_rbBitmap.clear();

            const uint32_t totalRb = m_phyMacConfig->GetNumRb();

            auto resolveDlSlice =
                [this](uint16_t rnti,
                       const UeSchedInfo& schedInfo) -> uint32_t
                {
                    uint32_t resolvedSlice = 0;

                    for (const auto& rlcPdu :
                         schedInfo.m_rlcPduInfo)
                    {
                        if (rlcPdu.m_lcid < 3)
                        {
                            continue;
                        }

                        const uint32_t flowSlice =
                            m_sliceManager.GetSliceIdForFlow(
                                rnti,
                                rlcPdu.m_lcid);

                        if (flowSlice == 0)
                        {
                            continue;
                        }

                        NS_ABORT_MSG_IF(
                            resolvedSlice != 0 &&
                            resolvedSlice != flowSlice,
                            "Step6: same RNTI has simultaneous "
                            "active LCIDs from different slices; "
                            "per-flow DCI split required");

                        resolvedSlice = flowSlice;
                    }

                    if (resolvedSlice != 0)
                    {
                        return resolvedSlice;
                    }

                    return m_sliceManager.GetSliceIdForUe(rnti);
                };

            const uint32_t resolvedGroupSlice =
                resolveDlSlice(
                    dci.m_rnti,
                    ueSchedInfo);

            NS_ABORT_MSG_IF(
                resolvedGroupSlice != forcedDlSliceId,
                "Step6: grouped RLC PDUs resolved to unexpected slice");

            const uint32_t sliceId =
                forcedDlSliceId;

            if (sliceId != 0)
            {
                std::map<uint32_t, bool> activeSlices;
                uint32_t activeTargetSum = 0;

                // 1. Detect active slices.
                for (const auto& ueEntry : ueInfo)
                {
                    if (ueEntry.second.m_maxDlSymbols <= 0)
                    {
                        continue;
                    }

                    const std::vector<RlcPduInfo>&
                        activeRlcPdus =
                            (ueEntry.first == itUeInfo->first)
                                ? originalDlRlcPduInfo
                                : ueEntry.second.m_rlcPduInfo;

                    bool foundFlowSlice = false;

                    for (const auto& activePdu :
                         activeRlcPdus)
                    {
                        uint32_t sid =
                            m_sliceManager.GetSliceIdForFlow(
                                ueEntry.first,
                                activePdu.m_lcid);

                        if (sid == 0)
                        {
                            sid =
                                m_sliceManager.GetSliceIdForUe(
                                    ueEntry.first);
                        }

                        if (sid == 0 ||
                            m_sliceManager.GetTargetRatio(sid) == 0)
                        {
                            continue;
                        }

                        activeSlices[sid] = true;
                        foundFlowSlice = true;
                    }

                    if (!foundFlowSlice)
                    {
                        const uint32_t sid =
                            m_sliceManager.GetSliceIdForUe(
                                ueEntry.first);

                        if (sid != 0 &&
                            m_sliceManager.GetTargetRatio(sid) != 0)
                        {
                            activeSlices[sid] = true;
                        }
                    }
                }

                for (const auto& policyEntry :
                     m_sliceManager.GetPolicies())
                {
                    const uint32_t sid = policyEntry.first;

                    if (activeSlices.find(sid) ==
                        activeSlices.end())
                    {
                        continue;
                    }

                    activeTargetSum +=
                        m_sliceManager.GetTargetRatio(sid);
                }

                std::map<uint32_t, uint32_t> sliceBudget;
                std::map<uint32_t, uint32_t> sliceMinRb;
                std::map<uint32_t, uint32_t> sliceMaxRb;
                std::map<uint32_t, double> sliceIdealRb;

                uint32_t idleDedicatedRb = 0;

                // 2. Reserve DedicatedRatio only for idle slices.
                for (const auto& policyEntry :
                     m_sliceManager.GetPolicies())
                {
                    const uint32_t sid = policyEntry.first;
                    const MmWaveSlicePolicy& policy =
                        policyEntry.second;

                    const uint32_t dedicatedRb =
                        (totalRb *
                         static_cast<uint32_t>(
                             policy.dedicatedRatio)) / 100;

                    const uint32_t minRb =
                        (totalRb *
                         static_cast<uint32_t>(
                             policy.minRatio)) / 100;

                    const uint32_t maxRb =
                        (totalRb *
                         static_cast<uint32_t>(
                             policy.maxRatio)) / 100;

                    sliceMinRb[sid] = minRb;
                    sliceMaxRb[sid] = maxRb;

                    if (activeSlices.find(sid) ==
                        activeSlices.end())
                    {
                        sliceBudget[sid] = dedicatedRb;
                        idleDedicatedRb += dedicatedRb;
                    }
                    else
                    {
                        sliceBudget[sid] = minRb;
                    }
                }

                NS_ASSERT_MSG(
                    idleDedicatedRb <= totalRb,
                    "Idle DedicatedRatio reservation exceeds total RBs");

                const uint32_t activePool =
                    totalRb - idleDedicatedRb;

                uint32_t activeMinSum = 0;

                for (const auto& policyEntry :
                     m_sliceManager.GetPolicies())
                {
                    const uint32_t sid = policyEntry.first;

                    if (activeSlices.find(sid) !=
                        activeSlices.end())
                    {
                        activeMinSum += sliceBudget[sid];
                    }
                }

                NS_ASSERT_MSG(
                    activeMinSum <= activePool,
                    "Active MinRatio guarantees exceed available RB pool");

                // 3. Compute each active slice's proportional target
                // inside the currently shareable active pool.
                if (activeTargetSum > 0)
                {
                    for (const auto& policyEntry :
                         m_sliceManager.GetPolicies())
                    {
                        const uint32_t sid =
                            policyEntry.first;

                        if (activeSlices.find(sid) ==
                            activeSlices.end())
                        {
                            continue;
                        }

                        sliceIdealRb[sid] =
                            static_cast<double>(activePool) *
                            static_cast<double>(
                                m_sliceManager.GetTargetRatio(
                                    sid)) /
                            static_cast<double>(
                                activeTargetSum);
                    }
                }

                uint32_t usedRb = idleDedicatedRb;

                for (const auto& policyEntry :
                     m_sliceManager.GetPolicies())
                {
                    const uint32_t sid = policyEntry.first;

                    if (activeSlices.find(sid) !=
                        activeSlices.end())
                    {
                        usedRb += sliceBudget[sid];
                    }
                }

                uint32_t remainingRb =
                    totalRb - usedRb;

                // 4. Allocate one RB at a time to the active slice
                // with the largest deficit from its proportional ideal.
                // Min is already protected; Max is never exceeded.
                while (remainingRb > 0)
                {
                    bool found = false;
                    uint32_t bestSlice = 0;
                    double bestDeficit = -1.0e30;

                    for (const auto& policyEntry :
                         m_sliceManager.GetPolicies())
                    {
                        const uint32_t sid =
                            policyEntry.first;

                        if (activeSlices.find(sid) ==
                            activeSlices.end())
                        {
                            continue;
                        }

                        if (sliceBudget[sid] >=
                            sliceMaxRb[sid])
                        {
                            continue;
                        }

                        const double deficit =
                            sliceIdealRb[sid] -
                            static_cast<double>(
                                sliceBudget[sid]);

                        if (!found ||
                            deficit > bestDeficit ||
                            (deficit == bestDeficit &&
                             sid < bestSlice))
                        {
                            found = true;
                            bestSlice = sid;
                            bestDeficit = deficit;
                        }
                    }

                    if (!found)
                    {
                        // All active slices reached MaxRatio.
                        break;
                    }

                    sliceBudget[bestSlice]++;
                    remainingRb--;
                }

                // 5. Convert budgets to contiguous RB ranges.
                // Idle dedicated reservations remain physical holes
                // unavailable to active slices.
                uint32_t rbCursor = 0;
                uint32_t rbStart = 0;
                uint32_t rbEnd = 0;

                for (const auto& policyEntry :
                     m_sliceManager.GetPolicies())
                {
                    const uint32_t sid = policyEntry.first;
                    const uint32_t budget =
                        sliceBudget[sid];

                    if (sid == sliceId)
                    {
                        rbStart = rbCursor;
                        rbEnd =
                            std::min(rbCursor + budget,
                                     totalRb);
                        break;
                    }

                    rbCursor += budget;
                }

                if (activeSlices.find(sliceId) !=
                    activeSlices.end())
                {
                    // ------------------------------------------------------
                    // Intra-slice proportional-fair PRB allocation.
                    //
                    // Inter-slice RRM has already assigned [rbStart, rbEnd)
                    // to this slice.  PF operates ONLY inside that range.
                    //
                    // Initial admission uses the feasible minimum-TB rate over
                    // the UE's historical average. Residual RBs are selected by
                    // recalculated marginal AMC/RLC service over that average.
                    // PF history is updated once after the whole slot decision.
                    // ------------------------------------------------------

                    const uint64_t pfNowNs =
                        static_cast<uint64_t>(
                            Simulator::Now().GetNanoSeconds());

                    // One PF decision per scheduler invocation.  Subsequent
                    // DCIs belonging to the same slice reuse this decision.
                    if (m_slicePfCacheTimeNs != pfNowNs)
                    {
                        m_slicePfRbCache.clear();
                        m_slicePfMetricCache.clear();
                        m_slicePfCacheTimeNs = pfNowNs;
                    }

                    if (m_slicePfRbCache.find(sliceId) ==
                        m_slicePfRbCache.end())
                    {
                        std::vector<uint16_t> activeSliceUes;
                        std::map<uint16_t, std::vector<RlcPduInfo>> selectedEntries;
                        std::map<uint16_t, uint32_t> finalSelectedSliceByRnti;

                        // Use the same rotated RNTI ordering as the shared-span
                        // planner, then apply the unchanged per-UE session rule.
                        for (const auto rnti : rotatingDlPfOrder)
                        {
                            const auto pfCursor = ueInfo.find(rnti);
                            NS_ASSERT_MSG(pfCursor != ueInfo.end(),
                                          "Rotating PF RNTI missing from UE map");
                            const auto& pfRlcPdus = (rnti == itUeInfo->first)
                                ? originalDlRlcPduInfo : pfCursor->second.m_rlcPduInfo;
                            std::map<uint32_t, std::vector<RlcPduInfo>> groups;
                            for (const auto& pdu : pfRlcPdus)
                            {
                                uint32_t group = m_sliceManager.GetSliceIdForFlow(rnti, pdu.m_lcid);
                                if (!group) group = m_sliceManager.GetSliceIdForUe(rnti);
                                groups[group].push_back(pdu);
                            }
                            // Match the actual per-UE multi-session slice rotation.
                            // A pending LCID in another slice is not a grant candidate.
                            if (!groups.empty() && pfCursor->second.m_dlSymbols > 0)
                            {
                                auto selected = groups.begin();
                                std::advance(selected, (selectionEpoch + rnti - 1) % groups.size());
                                if (selected->first == sliceId)
                                {
                                    finalSelectedSliceByRnti[rnti] = selected->first;
                                    selectedEntries[rnti] = selected->second;
                                }
                            }
                        }
                        activeSliceUes = FilterDlPfSliceCandidates(
                            rotatingDlPfOrder, finalSelectedSliceByRnti, sliceId);

                        NS_ASSERT_MSG(
                            !activeSliceUes.empty(),
                            "Active slice has no active UE");

                        const uint32_t sliceNumRb =
                            rbEnd - rbStart;

                        std::map<uint16_t, uint32_t> ueRbCount;
                        std::map<uint16_t, double> pfWeight;
                        std::map<uint16_t, double> pfReferenceRate;
                        std::map<uint16_t, uint32_t> minimumRb;
                        std::map<uint16_t, uint32_t> usefulMaximumRb;
                        const double slotSeconds =
                            m_phyMacConfig->GetSlotPeriod().GetSeconds();

                        auto preparedServiceBytes =
                            [this, &selectedEntries, &ueInfo, &dci](uint16_t rnti,
                                                                      uint32_t rb)
                            {
                                auto entries = selectedEntries.at(rnti);
                                const uint32_t tbBytes = m_amc->CalculateTbSize(
                                    ueInfo.at(rnti).m_dlMcs, dci.m_numSym, rb);
                                if (!PrepareDlRlcGrant(
                                        tbBytes, m_subHdrSize, m_rlcHdrSize, entries))
                                    return uint64_t{0};
                                uint64_t bytes = 0;
                                for (const auto& entry : entries) bytes += entry.m_size;
                                return bytes;
                            };

                        // Derive both feasibility and demand saturation from
                        // the final shared symbol span, actual PC2 AMC, and the
                        // exact selected RLC entries used by the commit guard.
                        for (const auto rnti : activeSliceUes)
                        {
                            NS_ASSERT_MSG(ueInfo.find(rnti) != ueInfo.end(),
                                          "PF UE missing from scheduler UE map");
                            ueRbCount[rnti] = 0;
                            minimumRb[rnti] = 0;
                            usefulMaximumRb[rnti] = 0;
                            uint64_t queuedBytes = 0;
                            for (const auto& entry : selectedEntries.at(rnti))
                                queuedBytes += entry.m_size;
                            auto& trace = dlFeasibilityTraces[rnti];
                            trace.sharedSymbols = dci.m_numSym;
                            trace.policyMinRb = sliceMinRb[sliceId];
                            trace.policyMaxRb = sliceMaxRb[sliceId];
                            trace.budgetRb = sliceBudget[sliceId];
                            trace.rangeStartRb = rbStart;
                            trace.rangeEndRb = rbEnd;
                            trace.queuedBytes = queuedBytes;
                            std::ostringstream candidateChecks;
                            for (uint32_t rb = 1; rb <= sliceNumRb; ++rb)
                            {
                                auto entries = selectedEntries.at(rnti);
                                const uint32_t tbBytes = m_amc->CalculateTbSize(
                                    ueInfo.at(rnti).m_dlMcs, dci.m_numSym, rb);
                                DlRlcGrantRejectReason rejectReason;
                                const bool feasible = PrepareDlRlcGrant(
                                    tbBytes, m_subHdrSize, m_rlcHdrSize, entries,
                                    &rejectReason);
                                candidateChecks << rb << ":tb=" << tbBytes << ":"
                                    << (feasible ? "feasible" :
                                        DlRlcGrantRejectReasonName(rejectReason)) << ";";
                                uint64_t served = 0;
                                if (feasible)
                                    for (const auto& entry : entries) served += entry.m_size;
                                if (!served) continue;
                                if (!minimumRb[rnti]) minimumRb[rnti] = rb;
                                usefulMaximumRb[rnti] = rb;
                                if (served >= queuedBytes) break;
                            }
                            trace.candidates = candidateChecks.str();
                            trace.minimumFeasibleRb = minimumRb[rnti];
                            trace.usefulMaximumRb = usefulMaximumRb[rnti];
                            const double minRate = minimumRb[rnti]
                                ? preparedServiceBytes(rnti, minimumRb[rnti]) * 8.0 / slotSeconds
                                : 0.0;
                            const double history = m_slicePfAvgTputDl[rnti];
                            pfReferenceRate[rnti] = minRate;
                            // Cold UEs use the existing neutral admission priority;
                            // experienced UEs use feasible rate divided by history.
                            pfWeight[rnti] = history > 1e-9
                                ? std::max(minRate / history, 1e-9) : 1.0;
                            m_slicePfMetricCache[sliceId][rnti] = pfWeight[rnti];
                        }

                        // Preserve the existing weighted proposal when all
                        // candidates fit the one-RB floor. If there are more
                        // eligible UEs than RBs, apportion the full budget by
                        // weight; waiting UEs receive an empty cached grant.
                        const uint32_t baseRb =
                            sliceNumRb >= activeSliceUes.size() ? 1 : 0;
                        const uint32_t proposalRb =
                            sliceNumRb - baseRb * activeSliceUes.size();
                        double weightSum = 0.0;
                        for (const auto rnti : activeSliceUes) weightSum += pfWeight[rnti];
                        std::vector<std::pair<double, uint16_t>> fractional;
                        uint32_t assignedExtra = 0;
                        for (const auto rnti : activeSliceUes)
                        {
                            const double exact = weightSum > 0.0
                                ? proposalRb * pfWeight[rnti] / weightSum : 0.0;
                            const uint32_t whole = static_cast<uint32_t>(std::floor(exact));
                            ueRbCount[rnti] = baseRb + whole;
                            assignedExtra += whole;
                            fractional.push_back({exact - whole, rnti});
                        }
                        std::stable_sort(fractional.begin(), fractional.end(),
                            [](const auto& a, const auto& b) { return a.first > b.first; });
                        const uint32_t leftovers = proposalRb - assignedExtra;
                        for (uint32_t i = 0; i < leftovers; ++i)
                            ueRbCount[fractional[i % fractional.size()].second]++;

                        auto marginalPfUtility =
                            [this, &preparedServiceBytes, &pfReferenceRate](uint16_t rnti,
                                                                            uint32_t currentRb)
                            {
                                const uint64_t current = preparedServiceBytes(rnti, currentRb);
                                const uint64_t next = preparedServiceBytes(rnti, currentRb + 1);
                                if (!next || next <= current) return 0.0;
                                const double deltaRate =
                                    (next - current) * 8.0 /
                                    m_phyMacConfig->GetSlotPeriod().GetSeconds();
                                const double history = m_slicePfAvgTputDl.at(rnti);
                                const double denominator = std::max(
                                    history, pfReferenceRate.at(rnti));
                                return deltaRate / std::max(denominator, 1e-9);
                            };
                        AllocateFeasibleDlRbShares(activeSliceUes,
                                                   minimumRb,
                                                   usefulMaximumRb,
                                                   pfWeight,
                                                   sliceNumRb,
                                                   ueRbCount,
                                                   marginalPfUtility);

                        // Convert each UE's PF share into a disjoint
                        // contiguous bitmap within this slice.
                        uint32_t pfRbCursor = rbStart;

                        for (const uint16_t rnti :
                             activeSliceUes)
                        {
                            std::vector<int> bitmap;

                            for (uint32_t n = 0;
                                 n < ueRbCount[rnti];
                                 ++n)
                            {
                                bitmap.push_back(
                                    pfRbCursor++);
                            }

                            m_slicePfRbCache[sliceId][rnti] =
                                bitmap;
                        }

                        NS_ASSERT_MSG(
                            pfRbCursor <= rbEnd,
                            "PF intra-slice allocation exceeds slice budget");


                    }

                    auto sliceCacheIt =
                        m_slicePfRbCache.find(sliceId);

                    NS_ASSERT_MSG(
                        sliceCacheIt !=
                            m_slicePfRbCache.end(),
                        "PF slice allocation cache missing");

                    auto ueCacheIt =
                        sliceCacheIt->second.find(
                            dci.m_rnti);

                    NS_ASSERT_MSG(
                        ueCacheIt !=
                            sliceCacheIt->second.end(),
                        "PF UE allocation cache missing");

                    dci.m_rbBitmap =
                        ueCacheIt->second;

                    const auto plannedSlice = plannedDlRbShares.find(sliceId);
                    if (plannedSlice != plannedDlRbShares.end())
                    {
                        const auto plannedUe =
                            plannedSlice->second.find(dci.m_rnti);
                        if (plannedUe != plannedSlice->second.end())
                        {
                            static std::map<std::string, uint64_t>
                                shareCompareCounts;
                            const std::string compareKey =
                                std::to_string(m_telemetryRunId) + ":" +
                                std::to_string(m_telemetryCellId) + ":" +
                                std::to_string(sliceId) + ":" +
                                std::to_string(dci.m_rnti);
                            const uint64_t compareCount =
                                ++shareCompareCounts[compareKey];
                            if (compareCount <= 8 || compareCount % 1000 == 0)
                            {
                                NS_LOG_UNCOND("[DL-SYMBOL-RB-COMPARE] run_id="
                                    << m_telemetryRunId
                                    << " cell_id=" << m_telemetryCellId
                                    << " sim_time_ns="
                                    << Simulator::Now().GetNanoSeconds()
                                    << " initial_shared_dl_symbols="
                                    << initialSharedDlSymbols
                                    << " fresh_dl_slack_symbols="
                                    << freshDlSymbolSlack
                                    << " selected_shared_dl_symbols="
                                    << sharedDlSymbols
                                    << " uplift_attempted="
                                    << symbolUpliftAttempted
                                    << " uplift_accepted="
                                    << symbolUpliftAccepted
                                    << " rejection_reason=" << symbolUpliftReason
                                    << " slice_id=" << sliceId
                                    << " rnti=" << dci.m_rnti
                                    << " planned_rb=" << plannedUe->second
                                    << " final_rb=" << dci.m_rbBitmap.size()
                                    << " shares_match="
                                    << (plannedUe->second == dci.m_rbBitmap.size())
                                    << " sample_count=" << compareCount);
                            }
                        }
                    }

                    // Empty bitmap is an intentional infeasible-candidate deferral.

                    static std::map<uint64_t, uint64_t>
                        lastPfLogNs;

                    const uint64_t logKey =
                        (static_cast<uint64_t>(
                             sliceId) << 32) |
                        static_cast<uint64_t>(
                            dci.m_rnti);

                    if (!dci.m_rbBitmap.empty() && pfNowNs >= 100000000ULL &&
                        pfNowNs -
                                lastPfLogNs[logKey] >=
                            10000000ULL)
                    {
                        NS_LOG_UNCOND(
                            "[SLICE-INTRA-PF] t="
                            << Simulator::Now()
                                   .GetSeconds()
                            << " Slice=" << sliceId
                            << " RNTI=" << dci.m_rnti
                            << " MCS="
                            << unsigned(dci.m_mcs)
                            << " metric="
                            << m_slicePfMetricCache[
                                   sliceId][
                                   dci.m_rnti]
                            << " avgTput="
                            << m_slicePfAvgTputDl[
                                   dci.m_rnti]
                            << " sliceRbStart="
                            << rbStart
                            << " sliceRbEnd="
                            << rbEnd
                            << " ueRbStart="
                            << dci.m_rbBitmap.front()
                            << " ueRbEnd="
                            << (dci.m_rbBitmap.back() +
                                1)
                            << " ueNumRb="
                            << dci.m_rbBitmap.size());

                        lastPfLogNs[logKey] =
                            pfNowNs;
                    }
                }

                static std::map<uint16_t, uint64_t> lastBudgetNs;
                const uint64_t budgetNow = Simulator::Now().GetNanoSeconds();
                if (budgetNow - lastBudgetNs[m_telemetryCellId] >= 100000000ULL)
                {
                    std::ostringstream record;
                    record << "[SLICE-SNAPSHOT] {\"cell_id\":" << m_telemetryCellId
                           << ",\"run_id\":\"" << m_telemetryRunId << "\""
                           << ",\"sim_time_ns\":" << budgetNow
                           << ",\"rnti\":" << dci.m_rnti
                           << ",\"total_rb\":" << totalRb
                           << ",\"symbols_per_slot\":" << m_phyMacConfig->GetSymbPerSlot()
                           << ",\"data_symbols_per_slot\":"
                           << (m_phyMacConfig->GetSymbPerSlot() - m_phyMacConfig->GetDlCtrlSymbols() - m_phyMacConfig->GetUlCtrlSymbols())
                           << ",\"slot_ns\":" << m_phyMacConfig->GetSlotPeriod().GetNanoSeconds()
                           << ",\"model_bandwidth_hz\":" << m_phyMacConfig->GetBandwidth()
                           << ",\"rb_width_hz\":" << m_phyMacConfig->GetRbWidth()
                           << ",\"scs_hz\":" << m_phyMacConfig->GetRbWidth() / 12.0
                           << ",\"slots_per_subframe\":" << m_phyMacConfig->GetSlotsPerSubframe()
                           << ",\"slices\":{";
                    bool first = true;
                    for (const auto& budget : sliceBudget)
                    {
                        if (!first) record << ",";
                        first = false;
                        record << "\"" << budget.first << "\":{\"budget_rb\":" << budget.second
                               << ",\"target\":" << unsigned(m_sliceManager.GetTargetRatio(budget.first))
                               << ",\"allocated_rb\":null,\"utilized_rb\":null}";
                    }
                    record << "}}";
                    NS_LOG_UNCOND(record.str());
                    lastBudgetNs[m_telemetryCellId] = budgetNow;
                }

                const MmWaveSlicePolicy* policy =
                    m_sliceManager.GetPolicy(sliceId);

                static std::map<uint32_t, uint64_t>
                    lastRrmLogNs;

                const uint64_t nowNs =
                    static_cast<uint64_t>(
                        Simulator::Now().GetNanoSeconds());

                if (policy != nullptr &&
                    nowNs >= 100000000ULL &&
                    nowNs - lastRrmLogNs[sliceId] >=
                        100000000ULL)
                {
                    NS_LOG_UNCOND(
                        "[SLICE-RRM] t="
                        << Simulator::Now().GetSeconds()
                        << " Slice=" << sliceId
                        << " active=1"
                        << " target="
                        << unsigned(
                               m_sliceManager.GetTargetRatio(
                                   sliceId))
                        << "%"
                        << " dedicated="
                        << unsigned(policy->dedicatedRatio)
                        << "%"
                        << " min="
                        << unsigned(policy->minRatio)
                        << "%"
                        << " max="
                        << unsigned(policy->maxRatio)
                        << "%"
                        << " idealRb="
                        << sliceIdealRb[sliceId]
                        << " budgetRb="
                        << sliceBudget[sliceId]
                        << " rbStart=" << rbStart
                        << " rbEnd=" << rbEnd
                        << " idleDedicatedRb="
                        << idleDedicatedRb
                        << " unusedRb="
                        << remainingRb
                        << " totalRb=" << totalRb);

                    lastRrmLogNs[sliceId] = nowNs;
                }

                // Feasibility repair may leave this UE without a fresh grant.
            }
            else
            {
                for (uint32_t rb = 0; rb < totalRb; ++rb)
                {
                    dci.m_rbBitmap.push_back(rb);
                }
            }

            if (dlSliceGroups.size() > 1)
            {
                NS_LOG_UNCOND(
                    "[STEP6-SLICE-SELECT] t="
                    << Simulator::Now().GetSeconds()
                    << " RNTI=" << dci.m_rnti
                    << " activeSlices=" << dlSliceGroups.size()
                    << " selectedSlice=" << sliceId
                    << " LCID="
                    << unsigned(
                           ueSchedInfo.m_rlcPduInfo.front().m_lcid)
                    << " epoch=" << selectionEpoch
                    << " numRb="
                    << dci.m_rbBitmap.size());
            }

            dci.m_tbSize = dci.m_rbBitmap.empty() ? 0 :
                m_amc->CalculateTbSize(dci.m_mcs,
                                       dci.m_numSym,
                                       dci.m_rbBitmap.size());
            const auto queuedDlEntries = ueSchedInfo.m_rlcPduInfo;
            DlRlcGrantRejectReason finalRejectReason =
                DlRlcGrantRejectReason::NONE;
            bool feasibleDlGrant = false;
            if (dci.m_rbBitmap.empty())
            {
                finalRejectReason = DlRlcGrantRejectReason::NO_RB_ALLOCATION;
            }
            else
            {
                feasibleDlGrant = PrepareDlRlcGrant(
                    dci.m_tbSize, m_subHdrSize, m_rlcHdrSize,
                    ueSchedInfo.m_rlcPduInfo, &finalRejectReason);
            }
            // Credit only bytes in a feasible scheduled RLC grant, not a
            // speculative AMC capacity. This is scheduling service, not ACKed delivery.
            uint64_t servedBytes = 0;
            if (feasibleDlGrant)
                for (const auto& entry : ueSchedInfo.m_rlcPduInfo) servedBytes += entry.m_size;
            if (feasibleDlGrant) pfScheduledServiceBytes[dci.m_rnti] += servedBytes;
            if (!feasibleDlGrant)
            {
                std::ostringstream queues;
                uint64_t queuedBytes = 0;
                for (const auto& entry : queuedDlEntries)
                {
                    queues << unsigned(entry.m_lcid) << ":" << entry.m_size << ",";
                    queuedBytes += entry.m_size;
                }
                std::ostringstream rawQueues;
                for (const auto& buffer : m_rlcBufferReq)
                {
                    if (buffer.m_rnti == dci.m_rnti)
                        rawQueues << unsigned(buffer.m_logicalChannelIdentity) << ":"
                            << buffer.m_rlcTransmissionQueueSize << "/"
                            << buffer.m_rlcRetransmissionQueueSize << "/"
                            << buffer.m_rlcStatusPduSize << ",";
                }
                std::ostringstream rbIndices;
                for (const auto rb : dci.m_rbBitmap) rbIndices << rb << ",";
                // First 16 deferrals per run/cell/RNTI, then every 1000th.
                // Suppressed repeats are counted, never reported as grants.
                static std::map<std::string, uint64_t> deferrals;
                const std::string key = std::to_string(m_telemetryRunId) + ":" +
                    std::to_string(m_telemetryCellId) + ":" + std::to_string(dci.m_rnti);
                const uint64_t count = ++deferrals[key];
                const auto cqi = m_wbCqiRxed.find(dci.m_rnti);
                if (count <= 16 || count % 1000 == 0)
                {
                    const auto diagnostic = dlFeasibilityTraces.find(dci.m_rnti);
                    const auto& trace = diagnostic == dlFeasibilityTraces.end()
                        ? DlRlcFeasibilityTrace{} : diagnostic->second;
                    std::string zeroRbCause = "not_applicable";
                    if (dci.m_rbBitmap.empty())
                    {
                        if (diagnostic == dlFeasibilityTraces.end())
                        {
                            zeroRbCause = "feasibility_trace_unavailable";
                        }
                        else if (trace.minimumFeasibleRb == 0)
                        {
                            zeroRbCause =
                                "no_feasible_tb_within_slice_rb_range";
                        }
                        else
                        {
                            uint32_t assignedSliceRb = 0;
                            const auto sliceCache =
                                m_slicePfRbCache.find(forcedDlSliceId);
                            if (sliceCache != m_slicePfRbCache.end())
                            {
                                for (const auto& allocation : sliceCache->second)
                                    assignedSliceRb += allocation.second.size();
                            }
                            const uint32_t residualRb =
                                trace.budgetRb > assignedSliceRb
                                    ? trace.budgetRb - assignedSliceRb : 0;
                            zeroRbCause = residualRb < trace.minimumFeasibleRb
                                ? "slice_pf_budget_below_minimum"
                                : "feasible_candidate_unassigned_by_pf";
                        }
                    }
                    NS_LOG_UNCOND("[DL-RLC-DEFER] run_id=" << m_telemetryRunId
                        << " cell_id=" << m_telemetryCellId << " t=" << Simulator::Now().GetSeconds()
                        << " rnti=" << dci.m_rnti << " slice=" << forcedDlSliceId
                        << " cqi=" << (cqi == m_wbCqiRxed.end() ? -1 : int(cqi->second))
                        << " mcs=" << unsigned(dci.m_mcs) << " tb_bytes=" << dci.m_tbSize
                        << " final_reject_reason=" << DlRlcGrantRejectReasonName(finalRejectReason)
                        << " zero_rb_cause=" << zeroRbCause
                        << " entries=" << queuedDlEntries.size() << " queued_bytes_with_headers=" << queuedBytes
                        << " lcid_queue_bytes=" << queues.str()
                        << " raw_lcid_tx_retx_status_bytes=" << rawQueues.str()
                        << " rb_indices=" << rbIndices.str()
                        << " num_rb=" << dci.m_rbBitmap.size() << " sym_start=" << unsigned(dci.m_symStart)
                        << " num_sym=" << unsigned(dci.m_numSym)
                        << " available_shared_symbols=" << trace.sharedSymbols
                        << " slice_policy_min_rb=" << trace.policyMinRb
                        << " slice_policy_max_rb=" << trace.policyMaxRb
                        << " slice_budget_rb=" << trace.budgetRb
                        << " slice_rb_start=" << trace.rangeStartRb
                        << " slice_rb_end=" << trace.rangeEndRb
                        << " selected_queue_bytes=" << (diagnostic == dlFeasibilityTraces.end() ? queuedBytes : trace.queuedBytes)
                        << " minimum_feasible_rb=" << trace.minimumFeasibleRb
                        << " useful_maximum_rb=" << trace.usefulMaximumRb
                        << " candidate_checks=" << (diagnostic == dlFeasibilityTraces.end() ? "unavailable" : trace.candidates)
                        << " defer_count=" << count);
                }
            }
            // No HARQ process, queue debit, TTI, or occupancy for an infeasible
            // DL grant. UL processing below must still run for this same UE.
            if (feasibleDlGrant)
            {
                /*while (dci.m_tbSize > m_phyMacConfig->GetMaxTbSize () && dci.m_mcs > 0)
                {
                        dci.m_mcs--;
                        dci.m_tbSize = m_amc->CalculateTbSize (dci.m_mcs, dci.m_numSym) / 8;
                }*/
                NS_ASSERT(symIdx <=
                          m_phyMacConfig->GetSymbPerSlot() - m_phyMacConfig->GetUlCtrlSymbols());
                dci.m_rv = 0;
                dci.m_harqProcess = UpdateDlHarqProcessId(itUeInfo->first);
                NS_ASSERT(dci.m_harqProcess < m_phyMacConfig->GetNumHarqProcess());
                NS_LOG_DEBUG("UE" << itUeInfo->first << " DL harqId " << +dci.m_harqProcess
                                  << " HARQ process assigned");
                TtiAllocInfo ttiInfo(ttiIdx++,
                                     TtiAllocInfo::DL_slotAllocInfo,
                                     TtiAllocInfo::CTRL_DATA,
                                     itUeInfo->first);
                ttiInfo.m_dci = dci;
                NS_LOG_DEBUG("UE" << dci.m_rnti << " gets DL OFDM symbols " << +dci.m_symStart << "-"
                                  << +(dci.m_symStart + dci.m_numSym - 1) << " tbs " << dci.m_tbSize
                                  << " mcs " << +dci.m_mcs << " harqId " << +dci.m_harqProcess << " rv "
                                  << +dci.m_rv << " in frame " << ret.m_sfnSf.m_frameNum << " subframe "
                                  << +ret.m_sfnSf.m_sfNum << " slot " << +ret.m_sfnSf.m_slotNum);

                if (m_harqOn == true)
                { // store DCI for HARQ buffer
                    std::map<uint16_t, DlHarqProcessesDciInfoList_t>::iterator itDciInfo =
                        m_dlHarqProcessesDciInfoMap.find(dci.m_rnti);
                    if (itDciInfo == m_dlHarqProcessesDciInfoMap.end())
                    {
                        NS_FATAL_ERROR("Unable to find RNTI entry in DCI HARQ buffer for RNTI "
                                       << dci.m_rnti);
                    }
                    (*itDciInfo).second.at(dci.m_harqProcess) = dci;
                    // refresh timer
                    std::map<uint16_t, DlHarqProcessesTimer_t>::iterator itHarqTimer =
                        m_dlHarqProcessesTimer.find(dci.m_rnti);
                    if (itHarqTimer == m_dlHarqProcessesTimer.end())
                    {
                        NS_FATAL_ERROR("Unable to find HARQ timer for RNTI " << (uint16_t)dci.m_rnti);
                    }
                    (*itHarqTimer).second.at(dci.m_harqProcess) = 0;
                }

                // Split was validated before HARQ commitment; retain the assertion.
                for (unsigned i = 0; i < ueSchedInfo.m_rlcPduInfo.size(); i++)
                {
                    // else tbSize equals RLC queue size
                    NS_ASSERT(ueSchedInfo.m_rlcPduInfo[i].m_size > 0);
                    /*for (itRlcBuf = m_rlcBufferReq.begin (); itRlcBuf != m_rlcBufferReq.end ();
                    itRlcBuf++)
                    {
                            if(itRlcBuf->m_rnti == itUeInfo->first)
                            {
                                    if(itRlcBuf->m_rlcTransmissionQueueSize == 0)
                                    {
                                            NS_FATAL_ERROR ("LC is scheduled but RLC buffer == 0");
                                    }
                            }
                    }*/
                    // update RLC buffer info with expected queue size after scheduling
                    UpdateDlRlcBufferInfo(itUeInfo->first,
                                          ueSchedInfo.m_rlcPduInfo[i].m_lcid,
                                          ueSchedInfo.m_rlcPduInfo[i].m_size - m_subHdrSize);
                    ttiInfo.m_rlcPduInfo.push_back(ueSchedInfo.m_rlcPduInfo[i]);
                    if (m_harqOn == true)
                    {
                        // store RLC PDU list for HARQ
                        std::map<uint16_t, DlHarqRlcPduList_t>::iterator itRlcPdu =
                            m_dlHarqProcessesRlcPduMap.find(dci.m_rnti);
                        if (itRlcPdu == m_dlHarqProcessesRlcPduMap.end())
                        {
                            NS_FATAL_ERROR("Unable to find RlcPdcList in HARQ buffer for RNTI "
                                           << dci.m_rnti);
                        }
                        (*itRlcPdu).second.at(dci.m_harqProcess).push_back(ueSchedInfo.m_rlcPduInfo[i]);
                    }
                }
                // reorder/reindex slots to maintain DL before UL slot order
                bool reordered = false;
                std::deque<TtiAllocInfo>::iterator itTti = ret.m_slotAllocInfo.m_ttiAllocInfo.begin();
                for (unsigned iTti = 0; iTti < ret.m_slotAllocInfo.m_ttiAllocInfo.size(); iTti++)
                {
                    if (ret.m_slotAllocInfo.m_ttiAllocInfo[iTti].m_tddMode ==
                        TtiAllocInfo::UL_slotAllocInfo)
                    {
                        ttiInfo.m_ttiIdx =
                        ret.m_slotAllocInfo.m_ttiAllocInfo[iTti].m_ttiIdx;

                    // Frequency-multiplexed DL grants retain their common
                    // symbol interval. Existing UL symbol positions must
                    // not be sequentialized again when another DL grant
                    // is inserted before them.
                    ret.m_slotAllocInfo.m_ttiAllocInfo.insert(itTti, ttiInfo);

                    for (unsigned jTti = iTti + 1;
                         jTti < ret.m_slotAllocInfo.m_ttiAllocInfo.size();
                         jTti++)
                    {
                        ret.m_slotAllocInfo.m_ttiAllocInfo[jTti].m_ttiIdx++;
                    }

                    reordered = true;
                    break;
                    }
                    itTti++;
                }
                if (!reordered)
                {
                    ret.m_slotAllocInfo.m_ttiAllocInfo.push_back(ttiInfo);
                }
                // Multiple DL grants can occupy the same OFDM-symbol
                // interval on disjoint PRBs. Count that shared time span once.
                uint32_t sameDlSpanCount = 0;

                for (const auto& alloc : ret.m_slotAllocInfo.m_ttiAllocInfo)
                {
                    if (alloc.m_tddMode == TtiAllocInfo::DL_slotAllocInfo &&
                        alloc.m_ttiType != TtiAllocInfo::CTRL &&
                        alloc.m_dci.m_symStart == dci.m_symStart &&
                        alloc.m_dci.m_numSym == dci.m_numSym)
                    {
                        sameDlSpanCount++;
                    }
                }

                if (sameDlSpanCount == 1)
                {
                    ret.m_slotAllocInfo.m_numSymAlloc += dci.m_numSym;
                }
            } // feasibleDlGrant
            // Restore the complete UE flow list for the remaining
            // scheduler processing.
            ueSchedInfo.m_rlcPduInfo =
                originalDlRlcPduInfo;
        }

        // UL DCI applies to subframe i+Tsched
        if (ueSchedInfo.m_ulSymbols > 0)
        {
            DciInfoElementTdma dci;
            dci.m_rnti = itUeInfo->first;
            dci.m_format = 1;
            NS_ASSERT(symIdx <=
                      m_phyMacConfig->GetSymbPerSlot() - m_phyMacConfig->GetUlCtrlSymbols());
            dci.m_numSym = ueSchedInfo.m_ulSymbols;
            dci.m_symStart = symIdx;
            symIdx += ueSchedInfo.m_ulSymbols;
            dci.m_mcs = ueSchedInfo.m_ulMcs;
            dci.m_ndi = 1;
            dci.m_tbSize = m_amc->CalculateTbSize(dci.m_mcs, dci.m_numSym);
            dci.m_harqProcess = UpdateUlHarqProcessId(itUeInfo->first);
            NS_LOG_DEBUG("UE" << itUeInfo->first << " UL harqId " << +dci.m_harqProcess
                              << " HARQ process assigned");
            NS_ASSERT(dci.m_harqProcess < m_phyMacConfig->GetNumHarqProcess());

            TtiAllocInfo ttiInfo(ttiIdx++,
                                 TtiAllocInfo::UL_slotAllocInfo,
                                 TtiAllocInfo::CTRL_DATA,
                                 itUeInfo->first);
            ttiInfo.m_dci = dci;

            NS_LOG_DEBUG("UE" << dci.m_rnti << " gets UL OFDM symbols " << +dci.m_symStart << "-"
                              << +(dci.m_symStart + dci.m_numSym - 1) << " tbs " << dci.m_tbSize
                              << " mcs " << +dci.m_mcs << " harqId " << +dci.m_harqProcess << " rv "
                              << +dci.m_rv << " in frame " << ret.m_sfnSf.m_frameNum << " subframe "
                              << +ret.m_sfnSf.m_sfNum << " slot " << +ret.m_sfnSf.m_slotNum);

            UpdateUlRlcBufferInfo(itUeInfo->first, dci.m_tbSize - m_subHdrSize);
            ret.m_slotAllocInfo.m_ttiAllocInfo.push_back(ttiInfo); // add to front
            ret.m_slotAllocInfo.m_numSymAlloc += dci.m_numSym;
            std::vector<uint16_t> ueChunkMap;
            for (uint32_t i = 0; i < m_phyMacConfig->GetNumRb(); i++)
            {
                ueChunkMap.push_back(dci.m_rnti);
            }
            SfnSf slotSfn = ret.m_slotAllocInfo.m_sfnSf;
            slotSfn.m_symStart =
                dci.m_symStart; // use the start symbol index of the slot because the absolute UL
                                // slot index depends on the future DL allocation
            // insert into allocation map to recall previous allocations upon receiving UL-CQI
            m_ulAllocationMap.insert(std::pair<uint32_t, struct AllocMapElem>(
                slotSfn.Encode(),
                AllocMapElem(ueChunkMap, dci.m_numSym, dci.m_tbSize)));

            if (m_harqOn == true)
            {
                uint8_t harqId = dci.m_harqProcess;
                std::map<uint16_t, UlHarqProcessesDciInfoList_t>::iterator itHarqTbInfo =
                    m_ulHarqProcessesDciInfoMap.find(dci.m_rnti);
                if (itHarqTbInfo == m_ulHarqProcessesDciInfoMap.end())
                {
                    NS_FATAL_ERROR("Unable to find RNTI entry in UL DCI HARQ buffer for RNTI "
                                   << dci.m_rnti);
                }
                (*itHarqTbInfo).second.at(harqId) = dci;
                // Update HARQ process status (RV 0)
                std::map<uint16_t, UlHarqProcessesStatus_t>::iterator itStat =
                    m_ulHarqProcessesStatus.find(dci.m_rnti);
                NS_ASSERT(itStat->second[dci.m_harqProcess] > 0);
                // refresh timer
                std::map<uint16_t, UlHarqProcessesTimer_t>::iterator itHarqTimer =
                    m_ulHarqProcessesTimer.find(dci.m_rnti);
                if (itHarqTimer == m_ulHarqProcessesTimer.end())
                {
                    NS_FATAL_ERROR("Unable to find HARQ timer for RNTI " << (uint16_t)dci.m_rnti);
                }
                (*itHarqTimer).second.at(dci.m_harqProcess) = 0;
            }
        }
        itUeInfo++;
        if (itUeInfo == ueInfo.end())
        { // loop around to first RNTI in map
            itUeInfo = ueInfo.begin();
        }
    } while (itUeInfo != itUeInfoStart); // break when looped back to initial RNTI

    // Add TTI for UL control at the end of the slot
    TtiAllocInfo ulCtrlTti(ttiIdx, TtiAllocInfo::UL_slotAllocInfo, TtiAllocInfo::CTRL, 0);
    ulCtrlTti.m_dci.m_numSym = 1;
    ulCtrlTti.m_dci.m_symStart = m_phyMacConfig->GetSymbPerSlot() - 1;
    ret.m_slotAllocInfo.m_ttiAllocInfo.push_back(ulCtrlTti);

    UpdateDlPfAverages(m_slicePfAvgTputDl,
                       pfEligibleUes,
                       pfScheduledServiceBytes,
                       m_phyMacConfig->GetSlotPeriod().GetSeconds(),
                       m_slicePfTimeWindow);
    RecordResourceWindow(ret);
    m_macSchedSapUser->SchedConfigInd(ret);
    return;
}

void
MmWaveFlexTtiMacScheduler::DoSchedUlMacCtrlInfoReq(
    const struct MmWaveMacSchedSapProvider::SchedUlMacCtrlInfoReqParameters& params)
{
    NS_LOG_FUNCTION(this);

    std::map<uint16_t, uint32_t>::iterator it;

    for (unsigned int i = 0; i < params.m_macCeList.size(); i++)
    {
        if (params.m_macCeList.at(i).m_macCeType == MacCeElement::BSR)
        {
            // buffer status report
            // note that this scheduler does not differentiate the
            // allocation according to which LCGs have more/less bytes
            // to send.
            // Hence the BSR of different LCGs are just summed up to get
            // a total queue size that is used for allocation purposes.

            uint32_t buffer = 0;
            for (uint8_t lcg = 0; lcg < 4; ++lcg)
            {
                uint8_t bsrId = params.m_macCeList.at(i).m_macCeValue.m_bufferStatus.at(lcg);
                buffer += BsrId2BufferSize(bsrId);
            }

            uint16_t rnti = params.m_macCeList.at(i).m_rnti;
            it = m_ceBsrRxed.find(rnti);
            if (it == m_ceBsrRxed.end())
            {
                // create the new entry
                m_ceBsrRxed.insert(std::pair<uint16_t, uint32_t>(rnti, buffer));
                NS_LOG_INFO(this << " Insert RNTI " << rnti << " queue " << buffer);
            }
            else
            {
                // update the buffer size value
                (*it).second = buffer;
                NS_LOG_INFO(this << " Update RNTI " << rnti << " queue " << buffer);
            }
        }
    }

    return;
}

void
MmWaveFlexTtiMacScheduler::DoSchedSetMcs(int mcs)
{
    if (mcs >= 0 && mcs <= 28)
    {
        m_mcsDefaultDl = mcs;
        m_mcsDefaultUl = mcs;
    }
}

bool
MmWaveFlexTtiMacScheduler::SortRlcBufferReq(
    MmWaveMacSchedSapProvider::SchedDlRlcBufferReqParameters i,
    MmWaveMacSchedSapProvider::SchedDlRlcBufferReqParameters j)
{
    return (i.m_rnti < j.m_rnti);
}

void
MmWaveFlexTtiMacScheduler::RefreshDlCqiMaps(void)
{
    NS_LOG_FUNCTION(this << m_wbCqiTimers.size());
    // refresh DL CQI P01 Map
    std::map<uint16_t, uint32_t>::iterator itP10 = m_wbCqiTimers.begin();
    while (itP10 != m_wbCqiTimers.end())
    {
        NS_LOG_INFO(this << " P10-CQI for user " << (*itP10).first << " is "
                         << (uint32_t)(*itP10).second << " thr " << (uint32_t)m_cqiTimersThreshold);
        if ((*itP10).second == 0)
        {
            // delete correspondent entries
            std::map<uint16_t, uint8_t>::iterator itMap = m_wbCqiRxed.find((*itP10).first);
            NS_ASSERT_MSG(itMap != m_wbCqiRxed.end(),
                          " Does not find CQI report for user " << (*itP10).first);
            NS_LOG_INFO(this << " P10-CQI exired for user " << (*itP10).first);
            m_wbCqiRxed.erase(itMap);
            std::map<uint16_t, uint32_t>::iterator temp = itP10;
            itP10++;
            m_wbCqiTimers.erase(temp);
        }
        else
        {
            (*itP10).second--;
            itP10++;
        }
    }

    return;
}

void
MmWaveFlexTtiMacScheduler::RefreshUlCqiMaps(void)
{
    // refresh UL CQI  Map
    std::map<uint16_t, uint32_t>::iterator itUl = m_ueCqiTimers.begin();
    while (itUl != m_ueCqiTimers.end())
    {
        NS_LOG_INFO(this << " UL-CQI for user " << (*itUl).first << " is "
                         << (uint32_t)(*itUl).second << " thr " << (uint32_t)m_cqiTimersThreshold);
        if ((*itUl).second == 0)
        {
            // delete correspondent entries
            std::map<uint16_t, struct UlCqiMapElem>::iterator itMap = m_ueUlCqi.find((*itUl).first);
            NS_ASSERT_MSG(itMap != m_ueUlCqi.end(),
                          " Does not find CQI report for user " << (*itUl).first);
            NS_LOG_INFO(this << " UL-CQI expired for user " << (*itUl).first);
            itMap->second.m_ueUlCqi.clear();
            m_ueUlCqi.erase(itMap);
            std::map<uint16_t, uint32_t>::iterator temp = itUl;
            itUl++;
            m_ueCqiTimers.erase(temp);
        }
        else
        {
            (*itUl).second--;
            itUl++;
        }
    }

    return;
}

void
MmWaveFlexTtiMacScheduler::UpdateDlRlcBufferInfo(uint16_t rnti, uint8_t lcid, uint16_t size)
{
    NS_LOG_FUNCTION(this);
    std::list<MmWaveMacSchedSapProvider::SchedDlRlcBufferReqParameters>::iterator it;
    for (it = m_rlcBufferReq.begin(); it != m_rlcBufferReq.end(); it++)
    {
        if (((*it).m_rnti == rnti) && ((*it).m_logicalChannelIdentity == lcid))
        {
            NS_LOG_INFO(this << " UE " << rnti << " LC " << (uint16_t)lcid << " txqueue "
                             << (*it).m_rlcTransmissionQueueSize << " retxqueue "
                             << (*it).m_rlcRetransmissionQueueSize << " status "
                             << (*it).m_rlcStatusPduSize << " decrease " << size);
            // Update queues: RLC tx order Status, ReTx, Tx
            // Update status queue
            if (((*it).m_rlcStatusPduSize > 0) && (size >= (*it).m_rlcStatusPduSize))
            {
                (*it).m_rlcStatusPduSize = 0;
            }

            if ((*it).m_rlcRetransmissionQueueSize > 0)
            {
                if ((*it).m_rlcRetransmissionQueueSize <=
                    (unsigned)(size - (*it).m_rlcStatusPduSize))
                {
                    (*it).m_rlcRetransmissionQueueSize = 0;
                }
                else
                {
                    (*it).m_rlcRetransmissionQueueSize -= (size - (*it).m_rlcStatusPduSize);
                }
            }
            else if ((*it).m_rlcTransmissionQueueSize > 0)
            {
                uint32_t rlcOverhead;
                if (lcid == 1)
                {
                    // for SRB1 (using RLC AM) it's better to
                    // overestimate RLC overhead rather than
                    // underestimate it and risk unneeded
                    // segmentation which increases delay
                    rlcOverhead = 4;
                }
                else
                {
                    // minimum RLC overhead due to header
                    rlcOverhead = 2;
                }
                // update transmission queue
                if ((*it).m_rlcTransmissionQueueSize <=
                    (size - rlcOverhead - (*it).m_rlcStatusPduSize))
                {
                    (*it).m_rlcTransmissionQueueSize = 0;
                }
                else
                {
                    (*it).m_rlcTransmissionQueueSize -=
                        (size - rlcOverhead - (*it).m_rlcStatusPduSize);
                }
            }
            return;
        }
    }
}

void
MmWaveFlexTtiMacScheduler::UpdateUlRlcBufferInfo(uint16_t rnti, uint16_t size)
{
    size = size - 2; // remove the minimum RLC overhead
    std::map<uint16_t, uint32_t>::iterator it = m_ceBsrRxed.find(rnti);
    if (it != m_ceBsrRxed.end())
    {
        NS_LOG_INFO(this << " Update RLC BSR UE " << rnti << " size " << size << " BSR "
                         << (*it).second);
        if ((*it).second >= size)
        {
            (*it).second -= size;
        }
        else
        {
            (*it).second = 0;
        }
    }
    else
    {
        NS_LOG_ERROR(this << " Does not find BSR report info of UE " << rnti);
    }
}

void
MmWaveFlexTtiMacScheduler::DoCschedCellConfigReq(
    const struct MmWaveMacCschedSapProvider::CschedCellConfigReqParameters& params)
{
    NS_LOG_FUNCTION(this);
    // Read the subset of parameters used
    m_cschedCellConfig = params;
    // m_rachAllocationMap.resize (m_cschedCellConfig.m_ulBandwidth, 0);
    MmWaveMacCschedSapUser::CschedUeConfigCnfParameters cnf;
    cnf.m_result = SUCCESS;
    m_macCschedSapUser->CschedUeConfigCnf(cnf);
    return;
}

void
MmWaveFlexTtiMacScheduler::DoCschedUeConfigReq(
    const struct MmWaveMacCschedSapProvider::CschedUeConfigReqParameters& params)
{
    NS_LOG_FUNCTION(this << " RNTI " << params.m_rnti << " txMode "
                         << (uint16_t)params.m_transmissionMode);

    if (m_dlHarqProcessesStatus.find(params.m_rnti) == m_dlHarqProcessesStatus.end())
    {
        // m_dlHarqCurrentProcessId.insert (std::pair <uint16_t,uint8_t > (params.m_rnti, 0));
        DlHarqProcessesStatus_t dlHarqPrcStatus;
        dlHarqPrcStatus.resize(m_phyMacConfig->GetNumHarqProcess(), 0);
        m_dlHarqProcessesStatus.insert(
            std::pair<uint16_t, DlHarqProcessesStatus_t>(params.m_rnti, dlHarqPrcStatus));
        DlHarqProcessesTimer_t dlHarqProcessesTimer;
        dlHarqProcessesTimer.resize(m_phyMacConfig->GetNumHarqProcess(), 0);
        m_dlHarqProcessesTimer.insert(
            std::pair<uint16_t, DlHarqProcessesTimer_t>(params.m_rnti, dlHarqProcessesTimer));
        DlHarqProcessesDciInfoList_t dlHarqTbInfoList;
        dlHarqTbInfoList.resize(m_phyMacConfig->GetNumHarqProcess());
        m_dlHarqProcessesDciInfoMap.insert(
            std::pair<uint16_t, DlHarqProcessesDciInfoList_t>(params.m_rnti, dlHarqTbInfoList));
        DlHarqRlcPduList_t dlHarqRlcPduList;
        dlHarqRlcPduList.resize(m_phyMacConfig->GetNumHarqProcess());
        m_dlHarqProcessesRlcPduMap.insert(
            std::pair<uint16_t, DlHarqRlcPduList_t>(params.m_rnti, dlHarqRlcPduList));
    }

    if (m_ulHarqProcessesStatus.find(params.m_rnti) == m_ulHarqProcessesStatus.end())
    {
        //              m_ulHarqCurrentProcessId.insert (std::pair <uint16_t,uint8_t > (rnti, 0));
        UlHarqProcessesStatus_t ulHarqPrcStatus;
        ulHarqPrcStatus.resize(m_phyMacConfig->GetNumHarqProcess(), 0);
        m_ulHarqProcessesStatus.insert(
            std::pair<uint16_t, UlHarqProcessesStatus_t>(params.m_rnti, ulHarqPrcStatus));
        UlHarqProcessesTimer_t ulHarqProcessesTimer;
        ulHarqProcessesTimer.resize(m_phyMacConfig->GetNumHarqProcess(), 0);
        m_ulHarqProcessesTimer.insert(
            std::pair<uint16_t, UlHarqProcessesTimer_t>(params.m_rnti, ulHarqProcessesTimer));
        UlHarqProcessesDciInfoList_t ulHarqTbInfoList;
        ulHarqTbInfoList.resize(m_phyMacConfig->GetNumHarqProcess());
        m_ulHarqProcessesDciInfoMap.insert(
            std::pair<uint16_t, UlHarqProcessesDciInfoList_t>(params.m_rnti, ulHarqTbInfoList));
    }
}

void
MmWaveFlexTtiMacScheduler::DoCschedLcConfigReq(
    const struct MmWaveMacCschedSapProvider::CschedLcConfigReqParameters& params)
{
    NS_LOG_FUNCTION(this);
    // Not used at this stage (LCs updated by DoSchedDlRlcBufferReq)
    return;
}

void
MmWaveFlexTtiMacScheduler::DoCschedLcReleaseReq(
    const struct MmWaveMacCschedSapProvider::CschedLcReleaseReqParameters& params)
{
    NS_LOG_FUNCTION(this);
    for (uint16_t i = 0; i < params.m_logicalChannelIdentity.size(); i++)
    {
        std::list<MmWaveMacSchedSapProvider::SchedDlRlcBufferReqParameters>::iterator it =
            m_rlcBufferReq.begin();
        while (it != m_rlcBufferReq.end())
        {
            if (((*it).m_rnti == params.m_rnti) &&
                ((*it).m_logicalChannelIdentity == params.m_logicalChannelIdentity.at(i)))
            {
                it = m_rlcBufferReq.erase(it);
            }
            else
            {
                it++;
            }
        }
    }
    return;
}

void
MmWaveFlexTtiMacScheduler::DoCschedUeReleaseReq(
    const struct MmWaveMacCschedSapProvider::CschedUeReleaseReqParameters& params)
{
    // Remove stale slice association when this radio RNTI is released.
    m_sliceManager.RemoveUe(params.m_rnti);
    NS_LOG_FUNCTION(this << " Release RNTI " << params.m_rnti);

    // m_dlHarqCurrentProcessId.erase (params.m_rnti);
    m_dlHarqProcessesStatus.erase(params.m_rnti);
    m_dlHarqProcessesTimer.erase(params.m_rnti);
    m_dlHarqProcessesDciInfoMap.erase(params.m_rnti);
    m_dlHarqProcessesRlcPduMap.erase(params.m_rnti);
    // m_ulHarqCurrentProcessId.erase  (params.m_rnti);
    m_ulHarqProcessesTimer.erase(params.m_rnti);
    m_ulHarqProcessesStatus.erase(params.m_rnti);
    m_ulHarqProcessesDciInfoMap.erase(params.m_rnti);
    m_ceBsrRxed.erase(params.m_rnti);
    std::list<MmWaveMacSchedSapProvider::SchedDlRlcBufferReqParameters>::iterator it =
        m_rlcBufferReq.begin();
    while (it != m_rlcBufferReq.end())
    {
        if ((*it).m_rnti == params.m_rnti)
        {
            NS_LOG_INFO(this << " Erase RNTI " << (*it).m_rnti << " LC "
                             << (uint16_t)(*it).m_logicalChannelIdentity);
            it = m_rlcBufferReq.erase(it);
        }
        else
        {
            it++;
        }
    }
    if (m_nextRntiUl == params.m_rnti)
    {
        m_nextRntiUl = 0;
    }

    if (m_nextRntiDl == params.m_rnti)
    {
        m_nextRntiDl = 0;
    }

    return;
}

} // namespace mmwave

} // namespace ns3


// Count final scheduled RB-symbol coordinates, including HARQ, once per cell slot.
// This measures granted occupancy; PHY success / actual utilization is separate.
void
ns3::mmwave::MmWaveFlexTtiMacScheduler::RecordResourceWindow(
    const MmWaveMacSchedSapUser::SchedConfigIndParameters& ret)
{
    struct Window
    {
        uint64_t start = 0, slots = 0, capacity = 0, dataBudget = 0;
        uint64_t occupied = 0, harq = 0, unknown = 0, overlaps = 0;
        std::map<uint32_t, uint64_t> slices;
    };
    static std::map<const MmWaveFlexTtiMacScheduler*, Window> windows;
    auto& w = windows[this];
    const uint64_t now = Simulator::Now().GetNanoSeconds();
    const uint32_t rbCount = m_phyMacConfig->GetNumRb();
    const uint32_t symbols = m_phyMacConfig->GetSymbPerSlot();
    w.slots++;
    w.capacity += rbCount * symbols;
    w.dataBudget += rbCount * (symbols - m_phyMacConfig->GetDlCtrlSymbols() - m_phyMacConfig->GetUlCtrlSymbols());
    std::set<std::pair<uint16_t, uint16_t>> occupied;
    for (const auto& allocation : ret.m_slotAllocInfo.m_ttiAllocInfo)
    {
        if (allocation.m_ttiType == TtiAllocInfo::CTRL ||
            allocation.m_tddMode != TtiAllocInfo::DL_slotAllocInfo) continue;
        const auto& dci = allocation.m_dci;
        if (dci.m_rbBitmap.empty()) { w.unknown++; continue; }
        uint32_t sid = 0;
        if (dci.m_ndi == 1)
        {
            std::set<uint32_t> ids;
            for (const auto& pdu : allocation.m_rlcPduInfo)
                ids.insert(m_sliceManager.GetSliceIdForFlow(dci.m_rnti, pdu.m_lcid));
            if (ids.size() == 1) sid = *ids.begin();
        }
        for (const auto rb : dci.m_rbBitmap)
            for (uint16_t symbol = dci.m_symStart; symbol < dci.m_symStart + dci.m_numSym; ++symbol)
            {
                if (rb >= rbCount || symbol >= symbols) { w.unknown++; continue; }
                if (!occupied.insert({symbol, rb}).second) { w.overlaps++; continue; }
                w.slices[sid]++;
                if (dci.m_ndi == 0) w.harq++;
            }
    }
    w.occupied += occupied.size();
    if (now - w.start < 100000000ULL) return;
    std::ostringstream record;
    record << "[SLICE-WINDOW] {\"cell_id\":" << m_telemetryCellId
           << ",\"run_id\":\"" << m_telemetryRunId << "\""
           << ",\"start_ns\":" << w.start << ",\"end_ns\":" << now
           << ",\"slots\":" << w.slots << ",\"total_rb\":" << rbCount
           << ",\"capacity_rb_symbols\":" << w.capacity
           << ",\"data_budget_rb_symbols\":" << w.dataBudget
           << ",\"allocated_rb_symbols\":" << w.occupied
           << ",\"harq_rb_symbols\":" << w.harq
           << ",\"unknown_grants\":" << w.unknown
           << ",\"overlap_rb_symbols\":" << w.overlaps
           << ",\"utilized_rb_symbols\":null,\"slice_allocated_rb_symbols\":{";
    bool first = true;
    for (const auto& entry : w.slices)
    {
        if (!first) record << ",";
        first = false;
        record << "\"" << entry.first << "\":" << entry.second;
    }
    record << "}}";
    NS_LOG_UNCOND(record.str());
    w = Window{};
    w.start = now;
}
