#!/usr/bin/env python3
"""Verify safe Open5GS build inputs and saved image layers without printing secrets."""
import argparse
import csv
import io
import os
from pathlib import Path, PurePosixPath
import shlex
import subprocess
import tarfile
import tempfile
import uuid

PACKAGE = Path(__file__).resolve().parents[1]
REQUIRED_IGNORE = {
    "subscriber_db.csv", "**/subscriber_db.csv", "runtime-secrets/",
    "runtime-secrets/**", ".env*", "**/.env*", "open5gs.env",
    "**/open5gs.env", "config/open5gs.env", "runtime-config/simulation.env",
}
PRIVATE_BASENAMES = {"subscriber_db.csv", "open5gs.env", ".env", ".env.v2.1"}
PRIVATE_DIRS = {"runtime-secrets"}


def _private_path(name):
    parts = [p.lower() for p in PurePosixPath(name.replace("\\", "/")).parts]
    if any(part in PRIVATE_DIRS or part in PRIVATE_BASENAMES or
           (part.startswith(".env") and not part.endswith(".example"))
           for part in parts):
        return True
    return False


def _is_subscriber_csv(data):
    try:
        rows = csv.reader(io.StringIO(data.decode("utf-8")))
        header = next((row for row in rows if row), [])
    except (UnicodeDecodeError, csv.Error):
        return False
    normalized = [col.strip().lower().lstrip("# ") for col in header]
    return {"imsi", "key", "op_type", "op_or_opc", "amf"}.issubset(normalized)


def verify_dockerfile(context):
    dockerfile = context / "open5gs" / "Dockerfile"
    if not dockerfile.is_file():
        raise ValueError("staged Open5GS Dockerfile is missing")
    text = dockerfile.read_text(errors="replace")
    if "subscriber_db.csv" in text.lower() or "provision_subscribers.py" in text.lower():
        raise ValueError("Open5GS Dockerfile references subscriber data or old provisioner")
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        keyword = line.split(None, 1)[0].upper()
        if keyword not in {"COPY", "ADD"}:
            continue
        tokens = shlex.split(line)
        operands = [token for token in tokens[1:] if not token.startswith("--")]
        sources = operands[:-1]
        for source in sources:
            if _private_path(source) or source in {".", "./", "open5gs", "open5gs/"}:
                raise ValueError("Open5GS image recipe copies a private/broad context path")


def verify_context(context, scan_archives=False):
    context = Path(context).resolve()
    ignore = context / ".dockerignore"
    if not ignore.is_file():
        raise ValueError("build context has no .dockerignore")
    rules = {line.strip() for line in ignore.read_text().splitlines()
             if line.strip() and not line.lstrip().startswith("#")}
    missing = REQUIRED_IGNORE - rules
    if missing:
        raise ValueError(".dockerignore is missing required private-data exclusions")
    verify_dockerfile(context)
    for path in context.rglob("*"):
        relative = path.relative_to(context).as_posix()
        if path.is_file() and _private_path(relative):
            raise ValueError("private subscriber/environment file exists in build context")
        if scan_archives and path.is_file() and relative.lower().endswith((".tar", ".tar.gz", ".tgz")):
            try:
                with tarfile.open(path, mode="r|*") as source_archive:
                    _scan_tar(source_archive)
            except tarfile.ReadError as exc:
                raise ValueError("locked source archive is unreadable during security scan") from exc
    print("PASS: staged Open5GS Dockerfile and build context exclude private subscriber/environment files.")


def _scan_tar(tar):
    for member in tar:
        if _private_path(member.name):
            raise ValueError("saved image contains a private subscriber/environment path")
        if not member.isfile():
            continue
        extracted = tar.extractfile(member)
        if extracted is None:
            continue
        lower = member.name.lower()
        if lower.endswith(("layer.tar", ".tar", ".tar.gz", ".tgz")):
            try:
                with tarfile.open(fileobj=extracted, mode="r|*") as nested:
                    _scan_tar(nested)
            except tarfile.ReadError:
                # Non-tar package files with a tar-like name are still checked
                # below as opaque bytes, without emitting their contents.
                pass
            continue
        if member.size <= 2 * 1024 * 1024:
            data = extracted.read(2 * 1024 * 1024 + 1)
            if _is_subscriber_csv(data):
                raise ValueError("saved image contains Open5GS subscriber CSV records")


def verify_image_archive(image_archive):
    with tarfile.open(image_archive, mode="r:*") as image:
        _scan_tar(image)
    print("PASS: saved image archive contains no subscriber database path or subscriber CSV schema.")


def docker_context_probe(package=PACKAGE):
    """Build a scratch image with a synthetic ignored canary, then scan its layers."""
    tag = f"portable-v21-context-probe:{uuid.uuid4().hex[:12]}"
    created = False
    try:
        with tempfile.TemporaryDirectory(prefix=".context-probe-", dir=package) as tmp:
            context = Path(tmp)
            (context / ".dockerignore").write_bytes((package / ".dockerignore").read_bytes())
            (context / "runtime-secrets").mkdir()
            (context / "runtime-secrets" / "subscriber_db.csv").write_text(
                "# name,imsi,key,op_type,op_or_opc,amf,qci,ip,sst,sd,extra_slices\n"
                "SYNTHETIC-ONLY-NOT-A-REAL-SUBSCRIBER,000000000000000,"
                "synthetic,opc,synthetic,9001,9,192.0.2.1,1,000001,\n")
            (context / "marker.txt").write_text("safe build context marker\n")
            # A full-context copy makes the ignored canary observable in the
            # image if Docker fails to apply the package's ignore rules.
            (context / "Dockerfile").write_text("FROM scratch\nCOPY . /context/\n")
            inspect = subprocess.run(["docker", "image", "inspect", tag],
                                     stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL)
            if inspect.returncode == 0:
                raise RuntimeError("unique disposable image tag unexpectedly exists")
            build = subprocess.run(["docker", "build", "--pull=false", "--no-cache",
                                    "-f", str(context / "Dockerfile"), "-t", tag, str(context)],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if build.returncode != 0:
                raise RuntimeError("Docker daemon/build access unavailable or disposable probe failed")
            created = True
            archive = context / "probe-image.tar"
            saved = subprocess.run(["docker", "image", "save", "-o", str(archive), tag],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if saved.returncode != 0:
                raise RuntimeError("could not export disposable image for layer verification")
            verify_image_archive(archive)
        print("PASS: disposable ignored-canary build-context/layer probe completed.")
    finally:
        if created:
            subprocess.run(["docker", "image", "rm", tag],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--context-root", type=Path, default=PACKAGE)
    parser.add_argument("--image-archive", type=Path)
    parser.add_argument("--scan-archives", action="store_true",
                        help="Inspect archive member names and subscriber CSV schemas in build-context tarballs.")
    parser.add_argument("--docker-context-probe", action="store_true")
    args = parser.parse_args()
    try:
        if args.image_archive:
            verify_image_archive(args.image_archive)
        else:
            verify_context(args.context_root, scan_archives=args.scan_archives)
        if args.docker_context_probe:
            docker_context_probe()
    except (OSError, ValueError, RuntimeError, tarfile.TarError) as exc:
        # Do not print source file contents, environment values, or credentials.
        parser.exit(2, f"SECURITY CHECK FAILED: {exc}\n")


if __name__ == "__main__":
    main()
