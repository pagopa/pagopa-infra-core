import importlib.util
import pathlib
from datetime import datetime, timezone

import pytest

_spec = importlib.util.spec_from_file_location("history_check", pathlib.Path(__file__).with_name("history-check.py"))
hc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(hc)

NOW = datetime(2026, 12, 30, 6, 0, tzinfo=timezone.utc)
REQUIRED = [
  "--host", "nodo-storico-db.d.internal.postgresql.pagopa.it",
  "--keyvault-name", "pagopa-d-nodo-kv",
  "--user-secret", "db-administrator-login",
  "--password-secret", "db-administrator-login-password",
  "--log-database", "nodo", "--log-schema", "partition", "--log-table", "pg_log",
  "--jobs", "job_modify_partition,job_archive_partition",
]


def config(*extra, environ=None):
  return hc.build_config(REQUIRED + list(extra), environ or {"CLOUDO_ENVIRONMENT": "dev", "CLOUDO_ENVIRONMENT_SHORT": "d"})


# --- arguments ---------------------------------------------------------------------------------------------------

def test_config_defaults():
  c = config()
  assert c["port"] == 5432 and c["hours"] == 24
  assert c["cron_database"] == "postgres" and c["cron_schema"] == "cron"
  assert c["jobs"] == ["job_modify_partition", "job_archive_partition"]
  assert c["slack_secret"] is None and c["slack_keyvault"] is None


def test_slack_keyvault_defaults_to_the_cloudo_vault_of_the_environment():
  assert config("--slack-webhook-secret", "hook")["slack_keyvault"] == "pagopa-d-itn-cloudo-kv"
  assert config("--slack-webhook-secret", "hook", "--slack-keyvault-name", "kv")["slack_keyvault"] == "kv"


@pytest.mark.parametrize(
  "extra, environ",
  [
    (["--jobs", " , "], None),
    (["--hours", "0"], None),
    (["--port", "x"], None),
    (["--slack-webhook-secret", "hook"], {"CLOUDO_ENVIRONMENT": "dev"}),
  ],
)
def test_config_rejects_invalid_arguments(extra, environ):
  with pytest.raises(SystemExit) as exit_info:
    config(*extra, environ=environ)
  assert exit_info.value.code == 2


def test_config_requires_the_log_table():
  argv = [a for a in REQUIRED if a not in ("--log-table", "pg_log")]
  with pytest.raises(SystemExit):
    hc.build_config(argv, {})


# --- procedure name ----------------------------------------------------------------------------------------------

@pytest.mark.parametrize(
  "command, expected",
  [
    ("call partition.modify_partition(7,0);", "modify_partition"),
    ("CALL partition.modify_partition_monthly(2, 0);", "modify_partition_monthly"),
    ("  call partition.archive_partition()  ", "archive_partition"),
    ("call archive_partition();", "archive_partition"),
    ('call "partition"."Archive"(1) ;', "Archive"),
    ("call partition.f('a', '(b)');", "f"),
  ],
)
def test_procedure_name_strips_call_schema_parameters_and_semicolon(command, expected):
  assert hc.procedure_name(command) == expected


@pytest.mark.parametrize(
  "command",
  [
    "SELECT partition.modify_partition(7,0);",
    "call partition.a(); call partition.b();",
    "call partition.modify_partition;",
    "VACUUM ANALYZE",
    "",
    None,
  ],
)
def test_procedure_name_rejects_anything_but_a_single_call(command):
  assert hc.procedure_name(command) is None


# --- scheduling check --------------------------------------------------------------------------------------------

def test_scheduling_check_needs_one_succeeded_run_per_job():
  rows = [
    ("job_a", "failed", "call p.a();"),
    ("job_a", "succeeded", "call p.a();"),
    ("job_b", "failed", "call p.b();"),
    ("job_c", None, None),
  ]
  results, warnings = hc.scheduling_check(["job_a", "job_b", "job_c", "job_d"], rows)
  assert results["job_a"]["ok"] and results["job_a"]["procedures"] == ["a"]
  assert results["job_a"]["statuses"] == {"failed": 1, "succeeded": 1}
  assert results["job_b"] == {"ok": False, "reason": "no_success", "statuses": {"failed": 1}, "procedures": []}
  assert results["job_c"]["reason"] == "no_success" and results["job_c"]["statuses"] == {}
  assert results["job_d"]["reason"] == "not_found"
  assert warnings == []


def test_scheduling_check_takes_procedures_from_every_distinct_succeeded_command():
  rows = [
    ("job_a", "succeeded", "call p.a(1);"),
    ("job_a", "succeeded", "call p.a(2);"),
    ("job_a", "succeeded", "call p.a_v2();"),
    ("job_a", "failed", "call p.ignored();"),
  ]
  results, _ = hc.scheduling_check(["job_a"], rows)
  assert results["job_a"]["procedures"] == ["a", "a_v2"]


def test_scheduling_check_warns_and_skips_an_unparsable_command():
  results, warnings = hc.scheduling_check(["job_a"], [("job_a", "succeeded", "VACUUM")])
  assert results["job_a"] == {"ok": True, "statuses": {"succeeded": 1}, "procedures": []}
  assert warnings == [{"type": "unparsable_command", "job": "job_a", "command": "VACUUM"}]


# --- log check ---------------------------------------------------------------------------------------------------

def test_log_check_needs_one_ok_and_reports_ko_as_warnings():
  start = datetime(2026, 12, 30, 0, 30)
  rows = [
    ("a", "KO", start, "boom"),
    ("a", "OK", start, "Procedura eseguita con successo"),
    ("b", "KO", start, "dblink down"),
    ("other", "OK", start, None),
  ]
  results, warnings = hc.log_check(["a", "b", "c"], rows)
  assert results == {"a": True, "b": False, "c": False}
  assert [(w["procedure"], w["note"]) for w in warnings] == [("a", "boom"), ("b", "dblink down")]


