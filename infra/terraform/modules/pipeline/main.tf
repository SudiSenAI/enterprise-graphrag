# Scheduled ingestion: Step Functions runs one short-lived Fargate task per stage and retries each one.

locals {
  stages = {
    build = {
      image   = var.app_image
      scratch = false
      cpu     = 2048
      memory  = 8192
      disk_gb = 21
      timeout = 3600
      secrets = {
        RCC_NEO4J_PASSWORD              = "neo4j-password"
        RCC_CUSTOMER_KEY                = "customer-key"
        RCC_GOOGLE_SERVICE_ACCOUNT_JSON = "google-service-account"
      }
      read   = ["active.json", "inbox/*", "runs/*", "revisions/*"]
      write  = ["runs/*", "revisions/*"]
      delete = []
    }
    extract = {
      image   = var.ml_image
      scratch = true # torch needs a writable /tmp
      cpu     = 4096
      memory  = 16384
      disk_gb = 40
      timeout = 14400
      secrets = {}
      read    = ["active.json", "runs/*", "revisions/*", "cache/*"]
      write   = ["runs/*", "revisions/*", "cache/*"]
      delete  = []
    }
    publish = {
      image   = var.ml_image
      scratch = true # torch needs a writable /tmp
      cpu     = 4096
      memory  = 16384
      disk_gb = 40
      timeout = 7200
      secrets = { RCC_NEO4J_PASSWORD = "neo4j-password" }
      read    = ["active.json", "runs/*", "revisions/*", "locks/*"]
      write   = ["active.json", "runs/*", "locks/*"]
      delete  = ["revisions/*"]
    }
  }
}

data "aws_iam_policy_document" "assume" {
  for_each = toset(["ecs-tasks", "states", "scheduler"])
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["${each.key}.amazonaws.com"]
    }
  }
}

# --- Network: outbound only -------------------------------------------------------------------------------

resource "aws_security_group" "tasks" {
  name        = "${var.name}-pipeline"
  description = "Pipeline tasks"
  vpc_id      = var.vpc_id
  tags        = { Name = "${var.name}-pipeline" }
}

resource "aws_vpc_security_group_egress_rule" "tasks" {
  for_each          = { https = 443, bolt = 7687 }
  security_group_id = aws_security_group.tasks.id
  description       = each.key == "https" ? "Google and AWS APIs" : "Neo4j in the VPC, or Aura"
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "tcp"
  from_port         = each.value
  to_port           = each.value
}

# --- One pair of roles per stage ---------------------------------------------------------------------------

resource "aws_iam_role" "execution" {
  for_each           = local.stages
  name               = "${var.name}-${each.key}-execution"
  assume_role_policy = data.aws_iam_policy_document.assume["ecs-tasks"].json
}

resource "aws_iam_role_policy_attachment" "execution" {
  for_each   = aws_iam_role.execution
  role       = each.value.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
}

data "aws_iam_policy_document" "execution" {
  for_each = { for stage, config in local.stages : stage => config if length(config.secrets) > 0 }
  statement {
    actions   = ["secretsmanager:GetSecretValue"]
    resources = [for entry in values(each.value.secrets) : var.secret_arns[entry]]
  }
  statement {
    actions   = ["kms:Decrypt"]
    resources = [var.kms_key_arn]
  }
}

resource "aws_iam_role_policy" "execution" {
  for_each = data.aws_iam_policy_document.execution
  role     = aws_iam_role.execution[each.key].id
  policy   = each.value.json
}

data "aws_iam_policy_document" "task" {
  for_each = local.stages
  statement {
    actions   = ["s3:GetObject"]
    resources = [for path in each.value.read : "${var.bucket_arn}/${path}"]
  }
  statement {
    actions   = ["s3:PutObject"]
    resources = [for path in each.value.write : "${var.bucket_arn}/${path}"]
  }
  dynamic "statement" {
    for_each = length(each.value.delete) > 0 ? [1] : []
    content {
      actions   = ["s3:DeleteObject"]
      resources = [for path in each.value.delete : "${var.bucket_arn}/${path}"]
    }
  }
  statement {
    actions   = ["s3:ListBucket"]
    resources = [var.bucket_arn]
  }
  statement {
    actions   = ["kms:Decrypt", "kms:GenerateDataKey"]
    resources = [var.kms_key_arn]
  }
}

resource "aws_iam_role" "task" {
  for_each           = local.stages
  name               = "${var.name}-${each.key}-task"
  assume_role_policy = data.aws_iam_policy_document.assume["ecs-tasks"].json
}

resource "aws_iam_role_policy" "task" {
  for_each = local.stages
  role     = aws_iam_role.task[each.key].id
  policy   = data.aws_iam_policy_document.task[each.key].json
}

# --- Tasks ----------------------------------------------------------------------------------------------------

