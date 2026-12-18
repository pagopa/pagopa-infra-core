{
  "schedule-default": {
    "partition_key": "Schedule",
    "entity": [
      {
        "name": "DEBT_POSITION_ARCHIVE_REPORT",
        "cron": "00 00 11 * * 1",
        "runbook": "gpd/archivedDebtPositionsReport.py",
        "run_args": "C081WTLJHB8",
        "worker_pool": "generic",
        "enabled": true,
        "oncall": false,
        "team": "core"
      },
      {
        "name": "FDR_ARCHIVE_MAINTENANCE_PROCESS",
        "cron": "0 0 8 * * *",
        "runbook": "fdr/check_archive_maintenance_processes.py",
        "run_args": "C084LL01EHX",
        "worker_pool": "generic",
        "enabled": true,
        "oncall": false,
        "team": "core"
      },
      {
        "name": "[finops] Cost spike 7 days ",
        "cron": "0 0 10 * * 1",
        "runbook": "finops/azure_cost_threshold.py",
        "run_args": "--days 7 -r 30 --top-types 30 --slack-team-id TQSBH3ZS4 --slack-bot-id B0C0X97T4UA --keyvault-name pagopa-p-itn-cloudo-kv --keyvault-slack-token finops-slack-token",
        "worker_pool": "generic",
        "enabled": true,
        "oncall": false,
        "team": "infra"
      },
      {
        "name": "[finops] Cost spike 30 days ",
        "cron": "0 0 09 1 * 1",
        "runbook": "finops/azure_cost_threshold.py",
        "run_args": "--days 30 -r 30 --top-types 30 --slack-team-id TQSBH3ZS4 --slack-bot-id B0C0X97T4UA --keyvault-name pagopa-p-itn-cloudo-kv --keyvault-slack-token finops-slack-token",
        "worker_pool": "generic",
        "enabled": true,
        "oncall": false,
        "team": "infra"
      },
      {
        "name": "[security] APIM subscription key rotation",
        "cron": "0 0 */12 * * 1-5",
        "runbook": "azure/export_subscription_keys.py",
        "run_args": "--rotation-since 2026-11-19 --blob-account-url https://pagopapcloudosa.blob.core.windows.net --blob-container csv-export-subscription-keys",
        "worker_pool": "generic",
        "enabled": true,
        "oncall": false,
        "team": "infra"
      },
      {
        "name": "[acr] Purge old images",
        "cron": "0 0 5 2 * *",
        "runbook": "azure/acr_purge.py",
        "run_args": "--registry pagopapcommonacr,pagopapitncoreacr,pagopapitncoreacrbck,pagopapweucoreacrbck --keep 3 --ago-days 1 --workers 5 --execute",
        "worker_pool": "generic",
        "enabled": true,
        "oncall": false,
        "team": "infra"
      },
      {
        "name": "[NDP] internal switch ore 9 1-4",
        "cron": "0 0 9 1-4 12 1-5",
        "runbook": "ndp/ndp-internal-switch.sh",
        "run_args": "input_09.json",
        "worker_pool": "generic",
        "enabled": true,
        "oncall": true,
        "team": "infra"
      },
      {
        "name": "[NDP] internal switch ore 9 9-11",
        "cron": "0 0 9 9-11 12 1-5",
        "runbook": "ndp/ndp-internal-switch.sh",
        "run_args": "input_09.json",
        "worker_pool": "generic",
        "enabled": true,
        "oncall": true,
        "team": "infra"
      },
      {
        "name": "[NDP] internal switch ore 17 1-4",
        "cron": "0 0 17 1-4 12 1-5",
        "runbook": "ndp/ndp-internal-switch.sh",
        "run_args": "input_17.json",
        "worker_pool": "generic",
        "enabled": true,
        "oncall": true,
        "team": "infra"
      },
      {
        "name": "[NDP] internal switch ore 17 9-11",
        "cron": "0 0 17 9-11 12 1-5",
        "runbook": "ndp/ndp-internal-switch.sh",
        "run_args": "input_17.json",
        "worker_pool": "generic",
        "enabled": true,
        "oncall": true,
        "team": "infra"
      },
      {
        "name": "[NDP] Update named values for Decoupler - Start day",
        "cron": "0 58 8 9-11 12 1-5",
        "runbook": "azure/update_named_values.py",
        "run_args": "-v decoupler-fiscalCodeNoticeNumber-ttl-duration=3600",
        "worker_pool": "generic",
        "enabled": true,
        "oncall": false,
        "team": "core"
      },
      {
        "name": "[NDP] Update named values for Decoupler - End day",
        "cron": "0 58 16 9-11 12 1-5",
        "runbook": "azure/update_named_values.py",
        "run_args": "-v decoupler-fiscalCodeNoticeNumber-ttl-duration=64800",
        "worker_pool": "generic",
        "enabled": true,
        "oncall": false,
        "team": "core"
      },
      {
        "name": "[NDP] Daily check of NDP cache alignment and freshness",
        "cron": "0 30 0 * * *",
        "runbook": "ndp/ndp-cache-alignment-and-freshness-check.py",
        "run_args": "--target=prod --base-url=https://api.platform.pagopa.it/technical-support/ndp/api/v1",
        "worker_pool": "generic",
        "enabled": false,
        "oncall": true,
        "team": "core",
        "severity": "Sev1"
      },
      {
        "name": "[Elastic] Daily stats collection",
        "cron": "0 30 1/8 * * *",
        "runbook": "elastic/storage-used/storage-used.py",
        "run_args": "",
        "worker_pool": "generic",
        "enabled": true,
        "oncall": false,
        "team": "infra"
      }
    ]
  }
}
