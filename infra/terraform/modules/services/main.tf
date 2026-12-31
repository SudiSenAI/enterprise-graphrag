# Long-running services: the query API behind a load balancer, and the embedder it calls.

resource "aws_ecs_cluster" "this" {
  name = var.name
  setting {
    name  = "containerInsights"
    value = "enabled"
  }
}

locals {
  # RCC variable name -> Secrets Manager entry, per service. Each task sees only what it needs.
  service_secrets = {
    api      = { RCC_NEO4J_PASSWORD = "neo4j-password", RCC_API_KEYS = "api-keys" }
    embedder = {}
  }
}

data "aws_iam_policy_document" "assume_ecs" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ecs-tasks.amazonaws.com"]
    }
  }
}

# --- Execution role: pull images, write logs, inject secrets at start ---------------------------------

resource "aws_iam_role" "execution" {
  for_each           = local.service_secrets
  name               = "${var.name}-${each.key}-execution"
  assume_role_policy = data.aws_iam_policy_document.assume_ecs.json
}

resource "aws_iam_role_policy_attachment" "execution" {
  for_each   = aws_iam_role.execution
  role       = each.value.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
}

data "aws_iam_policy_document" "api_execution" {
  statement {
    actions   = ["secretsmanager:GetSecretValue"]
    resources = [for entry in values(local.service_secrets.api) : var.secret_arns[entry]]
  }
  statement {
    actions   = ["kms:Decrypt"]
    resources = [var.kms_key_arn]
  }
}

resource "aws_iam_role_policy" "api_execution" {
  role   = aws_iam_role.execution["api"].id
  policy = data.aws_iam_policy_document.api_execution.json
}

# --- Task role: what the API itself may do. The embedder needs no AWS access. --------------------------

data "aws_iam_policy_document" "api_task" {
  statement {
    sid       = "ReadPublishedRevisions"
    actions   = ["s3:GetObject"]
    resources = ["${var.bucket_arn}/active.json", "${var.bucket_arn}/revisions/*"]
  }
  statement {
    sid       = "MissingKeysReturn404"
    actions   = ["s3:ListBucket"]
    resources = [var.bucket_arn]
  }
  statement {
    actions   = ["kms:Decrypt"]
    resources = [var.kms_key_arn]
  }
  statement {
    sid       = "ManualRefresh"
    actions   = ["states:StartExecution"]
    resources = [var.pipeline_state_machine_arn]
  }
}

resource "aws_iam_role" "api_task" {
  name               = "${var.name}-api-task"
  assume_role_policy = data.aws_iam_policy_document.assume_ecs.json
}

resource "aws_iam_role_policy" "api_task" {
  role   = aws_iam_role.api_task.id
  policy = data.aws_iam_policy_document.api_task.json
}

# --- Security groups ------------------------------------------------------------------------------------

resource "aws_security_group" "lb" {
  name        = "${var.name}-lb"
  description = "Callers of the API"
  vpc_id      = var.vpc_id
  tags        = { Name = "${var.name}-lb" }
}

resource "aws_vpc_security_group_ingress_rule" "lb" {
  for_each          = toset(var.allowed_cidrs)
  security_group_id = aws_security_group.lb.id
  description       = "API from ${each.key}"
  cidr_ipv4         = each.key
  ip_protocol       = "tcp"
  from_port         = local.listener_port
  to_port           = local.listener_port
}

resource "aws_vpc_security_group_egress_rule" "lb_to_api" {
  security_group_id            = aws_security_group.lb.id
  description                  = "To API tasks"
  referenced_security_group_id = aws_security_group.api.id
  ip_protocol                  = "tcp"
  from_port                    = 8000
  to_port                      = 8000
}

resource "aws_security_group" "api" {
  name        = "${var.name}-api"
  description = "API tasks"
  vpc_id      = var.vpc_id
  tags        = { Name = "${var.name}-api" }
}

resource "aws_vpc_security_group_ingress_rule" "api" {
  security_group_id            = aws_security_group.api.id
  description                  = "From the load balancer"
  referenced_security_group_id = aws_security_group.lb.id
  ip_protocol                  = "tcp"
  from_port                    = 8000
  to_port                      = 8000
}

resource "aws_vpc_security_group_egress_rule" "api" {
  for_each          = { https = 443, bolt = 7687 }
  security_group_id = aws_security_group.api.id
  description       = each.key == "https" ? "AWS APIs" : "Neo4j in the VPC, or Aura"
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "tcp"
  from_port         = each.value
  to_port           = each.value
}

