# Guarded v2.1 publication checklist (not executed)

This staging directory is not a Git worktree. Do not create a branch while
GitHub is unreachable or until both remote and local names have been checked.
All commands below are for a later reviewed release session; none were run.

## Git branch preparation

From the original repository checkout, after network access is available:

```bash
set -euo pipefail
git fetch origin
remote_refs="$(git ls-remote --heads origin)" # Network errors stop here.
if git show-ref --verify --quiet refs/heads/portable-v2.1; then
  echo 'local portable-v2.1 already exists; stop'; exit 1
fi
if grep -q $'\trefs/heads/portable-v2.1$' <<<"$remote_refs"; then
  echo 'remote portable-v2.1 already exists; stop'; exit 1
fi
grep -q $'\trefs/heads/portable-v2$' <<<"$remote_refs" || {
  echo 'portable-v2 base branch not verified; stop'; exit 1;
}
printf '%s\n' "$remote_refs" | awk '$2 ~ /^refs\/heads\// {print $2}'
```

Proceed only if the last command confirms the intended base branch,
`portable-v2.1` is absent both locally and remotely, and protected branches
match the separately recorded release-preflight state. A network/error result
is not proof that a branch is absent.

```bash
git worktree add -b portable-v2.1 ../ORAN-PORTABLE-SIM-v2.1-release origin/portable-v2
cp -a release-staging/portable-v2.1/. ../ORAN-PORTABLE-SIM-v2.1-release/
cd ../ORAN-PORTABLE-SIM-v2.1-release
git status --short
git add -- .dockerignore .gitignore .env.v2.1.example README.md RELEASE-CONTENTS.md \
  SHA256SUMS compose.portable-v2.1.yaml release-manifest.json config docs docker \
  open5gs repairs runtime-config scripts source tests xapp
git diff --cached --check
git diff --cached --stat
git commit -m 'Prepare Portable O-RAN Simulator v2.1 candidate'
git push -u origin portable-v2.1
```

Review the staged diff, secret scan, license files and checksums before creating
a commit. Push only the new branch after verifying it remains absent remotely;
never force-push. No merge or update of existing branches is part of this plan.

## Docker Hub publication gate

Before tagging, independently confirm that all proposed target tags are unused,
the source image IDs correspond to reviewed artifacts, and the Open5GS image
has no historical subscriber data in any layer. Record per-image immutable
digests and confirm GUI, Bridge and Pusher share one GUI image digest. The
current evidence lacks Open5GS/FlexRIC/GUI image IDs and registry tag status,
so there are no approved public tagging/push commands yet. Do not overwrite
or infer ownership of an existing tag.

### Local Open5GS candidate preparation (not run)

From the repository root, first run the staging checks and then build only a
new, locally tagged Open5GS candidate. The helper assembles an allowlisted
context from the existing PC2 build inputs, excludes development lock files
that contain subscriber-file metadata, probes Docker ignore/layer handling
with a synthetic canary, builds without pushing, then saves/scans image
layers. It refuses to overwrite an existing local tag. Docker access was
unavailable during this staging task, so this remains unverified.

```bash
cd /home/shakirul/ORAN-PORTABLE-SIM-v1/release-staging/portable-v2.1
python3 scripts/verify_open5gs_release.py --context-root .
OPEN5GS_TAG="oran-portable-core:pc2-v21-open5gs-$(date -u +%Y%m%dT%H%M%SZ)"
scripts/build-open5gs-v2.1.sh "$OPEN5GS_TAG"
scripts/tag-v2.1-images.sh "$OPEN5GS_TAG"
```

Use a new unique local tag if that example already exists. Do not point this
build at the development `open5gs/` directory; the helper stages only the
listed package files and locked build inputs. Inspect the resulting image ID
and saved-image scan before tagging.

### Local-only candidate tags (not run)

After the Open5GS build and image scan pass, create local v2.1 names for the
four required images. This helper checks source tags, refuses existing local
targets, verifies image IDs remain identical, and never pushes:

```bash
OPEN5GS_TAG="oran-portable-core:pc2-v21-open5gs-<exact-local-tag>"
scripts/tag-v2.1-images.sh "$OPEN5GS_TAG"
```

Replace `<exact-local-tag>` with the tag of the verified local Open5GS image.
The combined command sequence above already performs this step after building.

Before any later publication, verify all four Hub tags are unused, obtain
immutable manifest digests, compare image identities/content against approved
sources, complete the license/SBOM review, and obtain release approval. Only
then publish in a separate approved step. Do not run `docker push` as part of
this preparation.

After publication, replace the candidate defaults in Compose with reviewed
immutable digests, run the pull-only package on a separate clean PC, and only
then update the release status. Do not publish the candidate as stable/latest
before that acceptance passes.
