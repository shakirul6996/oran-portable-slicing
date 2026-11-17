# Portable O-RAN Simulator v2 — TESTING RELEASE

For colleague testing. **Not yet verified on a fresh PC. No final v2.0.0 release tag.**

This branch packages the exact PC2-owner-approved images; it does not rebuild the
simulator or require the private custom ns-3 source archive. Untested Phase B
static-distribution changes are excluded. Future updates will be named v2.1,
v2.2, etc.; existing v1/final images and branches remain unchanged.

## New Linux test PC: clone, pull and start

Use an x86-64 Linux host with Docker Engine, Docker Compose v2, Docker access,
Git, curl, and Internet access to Docker Hub. Windows/macOS Docker Desktop and
ARM hosts are not validated. Use a dedicated lab host: the stack uses host
networking, a privileged core container, and Docker socket access for GUI
Start/Stop. Ports 8000 and 8086 and subnets 10.77.0.0/24 and 10.45.1.0/24 must
not conflict with another stack or VPN. Startup refuses existing oran-portable
containers. **Do not run startup on the active PC2 simulator host or PC1.**

```bash
git clone --branch portable-v2 --single-branch https://github.com/shakirul6996/oran-portable-slicing.git
cd oran-portable-slicing
./start.sh
```

This pulls the images, creates but does not start ns-3/traffic, and starts only
Open5GS, FlexRIC, InfluxDB, GUI, Bridge and Pusher. There are no image build
instructions in Compose. Open http://127.0.0.1:8000 on the test PC.
For remote viewing, use an SSH tunnel (`ssh -L 8000:127.0.0.1:8000 user@test-pc`).
The GUI itself uses host networking and must be kept on a trusted lab network.

Expected initial GUI status: **Simulation inactive**. Click **Start new** with
`scratch/scenario-zero-slicing.cc`, 3 mmWave cells, 5 UEs, 600 m cell spacing,
500 m UE spacing, 3.5 GHz and 20 MHz. Start with 10 simulated seconds. The
validated model uses 60 kHz SCS and 28 modeled RB per cell. Simulated seconds
can take much longer than wall-clock seconds.

- Start launches ns-3 and the optional real downlink workload.
- Stop ends the run/workload and leaves infrastructure running.
- Reset clears run state without automatically starting a run.
- Natural completion should show **Run completed**, with recorded cards/history.
- Start a second run to test repeatability.

## Included functionality and limits

Real Open5GS N2/N3 integration, UE1's two-session workload, E2/FlexRIC control,
custom 2D scheduling, run-aware historical KPIs, separate KPI History tab, and
per-cell/per-slice scheduled RB-symbol accounting are included in the approved
images. An E2 ACK is separate from scheduler enforcement. Frequency budgets,
scheduled occupancy and successful payload utilization are different quantities.
Unsupported measurements remain unavailable. This release does not assert QoS
isolation, energy savings, mobility, handover or packet-to-PDU isolation.

Baseline UE geometry is the original eastward line, not a forced 2/2/1 attachment.
Actual serving cells must come from observations. The proposed future static
profile is absent.

The Open5GS image supplies its embedded laboratory subscriber CSV and utility;
no PC2 subscriber CSV, private environment file, database snapshot or telemetry
is included in Git. Default database settings are lab defaults, not production
credentials. Do not connect real subscribers or reuse these lab credentials.
Runtime directories are shared between root and simulator UID 1000 and are made
world-writable by startup; keep this checkout on a dedicated trusted lab host.

## Read-only acceptance checks

```bash
./scripts/compose.sh ps -a
curl --fail http://127.0.0.1:8000/kpi-runs
curl --fail http://127.0.0.1:8000/refresh-data
# After a manually completed run:
docker inspect -f '{{.State.Status}} exit={{.State.ExitCode}}' oran-portable-ns3
grep -E '\[RUN-CLOCK\]|\[UE-DL-RX\]|\[SLICE-STATE\]' logs/runtime-slice.log
```

Confirm five registrations, both UE1 sessions, new E2 Setup, nonzero receiver
counters (including UE1 ports 5000/6000), DU/CU telemetry, correct freshness,
KST run selection, completed-history reload, and valid per-cell scheduler
accounting. Retain evidence locally for two runs. Do not mistake old Docker logs
for evidence from the current run. Report the Run IDs, failures and host/Docker
versions to the maintainer before promoting this testing release.

If startup fails, inspect `./scripts/compose.sh logs --tail=100` and report it.
Do not prune resources, delete volumes, or rerun startup over an unknown stack.
On this test host only, shut down infrastructure with
`./scripts/compose.sh stop`; this preserves containers, volumes and history.
After that, resume with
`./scripts/compose.sh up -d --no-build open5gs flexric influxdb gui gui-bridge gui-pusher`.
Do not start ns3-ran directly; use the GUI.

## Images and provenance

Docker Hub repository: `shakirulewu/oran-portable`.

| Service | Testing tag |
|---|---|
| ns3-ran | ns3-v2 |
| Open5GS and traffic | open5gs-v2 |
| FlexRIC | flexric-v2 |
| GUI and GUI-Pusher | gui-v2 |
| GUI-Bridge | bridge-v2 |

`release/images.expected.json` contains the owner-approved local immutable IDs.
`release/images.published.json` and `release/images.published.env`, once generated
and committed by the publisher, contain verified registry digests. The Compose
wrapper uses those digest-pinned references when present. InfluxDB reuses its
existing official digest. Local image IDs/config digests and registry manifest
digests are not necessarily the same kind of identifier.

The baseline host launcher exactly matches the pre-Phase-B Task1 manifest:
`175bef7c4075b43f87dd81a91fd8bfcbd328462ea039c0c3c0921e276c1f9b94`.
Only lifecycle/traffic scripts and portable configuration templates are mounted;
no application source is rebuilt or overlaid. Application provenance is the
approved immutable image set, not the dirty PC2 source checkout.

## Maintainer: PC2 image publication only

Run these commands from a normal PC2 SSH terminal in this release checkout.
They do not stop, restart, modify or commit running containers. Do not run
`start.sh` on PC2.

```bash
docker login
python3 scripts/publish_images.py            # read-only ID and tag-absence checks
python3 scripts/publish_images.py --publish  # tag/push exactly the five approved images
python3 scripts/validate_release.py
```

The publisher fails closed on deployed/local ID mismatches, existing target v2
tags, conflicting local v2 tags, or unknown network/auth errors. It never uses
`docker build`, `docker commit`, force operations, or v1/final tag writes.
Publish from one terminal with no other publisher writing these new tags. Docker
push does not provide an atomic create-only tag operation; the checks cannot
exclude a concurrent external writer between the final check and push. Registry
write access must therefore be serialized. If a partial push fails, stop and
review receipts; a blind retry is intentionally rejected once any v2 tag exists.

After success, commit the two public digest receipt files and push only
`portable-v2`. Do not create `v2.0.0` yet. Do not upload runtime directories.
