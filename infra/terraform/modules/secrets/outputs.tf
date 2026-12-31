output "arns" { value = { for key, secret in aws_secretsmanager_secret.this : key => secret.arn } }
output "names" { value = { for key, secret in aws_secretsmanager_secret.this : key => secret.name } }
