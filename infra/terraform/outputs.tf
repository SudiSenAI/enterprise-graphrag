output "api_url" {
  value       = module.services.api_url
  description = "Point a DNS name that matches the certificate at this host."
}

output "bucket" {
  value       = module.storage.bucket_name
  description = "Graph revisions, run checkpoints and the inbox for snapshots and PDFs."
}

output "repositories" {
  value       = module.storage.repository_urls
  description = "Push the app and ml images here."
}

output "state_machine_arn" {
  value       = module.pipeline.state_machine_arn
  description = "Start a pipeline run with: aws stepfunctions start-execution"
}

output "secret_names" {
  value       = module.secrets.names
  description = "google-service-account and api-keys must be filled in by hand; see the README."
}
