locals {
  name = "rcc-${var.environment}"
}

data "aws_caller_identity" "current" {}

resource "terraform_data" "transport_security" {
  lifecycle {
    precondition {
      condition     = var.certificate_arn != "" || (var.allow_plain_http && var.api_internal)
      error_message = "Set certificate_arn. Plain HTTP needs allow_plain_http = true and an internal load balancer."
    }
  }
}

module "network" {
  source        = "./modules/network"
  name          = local.name
  cidr          = var.vpc_cidr
  nat_per_az    = var.nat_per_az
  zone_suffixes = var.zone_suffixes
}

module "storage" {
  source              = "./modules/storage"
  name                = local.name
  region              = var.region
  account_id          = data.aws_caller_identity.current.account_id
  log_retention_days  = var.log_retention_days
  deletion_protection = var.deletion_protection
}

module "secrets" {
  source      = "./modules/secrets"
  name        = local.name
  kms_key_arn = module.storage.kms_key_arn
}

resource "aws_service_discovery_private_dns_namespace" "internal" {
  name        = "${local.name}.internal"
  description = "Private names for Neo4j and the embedder"
  vpc         = module.network.vpc_id
}

module "neo4j" {
  source              = "./modules/neo4j"
  count               = var.neo4j_mode == "ec2" ? 1 : 0
  name                = local.name
  region              = var.region
  vpc_id              = module.network.vpc_id
  subnet_id           = module.network.private_subnet_ids[0]
  client_sg_ids       = { api = module.services.api_sg_id, pipeline = module.pipeline.task_sg_id }
  instance_type       = var.neo4j_instance_type
  volume_gb           = var.neo4j_volume_gb
  kms_key_arn         = module.storage.kms_key_arn
  password_secret_arn = module.secrets.arns["neo4j-password"]
  log_group_name      = module.storage.log_group_names["neo4j"]
  log_group_arn       = module.storage.log_group_arns["neo4j"]
  namespace_id        = aws_service_discovery_private_dns_namespace.internal.id
  namespace_name      = aws_service_discovery_private_dns_namespace.internal.name
  deletion_protection = var.deletion_protection
  alarm_topic_arn     = module.monitoring.topic_arn
}

locals {
  # bolt+ssc encrypts and accepts the instance's self-signed certificate; security groups decide who connects.
  neo4j_uri = var.neo4j_mode == "ec2" ? "bolt+ssc://neo4j.${local.name}.internal:7687" : var.neo4j_aura_uri

  common_environment = {
    RCC_LOG_LEVEL         = "INFO"
    RCC_BUSINESS_TIMEZONE = "America/New_York"
    RCC_OBJECT_STORE      = "s3://${module.storage.bucket_name}"
    RCC_NEO4J_URI         = local.neo4j_uri
    RCC_NEO4J_USER        = var.neo4j_user
    RCC_EMBED_SCOPE       = var.embed_scope
    AWS_REGION            = var.region
  }
}

module "services" {
  source                     = "./modules/services"
  name                       = local.name
  region                     = var.region
  vpc_id                     = module.network.vpc_id
  private_subnet_ids         = module.network.private_subnet_ids
  lb_subnet_ids              = var.api_internal ? module.network.private_subnet_ids : module.network.public_subnet_ids
  internal                   = var.api_internal
  allowed_cidrs              = var.api_allowed_cidrs
  certificate_arn            = var.certificate_arn
  deletion_protection        = var.deletion_protection
  access_logs_bucket         = module.storage.access_logs_bucket_name
  namespace_arn              = aws_service_discovery_private_dns_namespace.internal.arn
  app_image                  = "${module.storage.repository_urls["app"]}:${var.image_tag}"
  ml_image                   = "${module.storage.repository_urls["ml"]}:${var.image_tag}"
  environment                = local.common_environment
  bucket_arn                 = module.storage.bucket_arn
  kms_key_arn                = module.storage.kms_key_arn
  secret_arns                = module.secrets.arns
  log_group_names            = module.storage.log_group_names
  api_min_tasks              = var.api_min_tasks
  api_max_tasks              = var.api_max_tasks
  embedder_min_tasks         = var.embedder_min_tasks
  embedder_max_tasks         = var.embedder_max_tasks
  pipeline_state_machine_arn = module.pipeline.state_machine_arn
}

module "pipeline" {
  source             = "./modules/pipeline"
  name               = local.name
  region             = var.region
  vpc_id             = module.network.vpc_id
  private_subnet_ids = module.network.private_subnet_ids
  app_image          = "${module.storage.repository_urls["app"]}:${var.image_tag}"
  ml_image           = "${module.storage.repository_urls["ml"]}:${var.image_tag}"
  environment        = merge(local.common_environment, { RCC_EXTRACT_TEXT = tostring(var.extract_text) })
  bucket_name        = module.storage.bucket_name
  bucket_arn         = module.storage.bucket_arn
  kms_key_arn        = module.storage.kms_key_arn
  secret_arns        = module.secrets.arns
  log_group_names    = module.storage.log_group_names
  log_group_arns     = module.storage.log_group_arns
  schedule           = var.pipeline_schedule
  schedule_timezone  = var.schedule_timezone
  schedule_enabled   = var.pipeline_enabled
  alarm_topic_arn    = module.monitoring.topic_arn
}

module "monitoring" {
  source              = "./modules/monitoring"
  name                = local.name
  region              = var.region
  kms_key_arn         = module.storage.kms_key_arn
  api_min_tasks       = var.api_min_tasks
  alarm_emails        = var.alarm_emails
  alb_arn_suffix      = module.services.alb_arn_suffix
  target_group_suffix = module.services.target_group_suffix
  cluster_name        = module.services.cluster_name
  service_names       = module.services.service_names
  state_machine_arn   = module.pipeline.state_machine_arn
  pipeline_enabled    = var.pipeline_enabled
  log_group_names     = module.storage.log_group_names
}
