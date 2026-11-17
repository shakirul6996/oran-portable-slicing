#!/usr/bin/env bash
set -o pipefail
. /runtime-config/simulation.env
: "${N_UES:?Missing N_UES}"
: "${SIM_TIME:?Missing SIM_TIME}"

mkdir -p /telemetry

: > /logs/runtime-slice.log

rm -f \
  /telemetry/energyfilecell*.csv \
  /telemetry/cu-cp-cell-*.txt \
  /telemetry/cu-up-cell-*.txt \
  /telemetry/du-cell-*.txt

for cell in $(seq 2 $((N_GNBS + 1))); do
  for f in             "energyfilecell${cell}.csv"             "cu-cp-cell-${cell}.txt"             "cu-up-cell-${cell}.txt"             "du-cell-${cell}.txt"
  do
    rm -f "/opt/ns3/$f"
    ln -s "/telemetry/$f" "/opt/ns3/$f"
  done
done

./ns3 run --no-build "scratch/scenario-zero-slicing --ues=${N_UES} --simTime=${SIM_TIME} --e2TermIp=10.77.0.3 --N_MmWaveEnbNodes=${N_GNBS} --Bandwidth=${BANDWIDTH} --CenterFrequency=${FREQUENCY} --IntersideDistanceCells=${CELL_DISTANCE} --IntersideDistanceUEs=${UE_DISTANCE} --N_AntennasMcUe=${UE_ANTENNAS} --N_AntennasMmWave=${GNB_ANTENNAS} --hoSinrDifference=${HO_SINR} --indicationPeriodicity=${E2_PERIOD}" \
  2>&1 | tee /logs/runtime-slice.log
