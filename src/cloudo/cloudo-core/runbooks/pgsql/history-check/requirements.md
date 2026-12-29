# PostgreSQL history check (history-check)

Terms in **bold** are defined in `GLOSSARY.md` (same folder).

## Goal

A Python runbook, run once a day, that checks on a PostgreSQL server that the given pg_cron **Scheduled jobs** ran successfully in the **Check period**, and that the **Monitored procedure** each of them calls recorded a **Successful log entry** in its **Process log**. It is generic: every target comes from the command line, so one schedule per server is enough. It only reads: both sessions are read-only and only run `SELECT`.

## Configuration

Command line arguments (the schedule's `run_args`). Invalid values make the script exit 2:

| Argument | Default | Meaning |
| --- | --- | --- |
| `--host` | required | PostgreSQL server hostname |
| `--port` | `5432` | PostgreSQL port |
| `--keyvault-name` | required | Key Vault holding the database credentials |
| `--user-secret` | required | Secret with the database user. It must own the pg_cron jobs: pg_cron shows each non-superuser only their own jobs and runs |
| `--password-secret` | required | Secret with the database password |
| `--cron-database` | `postgres` | Database holding the pg_cron tables (`cron.database_name`) |
| `--cron-schema` | `cron` | Schema of `job` and `job_run_details` |
| `--log-database` | required | Database holding the **Process log** |
| `--log-schema`, `--log-table` | required | Schema and table of the **Process log** |
| `--jobs` | required | Comma-separated pg_cron job names, matched exactly on `cron.job.jobname` |
| `--hours` | `24` | Length of the **Check period**, a positive integer |
| `--slack-webhook-secret` | off | Secret with the Slack incoming webhook URL. Slack is off without it |
| `--slack-keyvault-name` | `pagopa-<CLOUDO_ENVIRONMENT_SHORT>-itn-cloudo-kv` | Key Vault holding the Slack webhook |

Credentials are never passed in `run_args`: the worker logs the full command line.

## Algorithm

1. Read the user and password from Key Vault and compute the **Check period**: the `--hours` hours ending now, in UTC.
2. **Scheduling check**, on `--cron-database`: for every job, read `cron.job` by `jobname` and its `cron.job_run_details` with `start_time` in the **Check period**. A job passes with at least one **Scheduled run** with `status = 'succeeded'`. It fails as "not found" when no job has that name (or it belongs to another user), or as "no successful run" otherwise. Failed runs do not fail a job that also has a succeeded one.
3. Take the **Monitored procedure** from the `command` of each succeeded run of the passing jobs (distinct commands; a job whose command changed in the period can name more than one): remove the `call` keyword (any case), the schema, the parameters in brackets and the closing `;`. `call partition.modify_partition(7,0);` gives `modify_partition`. A command that is not a single `call` is skipped with a warning, and is not a failure.
4. **Log check**, on `--log-database`, only for those procedures: read the closing **Log entries** (`messaggio = 'FINE'`) with `processo` equal to the procedure name and `data_inizio` in the **Check period**. A procedure passes with at least one **Successful log entry** (`esito = 'OK'`). Each **Failed log entry** (`esito = 'KO'`) is reported as a warning with its `note`. The opening entries (`INIZIO`) are ignored: they are always `OK`.
5. Print a line per job and procedure, then a summary. Exit 1 if any job or procedure failed, or if a Key Vault, database or Slack call failed; exit 0 otherwise, warnings included.
6. When Slack is on and there is any failure, warning or error, post one message in Italian listing them.

## Process log

The **Process log** must have the columns of nodo storico's `partition.pg_log`. The runbook reads `processo`, `data_inizio`, `esito`, `messaggio` and `note`:

```sql
CREATE TABLE partition.pg_log (
  id_trace numeric NOT NULL DEFAULT nextval('partition.seq_log'::regclass),
  utente varchar, processo varchar, data_inizio timestamp, data_fine timestamp,
  delta_time interval, esito varchar, messaggio varchar, note varchar
);
```

## Notes

- The procedures of nodo storico write `data_inizio` with `clock_timestamp()` into a `timestamp without time zone`, so it holds the server time zone, which is UTC (not changed on the server). The **Check period** is compared in UTC for the same reason. pg_cron schedules in UTC too (`cron.timezone` is not set).
- The procedures catch every exception, write a **Failed log entry** and return normally, so pg_cron records the run as `succeeded` even when the work failed: the **Log check** is what catches those failures.
- A rolling **Check period** is used instead of a calendar day: `job_modify_partition` runs at 22:30 UTC, which is 23:30 in Rome in winter and 00:30 of the next day in summer.
- The run must be scheduled after the last job has finished, otherwise its run of the day is not in the **Check period** yet.
- Out of scope: retrying or rerunning the procedures, and checking the work they did (partitions created or archived).

## Schedules

`env/<env>/schedules.yaml`, daily at 06:00 UTC on nodo storico (`nodo-storico-db.<d|u|p>.internal.postgresql.pagopa.it`, credentials in `pagopa-<d|u|p>-nodo-kv`), for `job_modify_partition` (22:30), `job_modify_partition_monthly` (22:00), `job_archive_partition` (00:30) and `job_archive_partition_monthly` (02:00). `oncall` is on only in prod. Slack is off until a webhook secret is added with `--slack-webhook-secret`.
