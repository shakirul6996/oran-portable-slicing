# Third-party attribution notices

This file identifies upstream components present in the staged candidate. It
does not grant a project-wide license or replace file-level copyright notices.

- **ns-O-RAN-flexric** — Orange-OpenSource, repository
  <https://github.com/Orange-OpenSource/ns-O-RAN-flexric>. Upstream root
  `LICENSE.txt` is GNU GPL version 2. The staged mmWave/ns-3 source snapshot
  includes its GPL-2.0 license text; preserve source notices and modified-file
  attribution in redistributed source.
- **ns-3/mmWave** — staged source files retain their GPL-2.0 headers. The
  source archive also contains `src/nr/LICENSE` and
  `contrib/oran-interface/LICENSE`; check component-specific terms before
  redistribution of those modules.
- **FlexRIC** — OAI FlexRIC source archive includes OAI Public License 1.1.
  The archive also bundles an MIT-licensed `alg_ds` component and an
  asn1c-derived component with its own BSD-style `COPYING`; the corresponding
  texts are included under `licenses/upstream/`.
- **Open5GS** — source archive for v2.7.6 commit
  `d9d3abdd480be96fac3bc8a997e83446648763ca` includes GNU AGPL version 3.
  Staged wrapper files preserve their `BSD-3-Clause-Open-MPI` identifiers;
  see the included license text and per-file notices.
- **E2SIM/KPM v3 integration** — source README and implementation headers
  identify AT&T Intellectual Property and Nokia copyright notices and Apache
  License 2.0 terms. The source snapshot has no standalone `LICENSE` file;
  preserve those headers and include the Apache-2.0 text. Generated ASN.1 and
  all transitive files still need a complete file-level license scan.
- **Project changes** — scheduler, dashboard, provisioning, configuration and
  documentation changes retain inherited notices where applicable. No
  project-wide license is asserted. See `docs/LICENSING.md` for blockers.

The `licenses/upstream/` directory contains texts copied from the local locked
source archives or standard system license texts. It is not a complete SPDX
inventory for every transitive dependency in the final images.
