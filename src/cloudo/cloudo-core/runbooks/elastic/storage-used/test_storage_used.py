import importlib.util
import json
import pathlib
from datetime import datetime, timezone

import pytest

_spec = importlib.util.spec_from_file_location(
    "storage_used", pathlib.Path(__file__).with_name("storage-used.py")
)
su = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(su)

DAY_MS = 86_400_000
NOW = datetime(2026, 12, 9, 0, 30, tzinfo=timezone.utc)
NOW_MS = int(NOW.timestamp() * 1000)
NS = "pagopa.prod"

# rows shaped like the documented _cat/indices response (bytes=b)
ROW_07 = {
    "index": ".ds-traces-apm-pagopa.prod-2026.12.07-002115",
    "docsCount": "64201721",
    "creation.date": "1796645377636",  # 2026-12-07T12:09:37Z
    "dataset.size": "32851636838",
}
ROW_08 = {
    "index": ".ds-traces-apm-pagopa.prod-2026.12.08-002119",
    "docsCount": "74218566",
    "creation.date": "1796732377711",  # 2026-12-08T12:19:37Z
    "dataset.size": "37902836531",
}


def phases(mapping):
    calls = []

    def explain(names):
        calls.append(list(names))
        return {n: (mapping[n], "complete") if mapping.get(n) else None for n in names}

    explain.calls = calls
    return explain


def test_settled_index_becomes_a_record():
    explain = phases({ROW_07["index"]: "warm"})
    records = su.select_settled([ROW_07], set(), 0, explain, NOW, NS)
    assert records == [
        {
            "index": ".ds-traces-apm-pagopa.prod-2026.12.07-002115",
            "dataset": "traces-apm-pagopa.prod",
            "name": "traces",
            "day": "2026-12-07",
            "size_bytes": 32851636838,
            "docs": 64201721,
            "@timestamp": "2026-12-07T00:00:00+00:00",
            "recorded_at": "2026-12-09T00:30:00+00:00",
        }
    ]


@pytest.mark.parametrize(
    "index, name",
    [
        (".ds-traces-apm-pagopa.prod-2026.12.07-002115", "traces"),
        (".ds-logs-pagopa-node-pagopa.prod-2026.12.07-000012", "pagopa-node"),
        ("logs-gps-pagopa.prod-2026.12.07-000012", "gps"),
        ("partial-.ds-logs-pagopawispconverter-pagopa.prod-2026.12.07-000012", "pagopawispconverter"),
        ("partial-.ds-traces-apm-pagopa.prod-2026.12.07-002115", "traces"),
    ],
)
def test_clean_name_keeps_only_traces_or_the_service(index, name):
    assert su.clean_name(su.dataset_of(index), NS) == name


def test_cold_and_unmanaged_indexes_are_not_recorded():
    explain = phases({ROW_07["index"]: "cold", ROW_08["index"]: None})
    assert su.select_settled([ROW_07, ROW_08], set(), 0, explain, NOW, NS) == []


def test_analyzed_indexes_are_not_sent_to_elasticsearch_again():
    explain = phases({ROW_08["index"]: "warm"})
    records = su.select_settled(
        [ROW_07, ROW_08], {ROW_07["index"]}, 0, explain, NOW, NS
    )
    assert [r["index"] for r in records] == [ROW_08["index"]]
    assert explain.calls == [[ROW_08["index"]]]


def test_no_ilm_call_when_nothing_is_left_to_check():
    explain = phases({})
    assert su.select_settled([ROW_07], {ROW_07["index"]}, 0, explain, NOW, NS) == []
    assert explain.calls == []


def test_indexes_older_than_the_window_are_ignored():
    explain = phases({ROW_07["index"]: "warm", ROW_08["index"]: "warm"})
    since_ms = 1796700000000  # between the two creation dates
    records = su.select_settled([ROW_07, ROW_08], set(), since_ms, explain, NOW, NS)
    assert [r["index"] for r in records] == [ROW_08["index"]]


def test_mounted_index_takes_day_and_timestamp_from_the_name_not_the_mount_time():
    mounted = {
        "index": "partial-.ds-traces-apm-pagopa.prod-2026.12.03-002101",
        "docsCount": "1",
        "creation.date": "1796932778314",  # 2026-12-10T19:59:38Z, the force-merge clone
        "dataset.size": "1",
    }
    explain = phases({mounted["index"]: "warm"})
    (record,) = su.select_settled([mounted], set(), 0, explain, NOW, NS)
    assert record["day"] == "2026-12-03"
    assert record["@timestamp"] == "2026-12-03T00:00:00+00:00"


