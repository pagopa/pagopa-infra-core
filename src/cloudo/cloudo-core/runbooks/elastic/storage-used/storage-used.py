import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone

ELASTIC_API_KEY_SECRET_NAME = "elastic-api-key"
ELASTIC_BASE_URL_SECRET_NAME = "elastic-base-url"
DAY_MS = 86_400_000
DEBUG = False  # set from --debug in main()

# one prefix ILM adds to a copy of a backing index: shrink (with 4 random lowercase url-safe base64 characters),
# mounted and restored searchable snapshots
COPY_PREFIX_RE = re.compile(r"shrink-(?:[a-z0-9_-]{4}-)?|partial-|restored-")
# strips the ".ds-" prefix and the "-yyyy.mm.dd-NNNNNN" suffix of an original backing index;
# the date is its UTC creation day
DATASET_RE = re.compile(r"^(?:\.ds-)?(?P<dataset>.+?)-(?P<day>\d{4}\.\d{2}\.\d{2})-\d+$")


def debug(message):
  if DEBUG:
    print(f"[DEBUG] {message}")


def strip_copy_prefixes(index):
  """'partial-shrink-ab12-.ds-X' -> ('.ds-X', 2): the Original backing index and the number of copy prefixes."""
  depth = 0
  while match := COPY_PREFIX_RE.match(index):
    index = index[match.end():]
    depth += 1
  return index, depth


def original_index(index):
  return strip_copy_prefixes(index)[0]


def copy_depth(index):
  return strip_copy_prefixes(index)[1]


def dataset_of(index):
  original = original_index(index)
  match = DATASET_RE.match(original)
  return match.group("dataset") if match else original


def clean_name(dataset, namespace):
  """'traces-apm-<ns>' -> 'traces'; 'logs-<service>-<ns>' -> '<service>'."""
  name = dataset[:-len(f"-{namespace}")] if dataset.endswith(f"-{namespace}") else dataset
  if name.startswith("traces-"):
    return "traces"
  return name[len("logs-"):] if name.startswith("logs-") else name


def creation_datetime(creation_date_ms):
  return datetime.fromtimestamp(creation_date_ms / 1000, timezone.utc)


def index_day(creation_date_ms):
  return creation_datetime(creation_date_ms).date().isoformat()


def original_creation(index, creation_date_ms):
  """Return (Index day, @timestamp) of the original backing index.

  Mounted (partial-) indexes are clones, so their creation.date is the mount time: the day is taken from the
  backing index name instead, and the time of day, which is lost, is set to midnight UTC.
  """
  match = DATASET_RE.match(original_index(index))
  if not match:
    created = creation_datetime(creation_date_ms)
    return created.date().isoformat(), created.isoformat()
  day = datetime.strptime(match.group("day"), "%Y.%m.%d").replace(tzinfo=timezone.utc)
  return day.date().isoformat(), day.isoformat()


def compute_window(now_ms, newest_recorded_ms, window_days):
  """Return (window start in ms, whether missed runs forced a wider window than window_days)."""
  min_window_ms = window_days * DAY_MS
  gap_ms = now_ms - newest_recorded_ms if newest_recorded_ms is not None else 0
  return now_ms - max(min_window_ms, gap_ms), gap_ms > min_window_ms


PAST_WARM_PHASES = {"cold", "frozen", "delete"}


def is_settled(state):
  """state is the (ILM phase, action) of an index, or None if it is not managed by ILM.

  Only warm indexes with every warm action done are settled: hot sizes still change with a shrink or forcemerge.
  """
  return state == ("warm", "complete")


def is_past_warm(state):
  return state is not None and state[0] in PAST_WARM_PHASES


