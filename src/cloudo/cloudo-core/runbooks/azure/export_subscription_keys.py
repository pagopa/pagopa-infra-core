"""
Job (pensato per girare ogni ora) che monitora la rotazione delle subscription key
di Azure API Management e produce CSV per Grafana Infinity.

Fonti:
- creazioni:     createdDate della subscription APIM;
- rigenerazioni: Activity Log di Azure (regeneratePrimaryKey / regenerateSecondaryKey).
                 NB: l'Activity Log conserva solo 90 giorni -> lo storico lo teniamo noi.

Ogni esecuzione:
1. legge gli eventi della finestra [ora - lookback, ora] (finestre sovrapposte di proposito:
   l'Activity Log può arrivare con ritardo, i duplicati vengono scartati);
2. scrive i CSV del run:          runs/AAAA/MM/GG/<run>_events.csv, <run>_status.csv
3. aggiorna i CSV cumulativi:
   - apim_subscription_keys_history.csv  storico eventi, senza duplicati
   - apim_subscriptions_status.csv       stato attuale di ogni subscription
   - apim_rotation_trend.csv             una riga per run e istanza APIM (andamento nel tempo)

Lo stato di rotazione è calcolato rispetto a --rotation-since (es. data di inizio della
rotazione): una subscription è "ruotata" se da quella data primary E secondary sono nuove.

Le chiavi non vengono mai scritte in chiaro, solo un'impronta (SHA-256, 12 caratteri).

Esempi:
    # job orario su blob
    python export_subscription_keys.py --rotation-since 2026-11-14 \
        --blob-account-url https://<account>.blob.core.windows.net --blob-container csv
    # primo run: recupera lo storico ancora presente nell'Activity Log
    python export_subscription_keys.py --rotation-since 2026-11-14 --from 2026-11-14 ...
    # senza blob: scrive tutto in ./output
    python export_subscription_keys.py --rotation-since 2026-11-14
"""

import argparse
import csv
import hashlib
import io
import os
import re
import sys
from datetime import datetime, time, timedelta, timezone

import requests
from azure.core import MatchConditions
from azure.core.exceptions import ResourceExistsError, ResourceModifiedError, ResourceNotFoundError
from azure.identity import DefaultAzureCredential
from azure.mgmt.apimanagement import ApiManagementClient
from azure.mgmt.resource.resources import ResourceManagementClient
from azure.storage.blob import BlobServiceClient, ContentSettings

ARM = "https://management.azure.com"
ACTIVITY_LOG_RETENTION_DAYS = 90

HISTORY_NAME = "apim_subscription_keys_history.csv"
STATUS_NAME = "apim_subscriptions_status.csv"
TREND_NAME = "apim_rotation_trend.csv"

OP_REGEN_PRIMARY = "microsoft.apimanagement/service/subscriptions/regenerateprimarykey/action"
OP_REGEN_SECONDARY = "microsoft.apimanagement/service/subscriptions/regeneratesecondarykey/action"
OP_WRITE = "microsoft.apimanagement/service/subscriptions/write"

SUB_ID_RE = re.compile(r"/service/([^/]+)/subscriptions/([^/]+)", re.IGNORECASE)

SUB_FIELDS = [
    "apim_service", "resource_group", "subscription_name", "display_name", "scope",
    "owner_id", "owner_name", "owner_email", "state", "created_date",
]
EVENT_FIELDS = SUB_FIELDS + [
    "event", "event_timestamp", "caller",
    "primary_key_fingerprint", "secondary_key_fingerprint", "exported_at",
]
SECRET_FIELDS = ["primary_key", "secondary_key"]
HISTORY_FIELDS = [f for f in EVENT_FIELDS if f != "exported_at"] + ["first_seen_at"]
STATUS_FIELDS = SUB_FIELDS + [
    "rotation_status", "rotated_flag", "last_primary_rotation", "last_secondary_rotation",
    "rotation_since", "exported_at",
]
TREND_FIELDS = ["run_at", "apim_service", "active", "ruotate", "parziali", "da_ruotare", "rotated_pct"]
TREND_ALL = "TUTTE"


