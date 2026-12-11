# Proposed v2.1 image map

These references are placeholders for release planning. Docker Hub access was
not verified during staging; do not set `PORTABLE_REGISTRY_TAGS_VERIFIED=1`
until each tag is confirmed to exist and its immutable digest is recorded.

| Compose service(s) | Proposed image | Current evidence |
|---|---|---|
| `open5gs`, `demo-traffic` | `shakirulewu/oran-portable:open5gs-v2.1` | Proposed; registry existence/digest pending |
| `flexric` | `shakirulewu/oran-portable:flexric-v2.1` | Proposed; registry existence/digest pending |
| `ns3-ran` | `shakirulewu/oran-portable:ns3-v2.1` | Proposed; registry existence/digest pending |
| `gui`, `gui-bridge`, `gui-pusher` | `shakirulewu/oran-portable:gui-v2.1.1` | Shared-image mapping; proposed tag pending |
| `influxdb` | `influxdb@sha256:2601e27d6b7eac276017d7ea48d2685d52639cea974744b5877924376283a4cd` | Existing Compose digest pin; verify availability on target platform |

The candidate ns-3 source evidence records local image
`oran-portable-ns3:pc2-scheduler-opt-20261204T115811Z` with image ID
`sha256:c290813ede9abdcb0cb9e8c445d0650cdcccc9881d3d2ecdc786dc9864fc8fea`.
That local image identity does not prove a v2.1 Hub image was published. Image
IDs for GUI, Open5GS, FlexRIC and Bridge were unavailable for this package.

The staged helper for a clean local Open5GS candidate is
`scripts/build-open5gs-v2.1.sh`; it does not publish. After build and saved
layer verification, `scripts/tag-v2.1-images.sh <verified-local-open5gs-tag>`
adds local v2.1 names for Open5GS, ns-3, FlexRIC and the shared GUI/Bridge/Pusher
image. The helper never pushes and refuses existing local target tags.

## Pre-publication checks

1. Confirm each proposed tag does not overwrite any existing image.
2. Publish from the reviewed/verified local image IDs and record manifest digests.
3. Confirm the GUI, Bridge and Pusher resolve to one identical GUI digest.
4. Replace tag-only Compose defaults with digest-pinned references for the
   final install artifact, while retaining a documented version tag.
5. Pull and start the exact Compose package on a separate clean host.

The Open5GS image must be newly assembled from the staged sanitized recipe or
otherwise proven free of historical subscriber records in every layer. Do not
reuse an older image merely because its tag has the expected name.


## GUI provisioning compatibility fix

The initial gui-v2.1 image used the obsolete
provision_subscribers module, which was absent from
the published Open5GS image.

gui-v2.1.1 includes the updated data_controller.py
that invokes /open5gs/add_users.py.

The corrected controller passed static verification.
Fresh-PC Start New and end-to-end acceptance remain pending.