# --- end to end with fakes ---------------------------------------------------------------------------------------

class FakeCursor:
  def __init__(self, db):
    self.db = db

  def __enter__(self):
    return self

  def __exit__(self, *exc):
    return False

  def execute(self, sql, params):
    self.db.queries.append((sql, params))

  def fetchall(self):
    return self.db.rows


class FakeConnection:
  def __init__(self, db):
    self.db = db

  def __enter__(self):
    return self

  def __exit__(self, *exc):
    return False

  def cursor(self):
    return FakeCursor(self.db)


class FakeDb:
  def __init__(self, rows):
    self.rows = rows
    self.queries = []


class Harness:
  def __init__(self, run_rows, log_rows, secrets=None, slack_error=None):
    self.dbs = {"postgres": FakeDb(run_rows), "nodo": FakeDb(log_rows)}
    self.secrets = secrets or {
      ("pagopa-d-nodo-kv", "db-administrator-login"): "admin",
      ("pagopa-d-nodo-kv", "db-administrator-login-password"): "pwd",
      ("pagopa-d-itn-cloudo-kv", "hook"): "https://hooks.slack.test/x",
    }
    self.slack_error = slack_error
    self.slack = []
    self.credentials = None

  def get_secret(self, keyvault, name):
    return self.secrets[(keyvault, name)]

  def connect_factory(self, user, password):
    self.credentials = (user, password)
    return lambda database: FakeConnection(self.dbs[database])

  def send_slack(self, url, text):
    if self.slack_error:
      raise self.slack_error
    self.slack.append((url, text))

  def run(self, *extra):
    return hc.run(config(*extra), NOW, self.get_secret, self.connect_factory, self.send_slack)


ALL_OK_RUNS = [
  ("job_modify_partition", "succeeded", "call partition.modify_partition(7,0);"),
  ("job_archive_partition", "succeeded", "call partition.archive_partition();"),
]
ALL_OK_LOG = [
  ("modify_partition", "OK", datetime(2026, 12, 29, 22, 31), "ok"),
  ("archive_partition", "OK", datetime(2026, 12, 30, 0, 45), "ok"),
]


def test_run_passes_and_stays_silent_when_everything_succeeded():
  h = Harness(ALL_OK_RUNS, ALL_OK_LOG)
  assert h.run("--slack-webhook-secret", "hook") == 0
  assert h.slack == []
  assert h.credentials == ("admin", "pwd")
  _, run_params = h.dbs["postgres"].queries[0]
  assert run_params == (datetime(2026, 12, 29, 6, 0, tzinfo=timezone.utc), NOW, ["job_modify_partition", "job_archive_partition"])
  log_sql, log_params = h.dbs["nodo"].queries[0]
  assert '"partition"."pg_log"' in log_sql and "messaggio = 'FINE'" in log_sql
  assert log_params == (["modify_partition", "archive_partition"], datetime(2026, 12, 29, 6, 0), datetime(2026, 12, 30, 6, 0))


def test_run_fails_and_notifies_when_a_job_has_no_successful_run():
  runs = [ALL_OK_RUNS[0], ("job_archive_partition", "failed", "call partition.archive_partition();")]
  h = Harness(runs, ALL_OK_LOG[:1])
  assert h.run("--slack-webhook-secret", "hook") == 1
  (url, text), = h.slack
  assert url == "https://hooks.slack.test/x"
  assert "Job `job_archive_partition`: nessuna esecuzione riuscita (esecuzioni: failed=1)" in text
  # the log check only covers the procedures of the jobs that passed the scheduling check
  assert h.dbs["nodo"].queries[0][1][0] == ["modify_partition"]


def test_run_skips_the_log_query_when_no_job_passed():
  h = Harness([], [])
  assert h.run() == 1
  assert h.dbs["nodo"].queries == []


def test_run_fails_when_a_procedure_has_no_successful_log_entry():
  h = Harness(ALL_OK_RUNS, ALL_OK_LOG[:1] + [("archive_partition", "KO", datetime(2026, 12, 30, 0, 30), "dblink")])
  assert h.run("--slack-webhook-secret", "hook") == 1
  text = h.slack[0][1]
  assert "Procedura `archive_partition` (job job_archive_partition): nessun log FINE/OK in partition.pg_log" in text
  assert "esecuzione KO iniziata alle 2026-12-30 00:30:00 UTC: dblink" in text


def test_run_passes_but_notifies_on_warnings_only():
  runs = ALL_OK_RUNS + [("job_archive_partition", "succeeded", "SELECT 1")]
  log_rows = ALL_OK_LOG + [("archive_partition", "KO", datetime(2026, 12, 30, 0, 30), "first try")]
  h = Harness(runs, log_rows)
  assert h.run("--slack-webhook-secret", "hook") == 0
  text = h.slack[0][1]
  assert "comando non riconosciuto, controllo dei log saltato: `SELECT 1`" in text
  assert "first try" in text and "Controlli falliti" not in text


def test_run_fails_when_slack_cannot_be_reached():
  h = Harness([], [], slack_error=RuntimeError("down"))
  assert h.run("--slack-webhook-secret", "hook") == 1


def test_run_fails_and_notifies_on_a_database_or_key_vault_error():
  h = Harness(ALL_OK_RUNS, ALL_OK_LOG)
  del h.secrets[("pagopa-d-nodo-kv", "db-administrator-login-password")]
  assert h.run("--slack-webhook-secret", "hook") == 1
  assert "Errore durante il controllo" in h.slack[0][1]