# ---------------------------------------------------------------- utilità
def parse_dt(value: str, end_of_day: bool = False) -> datetime:
    """Accetta 'YYYY-MM-DD' o ISO 8601. Senza fuso orario si assume UTC."""
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise argparse.ArgumentTypeError(f"Data non valida: {value!r}")
    if len(value) == 10 and end_of_day:
        dt = datetime.combine(dt.date(), time.max)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def to_utc(dt):
    if not dt:
        return None
    if isinstance(dt, str):
        dt = datetime.fromisoformat(dt.replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def iso(dt):
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z") if dt else ""


def fingerprint(key):
    """Impronta non reversibile della chiave: cambia quando la chiave viene ruotata."""
    return hashlib.sha256(key.encode()).hexdigest()[:12] if key else ""


def to_csv_bytes(fields, rows):
    buf = io.StringIO(newline="")
    writer = csv.DictWriter(buf, fieldnames=fields, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue().encode("utf-8")


def read_csv_bytes(data: bytes):
    return list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"))))


# ---------------------------------------------------------------- storage
class Conflict(Exception):
    """Il file è stato modificato da un'altra esecuzione tra lettura e scrittura."""


CSV_CONTENT = ContentSettings(content_type="text/csv; charset=utf-8")


class BlobStore:
    def __init__(self, credential, account_url, container):
        self.service = BlobServiceClient(account_url=account_url, credential=credential)
        self.container = container

    def _blob(self, name):
        return self.service.get_blob_client(container=self.container, blob=name)

    def read(self, name):
        try:
            d = self._blob(name).download_blob()
            return d.readall(), d.properties.etag
        except ResourceNotFoundError:
            return None, None

    def write(self, name, data, etag=None, create_only=False):
        blob = self._blob(name)
        try:
            if etag:
                blob.upload_blob(data, overwrite=True, content_settings=CSV_CONTENT,
                                 etag=etag, match_condition=MatchConditions.IfNotModified)
            else:
                blob.upload_blob(data, overwrite=not create_only, content_settings=CSV_CONTENT)
        except (ResourceModifiedError, ResourceExistsError) as e:
            raise Conflict(name) from e
        return blob.url


class LocalStore:
    def __init__(self, root):
        self.root = root

    def _path(self, name):
        return os.path.join(self.root, *name.split("/"))

    def read(self, name):
        path = self._path(name)
        if not os.path.exists(path):
            return None, None
        with open(path, "rb") as f:
            return f.read(), str(os.stat(path).st_mtime_ns)

    def write(self, name, data, etag=None, create_only=False):
        path = self._path(name)
        exists = os.path.exists(path)
        if (create_only and exists) or (etag and exists and str(os.stat(path).st_mtime_ns) != etag):
            raise Conflict(name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
        return path


def merge_into(store, name, fields, new_rows, key_fields, replace=False, retries=5):
    """Unisce new_rows al CSV cumulativo `name` senza duplicati (chiave = key_fields).
    replace=False: le righe esistenti vincono (storico immutabile).
    replace=True:  le nuove righe sostituiscono quelle con la stessa chiave.
    Con ETag: se un altro run ha scritto nel frattempo, rilegge e riprova."""
    def key(r):
        return tuple(r.get(k, "") for k in key_fields)

    for _ in range(retries):
        data, etag = store.read(name)
        merged = {key(r): r for r in (read_csv_bytes(data) if data else [])}
        added = 0
        for r in new_rows:
            k = key(r)
            if k not in merged:
                added += 1
                merged[k] = r
            elif replace:
                merged[k] = r
        rows = sorted(merged.values(), key=key)
        try:
            location = store.write(name, to_csv_bytes(fields, rows), etag=etag, create_only=etag is None)
            return rows, added, location
        except Conflict:
            print(f"  {name} modificato da un'altra esecuzione, riprovo...", file=sys.stderr)
    raise RuntimeError(f"Impossibile aggiornare {name}: troppe modifiche concorrenti")


# ------------------------------------------------------------- activity log
def fetch_regen_events(credential, subscription_id, rg, service, start, end, include_updates):
    """Ritorna {nome_subscription_apim (lower): [eventi]} dalle operazioni di rigenerazione."""
    token = credential.get_token("https://management.azure.com/.default").token
    headers = {"Authorization": f"Bearer {token}"}
    url = f"{ARM}/subscriptions/{subscription_id}/providers/Microsoft.Insights/eventtypes/management/values"
    params = {
        "api-version": "2015-04-01",
        "$filter": (f"eventTimestamp ge '{iso(start)}' and eventTimestamp le '{iso(end)}' "
                    f"and resourceGroupName eq '{rg}'"),
        "$select": "eventTimestamp,operationName,status,resourceId,caller,correlationId",
    }
    wanted = {OP_REGEN_PRIMARY: "regenerated_primary", OP_REGEN_SECONDARY: "regenerated_secondary"}
    if include_updates:
        wanted[OP_WRITE] = "updated"

    events, seen = {}, set()
    while url:
        resp = requests.get(url, headers=headers, params=params, timeout=60)
        resp.raise_for_status()
        data = resp.json()
        for ev in data.get("value", []):
            op = ((ev.get("operationName") or {}).get("value") or "").lower()
            status = ((ev.get("status") or {}).get("value") or "").lower()
            if op not in wanted or status != "succeeded":
                continue
            m = SUB_ID_RE.search(ev.get("resourceId", ""))
            if not m or m.group(1).lower() != service.lower():
                continue
            k = (m.group(2).lower(), op, ev.get("correlationId"))
            if k in seen:
                continue
            seen.add(k)
            events.setdefault(m.group(2).lower(), []).append({
                "event": wanted[op],
                "timestamp": to_utc(ev.get("eventTimestamp")),
                "caller": ev.get("caller", ""),
            })
        url = data.get("nextLink")
        params = None  # nextLink contiene già i parametri
    return events


# ------------------------------------------------------------------- APIM
def list_apim_services(resource_client, rg_filter, svc_filter):
    for res in resource_client.resources.list(filter="resourceType eq 'Microsoft.ApiManagement/service'"):
        rg = res.id.split("/")[4]
        if rg_filter and rg.lower() != rg_filter.lower():
            continue
        if svc_filter and res.name.lower() != svc_filter.lower():
            continue
        yield rg, res.name


def resolve_owner(apim_client, rg, svc, owner_id, cache):
    """Da owner_id (.../service/<svc>/users/<uid>) ricava nome ed email dell'utente APIM."""
    if not owner_id:
        return {"owner_name": "", "owner_email": ""}
    if owner_id not in cache:
        uid = owner_id.rstrip("/").split("/")[-1]
        try:
            u = apim_client.user.get(rg, svc, uid)
            name = " ".join(x for x in (u.first_name, u.last_name) if x)
            cache[owner_id] = {"owner_name": name, "owner_email": u.email or ""}
        except Exception as e:  # utente cancellato, permessi, ecc.
            print(f"  [ATTENZIONE] Owner {uid} non risolto: {e.__class__.__name__}", file=sys.stderr)
            cache[owner_id] = {"owner_name": f"<non trovato: {uid}>", "owner_email": ""}
    return cache[owner_id]


def rotation_status(created, events, since):
    """'ruotata' se dopo `since` sia primary sia secondary sono nuove
    (subscription creata dopo `since`, oppure entrambe le chiavi rigenerate)."""
    def last(kinds):
        ts = [ts for ev, ts in events if ev in kinds and ts >= since]
        if created and created >= since:
            ts.append(created)
        return max(ts) if ts else None

    primary = last({"regenerated_primary"})
    secondary = last({"regenerated_secondary"})
    if primary and secondary:
        status = "ruotata"
    elif primary or secondary:
        status = "parziale"
    else:
        status = "da_ruotare"
    return status, primary, secondary


def trend_rows(status_rows, run_hour):
    groups = {}
    for r in status_rows:
        if r["state"] != "active":
            continue
        for g in (r["apim_service"], TREND_ALL):
            c = groups.setdefault(g, {"active": 0, "ruotata": 0, "parziale": 0, "da_ruotare": 0})
            c["active"] += 1
            c[r["rotation_status"]] += 1
    return [{
        "run_at": iso(run_hour), "apim_service": g, "active": c["active"],
        "ruotate": c["ruotata"], "parziali": c["parziale"], "da_ruotare": c["da_ruotare"],
        "rotated_pct": round(c["ruotata"] / c["active"], 4) if c["active"] else "",
    } for g, c in groups.items()]


# ------------------------------------------------------------------- main
def env(name, default=None):
    return os.environ.get(name) or default


def parse_args():
    p = argparse.ArgumentParser(description="Monitoraggio rotazione subscription key APIM -> CSV per Grafana.")
    p.add_argument("--subscription-id", default=env("AZURE_SUBSCRIPTION_ID"), help="Azure subscription ID (env AZURE_SUBSCRIPTION_ID)")
    p.add_argument("--resource-group", default=env("APIM_RESOURCE_GROUP"), help="Limita a un resource group (env APIM_RESOURCE_GROUP)")
    p.add_argument("--service", default=env("APIM_SERVICE"), help="Limita a una istanza APIM (env APIM_SERVICE)")
    p.add_argument("--rotation-since", default=env("ROTATION_SINCE"), help="Data da cui una chiave conta come ruotata (env ROTATION_SINCE)")
    p.add_argument("--lookback-hours", type=float, default=float(env("LOOKBACK_HOURS", 3)), help="Finestra letta a ogni run, in ore (default 3, env LOOKBACK_HOURS)")
    p.add_argument("--from", dest="start", type=lambda v: parse_dt(v), help="Inizio finestra esplicito (backfill); sostituisce --lookback-hours")
    p.add_argument("--to", dest="end", type=lambda v: parse_dt(v, end_of_day=True), help="Fine finestra esplicita (default: adesso)")
    p.add_argument("--blob-account-url", default=env("BLOB_ACCOUNT_URL"), help="https://<account>.blob.core.windows.net (env BLOB_ACCOUNT_URL)")
    p.add_argument("--blob-container", default=env("BLOB_CONTAINER"), help="Container (env BLOB_CONTAINER)")
    p.add_argument("--out-dir", default=env("OUT_DIR", "output"), help="Cartella locale se non si usa il blob (default ./output)")
    p.add_argument("--runs-prefix", default=env("RUNS_PREFIX", "runs"), help="Prefisso dei CSV per-run (default 'runs')")
    p.add_argument("--include-secrets", action="store_true", help="Solo locale: aggiunge le chiavi in chiaro al CSV eventi del run")
    p.add_argument("--include-updates", action="store_true", help="Registra anche gli update della subscription (non contano come rotazione)")
    args = p.parse_args()

    if not args.subscription_id:
        p.error("Specifica --subscription-id o AZURE_SUBSCRIPTION_ID")
    if not args.rotation_since:
        p.error("Specifica --rotation-since o ROTATION_SINCE (es. 2026-11-14)")
    try:
        args.rotation_since = parse_dt(args.rotation_since)
    except argparse.ArgumentTypeError as e:
        p.error(str(e))
    if bool(args.blob_account_url) != bool(args.blob_container):
        p.error("--blob-account-url e --blob-container vanno indicati insieme")
    if args.blob_account_url and args.include_secrets:
        p.error("--include-secrets non è consentito con il blob: le chiavi finirebbero leggibili da Grafana")
    return args


def main():
    args = parse_args()
    now = datetime.now(timezone.utc)
    run_hour = now.replace(minute=0, second=0, microsecond=0)
    run_id = f"{now:%Y%m%dT%H%M%SZ}"
    start = args.start or now - timedelta(hours=args.lookback_hours)
    end = args.end or now
    exported_at = iso(now)
    errors = 0

    if start > end:
        sys.exit("--from deve essere precedente a --to")
    if start < now - timedelta(days=ACTIVITY_LOG_RETENTION_DAYS):
        print(f"[ATTENZIONE] L'Activity Log conserva solo {ACTIVITY_LOG_RETENTION_DAYS} giorni: "
              "rigenerazioni più vecchie non saranno rilevate.", file=sys.stderr)

    credential = DefaultAzureCredential()
    resource_client = ResourceManagementClient(credential, args.subscription_id)
    apim_client = ApiManagementClient(credential, args.subscription_id)
    store = (BlobStore(credential, args.blob_account_url, args.blob_container)
             if args.blob_account_url else LocalStore(args.out_dir))

    print(f"Run {run_id}: finestra {iso(start)} -> {iso(end)}, rotazione da {iso(args.rotation_since)}")

    services = list(list_apim_services(resource_client, args.resource_group, args.service))
    if not services:
        print("Nessuna istanza API Management trovata con i filtri indicati.")
        return 0

    # 1. raccolta subscription ed eventi della finestra
    subs, run_events = [], []
    for rg, svc in services:
        print(f"Analisi {svc} (RG: {rg})...")
        try:
            regen = fetch_regen_events(credential, args.subscription_id, rg, svc, start, end, args.include_updates)
        except requests.RequestException as e:
            print(f"  [ERRORE] Lettura Activity Log fallita: {e}", file=sys.stderr)
            regen, errors = {}, errors + 1

        owner_cache = {}
        n_before = len(run_events)
        for sub in apim_client.subscription.list(rg, svc):
            created = to_utc(sub.created_date)
            info = {
                "apim_service": svc, "resource_group": rg, "subscription_name": sub.name,
                "display_name": sub.display_name or "", "scope": sub.scope or "",
                "owner_id": sub.owner_id or "",
                **resolve_owner(apim_client, rg, svc, sub.owner_id, owner_cache),
                "state": sub.state or "", "created_date": iso(created),
            }
            subs.append((info, created))

            events = list(regen.get(sub.name.lower(), []))
            if created and start <= created <= end:
                events.append({"event": "created", "timestamp": created, "caller": ""})
            if not events:
                continue

            secrets = {}
            try:
                s = apim_client.subscription.list_secrets(rg, svc, sub.name)
                secrets = {"primary_key_fingerprint": fingerprint(s.primary_key),
                           "secondary_key_fingerprint": fingerprint(s.secondary_key)}
                if args.include_secrets:
                    secrets.update(primary_key=s.primary_key, secondary_key=s.secondary_key)
            except Exception as e:  # permessi mancanti, ecc.
                print(f"  [ERRORE] listSecrets fallito per {sub.name}: {e}", file=sys.stderr)
                errors += 1

            for ev in sorted(events, key=lambda e: e["timestamp"]):
                run_events.append({**info, "event": ev["event"], "event_timestamp": iso(ev["timestamp"]),
                                   "caller": ev["caller"], "exported_at": exported_at, **secrets})
        print(f"  {len(run_events) - n_before} eventi nella finestra")

    # 2. storico cumulativo (gli eventi già presenti restano invariati)
    history_new = [{**r, "first_seen_at": r["exported_at"]} for r in run_events]
    history, added, loc = merge_into(store, HISTORY_NAME, HISTORY_FIELDS, history_new,
                                     ("apim_service", "subscription_name", "event", "event_timestamp"))
    print(f"\nStorico: +{added} nuovi eventi, {len(history)} totali -> {loc}")

    # 3. stato attuale, calcolato sullo storico completo (non solo sulla finestra)
    by_sub = {}
    for h in history:
        by_sub.setdefault((h["apim_service"].lower(), h["subscription_name"].lower()), []).append(
            (h["event"], to_utc(h["event_timestamp"])))
    status_rows = []
    for info, created in subs:
        evs = by_sub.get((info["apim_service"].lower(), info["subscription_name"].lower()), [])
        status, last_p, last_s = rotation_status(created, evs, args.rotation_since)
        status_rows.append({**info, "rotation_status": status, "rotated_flag": int(status == "ruotata"),
                            "last_primary_rotation": iso(last_p), "last_secondary_rotation": iso(last_s),
                            "rotation_since": iso(args.rotation_since), "exported_at": exported_at})
    status_data = to_csv_bytes(STATUS_FIELDS, status_rows)
    print(f"Stato: {len(status_rows)} subscription -> {store.write(STATUS_NAME, status_data)}")

    # 4. CSV del run
    run_dir = f"{args.runs_prefix}/{now:%Y/%m/%d}/{run_id}"
    event_fields = EVENT_FIELDS + (SECRET_FIELDS if args.include_secrets else [])
    print(f"Run: {store.write(f'{run_dir}_events.csv', to_csv_bytes(event_fields, run_events))}")
    print(f"Run: {store.write(f'{run_dir}_status.csv', status_data)}")

    # 5. andamento: una riga per ora e istanza (un rerun nella stessa ora sostituisce la riga)
    trend, _, loc = merge_into(store, TREND_NAME, TREND_FIELDS, trend_rows(status_rows, run_hour),
                               ("run_at", "apim_service"), replace=True)
    print(f"Andamento: {len(trend)} righe -> {loc}")

    if args.include_secrets and run_events:
        print("[ATTENZIONE] Il CSV eventi del run contiene chiavi in chiaro: proteggilo.")
    if errors:
        print(f"\nCompletato con {errors} errori.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
