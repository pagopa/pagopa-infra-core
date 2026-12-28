import os
import re
import subprocess
import sys
import requests

class bcolors:
  SECTION = '\033[0;30;47m'
  INFO = '\033[96m'
  WARN = '\033[0;30;43m'
  ERROR = '\033[0;37;41m'
  OK = '\033[0;30;42m'
  ENDC = '\033[0m'
  RED = '\033[91m'
  BLU = '\033[94m'

ordered_folders = {
  # "core": { "prefix": ""}, skipped, it contains only payment manager that is "in wait"
  "next-core/next-core-secrets": {"prefix": ""},
  "next-core/next-core-common": { "prefix": ""},
  "core-itn/core-itn-secrets": {"prefix": ""},
  "core-itn/core-itn-common": {"prefix": ""},
  "network/network-secrets": { "prefix": ""},
  "network/network-common": { "prefix": ""},
  "aks-platform": { "prefix": "weu", "k8s": True, "k8s_context": "weu", "cluster_name_template": "pagopa-{env_short}-weu-{env}-aks" },
  "next-aks": { "prefix": "", "k8s": True, "k8s_context": "weu", "cluster_name_template": "pagopa-{env_short}-weu-{env}-aks"},
  "aks-leonardo": { "prefix": "itn", "k8s": True, "k8s_context": "itn", "cluster_name_template": "pagopa-{env_short}-itn-{env}-aks"},
  "packer": { "prefix": ""},
  "synthetic-monitoring": { "prefix": "weu"},
  "db-security/db-security-common": { "prefix": "", "limit_env": ["dev", "prod"]},
  "db-security/db-security-configuration": { "prefix": "", "limit_env": ["dev", "prod"]},
  "audit-logs": { "prefix": "" },
  "client-certs": { "prefix": "" },
  "continuos-platform-alerting": { "prefix": "" },
  "grafana-monitoring": { "prefix": "weu" },
  "release-notes-agent/rn-agent-secrets": { "prefix": "", "limit_env": ["dev"]},
  "release-notes-agent/rn-agent-common": { "prefix": "", "limit_env": ["dev"] },
  "cloudo/cloudo-secrets": { "prefix": ""},
  "cloudo/cloudo-core": { "prefix": ""},
  "tf-audit": { "prefix": "weu", "limit_env": ["prod"]}
}


def azure_login():
  # In Azure DevOps AzureCLI@2 the session is already authenticated (usually via service connection).
  # Reuse that session and only fallback to Managed Identity when explicitly requested.
  try:
    run_command(['az', 'account', 'show'])
    print("Azure CLI session already authenticated.")
    return
  except subprocess.CalledProcessError:
    pass

  if os.environ.get('FORCE_AZ_LOGIN_IDENTITY', '').lower() != 'true':
    raise RuntimeError(
      "Azure CLI is not authenticated. Run this script inside an AzureCLI@2 task or set "
      "FORCE_AZ_LOGIN_IDENTITY=true to use managed identity login."
    )

  print("Logging into Azure with Managed Identity...")
  client_id = os.environ.get('AZURE_CLIENT_ID')
  cmd = ['az', 'login', '--identity']
  if client_id:
    cmd += ['--client-id', client_id]
  run_command(cmd)


