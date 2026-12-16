#!/usr/bin/env python3
# usage: check_cosmos_rest -a nosql|table -H <host> -m <MSI client id> [-w <ms>] [-c <ms>]
# Cosmos DB REST APIs: authenticated round trip with an Entra ID token of the
# managed identity of the VM. The identity only has readMetadata on the account
# (data-plane roles created by continuos-platform-monitoring-app): it lists the
# databases / tables, it can't read data.
#   nosql: GET /dbs on the gateway (<account>.documents.azure.com)
#   table: GET /Tables on the Table endpoint (<account>.table.cosmos.azure.com).
#          Without the role the endpoint answers 200 with an empty list, so no
#          tables is WARNING (missing role, or an account with no tables)
# -H is the account host of Icinga (<account>.documents.azure.com) or the
# endpoint of the API: the request always goes to the endpoint of the API.
# The thresholds apply to the time of the request (TLS included, token excluded)
import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from email.utils import formatdate

OK, WARNING, CRITICAL, UNKNOWN = 0, 1, 2, 3
STATES = ["OK", "WARNING", "CRITICAL", "UNKNOWN"]

TIMEOUT_S = 10
USAGE = "usage: check_cosmos_rest -a nosql|table -H <host> -m <MSI client id> [-w <ms>] [-c <ms>]"

HOST_RE = re.compile(r"^([a-z0-9-]{3,44})\.(documents\.azure\.com|table\.cosmos\.azure\.com)$")

# API => endpoint, request and response of the check
APIS = {
    "nosql": {
        "domain": "documents.azure.com",
        "path": "/dbs",
        "version": "2018-12-31",
        "accept": "application/json",
        "auth": lambda t: urllib.parse.quote(f"type=aad&ver=1.0&sig={t}", safe=""),
        "count": lambda b: int(b.get("_count", len(b.get("Databases", [])))),
        "items": "databases",
        "empty_is_warning": False,
    },
    "table": {
        "domain": "table.cosmos.azure.com",
        "path": "/Tables",
        "version": "2019-02-02",
        "accept": "application/json;odata=nometadata",
        "auth": lambda t: f"Bearer {t}",
        # first page only (x-ms-continuation-NextTableName not followed)
        "count": lambda b: len(b.get("value", [])),
        "items": "tables",
        "empty_is_warning": True,
    },
}


def finish(status, message, perfdata=""):
    print(f"{STATES[status]} - {message}" + (f" | {perfdata}" if perfdata else ""))
    sys.exit(status)


def token(client_id):
    """Entra ID token for Cosmos DB, UNKNOWN on failure: a monitoring problem, not a Cosmos one"""
    try:
        query = urllib.parse.urlencode({
            "api-version": "2018-02-01",
            "resource": "https://cosmos.azure.com",
            "client_id": client_id,
        })
        req = urllib.request.Request(
            f"http://169.254.169.254/metadata/identity/oauth2/token?{query}",
            headers={"Metadata": "true"},
        )
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.load(r)["access_token"]
    except urllib.error.HTTPError as e:
        finish(UNKNOWN, f"cannot get a token from the identity endpoint: HTTP {e.code}")
    except (urllib.error.URLError, OSError, ValueError, KeyError) as e:
        finish(UNKNOWN, f"cannot get a token from the identity endpoint: {e}")


def error_message(e):
    """message of a Cosmos error response (NoSQL message or Table odata.error), first line only"""
    try:
        body = json.loads(e.read().decode())
        error = body.get("odata.error", body)
        message = error.get("message", "")
        if isinstance(message, dict):
            message = message.get("value", "")
        message = str(message).splitlines()[0]
    except (ValueError, AttributeError, IndexError, OSError):
        message = ""
    return f"HTTP {e.code}" + (f": {message[:300]}" if message else "")


def main():
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("-a", dest="api", choices=sorted(APIS), required=True)
    parser.add_argument("-H", dest="host", required=True)
    parser.add_argument("-m", dest="client_id", required=True)
    parser.add_argument("-w", dest="warning", type=int, default=500)
    parser.add_argument("-c", dest="critical", type=int, default=2000)
    try:
        args = parser.parse_args()
    except SystemExit:
        finish(UNKNOWN, USAGE)
    api = APIS[args.api]

    match = HOST_RE.match(args.host)
    if not match:
        finish(UNKNOWN, f"invalid host: {args.host}")
    host = f"{match.group(1)}.{api['domain']}"

    req = urllib.request.Request(
        f"https://{host}{api['path']}",
        headers={
            "Authorization": api["auth"](token(args.client_id)),
            "x-ms-date": formatdate(usegmt=True),
            "x-ms-version": api["version"],
            "Accept": api["accept"],
        },
    )

    start = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
            body = json.load(r)
            charge = r.headers.get("x-ms-request-charge", "")
        elapsed_ms = (time.monotonic() - start) * 1000
        count = api["count"](body)
    except urllib.error.HTTPError as e:
        # 401: role not assigned (yet) or invalid token, 403: VM not allowed by
        # the firewall or missing permission
        finish(CRITICAL, f"{host}: {error_message(e)}")
    except (urllib.error.URLError, OSError, ValueError, AttributeError, TypeError) as e:
        finish(CRITICAL, f"{host}: {e}")

    if elapsed_ms >= args.critical:
        status = CRITICAL
    elif elapsed_ms >= args.warning:
        status = WARNING
    else:
        status = OK

    perfdata = f"time={elapsed_ms:.0f}ms;{args.warning};{args.critical};0"
    if args.api == "table":
        perfdata += f" tables={count};;;0"
    try:
        perfdata += f" request_charge={float(charge):.2f};;;0"
    except ValueError:
        pass

    if count == 0 and api["empty_is_warning"]:
        finish(max(status, WARNING),
               f"{host}: no {api['items']} visible (readMetadata role missing?), {elapsed_ms:.0f} ms", perfdata)
    finish(status, f"{host}: {count} {api['items']}, {elapsed_ms:.0f} ms", perfdata)


main()
