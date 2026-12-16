# Fill in resource_group_name / storage_account_name / container_name from
# `terraform -chdir=terraform/bootstrap output backend_config_hcl` (run once).
resource_group_name  = "<rg-name>"
storage_account_name = "<storage-account-name>"
container_name        = "tfstate"
key                    = "prod.terraform.tfstate"
