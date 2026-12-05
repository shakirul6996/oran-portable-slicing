#!/usr/bin/env python3
"""Add only the Portable core's TUN/address/rules; never flush or replace state."""
import argparse
import errno
import ipaddress
from pathlib import Path
import socket
import subprocess


def attr(message, key, default=None):
    return dict(message.get("attrs", [])).get(key, default)


def configure_tun(ipr, if_name, network):
    network = ipaddress.ip_network(network)
    if network.version != 4 or network.prefixlen > 30:
        raise ValueError("A usable IPv4 UE subnet is required")
    gateway = str(next(network.hosts()))
    indexes = ipr.link_lookup(ifname=if_name)
    if not indexes:
        try:
            ipr.link("add", ifname=if_name, kind="tuntap", mode="tun")
        except Exception as exc:
            if getattr(exc, "code", None) != errno.EEXIST:
                raise
        indexes = ipr.link_lookup(ifname=if_name)
    if len(indexes) != 1:
        raise ValueError("Cannot identify a single Portable TUN interface")
    index = indexes[0]
    link = ipr.get_links(index)[0]
    info = attr(link, "IFLA_LINKINFO", {})
    if attr(info, "IFLA_INFO_KIND") != "tun":
        raise ValueError(f"Refusing to change non-TUN interface {if_name}")
    tun_data = attr(info, "IFLA_INFO_DATA", {})
    if attr(tun_data, "IFLA_TUN_TYPE", 1) != 1:
        raise ValueError(f"Refusing to change TAP interface {if_name}")
    # Do not steal a connected route owned by another interface.
    for route in ipr.get_routes(family=socket.AF_INET):
        if (route.get("dst_len") == network.prefixlen
                and attr(route, "RTA_DST") == str(network.network_address)
                and attr(route, "RTA_OIF", index) != index):
            raise ValueError("UE subnet already routed through another interface")
    addresses = ipr.get_addr(index=index, family=socket.AF_INET)
    matching = [a for a in addresses if attr(a, "IFA_LOCAL", attr(a, "IFA_ADDRESS")) == gateway]
    if matching and any(a["prefixlen"] != network.prefixlen for a in matching):
        raise ValueError("Existing gateway has a different prefix; refusing replacement")
    if not matching:
        ipr.addr("add", index=index, address=gateway, prefixlen=network.prefixlen)
    if not link.get("flags", 0) & 1:
        ipr.link("set", index=index, state="up")
    # Linux installs the connected route when the address is added. Do not replace routes.
    return gateway


def ensure_rule(table, chain, arguments, runner=subprocess.run):
    base = ["iptables", "--wait", "5", "-t", table]
    check = runner(base + ["-C", chain] + arguments, capture_output=True, text=True)
    if check.returncode == 0:
        return
    if check.returncode != 1:
        raise RuntimeError("Cannot inspect Portable firewall rule: " + check.stderr)
    runner(base + ["-A", chain] + arguments, check=True)


def configure_firewall(if_name, network, runner=subprocess.run):
    subnet = str(ipaddress.ip_network(network))
    comment = ["-m", "comment", "--comment", "oran-portable-core"]
    rules = [
        ("nat", "POSTROUTING", ["-s", subnet, "!", "-o", if_name] + comment + ["-j", "MASQUERADE"]),
        ("filter", "INPUT", ["-i", if_name, "-s", subnet] + comment + ["-j", "ACCEPT"]),
        ("filter", "FORWARD", ["-i", if_name, "-s", subnet] + comment + ["-j", "ACCEPT"]),
        ("filter", "FORWARD", ["-o", if_name, "-d", subnet, "-m", "conntrack", "--ctstate", "RELATED,ESTABLISHED"] + comment + ["-j", "ACCEPT"]),
    ]
    for table, chain, args in rules:
        ensure_rule(table, chain, args, runner)


def enable_forwarding(path=Path("/proc/sys/net/ipv4/ip_forward")):
    if path.read_text().strip() != "1":
        path.write_text("1\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--if_name", default="ogstun")
    parser.add_argument("--ip_range", default="10.45.1.0/24")
    parser.add_argument("--enable-forwarding", action="store_true",
                        help="Enable IPv4 forwarding in this core container's network namespace")
    args = parser.parse_args()
    from pyroute2 import IPRoute
    with IPRoute() as ipr:
        configure_tun(ipr, args.if_name, args.ip_range)
    configure_firewall(args.if_name, args.ip_range)
    if args.enable_forwarding:
        enable_forwarding()


if __name__ == "__main__":
    main()
