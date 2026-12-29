#!/usr/bin/env python3
"""
Runbook:  pgsql/history-check/history-check.py
Purpose:  Check that the given pg_cron Scheduled jobs ran successfully in the Check period, and that the
          Monitored procedures they call wrote a Successful log entry in the Process log.
          Terms in the docs are defined in GLOSSARY.md; the full spec is in requirements.md (same folder).
Trigger:  Schedule (daily)
Changes:  no (read-only database sessions, SELECT only)
Inputs:   run_args, see build_config(); credentials and the Slack webhook are read from Key Vault.
Exit:     0 all checks passed (warnings allowed), 1 a check failed or a call failed, 2 invalid arguments.
"""

import argparse
import os
import re
import sys
from datetime import datetime, timedelta, timezone

# call [schema.]procedure(params) with an optional closing ";"; identifiers may be double-quoted
CALL_RE = re.compile(
  r'^call\s+(?:(?:"[^"]+"|[A-Za-z_][\w$]*)\s*\.\s*)?(?:"(?P<quoted>[^"]+)"|(?P<plain>[A-Za-z_][\w$]*))\s*\(.*\)$',
  re.IGNORECASE | re.DOTALL,
)
NOTE_MAX_LENGTH = 300


def log(level, message):
  print(f"[{level}] {message}", flush=True)


def positive_int(value):
  number = int(value)
  if number < 1:
    raise argparse.ArgumentTypeError(f"must be a positive integer: {value!r}")
  return number


def build_config(argv, environ):
  """Read the CLI arguments; exits 2 on invalid input."""
  parser = argparse.ArgumentParser(description="Check pg_cron Scheduled jobs and the Process log of their procedures.")
  parser.add_argument("--host", required=True, help="PostgreSQL server hostname")
  parser.add_argument("--port", type=positive_int, default=5432, help="PostgreSQL port (default: 5432)")
  parser.add_argument("--keyvault-name", required=True, help="Key Vault holding the database credentials")
  parser.add_argument("--user-secret", required=True, help="Key Vault secret with the database user (owner of the pg_cron jobs)")
  parser.add_argument("--password-secret", required=True, help="Key Vault secret with the database password")
  parser.add_argument("--cron-database", default="postgres", help="database holding the pg_cron tables (default: postgres)")
  parser.add_argument("--cron-schema", default="cron", help="schema of the pg_cron tables (default: cron)")
  parser.add_argument("--log-database", required=True, help="database holding the Process log")
  parser.add_argument("--log-schema", required=True, help="schema of the Process log")
  parser.add_argument("--log-table", required=True, help="table name of the Process log")
  parser.add_argument("--jobs", required=True, help="comma-separated pg_cron job names to check")
  parser.add_argument("--hours", type=positive_int, default=24, help="length of the Check period in hours (default: 24)")
  parser.add_argument("--slack-webhook-secret", help="Key Vault secret with the Slack webhook URL; Slack is off without it")
  parser.add_argument("--slack-keyvault-name", help="Key Vault holding the Slack webhook (default: pagopa-<env>-itn-cloudo-kv)")
  args = parser.parse_args(argv)

  jobs = list(dict.fromkeys(j.strip() for j in args.jobs.split(",") if j.strip()))
  if not jobs:
    parser.error("--jobs must name at least one job")
  slack_keyvault = args.slack_keyvault_name
  if args.slack_webhook_secret and not slack_keyvault:
    env_short = environ.get("CLOUDO_ENVIRONMENT_SHORT")
    if not env_short:
      parser.error("--slack-keyvault-name is required when CLOUDO_ENVIRONMENT_SHORT is not set")
    slack_keyvault = f"pagopa-{env_short}-itn-cloudo-kv"

  return {
    "host": args.host,
    "port": args.port,
    "keyvault": args.keyvault_name,
    "user_secret": args.user_secret,
    "password_secret": args.password_secret,
    "cron_database": args.cron_database,
    "cron_schema": args.cron_schema,
    "log_database": args.log_database,
    "log_schema": args.log_schema,
    "log_table": args.log_table,
    "jobs": jobs,
    "hours": args.hours,
    "slack_secret": args.slack_webhook_secret,
    "slack_keyvault": slack_keyvault if args.slack_webhook_secret else None,
    "environment": environ.get("CLOUDO_ENVIRONMENT", "unknown"),
  }


def procedure_name(command):
  """'call partition.modify_partition(7,0);' -> 'modify_partition'; None if the command is not a single call."""
  text = (command or "").strip()
  if text.endswith(";"):
    text = text[:-1].rstrip()
  if ";" in text:
    return None
  match = CALL_RE.match(text)
  if not match:
    return None
  return match.group("quoted") or match.group("plain")


def quote_ident(name):
  return '"' + name.replace('"', '""') + '"'


