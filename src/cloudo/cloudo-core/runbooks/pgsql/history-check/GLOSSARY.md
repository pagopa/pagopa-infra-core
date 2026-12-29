# PostgreSQL History Check

A daily verification that the scheduled maintenance stored procedures of a PostgreSQL database ran, and that each of them recorded a successful outcome in its process log.

## Language

**Scheduled job**:
A pg_cron job, identified exactly by its job name (for example `job_modify_partition`), that the history check is asked to verify.
_Avoid_: Cron, schedule, task

**Monitored procedure**:
The stored procedure a **Scheduled run** calls, named as its command shows it once the `call` keyword, the schema, the parameters in brackets and the closing `;` are removed (`call partition.modify_partition(7,0);` names `modify_partition`). It is the name the procedure uses for itself in the **Process log**. A command that is not a single procedure call names no **Monitored procedure**.
_Avoid_: Job, process, task

**Scheduled run**:
One execution of a **Scheduled job** by pg_cron, together with the command it ran and the status pg_cron recorded for it.
_Avoid_: Job run, cron execution

**Scheduling check**:
The verification that every **Scheduled job** has at least one successful **Scheduled run** in the **Check period**.
_Avoid_: Cron check, job check

**Process log**:
The table where the **Monitored procedures** themselves record the start and the outcome of each execution (for nodo storico, `partition.pg_log`).
_Avoid_: Log table, audit table, pg_log

**Log entry**:
One row of the **Process log**, written by a **Monitored procedure**, with the procedure name, start and end time, and an outcome (`OK` or `KO`).
_Avoid_: Trace, log line

**Successful log entry**:
The **Log entry** a **Monitored procedure** writes when it finishes without errors: the closing entry (`FINE`) with outcome `OK`. The opening entry (`INIZIO`) is always `OK` and says nothing about the outcome.
_Avoid_: OK entry

**Failed log entry**:
The closing **Log entry** (`FINE`) with outcome `KO`. It is reported as a warning: it does not fail the history check when the same **Monitored procedure** also has a **Successful log entry** in the **Check period**, for example after a manual rerun.
_Avoid_: KO entry, error

**Check period**:
The rolling period, ending when the history check runs and lasting a given number of hours (24 by default), in which **Scheduled runs** and **Log entries** are looked for. It is not a calendar day: the procedures are scheduled in UTC, and a calendar day in local time would include or exclude a late-evening run depending on daylight saving time.
_Avoid_: Today, the day

**Log check**:
The verification, done only for the **Monitored procedures** of the **Scheduled jobs** that passed the **Scheduling check**, that the **Process log** holds at least one **Successful log entry** for them in the **Check period**.
_Avoid_: History check (that is the whole runbook)