def test_index_without_a_date_in_the_name_falls_back_to_creation_date_in_utc():
    undated = dict(ROW_07, index="custom-index", **{"creation.date": "1796687999000"})  # 12-07T23:59:59Z
    explain = phases({undated["index"]: "warm"})
    (record,) = su.select_settled([undated], set(), 0, explain, NOW, NS)
    assert record["day"] == "2026-12-07"
    assert record["@timestamp"] == "2026-12-07T23:59:59+00:00"


def test_window_defaults_to_the_configured_days_without_history():
    since_ms, gap_exceeded = su.compute_window(NOW_MS, None, 7)
    assert since_ms == NOW_MS - 7 * DAY_MS
    assert gap_exceeded is False


def test_window_stays_at_the_minimum_after_a_recent_run():
    since_ms, gap_exceeded = su.compute_window(NOW_MS, NOW_MS - DAY_MS, 7)
    assert since_ms == NOW_MS - 7 * DAY_MS
    assert gap_exceeded is False


def test_window_grows_to_cover_a_gap_of_missed_runs_and_flags_it():
    since_ms, gap_exceeded = su.compute_window(NOW_MS, NOW_MS - 10 * DAY_MS, 7)
    assert since_ms == NOW_MS - 10 * DAY_MS
    assert gap_exceeded is True


class FakeResponse:
    def __init__(self, body, status=200):
        self.status_code = status
        self._body = body
        self.text = json.dumps(body)

    def json(self):
        return self._body


class FakeElastic:
    """Fakes the Elasticsearch HTTP API with the response shapes of the real one."""

    def __init__(self, cat_rows, phases, newest_ms=None, recorded=(), bulk_errors=False, ilm_status=200, dest_missing=False, data_stream_created=True):
        self.cat_rows = cat_rows
        self.phases = phases
        self.newest_ms = newest_ms
        self.recorded = list(recorded)
        self.bulk_errors = bulk_errors
        self.ilm_status = ilm_status
        self.dest_missing = dest_missing
        self.data_stream_created = data_stream_created
        self.requests = []
        self.bulk_docs = []

    def _explain(self, name):
        """phases values are a phase ('warm', action taken as 'complete') or a (phase, action) pair; None = unmanaged."""
        state = self.phases.get(name)
        if state is None:
            return {"index": name, "managed": False}
        phase, action = state if isinstance(state, tuple) else (state, "complete")
        return {"index": name, "managed": True, "phase": phase, "action": action, "step": "complete"}

    def get(self, url, **kwargs):
        self.requests.append(("GET", url, kwargs))
        if "/_cat/indices/" in url:
            return FakeResponse(self.cat_rows)
        if url.endswith("/_ilm/explain"):
            if self.ilm_status != 200:
                return FakeResponse({"error": "boom"}, self.ilm_status)
            names = url[: -len("/_ilm/explain")].rsplit("/", 1)[-1].split(",")
            return FakeResponse({"indices": {n: self._explain(n) for n in names}})
        if "/_data_stream/" in url:
            return FakeResponse({"data_streams": []}, 200 if self.data_stream_created else 404)
        raise AssertionError(f"unexpected GET {url}")

    def post(self, url, **kwargs):
        self.requests.append(("POST", url, kwargs))
        if url.endswith("/_search"):
            if self.dest_missing:
                return FakeResponse({"error": {"type": "index_not_found_exception"}}, 404)
            body = kwargs["json"]
            if "newest" in body["aggs"]:
                return FakeResponse({"aggregations": {"newest": {"value": self.newest_ms}}})
            composite = body["aggs"]["names"]["composite"]
            after = composite.get("after", {}).get("index")
            page = [n for n in sorted(self.recorded) if after is None or n > after][: composite["size"]]
            names = {"buckets": [{"key": {"index": n}, "doc_count": 1} for n in page]}
            if page:
                names["after_key"] = {"index": page[-1]}
            return FakeResponse({"aggregations": {"names": names}})
        if url.endswith("/_bulk"):
            lines = [json.loads(line) for line in kwargs["data"].strip().split("\n")]
            self.bulk_docs = lines[1::2]
            self.bulk_actions = lines[0::2]
            return FakeResponse({"errors": self.bulk_errors, "items": []})
        raise AssertionError(f"unexpected POST {url}")


CONFIG = {"patterns": "traces-*-pagopa.prod,logs-*-pagopa.prod", "window_days": 7, "dest": "stats-cluster-pagopa.prod", "namespace": NS}
BASE = "https://es.example"


def run(es):
    return su.run(es, BASE, CONFIG, NOW)


