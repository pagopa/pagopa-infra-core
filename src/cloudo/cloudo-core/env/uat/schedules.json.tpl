{
  "schedule-default": {
    "partition_key": "Schedule",
    "entity": [
      {
        "name": "[finops] Cost spike 7 days ",
        "cron": "0 0 10 * * 1",
        "runbook": "finops/azure_cost_threshold.py",
        "run_args": "--days 7 -r 30 --top-types 30 --slack-team-id TQSBH3ZS4 --slack-bot-id B0C0X97T4UA --keyvault-name pagopa-u-itn-cloudo-kv --keyvault-slack-token finops-slack-token",
        "worker_pool": "generic",
        "enabled": true,
        "oncall": false,
        "team": "infra"
      },
      {
        "name": "[finops] Cost spike 30 days ",
        "cron": "0 0 09 1 * 1",
        "runbook": "finops/azure_cost_threshold.py",
        "run_args": "--days 30 -r 30 --top-types 30 --slack-team-id TQSBH3ZS4 --slack-bot-id B0C0X97T4UA --keyvault-name pagopa-u-itn-cloudo-kv --keyvault-slack-token finops-slack-token",
        "worker_pool": "generic",
        "enabled": true,
        "oncall": false,
        "team": "infra"
      },
      {
        "name": "[security] APIM subscription key rotation",
        "cron": "0 0 */12 * * 1-5",
        "runbook": "azure/export_subscription_keys.py",
        "run_args": "--rotation-since 2026-11-19 --blob-account-url https://pagopaucloudosa.blob.core.windows.net --blob-container csv-export-subscription-keys",
        "worker_pool": "generic",
        "enabled": true,
        "oncall": false,
        "team": "infra"
      },
      {
        "name": "[carbon] Monthly emissions report",
        "cron": "0 0 7 20 * *",
        "runbook": "carbon/fetch_carbon_report.py",
        "run_args": "--storage-account pagopauitncarbonfe",
        "worker_pool": "generic",
        "enabled": true,
        "oncall": false,
        "team": "infra"
      },
      {
        "name": "[acr] Purge old images",
        "cron": "0 25 11 19 * *",
        "runbook": "azure/acr_purge.py",
        "run_args": "--registry pagopaucommonacr,pagopauitncoreacr,pagopauitncoreacrbck,pagopauweucoreacrbck --keep 2 --ago-days 1 --workers 5 --execute",
        "worker_pool": "generic",
        "enabled": true,
        "oncall": false,
        "team": "infra"
      },
      {
        "name": "[NDP] Activate PagoPA NDP",
        "cron": "0 0 09 * * 1-5",
        "runbook": "ndp/ndp-pagopa-activation.py",
        "run_args": "--ndp-instance pagoPa --dry-run",
        "worker_pool": "generic",
        "enabled": false,
        "oncall": true,
        "team": "infra"
      },
      {
        "name": "[NDP] Activate NEXI NDP",
        "cron": "0 0 17 * * 1-5",
        "runbook": "ndp/ndp-pagopa-activation.py",
        "run_args": "--ndp-instance nexi --dry-run",
        "worker_pool": "generic",
        "enabled": false,
        "oncall": true,
        "team": "infra"
      },
      {
        "name": "[NDP] internal switch ore 9",
        "cron": "0 0 09 * * 1-5",
        "runbook": "ndp/ndp-internal-switch.sh",
        "run_args": "input_09.json",
        "worker_pool": "generic",
        "enabled": true,
        "oncall": true,
        "team": "infra"
      },
      {
        "name": "[NDP] internal switch ore 17",
        "cron": "0 0 17 * * 1-5",
        "runbook": "ndp/ndp-internal-switch.sh",
        "run_args": "input_17.json",
        "worker_pool": "generic",
        "enabled": true,
        "oncall": true,
        "team": "infra"
      },
      {
        "name": "[NDP] Update named values for Decoupler - Start day",
        "cron": "0 58 08 * * 1-5",
        "runbook": "azure/update_named_values.py",
        "run_args": "-v decoupler-fiscalCodeNoticeNumber-ttl-duration=3600",
        "worker_pool": "generic",
        "enabled": true,
        "oncall": false,
        "team": "core"
      },
      {
        "name": "[NDP] Update named values for Decoupler - End day",
        "cron": "0 58 16 * * 1-5",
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
        "run_args": "--target=uat --base-url=https://api.uat.platform.pagopa.it/technical-support/ndp/api/v1",
        "worker_pool": "generic",
        "enabled": false,
        "oncall": false,
        "team": "core"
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
