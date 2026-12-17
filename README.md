# Portable O-RAN Simulator

## An Extended Version of ns-O-RAN-flexric with Open5GS Integration and Network Slicing Support

![Release candidate](https://img.shields.io/badge/release-v2.1%20candidate-blue)
![PC2 candidate validation](https://img.shields.io/badge/PC2%20candidate-runtime%20evidence-green)
![Fresh PC validation](https://img.shields.io/badge/fresh%20PC-validation%20pending-orange)

> **Release status:** v2.1 is a published release candidate. The Docker images are published, including the corrected GUI image `gui-v2.1.1`. Fresh-PC installation and end-to-end simulation acceptance are not yet complete.

This project extends the [ns-O-RAN-flexric](https://github.com/Orange-OpenSource/ns-O-RAN-flexric) simulation environment with an Open5GS 5G Core, runtime RAN slice policies, a feasibility-aware mmWave scheduler, run-aware KPI collection, and a web dashboard. The project builds on upstream ns-3/mmWave and FlexRIC functionality; it is not an original NORI or 5G-LENA implementation.

The README structure follows the comprehensive technical-documentation approach used by [NORI](https://github.com/lasseufpa/nori). All descriptions below are specific to this project and its inspected source and evidence.

## Navigation

- [Overview](#overview)
- [What you get](#what-you-get)
- [How it works](#how-it-works)
- [Components and compatibility](#components-and-compatibility)
- [Quick start](#quick-start-with-docker)
- [Run a simulation](#running-simulations-through-the-gui)
- [Three-slice resource allocation](#three-slice-resource-allocation-and-e2-control)
- [MAC scheduling](#mac-scheduling-and-two-pass-symbol-uplift)
- [Dashboard](#dashboard-and-screenshots)
- [KPIs](#runtime-kpis-and-monitoring)
- [Validation](#pc2-runtime-validation)
- [Fresh-PC acceptance report](docs/validation/fresh-pc-v2.1-acceptance.md)
- [Troubleshooting](#troubleshooting)
- [Documentation and release notes](#documentation-and-release-notes)
- [Acknowledgments and license](#upstream-acknowledgment-licensing-and-contact)
- [v2.1 publication checklist](#v21-publication-and-fresh-pc-checklist)

## Overview

Portable O-RAN Simulator provides a reproducible research environment for exercising an ns-3 mmWave RAN, a FlexRIC Near-RT RIC, and an Open5GS 5G Core together. The RAN connects to the core over N2/NGAP for control-plane procedures and N3/GTP-U for user-plane traffic. FlexRIC connects to the simulated RAN over E2 for KPM monitoring and RAN control.

The work extends the ns-O-RAN-flexric base with these project contributions:

1. **Open5GS integration:** real Open5GS registration, PDU-session setup, N2/NGAP and N3/GTP-U paths in the integrated scenario.
2. **RAN slicing:** S-NSSAI-to-radio-slice association and configurable per-slice target/minimum/maximum/dedicated resource policies.
3. **Feasibility-aware scheduling:** a bounded two-pass procedure that checks slice-limited RB/TB/RLC feasibility, then considers legal shared downlink symbol-span uplift using the scheduler's AMC and RLC grant path.
4. **FlexRIC integration:** E2 Setup, E2SM-KPM indications, and E2SM-RC slice-control requests are supported by the integrated source. A control ACK is evidence of control-message handling; scheduler logs are used separately to verify an observed target update.
5. **KPI and dashboard pipeline:** telemetry ingestion, run-aware historical queries, freshness-aware live presentation, scheduler windows, and compact dashboard views.
6. **Portable deployment:** Docker Compose definitions, pinned build inputs, and lifecycle-gated simulation startup are provided. The published v2.1 pull-only installer is `compose.portable-v2.1.yaml`; the PC2 development environment remains separate.

The platform does **not** implement a GNN, a Non-RT RIC optimizer, or complete joint Core–RAN policy management. The Near-RT xApp changes RAN slice targets; it does not coordinate Open5GS PCF/SMF policy or perform end-to-end Core–RAN optimization.

## What you get

| Capability | Implementation | Evidence boundary |
|---|---|---|
| mmWave RAN simulation | ns-3 scenario `scratch_scenario-zero-slicing`, with the project mmWave stack and custom scheduler | Source and scenario builds are recorded in the candidate evidence archive. |
| 5G Core | Open5GS 5GC connected to the simulated RAN through N2 and N3 | PC2 runs have exercised registration, sessions and traffic. Fresh-PC interoperation remains pending. |
| Near-RT RIC | FlexRIC with E2 Setup, KPM monitoring and RC control integration | KPM/RC execution evidence exists for PC2. Do not infer successful scheduler enforcement from an ACK alone. |
| Three radio slices | Slice IDs 1–3 associated with core S-NSSAI values and per-cell resource policies | Scheduler snapshots and windows record budget and scheduled RB-symbol attribution. Policy ratios are not measured utilization. |
| Multi-PDU UE | UE1 can establish PSI 5 and PSI 6 sessions with separate application ports | The integrated scenario configures both sessions; run acceptance should verify each receiver counter. |
| Feasibility-aware DL scheduling | Slice-constrained PF allocation, AMC-derived TB checks, RLC grant feasibility and bounded symbol uplift | Candidate logs include `[DL-SYMBOL-PLAN]` and planned/final share comparisons. Runtime benefits are not claimed without matched comparisons. |
| Run lifecycle | Infrastructure starts independently; GUI Start New owns simulation launch; Stop and Reset update lifecycle state | The current launcher and lifecycle integration are in the source tree. Fresh-PC behavior remains to be accepted. |
| KPI history | Run-scoped measurements with source timestamps and separately tracked ingestion progress | Historical run selection and charts are implemented. Supported metrics and limitations are listed below. |
| Docker deployment | Compose services for core, RIC, database, GUI, bridge, pusher and gated RAN/traffic containers | The v2.1 installer references published Docker Hub tags. Clean-PC functional acceptance is pending. |

## How it works

```mermaid
flowchart LR
    UE[UE applications and radio devices] <-->|mmWave PHY / MAC / RLC / PDCP| RAN[ns-3 mmWave RAN\ncustom slice-aware scheduler]
    RAN <-->|N2: NGAP over SCTP| AMF[Open5GS AMF]
    RAN <-->|N3: GTP-U over UDP| UPF[Open5GS UPF]
    UEAPP[Downlink traffic generator] --> UPF
    RAN <-->|E2: KPM monitoring and RC control| RIC[FlexRIC Near-RT RIC\nKPM and slice-control xApps]
    RAN --> TEL[Telemetry files and KPI exporter]
    TEL --> DB[(InfluxDB)]
    DB --> GUI[Web dashboard\nGUI / bridge / pusher]
    LIFE[Lifecycle and run metadata] --> RAN
    LIFE --> GUI
```

### Control plane

The ns-3 RAN's Open5GS integration exchanges N2/NGAP signaling with the AMF. Open5GS owns core-side UE registration and PDU-session procedures; the integrated RAN handles the corresponding radio/core association and bearer setup. The E2 connection is separate: FlexRIC is the Near-RT RIC, while the scheduler remains in the simulated RAN.

### User plane

For downlink, the configured server/generator sends UDP traffic through the Open5GS UPF. The UPF forwards user packets over N3/GTP-U to the RAN, which maps the session/bearer to radio logical channels and schedules it through PDCP, RLC, MAC and PHY. The UE application receiver records delivered datagrams. Uplink follows the reverse radio-to-RAN-to-UPF path. Application delivery, PDCP counters and scheduler occupancy are separate measurements and should not be substituted for one another.

### Policy ownership

Open5GS supplies core session and S-NSSAI context. The RAN maps that context to a local radio slice. FlexRIC RC control can update slice target ratios at the RAN scheduler. The scheduler applies local budgets and grant decisions. This is RAN resource control, not proof that the Open5GS core independently enforces per-slice radio QoS.

## Components and compatibility

| Component | Role | Version/source note |
|---|---|---|
| ns-3 mmWave and ns-O-RAN-flexric base | Discrete-event simulation, radio stack and O-RAN integration base | Source overlays are included in this staging package; complete build archives are not. See `docs/BUILD-NOTES.md`. |
| Integrated scenario | Open5GS registration/session setup, slice binding and application traffic setup | `source/ns3-updates/scratch/scenario-zero-slicing.cc` |
| FlexRIC | Near-RT RIC and E2 interface | Published `shakirulewu/oran-portable:flexric-v2.1` candidate; record digest during acceptance. |
| Open5GS | 5G Core | Source preparation identifies v2.7.6 and commit `d9d3abdd480be96fac3bc8a997e83446648763ca`; published candidate `open5gs-v2.1` requires fresh-PC acceptance. |
| InfluxDB | KPI storage | Staged Compose pins an InfluxDB image digest. |
| GUI, bridge and pusher | Lifecycle controls, visualization and telemetry ingestion | All three use `shakirulewu/oran-portable:gui-v2.1.1` in `compose.portable-v2.1.yaml`. |
| Docker platform | Compose deployment | Published pull-only Compose targets `linux/amd64`. |

Compatibility is tied to the candidate images and configuration. The staged source tree is not a complete from-source build bundle; it should not be generalized to arbitrary ns-3, mmWave, Open5GS, FlexRIC or Docker versions.

## Quick Start

**Requirements:** Ubuntu/Linux (x86_64), Docker Engine, Docker Compose v2, and Git.

### Clone the repository

```bash
git clone -b portable-v2.1 https://github.com/shakirul6996/oran-portable-slicing.git
cd oran-portable-slicing
```

### First-time setup

Docker images and local configuration are prepared automatically when the simulator starts. No separate setup command is required.

### Start the simulator

```bash
chmod +x run.sh
./run.sh
```

### Open the dashboard

The dashboard opens automatically when a desktop browser is available:

http://127.0.0.1:8000

Click **Start New** to launch a simulation.

> **Release status:** v2.1 is a published candidate. Fresh-PC installation validation is pending.

### Services and startup behavior

The startup script pulls `open5gs`, `flexric`, `influxdb`, the corrected `gui-v2.1.1` for GUI/bridge/pusher, and `ns3-v2.1`. It starts infrastructure and recreates the gated `ns3-ran` container in a non-running state under the `simulation` profile, refusing to interrupt an actively running RAN. If enabled, it also creates the optional `demo-traffic` container without starting it. The dashboard listens at `http://127.0.0.1:8000`.

This setup mounts the Docker socket into the GUI so it can manage the gated simulation container. Use it on a trusted research host; it is not a hardened multi-tenant or public-facing deployment. InfluxDB is bound to loopback, and persistent named volumes retain database and Open5GS state.

## Running simulations through the GUI

1. Start the prepared infrastructure with `./run.sh` (it performs configuration setup and pulls the published images).
2. Open `http://127.0.0.1:8000` on the host.
3. Review the simulation configuration and choose a scenario, seed/run values, cell/UE counts, radio settings and traffic parameters.
4. Select **Start New**. The backend creates a run identity and launches the ns-3 scenario; optional traffic starts through the configured lifecycle path when readiness conditions are satisfied.
5. Observe lifecycle status, live KPIs, scheduler data and E2 status. Distinguish fresh live samples from retained historical measurements.
6. Use **Stop** to stop an active simulation/traffic process while leaving infrastructure services running. **Reset** clears run state; it does not automatically start another simulation.
7. A naturally completed run is shown as completed and remains selectable in KPI History.

For reproducible comparisons, record the full GUI/configuration export, simulation run ID, random seed and run number, policy transition times, traffic workload and image identities. A matching nominal seed alone does not guarantee identical outcomes if scenario inputs or software images differ.

## Three-slice resource allocation and E2 control

The integrated scenario defines three radio slices with initial target weights of **50/30/20**. The scenario policy definitions include configured minimum, maximum and dedicated ratios; the scheduler computes cell-specific RB budgets under those constraints. These values describe policy and frequency-resource budgets, not measured traffic or utilization.

The control path is:

```text
GUI slice-control request
  → FlexRIC RC control xApp
  → E2SM-RC control message
  → ns-3 RAN control handler
  → per-cell scheduler target update
  → slice RB budgets and UE scheduling
  → SLICE-SNAPSHOT / SLICE-WINDOW evidence
```

KPM monitoring and RC control are separate E2 functions. The simulator source advertises KPM function ID 2 and RC function ID 3 in its local configuration; these are implementation identifiers, not a claim that every external RIC supports the same model. An E2 control ACK confirms message handling, but the effective scheduler target and subsequent resource window must be observed independently.

The GUI reports requested policy, control/ACK state, scheduler-observed targets, per-cell RB budgets and recorded scheduled RB-symbol occupancy as distinct concepts. A target ratio does not mean that the same percentage of RBs or payload was actually used. Source files are included under `source/gui/topology-clock/` and `source/ns3-build/`; raw scheduler accounting semantics are documented in the source comments and `docs/BUILD-NOTES.md`.

## MAC scheduling and two-pass symbol uplift

The custom scheduler retains proportional-fair selection and per-slice constraints. Its bounded feasibility procedure has two stages:

1. **Slice-limited RB feasibility:** calculate candidate transport-block sizes using the configured mmWave AMC and test the actual queued RLC grant within each slice's allowed RB range. Feasible RB shares are allocated without exceeding the slice budget; the scheduler's final RLC grant guard remains active.
2. **Shared DL symbol-span selection:** when fresh downlink symbol slack remains after reservations, evaluate candidate shared symbol spans using per-slice service calculations and the actual AMC/RLC feasibility path. The selected span is constrained by the available fresh symbols and the existing scheduling reservations.

The implementation emits bounded `[DL-SYMBOL-PLAN]` and `[DL-SYMBOL-RB-COMPARE]` diagnostics, including the attempted/accepted uplift state and comparable planned/final RB shares. These diagnostics establish whether uplift decisions occurred and whether planned shares were applied. They do not establish that every added symbol produced successful PHY payload, nor do they guarantee higher throughput or fairness. The scheduling code is a project adaptation in the PC2 mmWave MAC; it is not a claim of exact NORI or 5G-LENA algorithm equivalence.

Scheduled RB-symbol occupancy is the scheduler's recorded grant occupancy. It is not equivalent to successful payload utilization, spectrum efficiency, or measured PHY resource use. Legacy DU PRB estimates are shown separately where present.

## Dashboard and screenshots

The web interface provides these views:

| View | Purpose |
|---|---|
| Observe simulation grid | Current-run topology and lifecycle state; the grid is empty outside a verified running run. |
| Observe KPIs | Compact live or last-recorded UE/cell KPI cards with freshness and support states. |
| KPI History | Select a run by recorded start time and inspect run-specific measurements, summaries and time series. |
| Observe ES | Existing energy-saving xApp controls and charts; unsupported state/baseline measurements remain unverified rather than fabricated. |
| Slicing | Requested/effective targets, E2 control status, RB budgets, scheduler windows and policy comparisons. |

No v2.1 screenshots are included yet. Before publication, capture reviewed idle, active, completed/history and slicing views from the final candidate. Review for internal IP addresses, subscriber identifiers, tokens and other sensitive details.

## Runtime KPIs and monitoring

The application exposes run-scoped UE and cell records through the pusher, InfluxDB and GUI API. Source measurement time is distinct from wall-clock ingestion progress; freshness is not inferred by comparing simulation time to wall-clock time.

| Measurement | Scope and units | Interpretation and limitation |
|---|---|---|
| Application UDP RX | UE / flow, packet count and bytes | Receiver-delivered application packets; use per-flow/session counters to validate both UE1 sessions. This is not a radio-layer counter. |
| PDCP throughput and volume | UE or trace-cell, kbit/s and bytes as labeled | Trace-derived values. Some legacy UE rates cover LCID 3; they are not aggregate application goodput. Cell PDCP trace volume covers the explicitly observed data bearers and trace-cell ownership. |
| PDCP delay | UE or packet-count-weighted cell statistic; source units are explicitly labeled (UE source uses 0.1 ms units) | PDCP-layer delay, not end-to-end application latency. Cell aggregation uses measured delay sums and packet counts. |
| Serving UE SINR | UE in dB; per-cell median with population and window metadata | Cell display is a median over valid serving-UE samples associated with that mmWave cell; it is not an intrinsic cell SINR. |
| RRC context count | Cell, count | Count of recorded RRC contexts, not a time-averaged active downlink UE metric. |
| Scheduler RB budget | Cell/slice, RB | Frequency-domain policy budget at a decision time. It is not actual allocation or utilization. |
| Scheduled occupancy | Cell/slice, RB-symbols and recorded window capacity | Scheduler-grant accounting over a window. Slice attribution and unattributed allocation are preserved; this is not confirmed PHY success or payload utilization. |
| Legacy DU PRB metrics | Cell or UE according to source schema | DU estimates; not interchangeable with final scheduler RB-symbol occupancy. |
| Energy-saving state and savings | Not currently supported as verified measured values | The GUI may expose controls, but no authoritative operational cell-state measurement or matched energy baseline is claimed here. |

The history interface separates **Recorded**, **Missing**, **Unsupported** and **Unavailable** states and preserves legitimate zero values. Historical aggregates are computed within the selected run's recorded interval to avoid mixing overlapping UE/cell identifiers between runs. Metric mappings are included in `source/gui/topology-clock/src/http/data_controller.py` and `source/gui/topology-clock/src/templates/chart.html`.

## PC2 runtime validation

Candidate run summaries and their evidence limitations are recorded in [`docs/validation/pc2-candidate-summary.md`](docs/validation/pc2-candidate-summary.md). The 5-UE and 10-UE observations are not a matched baseline comparison. No throughput improvement is claimed, and these PC2 results do not verify v2.1 on a fresh PC.

## Troubleshooting

> **Fresh-PC candidate caveat (17 December 2026):** PC1 and a colleague's host exposed an old GUI tag in `.env.v2.1.example`, omitted ns-3 image pull and stale ns-3 container reuse. These installer gaps have been patched in `portable-v2.1` but the revised one-command workflow has **not yet passed** a complete clean-PC acceptance test. PC1 additionally ran out of disk space, after which MongoDB aborted on a log-write failure; `docker restart oran-portable-open5gs` recovered MongoDB. Do not treat `POST /start_simulation 200` as a completed ns-3 run. See the [acceptance report](docs/validation/fresh-pc-v2.1-acceptance.md).


| Symptom | Checks |
|---|---|
| Old GUI image `gui-v2.1` is selected | Pull the latest `portable-v2.1` release scripts and use `./run.sh`; `setup-v2.1.sh` migrates the exact superseded default pin to `gui-v2.1.1`. Custom pins are not overwritten. |
| Old ns-3 `:final` image persists | Release script now explicitly pulls `ns3-v2.1` and recreates stopped/created gated ns-3 containers; active RAN runs are protected. |
| MongoDB `127.0.0.1:27017` connection refused | Check free disk space and Open5GS logs; a log-write failure can terminate mongod despite core processes being up. Protect volumes. |
| Dashboard is unavailable | Confirm the GUI container is healthy and port 8000 is available on loopback. Inspect the GUI service logs. The current Compose file uses host networking. |
| Dashboard loads but no simulation is running | This is expected after infrastructure startup. `scripts/run-v2.1.sh` creates `ns3-ran` but does not run the scenario. Use **Start New** in the GUI. |
| Start New cannot launch the RAN | Confirm Open5GS health, FlexRIC startup, the Created state of `ns3-ran`, writable lifecycle/log/telemetry mounts, and the GUI's Docker socket access. Do not manually run the scenario entrypoint around the GUI launch gate. |
| No downlink receiver packets | Check PDU-session setup, route readiness, selected flow/port configuration, demo-traffic enablement and run-scoped UE receiver output. Distinguish generator readiness from simulation time; ten simulated seconds may take longer than ten wall-clock seconds. |
| Slice ACK appears but budget does not change | Check the E2 control result, scheduler-observed target logs and subsequent per-cell `SLICE-SNAPSHOT` records separately. The ACK alone is not enforcement evidence. |
| KPI shows stale/missing/unsupported | Check the selected run, source timestamp, wall-clock ingestion progress, telemetry file presence and metric support state. A missing sample is not a measured zero. |
| Compose reports missing configuration | Provision local Open5GS environment/subscriber data and any required runtime files. Never copy live credentials into a public example. |
| Candidate run differs from a reference run | Compare image identity, cells, UEs, radio settings, random seed/run, traffic rate/packet size/flows/duration, slice policy and measured interval before attributing a difference to scheduling. |

Useful references in this package include [`docs/`](docs/) and [`compose.portable-v2.1.yaml`](compose.portable-v2.1.yaml). Internal audit reports and raw/restricted runtime evidence are intentionally excluded.

## Documentation and release notes

| Document | Contents |
|---|---|
| [`docs/BUILD-NOTES.md`](docs/BUILD-NOTES.md) | Pull-only installation boundary and source-build limitations. |
| [`docs/IMAGE-MAPPING.md`](docs/IMAGE-MAPPING.md) | Image-tag mapping and digest verification requirements; older staging notes may remain. |
| [`docs/LICENSING.md`](docs/LICENSING.md) | Upstream license/notice inventory. |
| [`docs/validation/pc2-candidate-summary.md`](docs/validation/pc2-candidate-summary.md) | Candidate evidence summary and provenance limits. |
| [`docs/PUBLISHING-CHECKLIST.md`](docs/PUBLISHING-CHECKLIST.md) | Guarded future branch/image publication steps. |

The release changelog and manifest are candidate artifacts. Registry digests, reviewed screenshots and successful fresh-PC end-to-end results remain pending. See [fresh-PC acceptance report](docs/validation/fresh-pc-v2.1-acceptance.md). Identify v2.1 as recommended/latest only after published images pass a clean-PC installation and acceptance run.

## Upstream acknowledgment, licensing and contact

This project extends the [ns-O-RAN-flexric project](https://github.com/Orange-OpenSource/ns-O-RAN-flexric) and incorporates upstream ns-3/mmWave and FlexRIC components. Please consult each vendored source archive and component's license and notices before redistribution. The current checkout does not contain a single root-level license file that unambiguously licenses the complete combined distribution; no project-wide license is asserted here. Before publishing source or images, include the applicable notices and resolve the top-level project licensing decision.

The scheduling work is a PC2 project adaptation. References to [NORI](https://github.com/lasseufpa/nori) and [5G-LENA](https://gitlab.com/cttc-lena/nr) describe technical comparison sources, not authorship or code provenance for this simulator.

For project questions, use the [existing GitHub repository](https://github.com/shakirul6996/oran-portable-slicing) and its issue tracker. The repository URL is retained; v2.1 is intended to be a separate release branch/release, subject to branch and release checks below.

## v2.1 publication and fresh-PC checklist

Before publishing, complete and record each item:

1. **Verify Git state and branch names.** Use the existing `portable-v2.1` release-candidate branch and confirm local state before testing. Preserve `main`, `portable-final` and `portable-v2`; do not rewrite or merge them.
2. **Review release contents.** Include only reviewed source and documentation. Exclude credentials, private subscriber/authentication data, environment files, raw runtime logs, private telemetry, Docker snapshots and `audit/.../restricted/` evidence.
3. **Resolve license and source artifacts.** Add appropriate upstream notices and a clear top-level license decision. Confirm that a fresh clone has every distributable source/dependency artifact or a documented, hash-verified acquisition process.
4. **Finalize image references.** Published candidate tags are `open5gs-v2.1`, `flexric-v2.1`, `ns3-v2.1` and `gui-v2.1.1`. Verify availability and record immutable digests/platforms; GUI/Bridge/Pusher must share one image digest. Do not overwrite existing tags.
5. **Publish a pull-only Compose package.** Confirm it has no local `build:` requirement, uses the published image digests/tags, documents safe environment-template creation, preserves persistent volumes, and starts infrastructure without automatically executing ns-3.
6. **Validate on a separate PC.** Clone the unchanged repository URL and use only the published v2.1 image package. Verify infrastructure startup, idle grid, GUI Start/Stop/Reset, normal completion, a 5-UE and a 10-UE run, Open5GS registration and sessions, N2/N3 traffic, E2/KPM/RC evidence, KPI history/freshness, slice accounting, and rollback.
7. **Publish and update status.** The candidate branch and Docker Hub tags already exist. After successful acceptance, record image digests/checksums, add evidence and changelog, then mark v2.1 recommended/latest stable.

Release commands and published tag references are documented; image digests, reviewed screenshots and successful fresh-PC results remain to be verified. The existing `portable-v2` branch and its published-paper reference must remain unchanged.