def scheduling_check(jobs, run_rows):
  """
  run_rows: (jobname, status, command) for every requested job found in cron.job, with status/command None
  when the job has no Scheduled run in the Check period.
  Returns (results, warnings): results maps each job to {"ok", "reason", "procedures"}.
  """
  found = {}
  for jobname, status, command in run_rows:
    entry = found.setdefault(jobname, {"statuses": {}, "commands": []})
    if status is None:
      continue
    entry["statuses"][status] = entry["statuses"].get(status, 0) + 1
    if status == "succeeded" and command not in entry["commands"]:
      entry["commands"].append(command)

  results, warnings = {}, []
  for job in jobs:
    if job not in found:
      results[job] = {"ok": False, "reason": "not_found", "procedures": []}
      continue
    entry = found[job]
    if not entry["commands"]:
      results[job] = {"ok": False, "reason": "no_success", "statuses": entry["statuses"], "procedures": []}
      continue
    procedures = []
    for command in entry["commands"]:
      name = procedure_name(command)
      if name is None:
        warnings.append({"type": "unparsable_command", "job": job, "command": command})
      elif name not in procedures:
        procedures.append(name)
    results[job] = {"ok": True, "statuses": entry["statuses"], "procedures": procedures}
  return results, warnings


def log_check(procedures, log_rows):
  """
  log_rows: (processo, esito, data_inizio, note) of the closing Log entries (messaggio = 'FINE') in the Check period.
  Returns (results, warnings): results maps each procedure to True when it has a Successful log entry.
  """
  results = {p: False for p in procedures}
  warnings = []
  for processo, esito, data_inizio, note in log_rows:
    if processo not in results:
      continue
    if esito == "OK":
      results[processo] = True
    elif esito == "KO":
      warnings.append({"type": "failed_log_entry", "procedure": processo, "start": data_inizio, "note": note})
  return results, warnings


def fetch_runs(cursor, config, since, until):
  schema = quote_ident(config["cron_schema"])
  cursor.execute(
    f"""SELECT j.jobname, d.status, d.command
        FROM {schema}.job j
        LEFT JOIN {schema}.job_run_details d
          ON d.jobid = j.jobid AND d.start_time >= %s AND d.start_time < %s
        WHERE j.jobname = ANY(%s)""",
    (since, until, config["jobs"]),
  )
  return cursor.fetchall()


def fetch_log(cursor, config, procedures, since, until):
  table = f'{quote_ident(config["log_schema"])}.{quote_ident(config["log_table"])}'
  # data_inizio is a timestamp without time zone written in the server time zone (UTC)
  cursor.execute(
    f"""SELECT processo, esito, data_inizio, note
        FROM {table}
        WHERE processo = ANY(%s)
          AND messaggio = 'FINE'
          AND data_inizio >= %s AND data_inizio < %s
        ORDER BY data_inizio""",
    (procedures, since.replace(tzinfo=None), until.replace(tzinfo=None)),
  )
  return cursor.fetchall()


def short(text):
  text = " ".join(str(text or "").split())
  return text if len(text) <= NOTE_MAX_LENGTH else text[:NOTE_MAX_LENGTH] + "…"


def format_statuses(statuses):
  return ", ".join(f"{k}={v}" for k, v in sorted(statuses.items())) or "nessuna"


def build_slack_text(config, failures, warnings, error=None):
  log_table = f'{config["log_schema"]}.{config["log_table"]}'
  lines = [
    f':warning: *History check PostgreSQL - {config["environment"]}*',
    f'Server `{config["host"]}`, ultime {config["hours"]} ore',
  ]
  if error:
    lines += ["", f"*Errore durante il controllo:* {short(error)}"]
  if failures:
    lines += ["", "*Controlli falliti:*"]
    for f in failures:
      if f["type"] == "not_found":
        lines.append(f'• Job `{f["job"]}`: non trovato in {config["cron_schema"]}.job')
      elif f["type"] == "no_success":
        lines.append(f'• Job `{f["job"]}`: nessuna esecuzione riuscita (esecuzioni: {format_statuses(f["statuses"])})')
      elif f["type"] == "no_log":
        lines.append(f'• Procedura `{f["procedure"]}` (job {", ".join(f["jobs"])}): nessun log FINE/OK in {log_table}')
  if warnings:
    lines += ["", "*Avvisi:*"]
    for w in warnings:
      if w["type"] == "unparsable_command":
        lines.append(f'• Job `{w["job"]}`: comando non riconosciuto, controllo dei log saltato: `{short(w["command"])}`')
      elif w["type"] == "failed_log_entry":
        lines.append(f'• Procedura `{w["procedure"]}`: esecuzione KO iniziata alle {w["start"]} UTC: {short(w["note"])}')
  return "\n".join(lines)


