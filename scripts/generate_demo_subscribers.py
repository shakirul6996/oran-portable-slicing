#!/usr/bin/env python3
"""Create installation-local Open5GS demo records with fresh random credentials.

The simulated RAN identifies users by SUPI. Current N2 integration does not
perform UE AKA or consume K/OPc on the simulated UE side; those values are
provisioned only into the Open5GS subscriber database.
"""
import argparse
import csv
import os
from pathlib import Path
import secrets
import tempfile

HEADER = ["# name", "imsi", "key", "op_type", "op_or_opc", "amf", "qci",
          "ip", "sst", "sd", "extra_slices"]
SUPI_PREFIX = "00101012345"


def build_rows(count=10, token_hex=secrets.token_hex):
    if not 1 <= count <= 10:
        raise ValueError("The release demo supports 1 through 10 UEs")
    rows = [HEADER]
    seen_keys, seen_opcs = set(), set()
    for index in range(count):
        key, opc = token_hex(16), token_hex(16)
        if key in seen_keys or opc in seen_opcs:
            raise ValueError("Credential generator returned a duplicate")
        seen_keys.add(key)
        seen_opcs.add(opc)
        imsi = f"{SUPI_PREFIX}{6780 + index}"
        ue_ip = f"10.45.1.{index + 2}"
        # All configured S-NSSAIs are authorized so selectable UE counts can
        # use the scenario's existing slice pattern without rewriting records.
        rows.append([f"UE{index + 1}", imsi, key, "opc", opc, "9001", "9",
                     ue_ip, "1", "000001", "2:000002|3:000003"])
    return rows


def write_private_csv(path, count=10):
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(target.parent, 0o700)
    fd, temporary = tempfile.mkstemp(prefix=".subscriber-", dir=target.parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", newline="") as stream:
            csv.writer(stream).writerows(build_rows(count))
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temporary, target)
        os.chmod(target, 0o600)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ues", type=int, default=10)
    parser.add_argument("--output", type=Path,
                        default=Path("runtime-secrets/subscriber_db.csv"))
    args = parser.parse_args()
    path = write_private_csv(args.output, args.ues)
    print(f"Created {args.ues} installation-local subscriber records at {path}; credentials were not displayed.")


if __name__ == "__main__":
    main()
