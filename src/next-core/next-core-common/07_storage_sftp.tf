resource "azurerm_resource_group" "sftp_storage_rg" {
  location = var.location_itn
  name     = "${local.project_itn}-sftp-rg"
}

# sops-encrypted secret, uploaded to the domain key vault by next-core-secrets
data "azurerm_key_vault_secret" "sftp_storage_allowed_ips" {
  name         = "sftp-storage-allowed-ips"
  key_vault_id = module.key_vault.id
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

  name = replace("${local.project_itn}-sftp-sa", "-", "")

  product_name        = "pagopa"
  env                 = var.env
  idh_resource_tier   = "sftp"
  domain              = var.domain
  location            = var.location_itn
  resource_group_name = azurerm_resource_group.sftp_storage_rg.name
  tags                = module.tag_config.tags
  network_rules       = local.sftp_storage_network_rules
}

# private endpoint for internal (vnet) access, bypassing the public endpoint and its IP firewall rules
resource "azurerm_private_endpoint" "sftp_storage_blob_private_endpoint" {
  name                = "${local.product}-sftp-blob-pe"
  location            = var.location
  resource_group_name = azurerm_resource_group.sftp_storage_rg.name
  subnet_id           = module.common_private_endpoint_snet.id

  private_dns_zone_group {
    name                 = "${local.product}-sftp-blob-private-dns-zone-group"
    private_dns_zone_ids = [data.azurerm_private_dns_zone.privatelink_blob_core_windows_net.id]
  }

  private_service_connection {
    name                           = "${local.product}-sftp-blob-private-service-connection"
    private_connection_resource_id = module.sftp_storage_account.id
    is_manual_connection           = false
    subresource_names              = ["blob"]
  }

  tags = module.tag_config.tags
}
