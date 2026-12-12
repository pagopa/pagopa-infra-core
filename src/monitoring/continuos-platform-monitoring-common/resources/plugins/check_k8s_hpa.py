#!/usr/bin/env python3
# usage: check_k8s_hpa -c <cluster name> -n <namespace> [-w <minutes>]
# HorizontalPodAutoscalers of a namespace, read from the API server with the
# ServiceAccount icinga (kubeconfig written by icinga-configure.sh, ClusterRole
# icinga-hpa of continuos-platform-monitoring-common/modules/aks_icinga).
# Conditions of the HPA status, WARNING (never CRITICAL: a capacity signal, not
# an outage) when one lasts -w minutes or more (from its lastTransitionTime):
#   ScalingLimited=True/TooManyReplicas: the HPA wants more than maxReplicas
#     (desiredReplicas is capped, only the condition tells it apart from "at
#     max"). TooFewReplicas (held at minReplicas, low load) is fine
#   ScalingActive=False (no metrics, e.g. FailedGetResourceMetric): the HPA
#     doesn't scale at all. ScalingDisabled (target scaled to 0, e.g. KEDA
#     idle) is fine
# API errors are UNKNOWN: the readyz/livez services report the API server
import argparse
import base64
import json
import re
import ssl
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone

OK, WARNING, CRITICAL, UNKNOWN = 0, 1, 2, 3
STATES = ["OK", "WARNING", "CRITICAL", "UNKNOWN"]

TIMEOUT_S = 10
KUBECONFIG_DIR = "/etc/icinga2/kubernetes"
USAGE = "usage: check_k8s_hpa -c <cluster> -n <namespace> [-w <minutes>]"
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


def minutes_since(timestamp, now):
    try:
        t = datetime.strptime(timestamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return 0
    return max(0, int((now - t).total_seconds() // 60))


def main():
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("-c", dest="cluster", required=True)
    parser.add_argument("-n", dest="namespace", required=True)
    parser.add_argument("-w", dest="warning", type=int, default=30)
    try:
        args = parser.parse_args()
    except SystemExit:
        finish(UNKNOWN, USAGE)
    if not (NAME_RE.match(args.cluster) and NAME_RE.match(args.namespace)):
        finish(UNKNOWN, "invalid arguments")

    server, token, tls = kubeconfig(args.cluster)
    req = urllib.request.Request(
        f"{server}/apis/autoscaling/v2/namespaces/{args.namespace}/horizontalpodautoscalers",
        headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S, context=tls) as r:
            items = json.load(r).get("items", [])
    except urllib.error.HTTPError as e:
        # 401: invalid token, 403: ClusterRole icinga-hpa missing
        finish(UNKNOWN, f"{args.cluster}: API server HTTP {e.code}")
    except (urllib.error.URLError, OSError, ValueError) as e:
        finish(UNKNOWN, f"{args.cluster}: API server: {e}")

    if not items:
        finish(OK, f"no HPA in namespace {args.namespace}")

    now = datetime.now(timezone.utc)
    status, details, perfdata = OK, [], []
    limited = inactive = 0
    for hpa in sorted(items, key=lambda h: h["metadata"]["name"]):
        name = hpa["metadata"]["name"]
        spec, st = hpa.get("spec", {}), hpa.get("status", {})
        current = st.get("currentReplicas", 0)
        maximum = spec.get("maxReplicas", 0)
        minimum = spec.get("minReplicas", 1)
        conds = {c.get("type"): c for c in st.get("conditions", [])}
        perfdata.append(f"'{name}'={current};;;{minimum};{maximum}")

        active = conds.get("ScalingActive", {})
        if active.get("status") == "False" and active.get("reason") != "ScalingDisabled":
            age = minutes_since(active.get("lastTransitionTime"), now)
            if age >= args.warning:
                inactive += 1
                status = WARNING
                details.append(f"[WARNING] {name}: not scaling for {age} min, "
                               f"{active.get('reason', '')}: {active.get('message', '')}"[:400])
            continue

        lim = conds.get("ScalingLimited", {})
        if lim.get("status") == "True" and lim.get("reason") == "TooManyReplicas":
            age = minutes_since(lim.get("lastTransitionTime"), now)
            if age < args.warning:
                continue
            limited += 1
            status = WARNING
            details.append(f"[WARNING] {name}: at maxReplicas {current}/{maximum} "
                           f"and wants more for {age} min")

    total = len(items)
    if status == OK:
        finish(OK, f"{total} HPA, none limited by maxReplicas for {args.warning}+ min", " ".join(perfdata))
    parts = []
    if limited:
        parts.append(f"{limited} at maxReplicas and wanting more")
    if inactive:
        parts.append(f"{inactive} not scaling (metrics)")
    finish(status, f"{total} HPA, " + ", ".join(parts), " ".join(perfdata), details)


main()
