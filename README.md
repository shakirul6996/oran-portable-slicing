# Portable O-RAN Simulator

**Version 2.1.1** · An integrated, Docker-based **ns-3/mmWave + Open5GS + FlexRIC** testbed for experimenting with 5G RAN slicing, E2 control, and network performance.

Portable O-RAN Simulator combines a simulated radio access network, a working 5G core, a Near-Real-Time RAN Intelligent Controller (Near-RT RIC), and a web dashboard in one deployable environment. It extends the [ns-O-RAN-flexric](https://github.com/Orange-OpenSource/ns-O-RAN-flexric) ecosystem with Open5GS connectivity, three-slice resource management, application traffic, and run-aware monitoring.

The supported installation method uses **prebuilt Docker images**; users do not need to compile ns-3, FlexRIC, or Open5GS to run the included scenario.

## What you get

| Component | Included functionality |
|---|---|
| **5G RAN simulation** | ns-3/mmWave radio scenario with configurable gNB/UE counts, radio parameters, mobility, and a slice-aware downlink scheduler. |
| **5G Core integration** | Open5GS with UE registration, PDU-session establishment, N2/NGAP signaling, and N3/GTP-U user-plane transport. |
| **O-RAN control** | FlexRIC Near-RT RIC integration for E2 setup, KPM monitoring, and E2SM-RC-based slice policy requests. |
| **RAN slicing** | Three radio slices associated with S-NSSAI, configurable target shares, per-cell RB budgets, and scheduler accounting. |
| **Application traffic** | Configurable downlink UDP workload, including a demonstration with five UEs and six flows across two PDU sessions for UE1. |
| **Web dashboard** | Simulation configuration and lifecycle controls, live KPIs, historical measurements, slicing views, and control results. |
| **Containerized deployment** | Docker Compose services, automatic image pulling, published-image digest verification, and installation-local configuration. |

## Architecture

```mermaid
flowchart LR
    RIC["FlexRIC Near-RT RIC<br/>KPM / RC xApps"] <-->|"E2"| RAN["ns-3 / mmWave RAN<br/>Slice-aware scheduler"]
    RAN <-->|"N2 / NGAP"| AMF["Open5GS AMF"]
    RAN <-->|"N3 / GTP-U"| UPF["Open5GS UPF"]
    TRAFFIC["UDP traffic generator"] --> UPF
    RAN --> METRICS["Runtime telemetry"]
    METRICS --> DB[("InfluxDB")]
    DB --> GUI["Web dashboard"]
    GUI -->|"Simulation lifecycle / slice controls"| RAN
```

The RAN processes radio scheduling and slice budgets; Open5GS provides core-network functions; FlexRIC exchanges monitoring and control messages over E2. The dashboard manages simulation runs and presents metrics collected from the integrated system.

## Components and versions

The following versions and image tags describe the **v2.1.1 packaged environment**, not a promise of compatibility with arbitrary upstream releases.

| Component | Version or configuration | Runtime image |
|---|---|---|
| **ns-3 / mmWave** | ns-3.42-based simulation environment with project-specific mmWave and O-RAN integration | `shakirulewu/oran-portable:ns3-v2.1.1` |
| **Open5GS** | **v2.7.6** | `shakirulewu/oran-portable:open5gs-v2.1.1` |
| **FlexRIC** | Bundled FlexRIC build; build configuration specifies **E2AP v1** and **E2SM-KPM v3.00** | `shakirulewu/oran-portable:flexric-v2.1.1` |
| **Web GUI / telemetry bridge / pusher** | Portable O-RAN Simulator **v2.1.1** application components | `shakirulewu/oran-portable:gui-v2.1.1` |
| **InfluxDB** | Registry-digest-pinned image for telemetry storage | Pinned in `compose.portable-v2.1.1.yaml` |
| **Deployment** | Docker Compose v2; `linux/amd64` container images | `compose.portable-v2.1.1.yaml` |

The `v2.1.1` image tags identify this project's release; they are **not** upstream software version numbers. The exact upstream release designation of the bundled FlexRIC snapshot is not asserted here. This package uses the **ns-3/mmWave lineage**, not a NORI/5G-LENA-based simulator.

## Quick start with Docker

### Requirements

- Ubuntu or another compatible **Linux x86_64** host
- **Git**, **Docker Engine**, and **Docker Compose v2**
- Permission to run Docker commands without `sudo`
- Approximately **20 GB of free disk space recommended** for the container images and runtime data

Install Docker using the [official Docker Engine instructions](https://docs.docker.com/engine/install/ubuntu/) if necessary.

### 1. Clone

```bash
git clone --depth 1 --branch portable-v2.1.1 \
  https://github.com/shakirul6996/oran-portable-slicing.git
cd oran-portable-slicing
```

### 2. Set up and start

```bash
./scripts/setup-v2.1.1.sh
./scripts/run-v2.1.1.sh
```

The setup script prepares local configuration and demo subscriber records. The run script pulls and checks the published Docker images, starts Open5GS, FlexRIC, InfluxDB, and GUI services, and prepares ns-3 for a GUI-triggered run.

**Open the dashboard:** <http://127.0.0.1:8000>

### 3. Run the included scenario

1. Open the dashboard and select **Show simulation setup**.
2. Select `scratch/scenario-zero-slicing.cc`.
3. Start with **5 UEs** and **10 seconds** of simulated time.
4. Click **Start New**.
5. Inspect the simulation grid, KPI panels, traffic measurements, and **Slicing** tab.

The bundled demonstration supports **1–10 UEs**. The default five-UE workload includes **six UDP downlink flows**, with two sessions for UE1.

### 4. Stop the environment

```bash
./scripts/stop-v2.1.1.sh
```

To start it again, run `./scripts/run-v2.1.1.sh` from the project directory.

## Monitoring and RAN control

The dashboard provides the following views and actions:

| View | What to inspect |
|---|---|
| **Simulation** | Scenario configuration, UE/cell topology, run status, Start/Stop/Reset. |
| **KPIs** | Available UE/cell measurements such as radio quality, PDCP/RLC statistics, and throughput. |
| **KPI History** | Recorded measurements from completed simulation runs. |
| **Slicing** | Slice target ratios, per-cell resource budgets, scheduler allocation, and E2 control results. |

The initial three-slice resource target is **50 / 30 / 20**. During an active run, users can submit supported target ratios through the GUI's slice-control interface. The control path is:

```text
GUI → FlexRIC control xApp → E2SM-RC → simulated RAN → slice scheduler
```

An **E2 CONTROL-ACK** confirms control-message acknowledgement; it should not be interpreted by itself as proof of a particular achieved resource share. Use the scheduler's recorded budgets and allocation windows to assess the resulting behavior.

Application-received packet counts, radio-layer KPIs, and scheduled RB-symbol occupancy represent different measurements and should not be treated as interchangeable.

## Inspecting a run

```bash
# Container status
docker ps -a

# Downlink traffic generator
docker logs --tail 50 oran-portable-demo-traffic

# UE application reception in the current scenario log
grep '\[UE-DL-RX\]' logs/runtime-slice.log

# Simulation and traffic lifecycle records
cat runtime-lifecycle/ns3-status.json
cat telemetry/workload-status.json
```

**Expected workflow:** start the infrastructure, launch the scenario from the GUI, observe registration and traffic, inspect the slicing view, and confirm that the simulation completes. Logs and measurements are available for research and troubleshooting.

## Scope and compatibility

- The distributed configuration is an integrated **simulation and experimentation environment**, not a physical 5G RAN or production-ready mobile network.
- The included Docker images and configurations form the supported v2.1.1 stack. Substituting another ns-3, mmWave, FlexRIC, or Open5GS release may require integration work.
- E2 monitoring and slice-target control are supported; complete end-to-end Core–RAN policy optimization and universal external-RIC interoperability are **not** claimed.
- The dashboard's container lifecycle functions require Docker socket access. **Use the application on a trusted host or private network**; do not expose the GUI directly to the public Internet.
- This distribution provides a **pull-only runtime path**; a clean-clone, full dependency source build is not part of the quick start.

## Upstream projects and licensing

This work builds on open-source components and their respective licenses:

- [ns-O-RAN-flexric](https://github.com/Orange-OpenSource/ns-O-RAN-flexric) and [ns-3](https://www.nsnam.org/) / mmWave — simulation and O-RAN integration foundations
- [Open5GS](https://github.com/open5gs/open5gs) — 5G Core
- [FlexRIC](https://gitlab.eurecom.fr/mosaic5g/flexric) — Near-RT RIC and xApp framework
- E2SIM and related E2 service-model components — E2 integration
- [InfluxDB](https://www.influxdata.com/) — metrics storage

See [NOTICE.md](NOTICE.md) and the [included upstream license texts](licenses/upstream/) for component attribution and license information. The combined repository does not assert a new blanket license over third-party code.

## Feedback

To report an issue or suggest an improvement, use [GitHub Issues](https://github.com/shakirul6996/oran-portable-slicing/issues). When reporting a runtime problem, include the simulator version, operating system, relevant container status, and a redacted log excerpt.
