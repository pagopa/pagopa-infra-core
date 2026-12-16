locals {
  # ---------------------------------------------------------------------------
  # General
  # ---------------------------------------------------------------------------
  prefix         = "pagopa"
  domain         = "cpm"
  location_short = "itn"
  product        = "${local.prefix}-${var.env_short}"
  project        = "${local.product}-${var.location_short}-${local.domain}"
  location       = "italynorth"

  # owners of the Entra ID application of Icinga Web (06_sso.tf)
  application_owners = [
    "matteo.alongi@pagopa.it",
    "marco.mari@pagopa.it",
    "umberto.coppolabottazzi@pagopa.it",
    "fabio.felici@pagopa.it"
  ]

  # Icinga Web role => display names of the Entra ID groups mapped to it.
  # Only the (direct) members of these groups can log in with Entra ID (06_sso.tf)
  #   Admin:  everything
  #   Editor: Business Process view and edit, Icinga DB read-only
  #   Viewer: Business Process view, Icinga DB read-only
  icinga_roles = {
    Admin  = ["pagopa-${var.env_short}-adgroup-admin"]
    Editor = ["pagopa-${var.env_short}-adgroup-operations"]
    Viewer = []
  }

  # ---------------------------------------------------------------------------
  # Icinga VM
  # ---------------------------------------------------------------------------
  icinga_vm_size = var.env_short != "p" ? "Standard_B2s_v2" : "Standard_D2as_v5"
  # LUN of the Icinga data disk (06_disk.tf): /dev/disk/azure/scsi1/lun0 on the VM
  icinga_data_disk_lun = 0
  # mount point of the Icinga data disk, same as DATA_MOUNT in
  # resources/configure/icinga-configure.sh and icinga-data-release.sh
  icinga_data_mount = "/var/lib/icinga-data"

  vnet_tools_name = "${local.product}-${local.location_short}-spoke-tools-vnet"
  vnet_tools_rg   = "${local.product}-${local.location_short}-network-hub-spoke-rg"

  # core WEU vnet: tools CAE subnet (synthetic monitoring job)
  vnet_core_name           = "${local.product}-vnet"
  vnet_core_rg             = "${local.product}-vnet-rg"
  vpn_client_address_space = "172.16.1.0/24"

  # private DNS zone internal.<env>.platform.pagopa.it (internal.platform.pagopa.it in prod)
  internal_dns_zone_name = var.env_short != "p" ? "internal.${var.env}.platform.pagopa.it" : "internal.platform.pagopa.it"
  internal_dns_zone_rg   = "${local.product}-vnet-rg"
  icinga_dns_record_name = "icinga"
  icinga_fqdn            = "${local.icinga_dns_record_name}.${local.internal_dns_zone_name}"

  # Let's Encrypt certificate of icinga_fqdn in domain_kv (renewed by the certificates procedure)
  icinga_tls_cert_name = replace(local.icinga_fqdn, ".", "-")
  # versionless: icinga-tls-sync (icinga-configure.sh) always reads the latest version
  icinga_tls_secret_url = "${data.azurerm_key_vault.domain_kv.vault_uri}secrets/${local.icinga_tls_cert_name}"

  # scripts run on the VM and installed on it (resources/)
  icinga_resources_dir = "${path.module}/resources"
  icinga_plugins_dir   = "${local.icinga_resources_dir}/plugins"
  icinga_run_command   = "${local.icinga_resources_dir}/run-command/run-command.sh"

  # identifies the Icinga configuration run, see 05_vm.tf
  icinga_configure_hash = substr(sha256(jsonencode([
    filesha256("${local.icinga_resources_dir}/configure/icinga-configure.sh"),
    { for f in sort(fileset(local.icinga_plugins_dir, "**")) : f => filesha256("${local.icinga_plugins_dir}/${f}") },
    data.azurerm_key_vault_secret.icingadb_db_password.version,
    data.azurerm_key_vault_secret.icingaweb_db_password.version,
    data.azurerm_key_vault_secret.icingaweb_admin_password.version,
    data.azurerm_key_vault_secret.icinga_api_terraform_password.version,
    data.azurerm_key_vault_secret.icinga_api_synthetic_password.version,
    [for k, m in local.aks_icinga : m.kubeconfig_hash],
    local.icinga_role_groups,
    # Entra ID application (07_sso.tf): a new secret rewrites sso/providers.ini.
    # Its hash only, not sensitive: the hash names the run command
    module.icinga_app.azure_client_id,
    nonsensitive(sha256(module.icinga_app.azure_client_secret)),
    # a bigger data disk grows its filesystem (icinga-configure.sh)
    var.icinga_data_disk_size_gb,
  ])), 0, 8)

  # ---------------------------------------------------------------------------
  # AKS
  # ---------------------------------------------------------------------------
  # cluster monitorati da Icinga, stessa naming di aks-platform
  # (<product>-<location>-<env>-aks); kubeconfig in <prefix>/config-<nome>
  aks_clusters = {
    for i in ["itn", "weu"] : i => {
      name                = "${local.product}-${i}-${var.env}-aks"
      resource_group_name = "${local.product}-${i}-${var.env}-aks-rg"
      kube_config_path    = "${var.k8s_kube_config_path_prefix}/config-${local.product}-${i}-${var.env}-aks"
    }
  }

  # chiave di local.aks_clusters => modulo aks_icinga (04_aks_icinga.tf)
  aks_icinga = {
    itn = module.aks_icinga_itn
    weu = module.aks_icinga_weu
  }
}
