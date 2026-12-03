#!/usr/bin/env python3
"""Prepare private, offline-capable Linux staff HTTPS; never grant access."""
import argparse
import ipaddress
import os
from pathlib import Path
import re
import sys

PRIVATE_NETWORKS = tuple(ipaddress.IPv4Network(value) for value in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\Z")


def render_config(hostname, address, staff_network):
    """Allow one explicitly selected private IPv4 LAN and exact DNS name."""
    hostname = hostname.lower()
    labels = hostname.split(".")
    if (len(hostname) > 253 or len(labels) < 2
            or not all(LABEL.fullmatch(label) for label in labels)
            or labels[-1] in {"localhost", "local"}
            or not any(c.isalpha() for c in labels[-1])):
        raise ValueError("Use an exact institute-managed private DNS hostname")
    address = ipaddress.IPv4Address(address)
    network = ipaddress.IPv4Network(staff_network, strict=True)
    if (not any(network.subnet_of(private) for private in PRIVATE_NETWORKS)
            or network.prefixlen < 16 or network.prefixlen > 30
            or address not in network
            or address in (network.network_address, network.broadcast_address)):
        raise ValueError("Use one RFC1918 staff subnet (/16 through /30) and its usable server address")
    return f"""# Private ERP HTTPS; requires authorized network and certificate setup.
{{
    admin off
    persist_config off
    auto_https disable_redirects
    skip_install_trust
    servers {{
        protocols h1 h2
        strict_sni_host on
    }}
    storage file_system {{
        root /var/lib/caddy/toefl-house-erp-private-https
    }}
}}

https://{hostname} {{
    bind {address}
    tls internal
    @excluded not remote_ip {network}
    respond @excluded 403
    header Strict-Transport-Security "max-age=86400"
    reverse_proxy 127.0.0.1:8000
}}
"""


def write_config(output, config):
    # Never replace an existing configuration or follow a destination symlink.
    with output.open("x", encoding="utf-8") as stream:
        if hasattr(os, "fchmod"):
            os.fchmod(stream.fileno(), 0o600)
        stream.write(config)
        stream.flush()
        os.fsync(stream.fileno())


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hostname", required=True)
    parser.add_argument("--server-ip", required=True)
    parser.add_argument("--staff-subnet", required=True)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        config = render_config(args.hostname, args.server_ip, args.staff_subnet)
        write_config(args.output, config)
    except (ValueError, OSError):
        print("Private HTTPS preparation refused. Check the private DNS, subnet, "
              "server address and unused output path. No services changed.", file=sys.stderr)
        return 1
    print("Prepared private HTTPS configuration only. Network, trust, firewall "
          "and staff-access acceptance remain required. No production authorization.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
