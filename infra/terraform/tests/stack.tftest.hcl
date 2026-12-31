# Runs offline against a mocked provider: terraform init -backend=false && terraform test

mock_provider "aws" {
  mock_data "aws_region" {
    defaults = { region = "us-east-1" }
  }
  mock_data "aws_iam_policy_document" {
    defaults = { json = "{\"Version\":\"2012-10-17\",\"Statement\":[]}" }
  }
  mock_data "aws_caller_identity" {
    defaults = { account_id = "123456789012" }
  }
  mock_data "aws_ssm_parameter" {
    defaults = { insecure_value = "ami-0123456789abcdef0" }
  }
  mock_resource "aws_iam_role" {
    defaults = { arn = "arn:aws:iam::123456789012:role/mock" }
  }
  mock_resource "aws_kms_key" {
    defaults = { arn = "arn:aws:kms:us-east-1:123456789012:key/mock" }
  }
  mock_resource "aws_secretsmanager_secret" {
    defaults = { arn = "arn:aws:secretsmanager:us-east-1:123456789012:secret:mock" }
  }
  mock_resource "aws_sfn_state_machine" {
    defaults = { arn = "arn:aws:states:us-east-1:123456789012:stateMachine:mock" }
  }
  mock_resource "aws_sns_topic" {
    defaults = { arn = "arn:aws:sns:us-east-1:123456789012:mock" }
  }
  mock_resource "aws_lb" {
    defaults = { arn = "arn:aws:elasticloadbalancing:us-east-1:123456789012:loadbalancer/app/mock/1" }
  }
  mock_resource "aws_lb_target_group" {
    defaults = { arn = "arn:aws:elasticloadbalancing:us-east-1:123456789012:targetgroup/mock/1" }
  }
  mock_resource "aws_cloudwatch_log_group" {
    defaults = { arn = "arn:aws:logs:us-east-1:123456789012:log-group:mock" }
  }
  mock_resource "aws_ecs_task_definition" {
    defaults = {
      arn                  = "arn:aws:ecs:us-east-1:123456789012:task-definition/mock:1"
      arn_without_revision = "arn:aws:ecs:us-east-1:123456789012:task-definition/mock"
    }
  }
  mock_resource "aws_service_discovery_private_dns_namespace" {
    defaults = { arn = "arn:aws:servicediscovery:us-east-1:123456789012:namespace/mock" }
  }
}

mock_provider "random" {}

variables {
  region            = "us-east-1"
  environment       = "test"
  image_tag         = "abc1234"
  api_allowed_cidrs = ["10.0.0.0/8"]
  certificate_arn   = "arn:aws:acm:us-east-1:123456789012:certificate/mock"
}

run "default_stack_is_private_and_redundant" {
  assert {
    condition     = module.services.internal && startswith(output.api_url, "https://")
    error_message = "The API must default to an internal load balancer with HTTPS."
  }
  assert {
    condition     = !module.neo4j[0].has_public_ip
    error_message = "Neo4j must not have a public address."
  }
  assert {
    condition     = module.network.nat_gateway_count == 2
    error_message = "Each zone needs its own NAT gateway by default."
  }
}

run "secrets_are_references_not_values" {
  assert {
    condition = alltrue([
      for secret in jsondecode(module.services.api_containers)[0].secrets : startswith(secret.valueFrom, "arn:aws:secretsmanager:")
    ])
    error_message = "Task definitions must reference Secrets Manager."
  }
  assert {
    condition = length(setintersection(
      [for item in jsondecode(module.services.api_containers)[0].environment : item.name],
      ["RCC_NEO4J_PASSWORD", "RCC_CUSTOMER_KEY", "RCC_API_KEYS", "RCC_GOOGLE_SERVICE_ACCOUNT_JSON"],
    )) == 0
    error_message = "A secret was passed as a plain environment variable."
  }
}

run "every_stage_retries_with_backoff_and_jitter" {
  assert {
    condition = alltrue([
      for stage in ["Build", "Extract", "Publish"] :
      jsondecode(module.pipeline.definition).States[stage].Retry[0].BackoffRate == 2 &&
      jsondecode(module.pipeline.definition).States[stage].Retry[0].JitterStrategy == "FULL" &&
      jsondecode(module.pipeline.definition).States[stage].Catch[0].Next == "Report failure"
    ])
    error_message = "Each stage needs exponential backoff, jitter and a failure path."
  }
}

run "read_only_containers_with_scratch_space_for_torch" {
  assert {
    condition = alltrue([
      for stage, containers in module.pipeline.stage_containers :
      one([for c in jsondecode(containers) : c.readonlyRootFilesystem if c.name == "stage"])
    ])
    error_message = "Every stage must have a read-only root filesystem."
  }
  assert {
    condition = alltrue([
      for stage in ["extract", "publish"] :
      one([for c in jsondecode(module.pipeline.stage_containers[stage]) : c.mountPoints[0].containerPath if c.name == "stage"]) == "/tmp"
    ])
    error_message = "torch fails to import without a writable /tmp."
  }
}

run "aura_replaces_the_instance" {
  variables {
    neo4j_mode     = "aura"
    neo4j_aura_uri = "neo4j+s://abcd1234.databases.neo4j.io"
  }
  assert {
    condition     = length(module.neo4j) == 0
    error_message = "Aura mode must not create an instance."
  }
}

run "plain_http_needs_an_explicit_choice" {
  command = plan
  variables {
    certificate_arn = ""
  }
  expect_failures = [terraform_data.transport_security]
}

run "the_api_cannot_be_opened_to_everyone" {
  command = plan
  variables {
    api_allowed_cidrs = ["0.0.0.0/0"]
  }
  expect_failures = [var.api_allowed_cidrs]
}

run "mutable_image_tags_are_refused" {
  command = plan
  variables {
    image_tag = "latest"
  }
  expect_failures = [var.image_tag]
}
