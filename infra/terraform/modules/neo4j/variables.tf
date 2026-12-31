variable "name" { type = string }
variable "region" { type = string }
variable "vpc_id" { type = string }
variable "subnet_id" { type = string }
variable "client_sg_ids" { type = map(string) }
variable "instance_type" { type = string }
variable "volume_gb" { type = number }
variable "kms_key_arn" { type = string }
variable "password_secret_arn" { type = string }
variable "log_group_name" { type = string }
variable "log_group_arn" { type = string }
variable "namespace_id" { type = string }
variable "namespace_name" { type = string }
variable "deletion_protection" { type = bool }
variable "alarm_topic_arn" { type = string }
variable "image" {
  type    = string
  default = "neo4j:5.26.31-community"
}