def refresh_oidc_token():
  """Request a fresh Azure DevOps OIDC token and propagate it to terraform (ARM_OIDC_TOKEN) and az CLI.

  The idToken exposed by AzureCLI@2 is fetched once at task start and expires after a short time,
  causing AADSTS700024 on the folders applied last. Older azurerm/azuread providers and the
  terraform <1.10 azurerm backend cannot refresh it on their own, so we do it before each folder.
  """
  if os.environ.get('ARM_USE_OIDC', '').lower() != 'true':
    return

  request_uri = os.environ.get('SYSTEM_OIDCREQUESTURI')
  access_token = os.environ.get('SYSTEM_ACCESSTOKEN')
  service_connection_id = os.environ.get('AZURESUBSCRIPTION_SERVICE_CONNECTION_ID')
  if not (request_uri and access_token and service_connection_id):
    print(f"{bcolors.WARN}Warning: cannot refresh OIDC token (missing SYSTEM_OIDCREQUESTURI, SYSTEM_ACCESSTOKEN "
          f"or AZURESUBSCRIPTION_SERVICE_CONNECTION_ID); using the existing one.{bcolors.ENDC}")
    return

  try:
    response = requests.post(
      f"{request_uri}?api-version=7.1&serviceConnectionId={service_connection_id}",
      headers={'Authorization': f'Bearer {access_token}', 'Content-Type': 'application/json'},
      timeout=30
    )
    response.raise_for_status()
    token = response.json()['oidcToken']

    os.environ['ARM_OIDC_TOKEN'] = token
    run_command(['az', 'login', '--service-principal',
                 '--username', os.environ['ARM_CLIENT_ID'],
                 '--tenant', os.environ['ARM_TENANT_ID'],
                 '--federated-token', token,
                 '--allow-no-subscriptions', '--output', 'none'])
    if os.environ.get('ARM_SUBSCRIPTION_ID'):
      run_command(['az', 'account', 'set', '--subscription', os.environ['ARM_SUBSCRIPTION_ID']])
    print("Azure OIDC token refreshed.")
  except Exception as e:
    print(f"{bcolors.WARN}Warning: OIDC token refresh failed, using the existing one: {e}{bcolors.ENDC}")


def run_command(cmd, cwd=None, env=None):
  result = subprocess.run(
    cmd,
    stdout=subprocess.PIPE,
    stderr=subprocess.PIPE,
    universal_newlines=True,
    cwd=cwd,
    env=env
  )
  if result.returncode != 0:
    raise subprocess.CalledProcessError(result.returncode, cmd,
                                        output=result.stdout,
                                        stderr=result.stderr)
  return result.stdout


def run_command_streaming(cmd, cwd=None, env=None):
  """Run a command printing its output in real time (stderr merged into stdout)
  and return the captured output."""
  process = subprocess.Popen(
    cmd,
    stdout=subprocess.PIPE,
    stderr=subprocess.STDOUT,
    universal_newlines=True,
    cwd=cwd,
    env=env
  )
  lines = []
  for line in process.stdout:
    print(line, end='', flush=True)
    lines.append(line)
  process.wait()
  output = ''.join(lines)
  if process.returncode != 0:
    raise subprocess.CalledProcessError(process.returncode, cmd, output=output)
  return output


ANSI_RE = re.compile(r'\x1b\[[0-9;]*[A-Za-z]')
PLAN_RE = re.compile(r'Plan: \d+ to add, \d+ to change, \d+ to destroy\.')
NO_CHANGES_RE = re.compile(r'No changes\. Your infrastructure matches the configuration\.')


def extract_tf_summary(output):
  """Return the terraform plan result line(s), e.g. 'Plan: 0 to add, 90 to change, 0 to destroy.'"""
  clean = ANSI_RE.sub('', output or '')
  matches = PLAN_RE.findall(clean) + NO_CHANGES_RE.findall(clean)
  return ' | '.join(matches) if matches else 'Plan summary not found'


def disable_opa_policy(repo_path):
  """Remove .terraform-opa from the repo root to disable the OPA policy check."""
  opa_marker = os.path.join(repo_path, '.terraform-opa')
  if os.path.isfile(opa_marker):
    print(f"Removing {opa_marker} to disable OPA policy check...")
    os.remove(opa_marker)