resource "aws_vpc_security_group_egress_rule" "api_to_embedder" {
  security_group_id            = aws_security_group.api.id
  description                  = "Embedder"
  referenced_security_group_id = aws_security_group.embedder.id
  ip_protocol                  = "tcp"
  from_port                    = 8001
  to_port                      = 8001
}

resource "aws_security_group" "embedder" {
  name        = "${var.name}-embedder"
  description = "Embedder tasks"
  vpc_id      = var.vpc_id
  tags        = { Name = "${var.name}-embedder" }
}

resource "aws_vpc_security_group_ingress_rule" "embedder" {
  security_group_id            = aws_security_group.embedder.id
  description                  = "From API tasks"
  referenced_security_group_id = aws_security_group.api.id
  ip_protocol                  = "tcp"
  from_port                    = 8001
  to_port                      = 8001
}

resource "aws_vpc_security_group_egress_rule" "embedder" {
  security_group_id = aws_security_group.embedder.id
  description       = "Image registry and logs"
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}

# --- Load balancer ----------------------------------------------------------------------------------------

locals {
  https         = var.certificate_arn != ""
  listener_port = local.https ? 443 : 80
}

resource "aws_lb" "this" {
  name                       = var.name
  internal                   = var.internal
  load_balancer_type         = "application"
  subnets                    = var.lb_subnet_ids
  security_groups            = [aws_security_group.lb.id]
  enable_deletion_protection = var.deletion_protection
  drop_invalid_header_fields = true
  idle_timeout               = 60
  access_logs {
    bucket  = var.access_logs_bucket
    prefix  = "alb"
    enabled = true
  }
}

resource "aws_lb_target_group" "api" {
  name                 = "${var.name}-api"
  vpc_id               = var.vpc_id
  port                 = 8000
  protocol             = "HTTP"
  target_type          = "ip"
  deregistration_delay = 30
  health_check {
    path                = "/readyz" # stays healthy during a Neo4j outage, so calculations keep working
    matcher             = "200"
    interval            = 15
    timeout             = 5
    healthy_threshold   = 2
    unhealthy_threshold = 3
  }
}

resource "aws_lb_listener" "api" {
  load_balancer_arn = aws_lb.this.arn
  port              = local.listener_port
  protocol          = local.https ? "HTTPS" : "HTTP"
  certificate_arn   = local.https ? var.certificate_arn : null
  ssl_policy        = local.https ? "ELBSecurityPolicy-TLS13-1-2-2021-06" : null
  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.api.arn
  }
}

# --- Tasks --------------------------------------------------------------------------------------------------

locals {
  container_defaults = {
    essential              = true
    readonlyRootFilesystem = true
    linuxParameters        = { initProcessEnabled = true, capabilities = { drop = ["ALL"] } }
  }
}

resource "aws_ecs_task_definition" "api" {
  family                   = "${var.name}-api"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = 1024
  memory                   = 4096 # two revisions are in memory during a swap
  execution_role_arn       = aws_iam_role.execution["api"].arn
  task_role_arn            = aws_iam_role.api_task.arn

  container_definitions = jsonencode([merge(local.container_defaults, {
    name         = "api"
    image        = var.app_image
    portMappings = [{ name = "http", containerPort = 8000, protocol = "tcp", appProtocol = "http" }]
    stopTimeout  = 30
    environment = [for key, value in merge(var.environment, {
      RCC_EMBEDDER_URL               = "http://embedder:8001"
      RCC_PIPELINE_STATE_MACHINE_ARN = var.pipeline_state_machine_arn
    }) : { name = key, value = value }]
    secrets = [for key, entry in local.service_secrets.api : { name = key, valueFrom = var.secret_arns[entry] }]
    logConfiguration = {
      logDriver = "awslogs"
      options = {
        awslogs-group         = var.log_group_names["api"]
        awslogs-region        = var.region
        awslogs-stream-prefix = "api"
      }
    }
  })])
}

