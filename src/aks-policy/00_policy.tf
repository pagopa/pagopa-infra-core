locals {
  aks_policies = {
    hpa-min-replicas = {
      display_name = "AKS - HPA con minReplicas minimo"
      template     = "hpa.yaml"
      api_groups   = ["autoscaling"]
      kinds        = ["HorizontalPodAutoscaler"]
      params = {
        minReplicas = { type = "Integer", defaultValue = 2 }
      }
    }
    deployment-required-spec = {
      display_name = "AKS - Deployment con resources, probe e spread"
      template     = "deployment.yaml"
      api_groups   = ["apps"]
      kinds        = ["Deployment"]
      params = {
        requireResources         = { type = "Boolean", defaultValue = true }
        requireProbes            = { type = "Boolean", defaultValue = true }
        requireSpreadConstraints = { type = "Boolean", defaultValue = true }
      }
    }
    pdb-drainable = {
      display_name = "AKS - PDB che non blocca il drain"
      template     = "pdb.yaml"
      api_groups   = ["policy"]
      kinds        = ["PodDisruptionBudget"]
      params       = {}
    }
  }
}

resource "azurerm_policy_definition" "aks" {
  for_each = local.aks_policies

  name         = "aks-${each.key}"
  policy_type  = "Custom"
  mode         = "Microsoft.Kubernetes.Data"
  display_name = each.value.display_name
  metadata     = jsonencode({ category = "Kubernetes" })

  parameters = jsonencode(merge(
    {
      effect = {
        type          = "String"
        allowedValues = ["audit", "deny", "disabled"]
        defaultValue  = "audit"
      }
      excludedNamespaces = {
        type         = "Array"
        defaultValue = ["kube-system", "gatekeeper-system", "azure-arc"]
      }
    },
    each.value.params
  ))

  policy_rule = jsonencode({
    if = {
      field = "type"
      in    = ["Microsoft.ContainerService/managedClusters"]
    }
    then = {
      effect = "[parameters('effect')]"
      details = {
        templateInfo = {
          sourceType = "Base64Encoded"
          content    = base64encode(file("${path.module}/templates/${each.value.template}"))
        }
        apiGroups          = each.value.api_groups
        kinds              = each.value.kinds
        excludedNamespaces = "[parameters('excludedNamespaces')]"
        values = {
          for k, _ in each.value.params : k => "[parameters('${k}')]"
        }
      }
    }
  })
}