locals {
  # Fargate mounts volumes as root, but stages run as uid 10001. This opens the volume and exits.
  tmp_permissions = {
    name        = "tmp-permissions"
    image       = var.ml_image
    user        = "0"
    essential   = false
    command     = ["chmod", "1777", "/tmp"]
    mountPoints = [{ sourceVolume = "tmp", containerPath = "/tmp" }]
  }
}

resource "aws_ecs_cluster" "this" {
  name = "${var.name}-pipeline"
  setting {
    name  = "containerInsights"
    value = "enabled"
  }
}

resource "aws_ecs_task_definition" "this" {
  for_each                 = local.stages
  family                   = "${var.name}-${each.key}"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = each.value.cpu
  memory                   = each.value.memory
  execution_role_arn       = aws_iam_role.execution[each.key].arn
  task_role_arn            = aws_iam_role.task[each.key].arn
  ephemeral_storage { size_in_gib = each.value.disk_gb }
  dynamic "volume" {
    for_each = each.value.scratch ? ["tmp"] : []
    content { name = volume.value }
  }

  container_definitions = jsonencode(concat(each.value.scratch ? [local.tmp_permissions] : [], [{
    name                   = "stage"
    image                  = each.value.image
    essential              = true
    readonlyRootFilesystem = true
    linuxParameters        = { initProcessEnabled = true, capabilities = { drop = ["ALL"] } }
    environment            = [for key, value in var.environment : { name = key, value = value }]
    secrets                = [for key, entry in each.value.secrets : { name = key, valueFrom = var.secret_arns[entry] }]
    logConfiguration = {
      logDriver = "awslogs"
      options = {
        awslogs-group         = var.log_group_names["pipeline"]
        awslogs-region        = var.region
        awslogs-stream-prefix = each.key
      }
    }
    mountPoints = each.value.scratch ? [{ sourceVolume = "tmp", containerPath = "/tmp" }] : []
    dependsOn   = each.value.scratch ? [{ containerName = "tmp-permissions", condition = "SUCCESS" }] : []
  }]))
}

# --- State machine -----------------------------------------------------------------------------------------------

locals {
  # Every stage resumes from its checkpoint, so repeating it is always safe.
  retry = [{
    ErrorEquals     = ["States.TaskFailed", "States.Timeout"]
    IntervalSeconds = 60
    BackoffRate     = 2
    MaxDelaySeconds = 900
    MaxAttempts     = 3
    JitterStrategy  = "FULL"
  }]
  on_failure = [{ ErrorEquals = ["States.ALL"], ResultPath = "$.error", Next = "Report failure" }]

  run_task = {
    for stage, config in local.stages : stage => {
      Type           = "Task"
      Resource       = "arn:aws:states:::ecs:runTask.sync"
      TimeoutSeconds = config.timeout
      Parameters = {
        LaunchType     = "FARGATE"
        Cluster        = aws_ecs_cluster.this.arn
        TaskDefinition = aws_ecs_task_definition.this[stage].arn
        PropagateTags  = "TASK_DEFINITION"
        NetworkConfiguration = {
          AwsvpcConfiguration = {
            Subnets        = var.private_subnet_ids
            SecurityGroups = [aws_security_group.tasks.id]
            AssignPublicIp = "DISABLED"
          }
        }
        Overrides = {
          ContainerOverrides = [{
            Name = "stage"
            "Command.$" = (
              stage == "build"
              ? "States.Array('rcc', 'build', '--run-id', $$.Execution.Name, States.Format('--force={}', $.force), States.Format('--snapshot-key={}', $.snapshot_key))"
              : "States.Array('rcc', '${stage}', '--run-id', $$.Execution.Name)"
            )
          }]
        }
      }
      ResultPath = null
      Retry      = local.retry
      Catch      = local.on_failure
    }
  }

  definition = {
    Comment = "Build, extract and publish one graph revision. The live revision changes only at the end of Publish."
    StartAt = "Build"
    States = {
      Build = merge(local.run_task["build"], { Next = "Read build status" })
      "Read build status" = {
        Type     = "Task"
        Resource = "arn:aws:states:::aws-sdk:s3:getObject"
        Parameters = {
          Bucket  = var.bucket_name
          "Key.$" = "States.Format('runs/{}/status.json', $$.Execution.Name)"
        }
        ResultSelector = { "status.$" = "States.StringToJson($.Body)" }
        ResultPath     = "$.build"
        Retry          = local.retry
        Catch          = local.on_failure
        Next           = "What next"
      }
      "What next" = {
        Type = "Choice"
        Choices = [
          { Variable = "$.build.status.state", StringEquals = "unchanged", Next = "Up to date" },
          { Variable = "$.build.status.state", StringEquals = "needs_extraction", Next = "Extract" },
        ]
        Default = "Publish"
      }
      Extract      = merge(local.run_task["extract"], { Next = "Publish" })
      Publish      = merge(local.run_task["publish"], { Next = "Published" })
      "Up to date" = { Type = "Succeed" }
      Published    = { Type = "Succeed" }
      "Report failure" = {
        Type     = "Task"
        Resource = "arn:aws:states:::sns:publish"
        Parameters = {
          TopicArn    = var.alarm_topic_arn
          Subject     = "${var.name}: graph pipeline failed"
          "Message.$" = "States.Format('Run {} failed: {}. The previous revision is still live. Logs: ${var.log_group_names["pipeline"]}', $$.Execution.Name, $.error.Error)"
        }
        Retry      = local.retry
        ResultPath = null
        Next       = "Failed"
      }
      Failed = { Type = "Fail", Error = "PipelineFailed", Cause = "See the pipeline log group" }
    }
  }
}

