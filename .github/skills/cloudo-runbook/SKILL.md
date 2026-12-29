---
name: cloudo-runbook
description: Write, review or register ClouDO runbooks (bash or Python) in src/cloudo/cloudo-core/runbooks, and wire them into the ClouDO schemas.yaml / schedules.yaml. Use when asked to create, change, fix or review a cloudo runbook, an alert remediation script, or a scheduled cloudo job.
---

# Writing ClouDO runbooks

ClouDO ([pagopa/payments-ClouDO](https://github.com/pagopa/payments-ClouDO)) runs scripts
("runbooks") on a worker, triggered by an Azure Monitor alert, a cron schedule, or a manual
run from the UI. This repo hosts the pagoPA runbooks and their configuration.

| What                      | Where                                                        |
| ------------------------- | ------------------------------------------------------------ |
| Runbooks                  | `src/cloudo/cloudo-core/runbooks/<domain>/<name>.(sh\|py)`   |
| Alert / manual mapping    | `src/cloudo/cloudo-core/env/{dev,uat,prod}/schemas.yaml`     |
| Cron schedules            | `src/cloudo/cloudo-core/env/{dev,uat,prod}/schedules.yaml`   |
| Module wiring (KV, roles) | `src/cloudo/cloudo-core/02_cloudo.tf`                        |
| Upstream templates        | `examples/runbooks/` in `pagopa/payments-ClouDO`             |

## Workflow

1. **Clarify** before writing: trigger (alert / schedule / manual), whether it is read-only
   or changes things, the inputs (alert env vars or `run_args`), the target environments,
   and whether it needs `kubectl`, `az`, Key Vault secrets or Slack.
2. **Look for a similar runbook** in `runbooks/` and reuse its structure (see the index
   below). Do not duplicate a generic one: `aks/aks-deployments-rollout.sh` already
   restarts any deployment named by the alert, for example.
3. **Write the runbook** following the contract and conventions below.
4. **Validate** locally (see "Testing").
5. **Register it** in `schemas.yaml` and/or `schedules.yaml` for every environment that needs it.
6. **Finish with the checklist** at the bottom.

## Worker execution contract (non-negotiable)

- **Source.** The worker downloads the runbook from GitHub (`pagopa/pagopa-infra-core`,
  branch `main`, path `src/cloudo/cloudo-core/runbooks`) **at execution time**. Merging to
  `main` makes it live immediately, with no deploy. Renaming/moving a file breaks every
  schema/schedule that points to it: update them in the same PR.
- **Single file.** The script runs alone in a temp dir. It **cannot** import sibling modules,
  `source` helpers, or read files stored next to it. If it needs a data file, download it
  from GitHub raw at runtime, as `ndp/ndp-internal-switch.sh` does:
  `https://raw.githubusercontent.com/pagopa/pagopa-infra-core/refs/heads/main/src/cloudo/cloudo-core/runbooks/...`
- **Interpreter.** `*.py` runs with the worker's Python (`python 3.14`). Anything else is
  executed directly, so `.sh` files need a shebang (`#!/usr/bin/env bash`) **and** the
  executable bit (`git update-index --chmod=+x <file>` / `chmod +x`).
- **Arguments.** `run_args` (from schema/schedule) are `shlex.split` and appended to the
  command line. The worker **logs the full command line**: never pass secrets in `run_args`.
- **Outcome.** Exit code `0` = succeeded, anything else = failed. If `oncall: true`, a failure
  opens a JSM alert, so return non-zero only for real problems.
- **Logs.** stdout is streamed and saved as the execution log; stderr is only shown when the
  run fails. Print progress to stdout. In Python use `print(..., flush=True)` or `logging`
  with `stream=sys.stdout`.
- **Secrets masking.** Env vars whose name contains `TOKEN`, `SECRET`, `KEY`, `PASS`, `PWD`,
  `AUTH`, … reach the script as `******`. Read secrets from Key Vault at runtime instead.

### Environment variables set by the worker

| Variable                                                           | Content                                                            |
| ------------------------------------------------------------------ | ------------------------------------------------------------------ |
| `CLOUDO_ENVIRONMENT`                                               | `dev` / `uat` / `prod`                                             |
| `CLOUDO_ENVIRONMENT_SHORT`                                         | `d` / `u` / `p` (first letter of the above)                        |
| `MONITOR_CONDITION`                                                | `Fired` or `Resolved` (empty for schedules/manual runs)            |
| `RESOURCE_ID`, `RESOURCE_RG`, `RESOURCE_NAME`                      | Azure resource named by the alert                                  |
| `AKS_NAMESPACE`, `AKS_POD`, `AKS_DEPLOYMENT`, `AKS_JOB`, `AKS_HPA` | Kubernetes objects named by the alert                              |
| `CLOUDO_PAYLOAD`                                                   | Full alert `resource_info` as JSON                                 |
| `CLOUDO_EXEC_ID`, `CLOUDO_NAME`, `CLOUDO_RUNBOOK`, `CLOUDO_WORKER` | Current execution metadata                                         |
| `CLOUDO_ONCALL`, `CLOUDO_REQUESTED_AT`                             | Execution metadata                                                 |
| `AZURE_CLIENT_ID`, `AZURE_SUBSCRIPTION_ID`                         | Worker managed identity / current subscription                     |
| `KUBECONFIG`                                                       | Only set if the schema has `aks_login_required` and login succeeds |

Alert variables are always exported, as **empty strings** when the alert has no value: test
with `-z`, not with "is set".

### Azure and AKS access

- The worker already runs `az login --identity` before every runbook (best effort). Bash
  runbooks may defensively repeat it, as the existing ones do:
  ```bash
  if [[ -n "${AZURE_CLIENT_ID:-}" ]]; then
    az login --identity --client-id "$AZURE_CLIENT_ID" > /dev/null
  else
    az login --identity > /dev/null
  fi
  ```
- Python runbooks use `azure.identity.DefaultAzureCredential()`.
- The identity's permissions are defined in `02_cloudo.tf` (`custom_roles_subscription`,
  `custom_role_assignments`, `key_vaults_integration`). If the runbook needs a new role or
  Key Vault, that file must change too: call it out.
- AKS: with `aks_login_required` the token lasts **10 minutes** (keep every wait below that)
  and access is **namespace-scoped** (no nodes or other cluster-wide resources). If the script
  depends on `kubectl`, check `KUBECONFIG` is set and fail clearly if not.

### Tools available on the worker

- CLI: `az` (with `az aks`), `kubectl`, `kubelogin`, `jq`, `curl`, `wget`, `git`, `psql`, `terraform`.
- Python packages: `requests`, `azure-identity`, `azure-keyvault-secrets`, `azure-mgmt-compute`,
  `azure-mgmt-storage`, `azure-mgmt-resource`, `azure-mgmt-apimanagement`,
  `azure-mgmt-consumption`, `azure-mgmt-subscription`, `azure-storage-blob`,
  `azure-storage-queue`, `azure-data-tables`, `azure-monitor-query`, `azure-cli`,
  `slack-sdk`, `psycopg2-binary`, `pymongo`.
- Anything else is **not installed** and cannot be `pip install`ed by the runbook: use the
  standard library, the packages above, or the `az rest` / `requests` fallback.

## Repository conventions

- **Location and naming.** Put the file in the matching domain folder (`aks`, `azure`, `cdn`,
  `elastic`, `fdr`, `finops`, `gpd`, `ndp`, `wisp`, `carbon`, `pgsql`…), creating a new one
  only for a new domain. Use lowercase kebab-case, prefixed with the domain when helpful
  (`aks-pod-logs.sh`, `ndp-check.py`).
- **Header.** Start with a comment/docstring stating what it does, the trigger, whether it
  changes anything, the required env vars / `run_args`, and the schema fields it needs
  (`aks_login_required`, `require_approval`).
- **Environment-derived names.** Build resource names from `CLOUDO_ENVIRONMENT_SHORT`
  rather than hardcoding an environment, e.g. `pagopa-${CLOUDO_ENVIRONMENT_SHORT}-api-rg`,
  `pagopa-${CLOUDO_ENVIRONMENT_SHORT}-apim`. Per-env values (IPs, node ids, subscription
  ids) go in a dict keyed by `CLOUDO_ENVIRONMENT`/`_SHORT`, as in `ndp/ndp-switch.py`.
  Do not default the environment to `p`: fail if it is missing.
- **Secrets.** Read them from Key Vault with the managed identity. The runbook-owned vault is
  `pagopa-<env_short>-itn-cloudo-kv`; the identity can also read `pagopa-<env_short>-gps-kv`,
  `-fdr-kv`, `-nodo-kv` (see `key_vaults_integration`). Never print secret values.
- **Inputs.** Validate required env vars / args up front with a clear error and non-zero
  exit. Bash: `set -euo pipefail` and `${VAR:-}`. Python: `argparse` with `parser.error(...)`
  (exit 2), keeping parsing in a pure function so it can be unit-tested.
- **Alert handlers.** Handle `MONITOR_CONDITION`: on `Resolved` either roll back what `Fired`
  did, or log "nothing to do" and `exit 0`. Never let `Resolved` fall through into the
  remediation.
- **Idempotency.** Alerts fire repeatedly: check current state before acting, so a second
  run is a no-op (e.g. "already scaled to N, skipping").
- **Mutating runbooks.** Prefer a `--dry-run` that is the default for manual runs, put a hard
  cap on what a single run can do (max replicas, max items), log before/after state, and set
  `require_approval: true` in the schema for anything risky.
- **Checks vs. failures.** Diagnostic runbooks accumulate an `EXIT_CODE` and exit `1` if any
  check failed (`aks/aks-node-status-check.sh`, `azure/storage_account_check.sh`). Use `0`
  for "healthy" and for "best-effort info collected".
- **Logging.** Use clear, prefixed lines (`[INFO]`, `[WARN]`, `[ERROR]`), separators for
  sections, and no sensitive data (query text, message bodies, keys).
- **Machine-readable result (optional).** When the output feeds something else, print a
  final `RESULT: {json}` line (see `test.py`).
- **Slack.** Take the channel id from `run_args` and the bot token from Key Vault, then post
  with `slack_sdk.WebClient` (`gpd/archivedDebtPositionsReport.py`, `finops/azure_cost_threshold.py`).
- **Language.** Write code, comments and log messages in English.
- **Tests.** For non-trivial Python logic, keep pure functions separate from I/O and add a
  `test_<name>.py` next to it (see `elastic/storage-used/`). Do not commit `__pycache__/`
  or `.pytest_cache/`.

## Templates

### Bash alert handler

```bash
#!/usr/bin/env bash
# Runbook:   <domain>/<name>.sh
# Purpose:   <what it checks / fixes>
# Trigger:   Alert (Fired/Resolved) | Schedule | Manual
# Changes:   yes|no
# Inputs:    AKS_NAMESPACE, AKS_DEPLOYMENT (from alert) | run_args: <...>
# Schema:    aks_login_required: true; require_approval: false

set -euo pipefail

log()  { echo "[INFO]  $(date -u '+%Y-%m-%dT%H:%M:%SZ') $*"; }
warn() { echo "[WARN]  $(date -u '+%Y-%m-%dT%H:%M:%SZ') $*"; }
err()  { echo "[ERROR] $(date -u '+%Y-%m-%dT%H:%M:%SZ') $*"; }

ENV_SHORT=${CLOUDO_ENVIRONMENT_SHORT:-}
CONDITION=${MONITOR_CONDITION:-Fired}
NAMESPACE=${AKS_NAMESPACE:-}
DEPLOYMENT=${AKS_DEPLOYMENT:-${1:-}}

if [[ -z "$ENV_SHORT" || -z "$NAMESPACE" || -z "$DEPLOYMENT" ]]; then
  err "CLOUDO_ENVIRONMENT_SHORT, AKS_NAMESPACE and AKS_DEPLOYMENT (or \$1) are required"
  exit 1
fi

if [[ -z "${KUBECONFIG:-}" ]]; then
  err "KUBECONFIG not set: is aks_login_required enabled in the schema?"
  exit 1
fi

if [[ "$CONDITION" == "Resolved" ]]; then
  log "Alert resolved, nothing to do"
  exit 0
fi

log "Restarting $DEPLOYMENT in $NAMESPACE (exec ${CLOUDO_EXEC_ID:-local})"
kubectl rollout restart "deployment/$DEPLOYMENT" -n "$NAMESPACE"
kubectl rollout status  "deployment/$DEPLOYMENT" -n "$NAMESPACE" --timeout=5m
log "Done"
```

### Python runbook

```python
#!/usr/bin/env python3
"""
Runbook:  <domain>/<name>.py
Purpose:  <what it checks / fixes>
Trigger:  Alert | Schedule | Manual
Changes:  yes|no
Inputs:   run_args: --foo <x> [--dry-run]
Schema:   require_approval: <true|false>
"""

import argparse
import logging
import os
import sys

from azure.identity import DefaultAzureCredential
from azure.keyvault.secrets import SecretClient

logging.basicConfig(level=logging.INFO, stream=sys.stdout,
                    format="[%(levelname)s] %(asctime)s %(message)s")
log = logging.getLogger(__name__)


def parse_args(argv, environ):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--foo", required=True)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    args.env_short = environ.get("CLOUDO_ENVIRONMENT_SHORT")
    if not args.env_short:
        parser.error("CLOUDO_ENVIRONMENT_SHORT is not set")
    return args


def get_secret(credential, env_short, name):
    vault = f"https://pagopa-{env_short}-itn-cloudo-kv.vault.azure.net"
    return SecretClient(vault_url=vault, credential=credential).get_secret(name).value


def main(argv=None):
    args = parse_args(sys.argv[1:] if argv is None else argv, os.environ)
    credential = DefaultAzureCredential()
    try:
        # 1. read current state  2. decide  3. act (unless --dry-run)  4. verify
        log.info("Starting (dry_run=%s)", args.dry_run)
        raise NotImplementedError
    except Exception:
        log.exception("Runbook failed")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
```

## Registering the runbook

`runbook` paths are **relative to the runbooks folder** (e.g. `aks/aks-pod-logs.sh`). Add the
entry to each environment's file (`env/dev`, `env/uat`, `env/prod`) that should run it, and
keep ids/names consistent across environments (`pagopa-d-…` / `pagopa-u-…` / `pagopa-p-…`).

### `schemas.yaml` (alert-triggered or manual)

```yaml
- partition_key: <team or domain, e.g. infra | core | elastic>
  entity:
  - id: <alert rule name for alert-triggered runbooks, or a unique slug>
    name: <short human name>
    description: <what it does>
    runbook: <domain>/<file>
    run_args: ''               # shlex-split; never secrets
    worker: generic            # worker capability (see workers_config in 02_cloudo.tf)
    team: <infra|core|...>
    oncall: false              # true => failure opens a JSM alert (prod only)
    require_approval: false    # true for risky/mutating actions (approval TTL 120 min)
    aks_login_required: true   # only if the script uses kubectl
    group: <optional grouping>
    tags: <comma,separated>
```

### `schedules.yaml` (cron)

Cron has **6 fields, with seconds first**: `sec min hour day month weekday`.

```yaml
schedule-default:
  partition_key: Schedule
  entity:
  - name: '[team] What it does'
    cron: 0 0 8 * * *          # 08:00 every day
    runbook: <domain>/<file>
    run_args: <args>
    worker_pool: generic
    enabled: true
    oncall: false
    team: <infra|core|...>
    severity: Sev3             # optional, used for paging when oncall is true
```

## Testing

- Syntax: `bash -n <file>.sh` (and `shellcheck` if available); `python3 -m py_compile <file>.py`.
- Unit tests: `python3 -m pytest <dir>` when a `test_*.py` exists.
- Local run: `az login` first, export the env vars the worker would set
  (`CLOUDO_ENVIRONMENT=dev CLOUDO_ENVIRONMENT_SHORT=d MONITOR_CONDITION=Fired AKS_NAMESPACE=…`),
  then run it against **dev**, using `--dry-run` for mutating runbooks.
- Without real access, put stub `kubectl`/`az` scripts first on `PATH` to exercise the logic.
- End to end: paste the script into the ClouDO UI **Studio** to run it on a worker without
  merging, then trigger it from the dev UI after merge.

## Final checklist

- [ ] File in the right `runbooks/<domain>/` folder, kebab-case name, header filled in.
- [ ] `.sh`: shebang, `set -euo pipefail`, executable bit set in git.
- [ ] Self-contained: no sibling imports or local data files; only available tools/packages.
- [ ] Required inputs validated up front; environment derived from `CLOUDO_ENVIRONMENT[_SHORT]`.
- [ ] `Resolved` handled explicitly; safe to run twice; mutating actions capped, dry-run, approval.
- [ ] Exit code reflects the real outcome; logs on stdout; no secrets in logs or `run_args`.
- [ ] Secrets from Key Vault; any new role/Key Vault added in `02_cloudo.tf`.
- [ ] `schemas.yaml` / `schedules.yaml` updated for every target environment.
- [ ] Syntax-checked and run against dev (or dry-run) before asking for review.

## Existing runbooks index

| Area    | Runbooks                                                                                                                                                                                                                         |
| ------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| AKS     | `aks-deployments-rollout.sh`, `aks-restart-pods-by-label.sh`, `aks-increate-max-keda-pod-scaling.sh`, `aks-scale-node-pool.sh`, `aks-pod-logs.sh`, `aks-pod-crash-analysis.sh`, `aks-get-events.sh`, `aks-node-status-check.sh`, `aks-check-resource-usage.sh`, `aks-info.py` |
| Azure   | `app_gateway_backend_health.sh`, `application_gateway_info.sh`, `vpn_gateway_status.sh`, `storage_account_check.sh`, `checkout_cdn_switch.sh`, `acr_purge.py`, `update_named_values.py`, `export_subscription_keys.py`         |
| CDN     | `cdn_to_apim_switch.sh`, `checkout_cdn_check.py`                                                                                                                                                                                 |
| Elastic | `reroute-retry.py`, `ilm-stuck.py`, `storage-used/storage-used.py` (with tests)                                                                                                                                                  |
| NDP     | `ndp-check.py`, `ndp-switch.py`, `ndp-pagopa-activation.py`, `ndp-cache-alignment-and-freshness-check.py`, `ndp-internal-switch.sh` (+ `internal_nodo/<env>/*.json` data)                                                       |
| PgSQL   | `history-check/history-check.py` (pg_cron jobs + process log check, with tests)                                                                                                                                                  |
| Others  | `fdr/fdr_cache_apiconfig_fix.sh`, `fdr/check_archive_maintenance_processes.py`, `gpd/archivedDebtPositionsReport.py`, `finops/azure_cost_threshold.py`, `carbon/fetch_carbon_report.py`, `wisp/wisp-redirect-analysis.sh`       |
