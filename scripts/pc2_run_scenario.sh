#!/usr/bin/env bash
set -o pipefail
. /runtime-config/simulation.env
: "${N_UES:?Missing N_UES}"
: "${SIM_TIME:?Missing SIM_TIME}"

# One demo behavior. Retained research profiles are not launchable here.
if [[ "${UE_MOBILITY:-original-disc-walk}" != original-disc-walk ]]; then
  echo 'Demo supports original-disc-walk mobility only' >&2; exit 2
fi
if [[ "${UE_PROFILE:-baseline}" != baseline ]]; then
  echo 'Experimental static profiles are not supported by the mobility demo' >&2; exit 2
fi
rng_args=""
python3 - "$CELL_DISTANCE" "${UE_DISTANCE:-500}" "${RNG_SEED:-}" "${RNG_RUN:-}" <<'PYVALIDATE' || exit 2
import sys,math
cell_radius=float(sys.argv[1])
if not math.isfinite(cell_radius) or not 0 < cell_radius <= 2000: raise SystemExit('Cell radius must be in (0,2000] m')
radius=float(sys.argv[2])
if not math.isfinite(radius) or not 0 < radius <= 2000: raise SystemExit('UE disc must fit mobility bounds: radius <= 2000 m')
for raw,maximum in [(sys.argv[3],4294944442),(sys.argv[4],2147483647)]:
    if raw and (not raw.isascii() or not raw.isdigit() or not 1 <= int(raw) <= maximum): raise SystemExit('Invalid RNG setting')
PYVALIDATE
if [[ -n "${RNG_SEED:-}" ]]; then rng_args+=" --profileRngSeed=${RNG_SEED}"; fi
if [[ -n "${RNG_RUN:-}" ]]; then rng_args+=" --profileRngRun=${RNG_RUN}"; fi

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

./ns3 run --no-build "scratch/scenario-zero-slicing --ues=${N_UES} --simTime=${SIM_TIME} --e2TermIp=${E2_TERM_IP:-10.77.0.3} --N_MmWaveEnbNodes=${N_GNBS} --Bandwidth=${BANDWIDTH} --CenterFrequency=${FREQUENCY} --IntersideDistanceCells=${CELL_DISTANCE} --IntersideDistanceUEs=${UE_DISTANCE} --N_AntennasMcUe=${UE_ANTENNAS} --N_AntennasMmWave=${GNB_ANTENNAS} --hoSinrDifference=${HO_SINR} --indicationPeriodicity=${E2_PERIOD}${rng_args}" \
  2>&1 | tee /logs/runtime-slice.log