data "aws_iam_policy_document" "state_machine" {
  statement {
    actions   = ["ecs:RunTask"]
    resources = [for task in aws_ecs_task_definition.this : "${task.arn_without_revision}:*"]
  }
  statement {
    actions   = ["ecs:StopTask", "ecs:DescribeTasks"]
    resources = ["*"]
    condition {
      test     = "ArnEquals"
      variable = "ecs:cluster"
      values   = [aws_ecs_cluster.this.arn]
    }
  }
  statement {
    actions   = ["ecs:TagResource"]
    resources = ["*"]
    condition {
      test     = "StringEquals"
      variable = "ecs:CreateAction"
      values   = ["RunTask"]
    }
  }
  statement {
    actions   = ["iam:PassRole"]
    resources = concat([for role in aws_iam_role.task : role.arn], [for role in aws_iam_role.execution : role.arn])
    condition {
      test     = "StringEquals"
      variable = "iam:PassedToService"
      values   = ["ecs-tasks.amazonaws.com"]
    }
  }
  statement {
    sid       = "TaskCompletionEvents"
    actions   = ["events:PutTargets", "events:PutRule", "events:DescribeRule"]
    resources = ["arn:aws:events:${var.region}:${data.aws_caller_identity.current.account_id}:rule/StepFunctionsGetEventsForECSTaskRule"]
  }
  statement {
    actions   = ["s3:GetObject"]
    resources = ["${var.bucket_arn}/runs/*"]
  }
  statement {
    actions   = ["kms:Decrypt", "kms:GenerateDataKey"]
    resources = [var.kms_key_arn]
  }
  statement {
    actions   = ["sns:Publish"]
    resources = [var.alarm_topic_arn]
  }
  statement {
    sid = "LogDelivery" # these actions do not support resource-level permissions
    actions = [
      "logs:CreateLogDelivery", "logs:GetLogDelivery", "logs:UpdateLogDelivery", "logs:DeleteLogDelivery",
      "logs:ListLogDeliveries", "logs:PutResourcePolicy", "logs:DescribeResourcePolicies", "logs:DescribeLogGroups",
    ]
    resources = ["*"]
  }
}

data "aws_caller_identity" "current" {}

resource "aws_iam_role" "state_machine" {
  name               = "${var.name}-state-machine"
  assume_role_policy = data.aws_iam_policy_document.assume["states"].json
}

resource "aws_iam_role_policy" "state_machine" {
  role   = aws_iam_role.state_machine.id
  policy = data.aws_iam_policy_document.state_machine.json
}

resource "aws_sfn_state_machine" "this" {
  name       = "${var.name}-graph"
  role_arn   = aws_iam_role.state_machine.arn
  definition = jsonencode(local.definition)
  logging_configuration {
    level                  = "ERROR"
    include_execution_data = false
    log_destination        = "${var.log_group_arns["state-machine"]}:*"
  }
  depends_on = [aws_iam_role_policy.state_machine]
}

# --- Schedule --------------------------------------------------------------------------------------------------------

resource "aws_iam_role" "scheduler" {
  name               = "${var.name}-scheduler"
  assume_role_policy = data.aws_iam_policy_document.assume["scheduler"].json
}

data "aws_iam_policy_document" "scheduler" {
  statement {
    actions   = ["states:StartExecution"]
    resources = [aws_sfn_state_machine.this.arn]
  }
}

resource "aws_iam_role_policy" "scheduler" {
  role   = aws_iam_role.scheduler.id
  policy = data.aws_iam_policy_document.scheduler.json
}

resource "aws_scheduler_schedule" "this" {
  name                         = "${var.name}-graph"
  schedule_expression          = var.schedule
  schedule_expression_timezone = var.schedule_timezone
  state                        = var.schedule_enabled ? "ENABLED" : "DISABLED"
  flexible_time_window { mode = "OFF" }
  target {
    arn      = aws_sfn_state_machine.this.arn
    role_arn = aws_iam_role.scheduler.arn
    input    = jsonencode({ force = false, snapshot_key = "" })
    retry_policy {
      maximum_retry_attempts       = 5
      maximum_event_age_in_seconds = 3600
    }
  }
}
