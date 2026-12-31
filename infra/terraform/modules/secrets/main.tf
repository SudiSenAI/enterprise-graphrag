# Names match the variables in .env.example. Values never appear in Terraform state:
# two are generated here as ephemeral values, two are entered by hand after the first apply.

locals {
  secrets = {
    neo4j-password         = "Neo4j password (RCC_NEO4J_PASSWORD)"
    customer-key           = "Customer pseudonym key (RCC_CUSTOMER_KEY). Changing it changes every Customer and Sale ID."
    google-service-account = "Read-only Google service account JSON (RCC_GOOGLE_SERVICE_ACCOUNT_JSON). Enter by hand."
    api-keys               = "API key digests (RCC_API_KEYS). Enter by hand."
  }
}

resource "aws_secretsmanager_secret" "this" {
  for_each                = local.secrets
  name                    = "${var.name}/${each.key}"
  description             = each.value
  kms_key_id              = var.kms_key_arn
  recovery_window_in_days = 30
}

ephemeral "random_password" "neo4j" {
  length  = 40
  special = false
}

ephemeral "random_password" "customer_key" {
  length  = 64
  special = false
}

# secret_string_wo is sent once per version number and never read back, so a value that an
# operator enters later (an Aura password, or the RCC_CUSTOMER_KEY already used in Colab) stays.
resource "aws_secretsmanager_secret_version" "neo4j_password" {
  secret_id                = aws_secretsmanager_secret.this["neo4j-password"].id
  secret_string_wo         = ephemeral.random_password.neo4j.result
  secret_string_wo_version = 1
}

resource "aws_secretsmanager_secret_version" "customer_key" {
  secret_id                = aws_secretsmanager_secret.this["customer-key"].id
  secret_string_wo         = ephemeral.random_password.customer_key.result
  secret_string_wo_version = 1
}
