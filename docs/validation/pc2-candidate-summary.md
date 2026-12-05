# PC2 candidate acceptance summary

This is a manually transcribed summary of accepted PC2 results. It is not raw
telemetry or a complete runtime log. No result below demonstrates a matched
baseline improvement or fresh-PC operation.

| Run ID | Scenario | Reported result | Qualification |
|---|---|---|---|
| `1796385765120` | 3 gNB, 5 UE, 10 simulated seconds | Completed, ExitCode 0 reported; 1,467 application packets received; all 5 UEs received traffic; Jain packet-count index 0.8921963; observed deferral lower bound 50; no invalid/overlapping scheduler windows; symbol uplift observed. | The complete runtime log for this earlier run is unavailable; results are based on accepted operator evidence. |
| `1796386329064` | 3 gNB, 10 UE, 10 simulated seconds | Completed, ExitCode 0 reported; 2,701 application packets received; all 10 UEs received traffic; Jain packet-count index 0.925837; sampled deferral lower bound 5; 297 windows with no overlap/unknown grants; 49 planned/final RB comparisons with zero mismatches; uplift observed in all three slices. | Available evidence is incomplete; the captured stdout does not itself establish ExitCode 0. |

Candidate ns-3 image identity reported for these runs:

- Local tag: `oran-portable-ns3:pc2-scheduler-opt-20261204T115811Z`
- Image ID: `sha256:c290813ede9abdcb0cb9e8c445d0650cdcccc9881d3d2ecdc786dc9864fc8fea`

These runs have different UE counts. They are not a paired comparison. Do not
derive optimization percentages from them. Sampled deferrals are lower bounds,
not exact totals.
