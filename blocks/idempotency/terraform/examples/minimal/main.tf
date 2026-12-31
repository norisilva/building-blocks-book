provider "aws" {
  region = "us-east-1"
}

module "idempotency" {
  source     = "../.."
  table_name = "idempotency-keys-minimal"
  profile    = "dev"
}

output "storage_config" {
  value = module.idempotency.block_storage_config
}