resource "aws_ecs_task_definition" "embedder" {
  family                   = "${var.name}-embedder"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = 1024
  memory                   = 3072
  execution_role_arn       = aws_iam_role.execution["embedder"].arn
  volume { name = "tmp" }
  ephemeral_storage { size_in_gib = 40 } # holds the image both compressed and unpacked

  container_definitions = jsonencode([
    {
      # torch needs a writable /tmp. Fargate mounts volumes as root, so this opens the volume to uid 10001 and exits.
      name        = "tmp-permissions"
      image       = var.ml_image
      user        = "0"
      essential   = false
      command     = ["chmod", "1777", "/tmp"]
      mountPoints = [{ sourceVolume = "tmp", containerPath = "/tmp" }]
    },
    merge(local.container_defaults, {
      name         = "embedder"
      image        = var.ml_image
      dependsOn    = [{ containerName = "tmp-permissions", condition = "SUCCESS" }]
      mountPoints  = [{ sourceVolume = "tmp", containerPath = "/tmp" }]
      portMappings = [{ name = "http", containerPort = 8001, protocol = "tcp", appProtocol = "http" }]
      environment  = [{ name = "RCC_LOG_LEVEL", value = "INFO" }]
      healthCheck = {
        command     = ["CMD", "python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8001/healthz', timeout=3)"]
        interval    = 15
        timeout     = 5
        retries     = 3
        startPeriod = 90
      }
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          awslogs-group         = var.log_group_names["embedder"]
          awslogs-region        = var.region
          awslogs-stream-prefix = "embedder"
        }
      }
  })])
}

# --- Services ------------------------------------------------------------------------------------------------

resource "aws_ecs_service" "embedder" {
  name                               = "embedder"
  cluster                            = aws_ecs_cluster.this.id
  task_definition                    = aws_ecs_task_definition.embedder.arn
  desired_count                      = var.embedder_min_tasks
  launch_type                        = "FARGATE"
  deployment_minimum_healthy_percent = 100
  deployment_maximum_percent         = 200
  propagate_tags                     = "SERVICE"
  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }
  network_configuration {
    subnets         = var.private_subnet_ids
    security_groups = [aws_security_group.embedder.id]
  }
  # Service Connect resolves http://embedder:8001 and steers calls away from failing tasks.
  service_connect_configuration {
    enabled   = true
    namespace = var.namespace_arn
    service {
      port_name      = "http"
      discovery_name = "embedder"
      client_alias {
        port     = 8001
        dns_name = "embedder"
      }
    }
  }
  lifecycle { ignore_changes = [desired_count] }
}

resource "aws_ecs_service" "api" {
  name                               = "api"
  cluster                            = aws_ecs_cluster.this.id
  task_definition                    = aws_ecs_task_definition.api.arn
  desired_count                      = var.api_min_tasks
  launch_type                        = "FARGATE"
  health_check_grace_period_seconds  = 120
  deployment_minimum_healthy_percent = 100
  deployment_maximum_percent         = 200
  propagate_tags                     = "SERVICE"
  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }
  network_configuration {
    subnets         = var.private_subnet_ids
    security_groups = [aws_security_group.api.id]
  }
  load_balancer {
    target_group_arn = aws_lb_target_group.api.arn
    container_name   = "api"
    container_port   = 8000
  }
  service_connect_configuration {
    enabled   = true
    namespace = var.namespace_arn
  }
  lifecycle { ignore_changes = [desired_count] }
  depends_on = [aws_lb_listener.api, aws_ecs_service.embedder]
}

# --- Autoscaling ----------------------------------------------------------------------------------------------

locals {
  scaling = {
    api      = { service = aws_ecs_service.api.name, min = var.api_min_tasks, max = var.api_max_tasks }
    embedder = { service = aws_ecs_service.embedder.name, min = var.embedder_min_tasks, max = var.embedder_max_tasks }
  }
}

resource "aws_appautoscaling_target" "this" {
  for_each           = local.scaling
  service_namespace  = "ecs"
  scalable_dimension = "ecs:service:DesiredCount"
  resource_id        = "service/${aws_ecs_cluster.this.name}/${each.value.service}"
  min_capacity       = each.value.min
  max_capacity       = each.value.max
}

resource "aws_appautoscaling_policy" "cpu" {
  for_each           = aws_appautoscaling_target.this
  name               = "${var.name}-${each.key}-cpu"
  policy_type        = "TargetTrackingScaling"
  service_namespace  = each.value.service_namespace
  scalable_dimension = each.value.scalable_dimension
  resource_id        = each.value.resource_id
  target_tracking_scaling_policy_configuration {
    target_value       = 60
    scale_out_cooldown = 60
    scale_in_cooldown  = 300
    predefined_metric_specification {
      predefined_metric_type = "ECSServiceAverageCPUUtilization"
    }
  }
}
