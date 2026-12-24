resource "azurerm_resource_group" "sftp_storage_rg" {
  location = var.location
  name     = "${local.project}-sftp-rg"

  tags = module.tag_config.tags
}

# sops-encrypted secret, uploaded to the core key vault by next-core-secrets
data "azurerm_key_vault_secret" "sftp_storage_allowed_ips" {
  name         = "sftp-storage-allowed-ips"
  key_vault_id = data.azurerm_key_vault.kv_core_itn.id
}

locals {
  sftp_storage_allowed_ips = compact(split(",", data.azurerm_key_vault_secret.sftp_storage_allowed_ips.value))

  # network_rules requires default_action = Deny and at least one rule, so fall back to null when none are configured.
  sftp_storage_network_rules = length(local.sftp_storage_allowed_ips) > 0 ? {
    default_action             = "Deny"
    bypass                     = ["AzureServices"]
    ip_rules                   = local.sftp_storage_allowed_ips
    virtual_network_subnet_ids = []
  } : null
}

module "sftp_storage_account" {
  source = "./.terraform/modules/__v4__/IDH/storage_account"

  name = replace("${local.project}-sftp-sa", "-", "")

  product_name        = "pagopa"
  env                 = var.env
  idh_resource_tier   = var.env == "dev" ? "sftp_pe" : "sftp"
  domain              = var.domain
  location            = var.location
  resource_group_name = azurerm_resource_group.sftp_storage_rg.name
  tags                = module.tag_config.tags
  network_rules       = local.sftp_storage_network_rules

  private_endpoint_subnet_id = module.common_private_endpoint_snet.id
  private_dns_zone_blob_ids  = [data.azurerm_private_dns_zone.privatelink_blob_core_windows_net.id]
}
