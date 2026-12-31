variable "region" {
  type        = string
  description = "AWS region."
}

variable "environment" {
  type        = string
  description = "Short environment name, used in every resource name."
  validation {
    condition     = can(regex("^[a-z][a-z0-9]{1,9}$", var.environment))
    error_message = "Use 2 to 10 lowercase letters or digits, starting with a letter."
  }
}

variable "image_tag" {
  type        = string
  description = "Immutable tag of the app and ml images, normally the git commit."
  validation {
    condition     = var.image_tag != "latest"
    error_message = "Deploy an immutable tag. ECR rejects overwriting tags, and a rollback needs the old one."
  }
}

# --- Network ---

variable "vpc_cidr" {
  type    = string
  default = "10.40.0.0/16"
}

variable "zone_suffixes" {
  type        = list(string)
  default     = ["a", "b"]
  description = "Availability zones to use. Some regions lack one of these letters."
  validation {
    condition     = length(var.zone_suffixes) == 2 && length(distinct(var.zone_suffixes)) == 2
    error_message = "Name exactly two different zones."
  }
}

variable "nat_per_az" {
  type        = bool
  default     = true
  description = "One NAT gateway per zone. False saves cost, but a zone outage then stops outbound traffic."
}

variable "api_internal" {
  type        = bool
  default     = true
  description = "Keep the load balancer private to the VPC. The graph holds staff names and revenue."
}

variable "api_allowed_cidrs" {
  type        = list(string)
  description = "Networks that may reach the API, such as the office or VPN range."
  validation {
    condition     = length(var.api_allowed_cidrs) > 0 && !contains(var.api_allowed_cidrs, "0.0.0.0/0")
    error_message = "List specific networks. The API must not be open to the whole internet."
  }
}

variable "certificate_arn" {
  type        = string
  default     = ""
  description = "ACM certificate for HTTPS. Required unless allow_plain_http is true."
}

variable "allow_plain_http" {
  type        = bool
  default     = false
  description = "Serve HTTP without a certificate. API keys and data then travel unencrypted; for throwaway tests only."
}

# --- Neo4j ---

variable "neo4j_mode" {
  type        = string
  default     = "ec2"
  description = "ec2: Neo4j Community on one self-healing instance in the VPC. aura: an existing Neo4j Aura database."
  validation {
    condition     = contains(["ec2", "aura"], var.neo4j_mode)
    error_message = "Choose ec2 or aura."
  }
}

variable "neo4j_aura_uri" {
  type        = string
  default     = ""
  description = "neo4j+s://<id>.databases.neo4j.io, only for neo4j_mode = aura."
  validation {
    condition     = var.neo4j_mode != "aura" || can(regex("^neo4j\\+s://[A-Za-z0-9.-]+\\.databases\\.neo4j\\.io$", var.neo4j_aura_uri))
    error_message = "Set the exact neo4j+s:// URI of the Aura instance."
  }
}

variable "neo4j_user" {
  type    = string
  default = "neo4j"
}

variable "neo4j_instance_type" {
  type        = string
  default     = "r7g.large"
  description = "Graviton instance for Neo4j."
}

variable "neo4j_volume_gb" {
  type    = number
  default = 50
}

# --- Services ---

variable "api_min_tasks" {
  type    = number
  default = 2
}

variable "api_max_tasks" {
  type    = number
  default = 6
}

variable "embedder_min_tasks" {
  type    = number
  default = 2
}

variable "embedder_max_tasks" {
  type    = number
  default = 4
}

# --- Pipeline ---

variable "pipeline_schedule" {
  type        = string
  default     = "cron(15 5 * * ? *)"
  description = "When to look for changed workbooks, in schedule_timezone. Off-hours avoids mid-read edits."
}

variable "schedule_timezone" {
  type    = string
  default = "America/New_York"
}

variable "pipeline_enabled" {
  type        = bool
  default     = true
  description = "Turn the schedule off, for example until the Google credentials are in place."
}

variable "extract_text" {
  type    = bool
  default = true
}

variable "embed_scope" {
  type    = string
  default = "Entities"
  validation {
    condition     = contains(["Entities", "Entities + blocks", "Extended"], var.embed_scope)
    error_message = "Choose Entities, Entities + blocks, or Extended."
  }
}

# --- Operations ---

variable "alarm_emails" {
  type        = list(string)
  default     = []
  description = "Addresses that receive alarms. Each must confirm the SNS subscription email."
}

variable "log_retention_days" {
  type    = number
  default = 90
}

variable "deletion_protection" {
  type        = bool
  default     = true
  description = "Protect the load balancer, Neo4j instance and bucket from terraform destroy."
}
