output "kms_key_arn" { value = aws_kms_key.this.arn }

# Read through the policy so that nothing uses a bucket before its policy is in place.
output "bucket_name" { value = aws_s3_bucket_policy.graph.bucket }
output "bucket_arn" { value = aws_s3_bucket.graph.arn }
output "access_logs_bucket_name" { value = aws_s3_bucket_policy.access_logs.bucket }

output "repository_urls" { value = { for key, repository in aws_ecr_repository.this : key => repository.repository_url } }
output "log_group_names" { value = { for key, group in aws_cloudwatch_log_group.this : key => group.name } }
output "log_group_arns" { value = { for key, group in aws_cloudwatch_log_group.this : key => group.arn } }
