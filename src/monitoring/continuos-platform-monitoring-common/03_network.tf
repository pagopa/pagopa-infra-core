module "vm_icinga_subnet" {
  source = "./.terraform/modules/__v4__/IDH/subnet"

  env               = var.env
  idh_resource_tier = "slash28_privatelink_true"
  name              = "${local.project}-spoke-tools-vm-icinga-snet"
  product_name      = local.prefix

  resource_group_name  = local.vnet_tools_rg
  virtual_network_name = local.vnet_tools_name

  # inbound: only 443 (reverse proxy for Icinga Web, API and BP API) from the
  # synthetic CAE and the VPN, plus 22 in dev only; everything else is denied.
  # Outbound unrestricted
  custom_nsg_configuration = {
    source_address_prefixes = concat(
      data.azurerm_subnet.tools_cae.address_prefixes,
      [local.vpn_client_address_space],
    )
    source_address_prefixes_name = "SyntheticAndVpn"
    target_ports                 = var.env_short == "d" ? ["443", "22"] : ["443"]
    protocol                     = "Tcp"
  }

  tags = module.tag_config.tags
}

# -----------------------------------------------------------------------------
# Private DNS
# -----------------------------------------------------------------------------
resource "azurerm_private_dns_a_record" "icinga" {
  name                = local.icinga_dns_record_name
  zone_name           = data.azurerm_private_dns_zone.internal_platform.name
  resource_group_name = data.azurerm_private_dns_zone.internal_platform.resource_group_name
  ttl                 = 3600
  records = [
    azurerm_network_interface.icinga.private_ip_address
  ]

  tags = module.tag_config.tags
}

resource "azurerm_key_vault_secret" "icinga_api_url" {
  key_vault_id = data.azurerm_key_vault.domain_kv.id
  name         = "icinga-api-url"
  value        = local.icinga_fqdn

  tags = module.tag_config.tags
}