# Historical subscriber credential exposure: rotation runbook

The old development subscriber file was tracked in repository history and was
copied by an older image recipe. Treat its authentication material as exposed.
This runbook is advisory and deliberately does not change active PC2 services,
databases, images, Git history or credentials.

## Controlled rotation procedure

1. **Authorize a maintenance window.** Identify the affected Open5GS
   installation owners and agree on a rollback/contact plan. Do not put
   subscriber keys, OP/OPc values or full subscriber exports into tickets,
   chat, terminal transcripts or public evidence.
2. **Inventory privately.** On an access-controlled host, identify affected
   SUPIs from the protected subscriber source and active Open5GS database.
   Record only the SUPI list and rotation status in the restricted change
   record. Keep the old credential values out of the record.
3. **Prepare replacements off-line.** Use the package's
   `scripts/generate_demo_subscribers.py` for a fresh demo installation, or an
   approved operator provisioning process for an existing installation.
   Preserve each intended SUPI and authorized S-NSSAI/session configuration;
   generate fresh random K and OPc values. Protect exported files as mode
   `0600` in a mode `0700` directory.
4. **Test in isolation first.** Use a separate Open5GS database/volume and
   separate Compose project/network. Confirm the intended UE SUPIs register
   and establish their expected sessions using the replacement records. Do
   not point this test at the active PC2 MongoDB volume.
5. **Schedule coordinated replacement.** During the approved window, update
   the subscriber records for the same SUPIs in the intended Open5GS database
   and install the matching local provisioning file. The simulated RAN
   identifies UEs by SUPI and does not run UE-side AKA; Open5GS K/OPc values
   must still match the external UE credentials wherever real AKA clients are
   used.
6. **Verify and revoke.** Verify registration/session behavior and application
   traffic, then confirm the old records are no longer accepted by the
   authoritative database. Revoke/remove exposed credentials from any other
   systems where they were reused. Retain encrypted pre-change backups under
   the organization's retention policy; do not restore exposed credentials
   except for a specifically authorized emergency rollback.
7. **Address historical artifacts separately.** Do not rewrite old Git
   history or overwrite existing image tags as part of this runbook. Restrict
   access to old repositories, archives and images, assess whether access
   revocation or deprecation is required, and publish replacement artifacts
   only after the relevant owners approve the release action.

No rotation step has been executed by this staging task.