def patch_terraform_script(repo_path):
  """Patch scripts/terraform.sh for non-interactive pipeline runs (no prompts, service principal user lookup)."""
  script_path = os.path.join(repo_path, 'scripts', 'terraform.sh')
  if not os.path.isfile(script_path):
    return

  with open(script_path, 'r') as f:
    content = f.read()

  match = re.search(r'function other_actions\(\)\s*\{.*?\n\}\n', content, re.DOTALL)
  if not match:
    raise RuntimeError("Could not locate other_actions() function in terraform.sh")

  original_block = match.group(0)
  patched_block = original_block
  patches = [
    # remove the check_arguments call
    (r'^[ \t]*check_arguments[ \t]*\n', ''),
    # remove the interactive apply confirmation prompt
    (r'^[ \t]*read[ \t]+-p[ \t]+"[^\n]*apply_confirmation[ \t]*\n', ''),
    # always proceed with the apply, regardless of user response
    (r'if \[ "\$apply_confirmation" == "yes" \]; then', 'if true; then'),
  ]
  for pattern, replacement in patches:
    patched_block, count = re.subn(pattern, replacement, patched_block, count=1, flags=re.MULTILINE)
    if count == 0:
      print(f"{bcolors.WARN}Warning: pattern {pattern!r} not found in other_actions(); skipped.{bcolors.ENDC}")

  content = content.replace(original_block, patched_block, 1)

  # 'az ad signed-in-user' only works with delegated auth: resolve the service principal display name,
  # falling back to the az account name (app id or UPN) if the lookup fails
  content, count = re.subn(
    r'current_user=\$\(az ad signed-in-user show --query userPrincipalName -o tsv\)',
    lambda _: (
      'current_account=$(az account show --query user.name -o tsv)\n'
      '  current_user=$(az ad sp show --id "$current_account" --query displayName -o tsv 2>/dev/null)\n'
      '  current_user=${current_user:-$current_account}'
    ),
    content)
  if count == 0:
    print(f"{bcolors.WARN}Warning: 'az ad signed-in-user' call not found in terraform.sh; skipped.{bcolors.ENDC}")

  print(f"Patching {script_path}: removing check_arguments/apply confirmation and fixing current user lookup...")
  with open(script_path, 'w') as f:
    f.write(content)


def send_slack_report(total_folders, apply_summaries, skipped_folders, failed_folders, webhook_url, build_url, dry_run, env):
  applied_folders = len(apply_summaries)
  apply_summary_message = []
  for folder, summary in apply_summaries.items():
    print(f"{bcolors.BLU}- {folder}: {summary}{bcolors.ENDC}")
    apply_summary_message.append({
    "type": "text",
    "text": f"{folder}: {summary}\n"
  })

  message = {
    "blocks": [
      {
        "type": "header",
        "text": {
          "type": "plain_text",
          "text": "CI/CD pagopa-infra-core",
          "emoji": True
        },
        "level": 1
      },
      {
        "type": "markdown",
        "text": f"**{env}** Esecuzione **{'plan' if dry_run else 'apply'}** completata",
      },
      {
        "type": "header",
        "text": {
          "type": "plain_text",
          "text": f"Applied: {applied_folders}/{total_folders}",
          "emoji": True
        },
        "level": 4
      },
      {
        "type": "header",
        "text": {
          "type": "plain_text",
          "text": f"Skipped: {len(skipped_folders)}/{total_folders}",
          "emoji": True
        },
        "level": 4
      },
      {
        "type": "header",
        "text": {
          "type": "plain_text",
          "text": f"Failed: {len(failed_folders)}/{total_folders}",
          "emoji": True
        },
        "level": 4
      },
      {
        "type": "divider"
      },
      {
        "type": "container",
        "block_id": "bkb_container_collapsible",
        "title": {
          "type": "plain_text",
          "text": "Apply summary"
        },
        "is_collapsible": True,
        "default_collapsed": True,
        "child_blocks": [
          {
            "type": "rich_text",
            "block_id": "rt-simple",
            "elements": [
              {
                "type": "rich_text_section",
                "elements": apply_summary_message
              }
            ]
          }
        ]
      },
      {
        "type": "divider"
      },
      {
        "type": "section",
        "text": {
          "type": "mrkdwn",
          "text": "Pipeline logs: "
        },
        "accessory": {
          "type": "button",
          "text": {
            "type": "plain_text",
            "text": "Here",
            "emoji": True
          },
          "value": "click_me_123",
          "url": f"{build_url}",
          "action_id": "button-action"
        }
      }
    ]
  }

  try:
    requests.post(webhook_url, json=message)
  except Exception as e:
    print(f"{bcolors.ERROR}Error sending Slack report: {e}{bcolors.ENDC}")