def check(config, now, connect):
  """Run both checks; returns (failures, warnings). connect(database) returns a DB-API connection."""
  since = now - timedelta(hours=config["hours"])
  log("INFO", f'Check period: {since:%Y-%m-%d %H:%M} -> {now:%Y-%m-%d %H:%M} UTC')

  with connect(config["cron_database"]) as conn, conn.cursor() as cursor:
    run_rows = fetch_runs(cursor, config, since, now)
  sched_results, warnings = scheduling_check(config["jobs"], run_rows)

  failures = []
  procedure_jobs = {}
  for job, result in sched_results.items():
    if result["ok"]:
      log("INFO", f'Job {job}: successful scheduled run found (runs: {format_statuses(result["statuses"])}), '
                  f'procedures: {", ".join(result["procedures"]) or "none"}')
      for p in result["procedures"]:
        procedure_jobs.setdefault(p, []).append(job)
    elif result["reason"] == "not_found":
      log("ERROR", f'Job {job}: not found in {config["cron_schema"]}.job (wrong name, or owned by another user)')
      failures.append({"type": "not_found", "job": job})
    else:
      log("ERROR", f'Job {job}: no successful scheduled run (runs: {format_statuses(result["statuses"])})')
      failures.append({"type": "no_success", "job": job, "statuses": result["statuses"]})
  for w in warnings:
    log("WARN", f'Job {w["job"]}: command is not a single procedure call, log check skipped: {short(w["command"])}')

  if procedure_jobs:
    procedures = list(procedure_jobs)
    with connect(config["log_database"]) as conn, conn.cursor() as cursor:
      log_rows = fetch_log(cursor, config, procedures, since, now)
    log_results, log_warnings = log_check(procedures, log_rows)
    for w in log_warnings:
      log("WARN", f'Procedure {w["procedure"]}: failed log entry started at {w["start"]} UTC: {short(w["note"])}')
    warnings += log_warnings
    for p, ok in log_results.items():
      if ok:
        log("INFO", f"Procedure {p}: successful log entry found")
      else:
        log("ERROR", f'Procedure {p}: no successful log entry in {config["log_schema"]}.{config["log_table"]}')
        failures.append({"type": "no_log", "procedure": p, "jobs": procedure_jobs[p]})
  return failures, warnings


def run(config, now, get_secret, connect_factory, send_slack):
  """Returns the exit code. Dependencies are injected so the logic can be tested without Azure or PostgreSQL."""
  failures, warnings, error = [], [], None
  try:
    user = get_secret(config["keyvault"], config["user_secret"])
    password = get_secret(config["keyvault"], config["password_secret"])
    failures, warnings = check(config, now, connect_factory(user, password))
  except Exception as exc:  # any database or Key Vault error ends the run as failed
    error = f"{type(exc).__name__}: {exc}"
    log("ERROR", f"History check could not complete: {error}")

  exit_code = 1 if failures or error else 0
  log("INFO", f"Result: {len(failures)} failed check(s), {len(warnings)} warning(s)")

  if config["slack_secret"] and (failures or warnings or error):
    try:
      webhook = get_secret(config["slack_keyvault"], config["slack_secret"])
      send_slack(webhook, build_slack_text(config, failures, warnings, error))
      log("INFO", "Slack notification sent")
    except Exception as exc:
      log("ERROR", f"Slack notification failed: {type(exc).__name__}: {exc}")
      exit_code = 1
  return exit_code


def get_secret(keyvault, name):
  from azure.identity import DefaultAzureCredential
  from azure.keyvault.secrets import SecretClient
  client = SecretClient(vault_url=f"https://{keyvault}.vault.azure.net", credential=DefaultAzureCredential())
  return client.get_secret(name).value


def postgres_connect_factory(config):
  def factory(user, password):
    import psycopg2

    def connect(database):
      conn = psycopg2.connect(
        host=config["host"], port=config["port"], dbname=database, user=user, password=password,
        sslmode="require", connect_timeout=15, application_name="cloudo-history-check",
      )
      conn.set_session(readonly=True, autocommit=True)
      return _ClosingConnection(conn)
    return connect
  return factory


class _ClosingConnection:
  """psycopg2's connection context manager does not close the connection: this one does."""

  def __init__(self, conn):
    self._conn = conn

  def __enter__(self):
    return self._conn

  def __exit__(self, *exc):
    self._conn.close()
    return False


def send_slack(webhook_url, text):
  from slack_sdk.webhook import WebhookClient
  response = WebhookClient(webhook_url).send(text=text)
  if response.status_code != 200:
    raise RuntimeError(f"Slack returned {response.status_code}: {response.body}")


def main():
  config = build_config(sys.argv[1:], os.environ)
  sys.exit(run(config, datetime.now(timezone.utc), get_secret, postgres_connect_factory(config), send_slack))


if __name__ == "__main__":
  main()
