# Portable O-RAN Simulator v2.1 — Fresh-PC Acceptance Report

**Date:** 2026-12-17  
**Branch:** `portable-v2.1`  
**Status:** **IN PROGRESS — NOT YET ACCEPTED**  
**Scope:** Release installer and fresh-host runtime; no ICGHIT research images or datasets deleted.

## Executive summary

The PC2 development setup previously exercised integrated ns-3/Open5GS/FlexRIC features. The published v2.1 candidate did **not** yet pass one-command installation and functional acceptance on a separate host. PC1 and a colleague's machine exposed image-selection, stale-container and runtime issues. The installer and documentation were corrected on the release branch; those changes remain to be verified in a fresh-PC run before declaring success. This is an incident/acceptance report, **not** a claim of successful final verification.

## Findings and evidence

| ID | Evidence / observation | Status and interpretation |
|---|---|---|
| F1 | `.env.v2.1.example` pinned `GUI_IMAGE=shakirulewu/oran-portable:gui-v2.1`; Compose fallback was already `gui-v2.1.1`. PC1 and colleague host ran `gui-v2.1`. | **Confirmed deployment mismatch.** Explicit env pin wins over Compose fallback. |
| F2 | `scripts/run-v2.1.sh` did not pull `ns3-ran`; used `create --no-recreate`. PC1 retained `oran-portable-ns3:final`. | **Confirmed stale-container risk.** |
| F3 | PC1 root filesystem reached 100% available-space usage; Docker pull and GUI container recreation failed with `no space left on device`. | **Confirmed host capacity blocker**, not a general reason to delete experiment builds. |
| F4 | PC1 MongoDB log: `Writing to log file failed, aborting application` for `/tmp/mongodb.log`. `mongod` absent and port 27017 refused connections. | **Confirmed failure mode**; disk exhaustion is strongly implicated. |
| F5 | After reserving additional filesystem availability and restarting only Open5GS, `mongod` listened on 127.0.0.1:27017. GUI `gui-v2.1.1` logged `Auto-provision PASS: 5 UEs` and `POST /start_simulation 200 OK`. | **Provisioning recovered**; HTTP 200 does not prove successful RAN simulation. |
| F6 | PC1 stale `ns3:final` started on Dec 17 and aborted at simulation t=0.1 s: `Strict S-NSSAI binding requires a registered RAN-UE-NGAP-ID`; exit code 250. | **Failed old-image run**, not an acceptance result for `ns3-v2.1`. |
| F7 | Colleague machine ran `gui-v2.1` and its ns-3 run aborted with `RealtimeSimulatorImpl::Schedule(): Negative delay`. | **Observed separate failure**; correct-image reproduction outstanding. |

## Release-branch corrections committed

1. `.env.v2.1.example`: corrected GUI image pin to `gui-v2.1.1`; removed obsolete staging-only wording.
2. `scripts/setup-v2.1.sh`: migrates **only** the exact superseded GUI default pin in existing local `.env.v2.1`, leaving unrelated custom image pins and local credentials untouched.
3. `scripts/run-v2.1.sh`: checks for active ns-3 run, explicitly pulls the `ns3-ran` published image before container changes, and recreates the gated stopped/created `ns3-ran` container. Optional demo traffic has an active-container guard and recreate behavior.
4. `README.md`: reflects published image tags, verified failure modes, current candidate status and updated acceptance instructions.

**Important:** The installer updates were committed on GitHub; at report time no evidence establishes that the revised script has been exercised end-to-end on PC2 or a clean PC. No Docker Hub rebuild is asserted. All previously published experimental/legacy image tags remain untouched.

## Minimum PC2 preflight

On PC2, use the actual checkout `~/ORAN-PORTABLE-SIM-v2.1`:

```bash
cd ~/ORAN-PORTABLE-SIM-v2.1
git status --short
git pull --ff-only origin portable-v2.1
bash -n run.sh scripts/setup-v2.1.sh scripts/run-v2.1.sh
docker compose --env-file .env.v2.1 -f compose.portable-v2.1.yaml config --quiet
```

Before executing `./run.sh`, make sure no active PC2 ns-3 research run should be interrupted; the release script explicitly refuses to recreate an active RAN. Avoid executing installer scripts over a live research experiment. For isolation, test using a separately planned deployment/Compose project; Docker fixed `container_name` values mean a second checkout alone is **not** sufficient isolation.

## Fresh-PC acceptance matrix (fill after actual execution)

| Test | Expected proof | Result |
|---|---|---|
| Image selection | GUI/bridge/pusher `gui-v2.1.1`; RAN `ns3-v2.1` from container inspect | **PENDING** |
| One-command installer | Clone branch; `./run.sh` exits 0; infra healthy; RAN is Created | **PENDING** |
| MongoDB/5GC | port 27017 listening, successful subscriber provisioning, AMF/SMF/UPF healthy | **PENDING** |
| GUI 5 UE / 3 gNB / 10 s | Fresh run_id, successful exit code, populated run-scoped KPI output | **PENDING** |
| GUI 10 UE / 3 gNB / 10 s | New run_id, success, separate history/KPI records | **PENDING** |
| N2/NGAP | Registration and PDU session evidence | **PENDING** |
| N3/GTP-U | Directional UL/DL packet and bearer/TEID evidence | **PENDING** |
| FlexRIC/E2 | E2 setup, KPM indications, RC control plus observed scheduler effect | **PENDING** |
| Slicing | 50/30/20 target and schedule windows; requested vs applied vs measured separated | **PENDING** |
| Lifecycle | Start, Stop, Reset, completed/failed correct statuses | **PENDING** |
| Rollback/data preservation | Legacy ICGHIT builds, persistent volumes and credentials retained | **PENDING** |

## Release decision

**No-go for stable/latest v2.1 until all mandatory acceptance tests pass.** Preserve PC1's legacy ICGHIT and energy experiment containers/images; do not execute broad `docker system prune`, `compose down -v`, or destructive database resets. PC1's 80 GB Linux partition has insufficient headroom for reliable full-image deployment: resolve capacity without deleting protected research artefacts before final PC1 acceptance.

The pending tests are actionable next steps, not completed results.
