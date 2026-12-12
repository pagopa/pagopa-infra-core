#!/usr/bin/env python3
# usage: check_k8s_ingress_cert -c <cluster name> -n <namespace> [-w <days>] [-C <days>]
# TLS certificates served for the Ingresses of a namespace, read from the API
# server with the ServiceAccount icinga (kubeconfig written by
# icinga-configure.sh, ClusterRole icinga-read of
# continuos-platform-monitoring-common/modules/aks_icinga).
# Hosts of spec.tls only (those served with the default certificate of the
# controller are left out), each checked on the address of the Ingress
# (status.loadBalancer, the ingress controller) with SNI = host: the certificate
# actually served, also when the host doesn't resolve from the VM. Wildcard
# hosts are checked with a name of theirs (WILDCARD_LABEL).
# The chain and the hostname are verified with the system CAs (Let's Encrypt):
#   expiring in -w days or less: WARNING, -C days or less: CRITICAL
#   not verifiable (expired, wrong host or chain) or unreachable: CRITICAL
#   Ingress without an address: WARNING (not served by a controller)
# API errors are UNKNOWN: the readyz/livez services report the API server
import argparse
import base64
import json
import re
import socket
import ssl
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

OK, WARNING, CRITICAL, UNKNOWN = 0, 1, 2, 3
STATES = ["OK", "WARNING", "CRITICAL", "UNKNOWN"]

TIMEOUT_S = 10
WORKERS = 8
TLS_PORT = 443
WILDCARD_LABEL = "icinga-check"
KUBECONFIG_DIR = "/etc/icinga2/kubernetes"
USAGE = "usage: check_k8s_ingress_cert -c <cluster> -n <namespace> [-w <days>] [-C <days>]"
NAME_RE = re.compile(r"^[a-z0-9-]+$")


def finish(status, message, perfdata="", details=None):
    out = f"{STATES[status]} - {message}" + (f" | {perfdata}" if perfdata else "")
    if details:
        out += "\n" + "\n".join(details)
    print(out)
    sys.exit(status)


def kubeconfig(cluster):
    """server, token and TLS context of the current context (JSON kubeconfig)"""
    path = f"{KUBECONFIG_DIR}/{cluster}.kubeconfig"
    try:
        with open(path) as f:
            cfg = json.load(f)
        ctx = next(c["context"] for c in cfg["contexts"] if c["name"] == cfg["current-context"])
        cl = next(c["cluster"] for c in cfg["clusters"] if c["name"] == ctx["cluster"])
        user = next(u["user"] for u in cfg["users"] if u["name"] == ctx["user"])
        tls = ssl.create_default_context(
            cadata=base64.b64decode(cl["certificate-authority-data"]).decode())
        tls.minimum_version = ssl.TLSVersion.TLSv1_2
        return cl["server"].rstrip("/"), user["token"], tls
    except (OSError, ValueError, KeyError, StopIteration, ssl.SSLError) as e:
        finish(UNKNOWN, f"cannot read {path}: {e}")


def days_left(host, address):
    """(days to expiry, None) or (None, error) of the certificate served for host"""
    sni = f"{WILDCARD_LABEL}{host[1:]}" if host.startswith("*.") else host
    ctx = ssl.create_default_context()
    # explicit, also on Pythons whose default still allows TLS 1.0/1.1
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    try:
        with socket.create_connection((address, TLS_PORT), timeout=TIMEOUT_S) as sock:
            with ctx.wrap_socket(sock, server_hostname=sni) as tls:
                cert = tls.getpeercert()
        return (ssl.cert_time_to_seconds(cert["notAfter"]) - time.time()) / 86400, None
    except ssl.SSLCertVerificationError as e:
        return None, f"certificate not valid: {e.verify_message}"
    except (OSError, ValueError, KeyError) as e:
        return None, f"TLS on {address}:{TLS_PORT}: {e}"


def main():
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("-c", dest="cluster", required=True)
    parser.add_argument("-n", dest="namespace", required=True)
    parser.add_argument("-w", dest="warning", type=int, default=30)
    parser.add_argument("-C", dest="critical", type=int, default=15)
    try:
        args = parser.parse_args()
    except SystemExit:
        finish(UNKNOWN, USAGE)
    if not (NAME_RE.match(args.cluster) and NAME_RE.match(args.namespace)):
        finish(UNKNOWN, "invalid arguments")

    server, token, tls = kubeconfig(args.cluster)
    req = urllib.request.Request(
        f"{server}/apis/networking.k8s.io/v1/namespaces/{args.namespace}/ingresses",
        headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S, context=tls) as r:
            items = json.load(r).get("items", [])
    except urllib.error.HTTPError as e:
        # 401: invalid token, 403: ClusterRole icinga-read missing
        finish(UNKNOWN, f"{args.cluster}: API server HTTP {e.code}")
    except (urllib.error.URLError, OSError, ValueError) as e:
        finish(UNKNOWN, f"{args.cluster}: API server: {e}")

    # (host, address) => Ingresses: Ingresses with different paths often share
    # the host, checked once
    targets, no_address = {}, set()
    for ing in items:
        name = ing["metadata"]["name"]
        hosts = {h for t in ing.get("spec", {}).get("tls") or [] for h in t.get("hosts") or []}
        if not hosts:
            continue
        lb = ing.get("status", {}).get("loadBalancer", {}).get("ingress") or []
        addresses = {a.get("ip") or a.get("hostname") for a in lb} - {None, ""}
        if not addresses:
            no_address.add(name)
            continue
        for host in hosts:
            for address in addresses:
                targets.setdefault((host, address), []).append(name)

    if not targets and not no_address:
        finish(OK, f"no TLS Ingress in namespace {args.namespace}")

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        results = dict(zip(targets, pool.map(lambda t: days_left(*t), targets)))

    status, details, perfdata = OK, [], []
    counts = {CRITICAL: 0, WARNING: 0}
    min_days = None
    for (host, address), (days, error) in sorted(results.items()):
        ingresses = ", ".join(sorted(targets[(host, address)]))
        if error:
            st, msg = CRITICAL, error
        else:
            whole = int(days)
            min_days = whole if min_days is None else min(min_days, whole)
            perfdata.append(f"'{host}@{address}'={whole}d;{args.warning};{args.critical};0")
            if whole <= args.critical:
                st = CRITICAL
            elif whole <= args.warning:
                st = WARNING
            else:
                continue
            msg = f"expires in {whole} days"
        counts[st] += 1
        status = max(status, st)
        details.append(f"[{STATES[st]}] {host} ({address}, Ingress {ingresses}): {msg}"[:400])

    for name in sorted(no_address):
        counts[WARNING] += 1
        status = max(status, WARNING)
        details.append(f"[WARNING] Ingress {name}: TLS hosts but no address in status.loadBalancer")

    total = len(targets)
    if status == OK:
        finish(OK, f"{total} TLS hosts, nearest expiry in {min_days} days", " ".join(perfdata))
    # CRITICAL first
    details.sort(key=lambda d: not d.startswith("[CRITICAL]"))
    finish(status, f"{total} TLS hosts: {counts[CRITICAL]} critical, {counts[WARNING]} warning",
           " ".join(perfdata), details)


main()
