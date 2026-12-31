output "api_url" { value = "${local.https ? "https" : "http"}://${aws_lb.this.dns_name}" }
output "api_sg_id" { value = aws_security_group.api.id }
output "alb_arn_suffix" { value = aws_lb.this.arn_suffix }
output "target_group_suffix" { value = aws_lb_target_group.api.arn_suffix }
output "cluster_name" { value = aws_ecs_cluster.this.name }
output "service_names" { value = [aws_ecs_service.api.name, aws_ecs_service.embedder.name] }
output "internal" { value = aws_lb.this.internal }
output "api_containers" { value = aws_ecs_task_definition.api.container_definitions }
