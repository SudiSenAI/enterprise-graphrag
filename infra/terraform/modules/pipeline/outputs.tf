output "state_machine_arn" { value = aws_sfn_state_machine.this.arn }
output "task_sg_id" { value = aws_security_group.tasks.id }
output "definition" { value = jsonencode(local.definition) }
output "stage_containers" { value = { for stage, task in aws_ecs_task_definition.this : stage => task.container_definitions } }
