output "workspace_id" {
  value = azurerm_machine_learning_workspace.main.id
}

output "workspace_name" {
  value = azurerm_machine_learning_workspace.main.name
}

output "storage_account_id" {
  value = azurerm_storage_account.ml.id
}

output "storage_account_name" {
  value = azurerm_storage_account.ml.name
}

output "compute_cluster_name" {
  value = azurerm_machine_learning_compute_cluster.main.name
}
