# Portable O-RAN Simulator v2.1 — candidate changelog

## Candidate content

- Packages the integrated ns-3 mmWave RAN, FlexRIC Near-RT RIC, Open5GS 5GC,
  telemetry pipeline and web dashboard as a pull-only Compose distribution.
- Carries the reviewed multi-slice feasibility/symbol-span scheduler source
  and the accepted PC2 candidate evidence summarized in
  `validation/pc2-candidate-summary.md`.
- Shares one GUI image between the GUI, bridge and pusher services.
- Separates infrastructure startup from simulation launch; the gated
  `ns3-ran` service is created but remains stopped until GUI **Start New**.
- Generates installation-local Open5GS subscriber records and an InfluxDB
  password instead of packaging PC2 subscriber credentials.

## Not yet release-verified

- Docker Hub tags/digests have not been verified or published.
- No fresh-PC installation has passed acceptance.
- The release branch/tag and final source license/notices remain pending.
- No GNN, Non-RT RIC optimizer, Core–RAN joint optimizer, or measured energy
  saving claim is included.
- Candidate measurements are not a matched baseline improvement claim.
