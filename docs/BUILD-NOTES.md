# Build and installation boundary

The intended v2.1 colleague path is **pull-only** through
`compose.portable-v2.1.yaml`; it does not contain `build:` directives.
`scripts/run-v2.1.sh` refuses to pull until registry tags are explicitly
verified and starts infrastructure without starting ns-3.

This package is not a reproducible from-source build bundle. The development
checkout relies on large ignored source archives, vendor packages, wheels,
package locks and other build inputs that are not all present in this staged
allowlist. The ns-3 source archive alone is approximately 172 MB in the local
development environment. The included Dockerfiles are provenance/reference
material and cannot be used as a clean-clone build recipe until those inputs,
hashes, licenses and acquisition terms are assembled and reviewed.

No Docker build was run for this package. Registry-published images and a
fresh-host Compose acceptance test are required before claiming portability.
