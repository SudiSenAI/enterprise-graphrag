# Neo4j Community runs on one instance; clustering needs the Enterprise edition. The graph in it is
# a derived copy: every revision is also in S3, and the next pipeline run restores a lost database.

data "aws_ssm_parameter" "ami" {
  name = "/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-arm64"
}

data "aws_subnet" "this" {
  id = var.subnet_id
}

resource "aws_security_group" "this" {
  name        = "${var.name}-neo4j"
  description = "Bolt from the API and the pipeline only"
  vpc_id      = var.vpc_id
  tags        = { Name = "${var.name}-neo4j" }
}

resource "aws_vpc_security_group_ingress_rule" "bolt" {
  for_each                     = var.client_sg_ids
  security_group_id            = aws_security_group.this.id
  description                  = "Bolt from ${each.key}"
  referenced_security_group_id = each.value
  ip_protocol                  = "tcp"
  from_port                    = 7687
  to_port                      = 7687
}

resource "aws_vpc_security_group_egress_rule" "https" {
  security_group_id = aws_security_group.this.id
  description       = "Packages, image registry and AWS APIs"
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}

# --- Instance role: read one secret, write one log group, Session Manager instead of SSH -----------

data "aws_iam_policy_document" "assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ec2.amazonaws.com"]
    }
  }
}

data "aws_iam_policy_document" "instance" {
  statement {
    actions   = ["secretsmanager:GetSecretValue"]
    resources = [var.password_secret_arn]
  }
  statement {
    actions   = ["kms:Decrypt"]
    resources = [var.kms_key_arn]
  }
  statement {
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${var.log_group_arn}:*"]
  }
}

resource "aws_iam_role" "this" {
  name               = "${var.name}-neo4j"
  assume_role_policy = data.aws_iam_policy_document.assume.json
}

resource "aws_iam_role_policy" "this" {
  role   = aws_iam_role.this.id
  policy = data.aws_iam_policy_document.instance.json
}

resource "aws_iam_role_policy_attachment" "ssm" {
  role       = aws_iam_role.this.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
}

resource "aws_iam_instance_profile" "this" {
  name = "${var.name}-neo4j"
  role = aws_iam_role.this.name
}

# --- Instance with a separate data volume, so replacing the instance keeps the data ------------------

resource "aws_ebs_volume" "data" {
  availability_zone = data.aws_subnet.this.availability_zone
  size              = var.volume_gb
  type              = "gp3"
  encrypted         = true
  kms_key_id        = var.kms_key_arn
  tags              = { Name = "${var.name}-neo4j-data" }
}

resource "aws_instance" "this" {
  ami                         = data.aws_ssm_parameter.ami.insecure_value
  instance_type               = var.instance_type
  subnet_id                   = var.subnet_id
  vpc_security_group_ids      = [aws_security_group.this.id]
  iam_instance_profile        = aws_iam_instance_profile.this.name
  associate_public_ip_address = false
  disable_api_termination     = var.deletion_protection
  ebs_optimized               = true
  monitoring                  = true

  user_data_replace_on_change = true
  user_data = templatefile("${path.module}/user_data.sh.tftpl", {
    region         = var.region
    volume_id      = aws_ebs_volume.data.id
    secret_arn     = var.password_secret_arn
    log_group      = var.log_group_name
    neo4j_image    = var.image
    neo4j_hostname = "neo4j.${var.namespace_name}"
  })

  metadata_options {
    http_tokens                 = "required"
    http_put_response_hop_limit = 1
  }
  root_block_device {
    volume_type = "gp3"
    volume_size = 20
    encrypted   = true
    kms_key_id  = var.kms_key_arn
  }
  tags = { Name = "${var.name}-neo4j" }

  lifecycle {
    ignore_changes = [ami] # a newly released AMI must not replace the database during an unrelated apply
  }
}

resource "aws_volume_attachment" "data" {
  device_name                    = "/dev/sdf"
  volume_id                      = aws_ebs_volume.data.id
  instance_id                    = aws_instance.this.id
  stop_instance_before_detaching = true
}

# --- Stable name ------------------------------------------------------------------------------------

resource "aws_service_discovery_service" "this" {
  name = "neo4j"
  dns_config {
    namespace_id = var.namespace_id
    dns_records {
      type = "A"
      ttl  = 15
    }
  }
}

resource "aws_service_discovery_instance" "this" {
  instance_id = "neo4j"
  service_id  = aws_service_discovery_service.this.id
  attributes  = { AWS_INSTANCE_IPV4 = aws_instance.this.private_ip }
}

# --- Self-healing: move off failed hardware, reboot a hung system -------------------------------------

resource "aws_cloudwatch_metric_alarm" "recover" {
  alarm_name          = "${var.name}-neo4j-hardware"
  alarm_description   = "Host failure: EC2 moves the instance to new hardware and keeps its volume and address."
  namespace           = "AWS/EC2"
  metric_name         = "StatusCheckFailed_System"
  dimensions          = { InstanceId = aws_instance.this.id }
  statistic           = "Maximum"
  comparison_operator = "GreaterThanThreshold"
  threshold           = 0
  period              = 60
  evaluation_periods  = 2
  alarm_actions       = ["arn:aws:automate:${var.region}:ec2:recover", var.alarm_topic_arn]
  ok_actions          = [var.alarm_topic_arn]
}

resource "aws_cloudwatch_metric_alarm" "reboot" {
  alarm_name          = "${var.name}-neo4j-system"
  alarm_description   = "Operating system stopped responding: reboot it. systemd then restarts Neo4j."
  namespace           = "AWS/EC2"
  metric_name         = "StatusCheckFailed_Instance"
  dimensions          = { InstanceId = aws_instance.this.id }
  statistic           = "Maximum"
  comparison_operator = "GreaterThanThreshold"
  threshold           = 0
  period              = 60
  evaluation_periods  = 3
  alarm_actions       = ["arn:aws:automate:${var.region}:ec2:reboot", var.alarm_topic_arn]
  ok_actions          = [var.alarm_topic_arn]
}
