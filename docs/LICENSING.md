# License and notice inventory

This records licenses found in the exact local source inputs and file headers
reviewed for this staging package. It is not legal advice and does not assert
that the combined distribution may be published without further review.

## Verified component evidence

| Component/files | Evidence found | Staged notice text |
|---|---|---|
| ns-O-RAN-flexric and selected ns-3/mmWave files | Upstream repository `LICENSE.txt` is GPL-2.0; the local mmWave archive contains a GPL-2.0 root license, plus separate `src/nr/LICENSE` and `contrib/oran-interface/LICENSE`. Staged C++ files retain GPL-2.0 headers. | `licenses/upstream/GPL-2.0-ns-O-RAN-flexric.txt`, `GPL-2.0-ns3-mmwave.txt`, `GPL-2.0-ns3-nr-submodule.txt`, `GPL-2.0-oran-interface.txt` |
| FlexRIC snapshot | Local source archive contains OAI Public License 1.1. It also contains MIT `alg_ds` and a bundled asn1c `COPYING` with its own BSD-style terms. | `OAI-Public-License-1.1-FlexRIC.txt`, `FlexRIC-alg_ds-LICENSE.txt`, `FlexRIC-bundled-asn1c-COPYING.txt` |
| Open5GS v2.7.6 | Locked archive commit `d9d3abdd480be96fac3bc8a997e83446648763ca` contains GNU AGPL-3.0. Some staged wrapper files carry `BSD-3-Clause-Open-MPI` SPDX identifiers. | `AGPL-3.0-Open5GS.txt`, `BSD-3-Clause-Open-MPI.txt` |
| E2SIM/KPM v3 | The local archive has no standalone `LICENSE` file. Its README/source header attributes code to AT&T Intellectual Property and Nokia and states Apache-2.0 terms. | `Apache-2.0-E2SIM.txt`; retain upstream file headers. |

The ns-O-RAN-flexric upstream license is also listed in the upstream project
repository at <https://github.com/Orange-OpenSource/ns-O-RAN-flexric>.
Open5GS source and license are available at
<https://github.com/open5gs/open5gs/tree/d9d3abdd480be96fac3bc8a997e83446648763ca>.
The SPDX text for the BSD variant is at
<https://spdx.org/licenses/BSD-3-Clause-Open-MPI.html>.

## Required before publication

1. Perform a complete file-level SPDX/copyright scan of every redistributed
   source archive and compiled image, including generated ASN.1, submodules,
   fonts, JavaScript, Python wheels, npm packages, system packages and MongoDB.
2. Reconcile the exact OAI Public License 1.1 text and its redistribution
   conditions with the desired public Docker/source distribution.
3. Confirm notices for all E2SM/KPM generated source files; the E2SIM archive's
   missing standalone license file does not prove that every file shares the
   README's Apache-2.0 terms.
4. Review the GPL-2.0 modification-notice requirements for the staged modified
   source files. Candidate source content is preserved byte-for-byte for
   runtime provenance; this package has not added per-file modification
   banners that would alter the archived scheduler checksum.
5. Choose a project-level license for original additions and documentation,
   confirm contributor rights, and determine how those original files are
   distributed alongside GPL-2.0, AGPL-3.0, OAI Public License and Apache/BSD
   components. No project-wide license is asserted here.
6. Produce the final image SBOM/license report from the exact published image
   digests and include all required notices/source offers.

The checked-in `NOTICE.md` provides attribution, while `licenses/upstream/`
contains copied license text from locked archives or the system's canonical
license-text package. Neither is a substitute for the final dependency and
legal review above.
