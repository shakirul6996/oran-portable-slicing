# v2.1 staging contents and provenance

This directory is an isolated release staging tree assembled from an explicit
allowlist. It is not a Git worktree and has not been published.

## Included

- `compose.portable-v2.1.yaml`, `.env.v2.1.example`, safe Open5GS and
  simulation environment templates.
- `scripts/`: lifecycle/traffic helpers copied from the reviewed source,
  plus v2.1 setup, pull/start, stop and fresh demo-subscriber generation.
- `open5gs/`: safe runtime config template, entrypoint, non-secret account
  provisioner and TUN setup; the development `subscriber_db.csv` and
  development provision script are excluded.
- `config/flexric.conf` and the selected ns-3/Open5GS/FlexRIC integration
  source files under `source/`, `repairs/` and `xapp/`.
- Selected GUI runtime files for the base, Phase B and topology-clock layers.
- Reference Dockerfiles, package README, changelog, image map, build boundary,
  license inventory and a sanitized manual candidate summary.
- `NOTICE.md` and `licenses/upstream/`: attribution and license texts found in
  selected locked source inputs; not a complete dependency clearance.
- `docs/CREDENTIAL-ROTATION.md`: non-destructive procedure for separately
  rotating historical subscriber credentials; no active data is changed.

## Explicit exclusions

- Real PC2 subscriber keys/OPc, private `.env` files, authentication data,
  runtime configuration, logs, telemetry, databases, checkpoints and Docker
  image archives.
- Internal audit reports and `restricted/` evidence; no raw runtime stdout or
  telemetry is included.
- Large local source/vendor archives and build caches. The package is pull-only
  and is not a from-source reproducible build bundle.
- Historical Git history; no credential-cleanup or history rewrite is part of
  this release preparation.

## Security and publication notes

The development subscriber database has existed in repository history and was
copied by older image recipes. Treat those credentials as exposed and rotate or
revoke them separately. The staged Open5GS image recipe no longer copies a
subscriber database; each installation generates private local records. This
staging step does not alter old commits, tags, images or runtime data.

Before public packaging, scan the final archive and exact image layers for
secrets, complete the license/notice review, verify image digests, and run the
package on a clean separate host.