def select_settled(candidates, analyzed, since_ms, explain_states, now, namespace):
  """Build the records of the settled indexes not analyzed yet.

  analyzed holds recorded index names: any copy of their Original backing index is skipped. At most one record per
  Original backing index is returned, the one with the fewest copy prefixes.
  explain_states(names) must return {index: (ILM phase, action) or None}; it is called only for new indexes.
  """
  analyzed_originals = {original_index(name) for name in analyzed}
  new_rows = []
  for row in candidates:
    if int(row["creation.date"]) < since_ms:
      debug(f"skip {row['index']}: older than the window")
    elif original_index(row["index"]) in analyzed_originals:
      debug(f"skip {row['index']}: already analyzed")
    else:
      new_rows.append(row)
  if not new_rows:
    return []
  states = explain_states([row["index"] for row in new_rows])
  for row in new_rows:
    state = states.get(row["index"])
    if not is_settled(state):
      debug(f"skip {row['index']}: ILM phase/action {state}")
  chosen = {}
  past_warm = {}
  for row in new_rows:
    state = states.get(row["index"])
    original = original_index(row["index"])
    if is_past_warm(state) and (original not in past_warm or copy_depth(row["index"]) < copy_depth(past_warm[original])):
      past_warm[original] = row["index"]
    if not is_settled(state):
      continue
    if original not in chosen or copy_depth(row["index"]) < copy_depth(chosen[original]["index"]):
      chosen[original] = row
  missed = sorted(index for original, index in past_warm.items() if original not in chosen)
  if missed:
    print(
      f"[WARN] {len(missed)} indexes in the window were skipped because they passed the warm phase without being"
      f" recorded: {', '.join(missed)}"
    )
  records = []
  for row in chosen.values():
    phase, action = states[row["index"]]
    debug(f"record {row['index']}: {phase} - {action}, {int(row['dataset.size']) / 1024 ** 3:.2f} GB")
    day, timestamp = original_creation(row["index"], int(row["creation.date"]))
    records.append({
      "index": row["index"],
      "dataset": dataset_of(row["index"]),
      "name": clean_name(dataset_of(row["index"]), namespace),
      "day": day,
      "size_bytes": int(row["dataset.size"]),
      "docs": int(row["docsCount"]),
      "@timestamp": timestamp,
      "recorded_at": now.isoformat(),
    })
  return records


class ElasticError(Exception):
  pass


def _check(response, what):
  debug(f"{what}: HTTP {response.status_code}")
  if response.status_code != 200:
    raise ElasticError(f"{what} failed: {response.status_code} - {response.text}")
  return response.json()


def analyzed_indexes(session, base_url, dest, oldest_day):
  """Names of the indexes recorded with day >= oldest_day, read page by page with a composite aggregation."""
  names = set()
  after = None
  while True:
    composite = {"size": 1000, "sources": [{"index": {"terms": {"field": "index.keyword"}}}]}
    if after is not None:
      composite["after"] = after
    result = _check(
      session.post(
        f"{base_url}/{dest}/_search",
        json={"size": 0, "query": {"range": {"day": {"gte": oldest_day}}}, "aggs": {"names": {"composite": composite}}},
      ),
      "analyzed indexes lookup",
    )["aggregations"]["names"]
    if not result["buckets"]:
      return names
    names.update(bucket["key"]["index"] for bucket in result["buckets"])
    after = result.get("after_key")
    if after is None:
      return names


def run(session, base_url, config, now):
  """Collect the statistics of the new settled indexes and store them. Returns the exit code."""
  dest = config["dest"]
  now_ms = int(now.timestamp() * 1000)
  debug(f"start: base_url=*** config={config} now={now.isoformat()}")
  try:
    newest_response = session.post(
      f"{base_url}/{dest}/_search", json={"size": 0, "aggs": {"newest": {"max": {"field": "recorded_at"}}}}
    )
    # first run: the destination index does not exist yet, so there is no history
    dest_missing = newest_response.status_code == 404
    if dest_missing:
      print(f"[INFO] destination index {dest} not found, using default values")
      newest = None
    else:
      newest = _check(newest_response, "newest record lookup")["aggregations"]["newest"]["value"]
    since_ms, gap_exceeded = compute_window(now_ms, int(newest) if newest is not None else None, config["window_days"])
    debug(f"newest recorded run time={newest}, window starts at {since_ms} ({index_day(since_ms)})")
    if gap_exceeded:
      print(f"[WARN] last run is older than {config['window_days']} days, widening the window")

    candidates = _check(
      session.get(
        f"{base_url}/_cat/indices/{config['patterns']}",
        params={
          "format": "json",
          "expand_wildcards": "all",
          "bytes": "b",
          "h": "index,docsCount,creation.date,dataset.size",
          "s": "creation.date:desc",
        },
      ),
      "index listing",
    )

    debug(f"{len(candidates)} candidate indexes listed")

    in_window = [row for row in candidates if int(row["creation.date"]) >= since_ms]
    analyzed = set()
    if in_window and not dest_missing:
      # by day, not recorded_at: a copy (shrink, mount) is listed by its own creation time, possibly long after its
      # Original backing index was recorded, so the lookup must reach back to the oldest Index day among the candidates
      oldest_day = min(original_creation(row["index"], int(row["creation.date"]))[0] for row in in_window)
      analyzed = analyzed_indexes(session, base_url, dest, oldest_day)
    debug(f"{len(analyzed)} indexes already analyzed")

    def explain_states(names):
      states = {}
      for i in range(0, len(names), 50):
        chunk = names[i:i + 50]
        debug(f"ILM explain for {len(chunk)} indexes")
        indices = _check(session.get(f"{base_url}/{','.join(chunk)}/_ilm/explain"), "ILM explain")["indices"]
        states.update({
          name: (info["phase"], info.get("action")) if info.get("phase") else None for name, info in indices.items()
        })
      return states

    records = select_settled(candidates, analyzed, since_ms, explain_states, now, config["namespace"])
    print(f"[INFO] {len(records)} new settled indexes to record")
    if not records:
      return 0

    debug(f"bulk indexing {len(records)} records into {dest}")
    lines = []
    for record in records:
      lines.append(json.dumps({"create": {"_index": dest, "_id": record["index"]}}))
      lines.append(json.dumps(record))
    result = _check(
      session.post(f"{base_url}/_bulk", data="\n".join(lines) + "\n", headers={"Content-Type": "application/x-ndjson"}),
      "bulk write",
    )
    if result.get("errors"):
      print(f"[ERROR] bulk write had failing items: {json.dumps(result)[:2000]}")
      return 1
    # without a matching data stream index template the bulk write silently creates a plain index
    _check(session.get(f"{base_url}/_data_stream/{dest}"), f"data stream {dest} check")
  except ElasticError as e:
    print(f"[ERROR] {e}")
    return 1
  return 0


