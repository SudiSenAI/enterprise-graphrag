resource "aws_sns_topic" "alarms" {
  name              = "${var.name}-alarms"
  kms_master_key_id = var.kms_key_arn
}

resource "aws_sns_topic_subscription" "email" {
  for_each  = toset(var.alarm_emails)
  topic_arn = aws_sns_topic.alarms.arn
  protocol  = "email"
  endpoint  = each.key
}

locals {
  load_balancer = { LoadBalancer = var.alb_arn_suffix, TargetGroup = var.target_group_suffix }

  alarms = {
    api-errors = {
      description = "The API returned server errors."
      namespace   = "AWS/ApplicationELB", metric = "HTTPCode_Target_5XX_Count", dimensions = local.load_balancer
      statistic   = "Sum", comparison = "GreaterThanThreshold", threshold = 10, period = 300, periods = 1
      missing     = "notBreaching"
    }
    api-capacity = {
      description = "Fewer than two healthy API tasks."
      namespace   = "AWS/ApplicationELB", metric = "HealthyHostCount", dimensions = local.load_balancer
      statistic   = "Minimum", comparison = "LessThanThreshold", threshold = min(2, var.api_min_tasks), period = 60, periods = 5
      missing     = "breaching"
    }
    api-latency = {
      description = "Slow answers: 95th percentile above 5 seconds."
      namespace   = "AWS/ApplicationELB", metric = "TargetResponseTime", dimensions = local.load_balancer
      statistic   = "p95", comparison = "GreaterThanThreshold", threshold = 5, period = 300, periods = 3
      missing     = "notBreaching"
    }
    dependency-errors = {
      description = "The API logged errors: a circuit opened, or Neo4j lost the live revision."
      namespace   = "RccGraph/${var.name}", metric = "ApiErrors", dimensions = {}
      statistic   = "Sum", comparison = "GreaterThanOrEqualToThreshold", threshold = 1, period = 300, periods = 1
      missing     = "notBreaching"
    }
    pipeline-failed = {
      description = "A pipeline run failed after all retries. The previous revision is still live."
      namespace   = "AWS/States", metric = "ExecutionsFailed", dimensions = { StateMachineArn = var.state_machine_arn }
      statistic   = "Sum", comparison = "GreaterThanThreshold", threshold = 0, period = 300, periods = 1
      missing     = "notBreaching"
    }
    data-stale = {
      description = "No pipeline run has succeeded for two days."
      namespace   = "AWS/States", metric = "ExecutionsSucceeded", dimensions = { StateMachineArn = var.state_machine_arn }
      statistic   = "Sum", comparison = "LessThanThreshold", threshold = 1, period = 86400, periods = 2
      missing     = "breaching"
    }
  }
}

resource "aws_cloudwatch_log_metric_filter" "api_errors" {
  name           = "${var.name}-api-errors"
  log_group_name = var.log_group_names["api"]
  pattern        = "{ $.level = \"ERROR\" }"
  metric_transformation {
    namespace = "RccGraph/${var.name}"
    name      = "ApiErrors"
    value     = "1"
  }
}

resource "aws_cloudwatch_metric_alarm" "this" {
  for_each            = { for name, alarm in local.alarms : name => alarm if name != "data-stale" || var.pipeline_enabled }
  alarm_name          = "${var.name}-${each.key}"
  alarm_description   = each.value.description
  namespace           = each.value.namespace
  metric_name         = each.value.metric
  dimensions          = each.value.dimensions
  statistic           = startswith(each.value.statistic, "p") ? null : each.value.statistic
  extended_statistic  = startswith(each.value.statistic, "p") ? each.value.statistic : null
  comparison_operator = each.value.comparison
  threshold           = each.value.threshold
  period              = each.value.period
  evaluation_periods  = each.value.periods
  treat_missing_data  = each.value.missing
  alarm_actions       = [aws_sns_topic.alarms.arn]
  ok_actions          = [aws_sns_topic.alarms.arn]
}

resource "aws_cloudwatch_dashboard" "this" {
  dashboard_name = var.name
  dashboard_body = jsonencode({
    widgets = [
      for index, widget in [
        { title = "API requests and errors", stat = "Sum", metrics = [
          ["AWS/ApplicationELB", "RequestCount", "LoadBalancer", var.alb_arn_suffix],
          [".", "HTTPCode_Target_5XX_Count", ".", "."],
        ] },
        { title = "API latency (p95)", stat = "p95", metrics = [["AWS/ApplicationELB", "TargetResponseTime", "LoadBalancer", var.alb_arn_suffix]] },
        { title = "Service CPU", stat = "Average", metrics = [
          for service in var.service_names : ["AWS/ECS", "CPUUtilization", "ClusterName", var.cluster_name, "ServiceName", service]
        ] },
        { title = "Service memory", stat = "Maximum", metrics = [
          for service in var.service_names : ["AWS/ECS", "MemoryUtilization", "ClusterName", var.cluster_name, "ServiceName", service]
        ] },
        { title = "Pipeline runs", stat = "Sum", metrics = [
          ["AWS/States", "ExecutionsSucceeded", "StateMachineArn", var.state_machine_arn],
          [".", "ExecutionsFailed", ".", "."],
        ] },
      ] :
      {
        type       = "metric"
        x          = (index % 2) * 12
        y          = floor(index / 2) * 6
        width      = 12
        height     = 6
        properties = merge(widget, { region = var.region, period = 300, view = "timeSeries" })
      }
    ]
  })
}