def apply_folder(repo_path, folder, config, env, k8s_config_folder, dry_run):
  folder_path = os.path.join(repo_path, 'src', folder)
  if not os.path.isdir(folder_path):
    raise FileNotFoundError(f"{bcolors.WARN}Folder not found: {folder_path}{bcolors.ENDC}")



  env_name = f"{config['prefix']}-{env}" if config['prefix'] else env
  k8s_arguments = ['-var', f'k8s_kube_config_path_prefix={k8s_config_folder}']
  arguments = ['./terraform.sh', 'plan' if dry_run else 'apply', env_name, '--auto-approve' if not dry_run else '']

  if config.get('k8s', False):
    cluster_name = config.get('cluster_name_template', '').format(
      env_short=env[:1], env=env)
    run_command_streaming(
      ['kubectl', 'config', 'use-context', f"{config['k8s_context']}",
       '--kubeconfig', f"{k8s_config_folder}/config-{cluster_name}"])
    arguments.extend(k8s_arguments)
  print(
    f"{bcolors.INFO}Apply command in folder {folder_path}: {arguments}{bcolors.ENDC}")

  output = run_command_streaming(arguments, cwd=folder_path)
  return extract_tf_summary(output)


def main():
  env = sys.argv[1]
  k8s_config_folder = sys.argv[2]
  slack_webhook_url = sys.argv[3]
  build_url = sys.argv[4]
  dry_run = sys.argv[5].lower() == 'true'

  repo_path = "."
  azure_login()
  failed_folders = []
  apply_summaries = {}
  skipped_folders = []
  total_folders = len(ordered_folders)

  print(f"{bcolors.INFO}Executing terraform with dry_run={dry_run}{bcolors.ENDC}")

  disable_opa_policy(repo_path)
  patch_terraform_script(repo_path)
  # run command on each folder in order
  for folder_index, (folder, config) in enumerate(ordered_folders.items(), start=1):
    if env in config.get('limit_env', ["dev", "uat", "prod"]):
      try:
        print(f"##[group]{bcolors.SECTION}=== Applying [{folder_index}/{total_folders}] '{folder}' (env: {env}) ==={bcolors.ENDC}")
        refresh_oidc_token()
        apply_summaries[folder] = apply_folder(repo_path, folder, config, env, k8s_config_folder, dry_run)
        print(f"{bcolors.OK}Successfully applied folder {folder_index}/{total_folders} '{folder}': {apply_summaries[folder]}{bcolors.ENDC}")
      except Exception as e:
        failed_folders.append(folder)
        print(f"{bcolors.ERROR}Error applying folder '{folder}': {e}{bcolors.ENDC}")
      finally:
        print(f"##[endgroup]")
    else:
      skipped_folders.append(folder)
      print(f"{bcolors.INFO}Skipping '{folder}' for env: '{env}'. Exclusion configured{bcolors.ENDC}")

  send_slack_report(total_folders, apply_summaries, skipped_folders, failed_folders,
                    slack_webhook_url, f"{build_url}&view=logs", dry_run, env)

  # report apply summary per folder
  if apply_summaries:
    print(f"\n{bcolors.INFO}=== Apply summary (env: {env}) ==={bcolors.ENDC}")
    for folder, summary in apply_summaries.items():
      print(f"{bcolors.BLU}- {folder}: {summary}{bcolors.ENDC}")

  # report skipped and failed folders
  if skipped_folders:
    print(f"\n{bcolors.INFO}=== Skipped folders ({len(skipped_folders)}) ==={bcolors.ENDC}")
    for folder in skipped_folders:
      print(f"{bcolors.BLU}- {folder}{bcolors.ENDC}")

  if failed_folders:
    print(
      f"\n{bcolors.ERROR}=== Failed folders ({len(failed_folders)}) ==={bcolors.ENDC}")
    for folder in failed_folders:
      print(f"{bcolors.RED}- {folder}{bcolors.ENDC}")
    exit(1)

if __name__ == '__main__':
  main()