class ElasticSession:
  """requests wrapper that adds the API key and a timeout, and reports network errors as ElasticError."""

  def __init__(self, api_key):
    import requests
    self._requests = requests
    self._headers = {"Authorization": f"ApiKey {api_key}"}

  def _send(self, method, url, **kwargs):
    kwargs["headers"] = {**self._headers, **kwargs.get("headers", {})}
    try:
      return getattr(self._requests, method)(url, timeout=60, **kwargs)
    except self._requests.RequestException as e:
      raise ElasticError(f"{method.upper()} {url} failed: {e}") from e

  def get(self, url, **kwargs):
    return self._send("get", url, **kwargs)

  def post(self, url, **kwargs):
    return self._send("post", url, **kwargs)


def get_runbook_secrets():
  from azure.identity import DefaultAzureCredential
  from azure.keyvault.secrets import SecretClient
  kv_uri = f"https://pagopa-{os.environ.get('CLOUDO_ENVIRONMENT_SHORT', 'p')}-itn-cloudo-kv.vault.azure.net"
  kv_client = SecretClient(vault_url=kv_uri, credential=DefaultAzureCredential())
  return {
    ELASTIC_API_KEY_SECRET_NAME: kv_client.get_secret(ELASTIC_API_KEY_SECRET_NAME).value,
    ELASTIC_BASE_URL_SECRET_NAME: kv_client.get_secret(ELASTIC_BASE_URL_SECRET_NAME).value,
  }


def positive_int(value):
  number = int(value)
  if number < 1:
    raise argparse.ArgumentTypeError(f"must be a positive integer: {value!r}")
  return number


def build_config(argv, environ):
  """Read the CLI arguments and the CLOUDO_ENVIRONMENT set by the Cloudo worker; exits 2 on invalid input."""
  parser = argparse.ArgumentParser(description="Record the storage statistics of the settled Elastic indexes.")
  parser.add_argument("--platform", default="pagopa", help="platform part of the namespace <platform>.<env> (default: pagopa)")
  parser.add_argument("--stream-prefixes", default="traces,logs", help="comma-separated data stream prefixes (default: traces,logs)")
  parser.add_argument("--window-days", type=positive_int, default=7, help="minimum look-back window in days (default: 7)")
  parser.add_argument("--data-stream", help="stats data stream to write to (default: stats-cluster-<namespace>)")
  parser.add_argument("--debug", action="store_true", help="print [DEBUG] lines")
  args = parser.parse_args(argv)
  environment = environ.get("CLOUDO_ENVIRONMENT")
  if not environment:
    parser.error("CLOUDO_ENVIRONMENT is not set: cannot tell which namespace to analyze")
  prefixes = [p.strip() for p in args.stream_prefixes.split(",") if p.strip()]
  if not prefixes:
    parser.error("--stream-prefixes must name at least one prefix")
  namespace = f"{args.platform}.{environment}"
  return {
    "namespace": namespace,
    "patterns": ",".join(f"{prefix}-*-{namespace}" for prefix in prefixes),
    "window_days": args.window_days,
    "dest": args.data_stream or f"stats-cluster-{namespace}",
    "debug": args.debug,
  }


def main():
  global DEBUG
  config = build_config(sys.argv[1:], os.environ)
  DEBUG = config["debug"]
  secrets = get_runbook_secrets()
  debug("secrets retrieved from Key Vault")
  session = ElasticSession(secrets[ELASTIC_API_KEY_SECRET_NAME])
  sys.exit(run(session, secrets[ELASTIC_BASE_URL_SECRET_NAME], config, datetime.now(timezone.utc)))


if __name__ == "__main__":
  main()