def test_run_indexes_only_settled_indexes_by_name():
    es = FakeElastic([ROW_07, ROW_08], {ROW_07["index"]: "warm", ROW_08["index"]: ("hot", "rollover")})
    assert run(es) == 0
    assert [d["index"] for d in es.bulk_docs] == [ROW_07["index"]]
    assert es.bulk_actions == [{"create": {"_index": "stats-cluster-pagopa.prod", "_id": ROW_07["index"]}}]


@pytest.mark.parametrize(
    "state, recorded",
    [
        (("hot", "complete"), False),
        (("hot", "rollover"), False),
        (("hot", "forcemerge"), False),
        (("warm", "shrink"), False),
        (("warm", "forcemerge"), False),
        (("warm", "complete"), True),
        (("cold", "complete"), False),
        (("frozen", "complete"), False),
        (("delete", "wait_for_snapshot"), False),
        (("new", "complete"), False),
        (None, False),
    ],
)
def test_run_records_only_warm_indexes_with_completed_actions(state, recorded):
    es = FakeElastic([ROW_07], {ROW_07["index"]: state})
    assert run(es) == 0
    assert [d["index"] for d in es.bulk_docs] == ([ROW_07["index"]] if recorded else [])


def test_run_warns_about_indexes_that_passed_warm_without_being_recorded(capsys):
    # two copies of the same original count once; the warm index still waiting for its actions is not counted
    rows = [MOUNTED_COLD_08, COLD_SHRUNK_08, ROW_07]
    es = FakeElastic(rows, {MOUNTED_COLD_08["index"]: "frozen", COLD_SHRUNK_08["index"]: "cold", ROW_07["index"]: ("warm", "forcemerge")})
    assert run(es) == 0
    assert not es.bulk_docs
    out = capsys.readouterr().out
    assert "[WARN] 1 indexes in the window were skipped because they passed the warm phase" in out
    assert out.count(".ds-traces-apm-pagopa.prod-2026.12.08-002119") == 1
    assert f"recorded: {COLD_SHRUNK_08['index']}\n" in out


def test_run_does_not_warn_without_indexes_past_warm(capsys):
    es = FakeElastic([ROW_07, ROW_08], {ROW_07["index"]: "warm", ROW_08["index"]: ("hot", "complete")})
    assert run(es) == 0
    assert "[WARN]" not in capsys.readouterr().out


MOUNTED_COLD_08 = dict(ROW_08, index="partial-shrink-zz99-.ds-traces-apm-pagopa.prod-2026.12.08-002119")
COLD_SHRUNK_08 = dict(ROW_08, index="shrink-zz99-.ds-traces-apm-pagopa.prod-2026.12.08-002119")
LOGS_07 = dict(ROW_07, index=".ds-logs-gps-pagopa.prod-2026.12.07-000012")
SHRUNK_07 = dict(ROW_07, index="shrink-ab12-.ds-logs-gps-pagopa.prod-2026.12.07-000012")
MOUNTED_SHRUNK_07 = dict(ROW_07, index="partial-shrink-cd34-.ds-logs-gps-pagopa.prod-2026.12.07-000012")


def test_run_describes_a_shrunk_copy_by_its_original_backing_index():
    es = FakeElastic([SHRUNK_07], {SHRUNK_07["index"]: "warm"})
    assert run(es) == 0
    (doc,) = es.bulk_docs
    assert (doc["index"], doc["dataset"], doc["name"], doc["day"]) == (
        "shrink-ab12-.ds-logs-gps-pagopa.prod-2026.12.07-000012",
        "logs-gps-pagopa.prod",
        "gps",
        "2026-12-07",
    )


@pytest.mark.parametrize("shrink_hash", ["ab12", "a_1b", "a-1b"])  # lowercase url-safe base64
def test_run_skips_a_copy_whose_original_backing_index_is_already_recorded(shrink_hash):
    shrunk = dict(ROW_07, index=f"shrink-{shrink_hash}-{LOGS_07['index']}")
    es = FakeElastic([shrunk], {shrunk["index"]: "warm"}, recorded=[LOGS_07["index"]])
    assert run(es) == 0
    assert not es.bulk_docs


def test_run_records_one_copy_per_original_backing_index_preferring_the_original():
    rows = [MOUNTED_SHRUNK_07, SHRUNK_07, LOGS_07]
    es = FakeElastic(rows, {r["index"]: "warm" for r in rows})
    assert run(es) == 0
    assert [d["index"] for d in es.bulk_docs] == [LOGS_07["index"]]


def test_run_records_the_copy_with_fewest_prefixes_when_the_original_is_gone():
    rows = [MOUNTED_SHRUNK_07, SHRUNK_07]
    es = FakeElastic(rows, {r["index"]: "warm" for r in rows})
    assert run(es) == 0
    assert [d["index"] for d in es.bulk_docs] == [SHRUNK_07["index"]]


