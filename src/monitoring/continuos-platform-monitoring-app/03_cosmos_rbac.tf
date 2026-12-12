# -----------------------------------------------------------------------------
# Cosmos DB for NoSQL: ruolo data-plane per il check cosmos_nosql (common)
# Per ogni account NoSQL monitorato un ruolo custom con la sola readMetadata
# (elenco di database e container, nessun accesso ai dati), assegnato alla
# managed identity della VM Icinga (continuos-platform-monitoring-common)
# -----------------------------------------------------------------------------
data "azurerm_user_assigned_identity" "icinga" {
  name                = "${local.project}-icinga-vm-identity"
  resource_group_name = "${local.project}-icinga-rg"
}

locals {
  # chiave di local.resources_full => account NoSQL (nome e resource group)
  cosmos_nosql_accounts = {
    for k, r in local.resources_full : k => {
      id                  = r.id
      name                = r.name
      resource_group_name = split("/", r.id)[4]
    }
    if r.type == "Microsoft.DocumentDB/databaseAccounts" && r.variant == "GlobalDocumentDB"
  }
}

resource "azurerm_cosmosdb_sql_role_definition" "icinga_read_metadata" {
  for_each = local.cosmos_nosql_accounts

  name                = "icinga-read-metadata"
  resource_group_name = each.value.resource_group_name
  account_name        = each.value.name
  type                = "CustomRole"
  assignable_scopes   = [each.value.id]

  permissions {
    data_actions = ["Microsoft.DocumentDB/databaseAccounts/readMetadata"]
  }
}

resource "azurerm_cosmosdb_sql_role_assignment" "icinga_read_metadata" {
  for_each = local.cosmos_nosql_accounts

  resource_group_name = each.value.resource_group_name
  account_name        = each.value.name
  role_definition_id  = azurerm_cosmosdb_sql_role_definition.icinga_read_metadata[each.key].id
  principal_id        = data.azurerm_user_assigned_identity.icinga.principal_id
  scope               = each.value.id
}

# -----------------------------------------------------------------------------
# Cosmos DB for Table: ruolo data-plane per il check cosmos_table (common)
# Le API Table hanno un RBAC proprio (tableRoleDefinitions/tableRoleAssignments,
# i ruoli sql* non valgono), non gestito da azurerm: azapi. Ruolo custom con la
# sola readMetadata (elenco delle tabelle, nessun accesso alle entità).
# API version: serve una versione successiva alla 2024-08-15 (le precedenti
# danno "invalid or too old to be used for RBAC support"); 2026-03-15 è la GA
# più recente nello schema di azapi 2.13
# -----------------------------------------------------------------------------
locals {
  cosmos_table_rbac_api_version = "2026-03-15"

  # chiave di local.resources_full => id dell'account Table
  cosmos_table_accounts = {
    for k, r in local.resources_full : k => r.id
    if r.type == "Microsoft.DocumentDB/databaseAccounts" && r.variant == "EnableTable"
  }
}

resource "azapi_resource" "icinga_table_read_metadata_role" {
  for_each = local.cosmos_table_accounts

  type = "Microsoft.DocumentDB/databaseAccounts/tableRoleDefinitions@${local.cosmos_table_rbac_api_version}"
  # il nome deve essere un GUID: stabile per account
  name      = uuidv5("url", "${each.value}/tableRoleDefinitions/icinga-read-metadata")
  parent_id = each.value

  body = {
    properties = {
      roleName         = "icinga-read-metadata"
      type             = "CustomRole"
      assignableScopes = [each.value]
      permissions = [
        { dataActions = ["Microsoft.DocumentDB/databaseAccounts/readMetadata"] }
      ]
    }
  }
}

resource "azapi_resource" "icinga_table_read_metadata_assignment" {
  for_each = local.cosmos_table_accounts

  type      = "Microsoft.DocumentDB/databaseAccounts/tableRoleAssignments@${local.cosmos_table_rbac_api_version}"
  name      = uuidv5("url", "${each.value}/tableRoleAssignments/icinga-read-metadata/${data.azurerm_user_assigned_identity.icinga.principal_id}")
  parent_id = each.value

  body = {
    properties = {
      roleDefinitionId = azapi_resource.icinga_table_read_metadata_role[each.key].id
      scope            = each.value
      principalId      = data.azurerm_user_assigned_identity.icinga.principal_id
    }
  }
}