def test_run_asks_for_hidden_backing_indexes_with_byte_sizes():
    es = FakeElastic([], {})
    assert run(es) == 0
    (_, url, kwargs), = [r for r in es.requests if "/_cat/indices/" in r[1]]
    assert url.endswith("/_cat/indices/traces-*-pagopa.prod,logs-*-pagopa.prod")
    assert kwargs["params"]["expand_wildcards"] == "all"
    assert kwargs["params"]["bytes"] == "b"
    assert not es.bulk_docs


def test_run_does_not_query_ilm_for_already_recorded_indexes():
    es = FakeElastic([ROW_07], {ROW_07["index"]: "warm"}, recorded=[ROW_07["index"]])
    assert run(es) == 0
    assert not [r for r in es.requests if r[1].endswith("/_ilm/explain")]
    assert not es.bulk_docs


def _lookups(es):
    return [r[2]["json"] for r in es.requests if r[0] == "POST" and "names" in r[2]["json"].get("aggs", {})]


def test_run_looks_up_analyzed_indexes_from_the_oldest_index_day_among_the_candidates():
    # created inside the window by a shrink, but its original backing index is from 11-20
    old_copy = dict(ROW_08, index="shrink-ef56-.ds-logs-gps-pagopa.prod-2026.11.20-000003")
    es = FakeElastic([ROW_07, old_copy], {})
    assert run(es) == 0
    (lookup,) = _lookups(es)
    assert lookup["query"] == {"range": {"day": {"gte": "2026-11-20"}}}
    assert lookup["aggs"]["names"]["composite"]["sources"] == [{"index": {"terms": {"field": "index.keyword"}}}]


def test_run_reads_every_page_of_analyzed_indexes():
    recorded = [f".ds-logs-svc{i:04d}-pagopa.prod-2026.12.07-000001" for i in range(1500)] + [LOGS_07["index"]]
    es = FakeElastic([SHRUNK_07], {SHRUNK_07["index"]: "warm"}, recorded=recorded)
    assert run(es) == 0
    assert not es.bulk_docs
    assert len(_lookups(es)) > 1


def test_run_skips_the_analyzed_lookup_without_candidates_in_the_window():
    es = FakeElastic([], {})
    assert run(es) == 0
    assert not _lookups(es)


def test_run_fails_when_ilm_explain_fails():
    es = FakeElastic([ROW_07], {}, ilm_status=500)
    assert run(es) == 1
    assert not es.bulk_docs


def test_run_fails_when_a_bulk_item_fails():
    es = FakeElastic([ROW_07], {ROW_07["index"]: "warm"}, bulk_errors=True)
    assert run(es) == 1


def test_first_run_without_stats_index_uses_defaults_and_records_everything_in_the_window():
    es = FakeElastic([ROW_07, ROW_08], {ROW_07["index"]: "warm", ROW_08["index"]: "warm"}, dest_missing=True)
    assert run(es) == 0
    assert [d["index"] for d in es.bulk_docs] == [ROW_07["index"], ROW_08["index"]]


def test_config_is_scoped_to_the_namespace_of_the_running_environment():
    config = su.build_config([], {"CLOUDO_ENVIRONMENT": "dev"})
    assert config == {
        "namespace": "pagopa.dev",
        "patterns": "traces-*-pagopa.dev,logs-*-pagopa.dev",
        "window_days": 7,
        "dest": "stats-cluster-pagopa.dev",
        "debug": False,
    }


def test_config_honours_every_argument():
    argv = ["--platform", "other", "--stream-prefixes", "logs", "--data-stream", "custom", "--window-days", "3", "--debug"]
    config = su.build_config(argv, {"CLOUDO_ENVIRONMENT": "uat"})
    assert config == {"namespace": "other.uat", "patterns": "logs-*-other.uat", "dest": "custom", "window_days": 3, "debug": True}


@pytest.mark.parametrize(
    "argv, environ",
    [
        ([], {}),
        (["--window-days", "0"], {"CLOUDO_ENVIRONMENT": "dev"}),
        (["--window-days", "x"], {"CLOUDO_ENVIRONMENT": "dev"}),
        (["--stream-prefixes", " , "], {"CLOUDO_ENVIRONMENT": "dev"}),
    ],
)
def test_config_rejects_a_missing_environment_or_invalid_arguments(argv, environ):
    with pytest.raises(SystemExit) as exit_info:
        su.build_config(argv, environ)
    assert exit_info.value.code == 2


def test_run_fails_when_the_destination_did_not_become_a_data_stream():
    es = FakeElastic([ROW_07], {ROW_07["index"]: "warm"}, dest_missing=True, data_stream_created=False)
    assert run(es) == 1
