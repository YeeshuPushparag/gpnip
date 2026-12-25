# Generator server: runs the gpnip-generator image from ECR, uploads the result to S3
# and publishes it to Kafka. No SSH key and no inbound port: open a shell with Session
# Manager (EC2 console -> Connect -> Session Manager), then run `sudo gpnip-generate`,
# `sudo gpnip-publish` or `sudo gpnip-check`.
#
# Created by the manual Jenkins job. Its disk holds nothing that has to survive: batches
# and the world are in S3, the code is in ECR.

# ---- What the foundation stack built, found by name ----

data "aws_caller_identity" "current" {}

data "aws_vpc" "this" {
  tags = { Name = "${var.name}-vpc" }
}

data "aws_subnets" "public" {
  filter {
    name   = "vpc-id"
    values = [data.aws_vpc.this.id]
  }

  tags = { Name = "${var.name}-public-*" }
}

# Role and firewall group: terraform/modules/generator-access.
data "aws_security_group" "generator" {
  name   = "${var.name}-generator"
  vpc_id = data.aws_vpc.this.id
}

data "aws_ami" "al2023" {
  most_recent = true
  owners      = ["amazon"]

  filter {
    name   = "name"
    values = ["al2023-ami-2023.*-x86_64"]
  }

  filter {
    name   = "virtualization-type"
    values = ["hvm"]
  }
}

# ---- The server ----

resource "aws_instance" "generator" {
  ami                    = data.aws_ami.al2023.id
  instance_type          = var.instance_type
  subnet_id              = sort(data.aws_subnets.public.ids)[0]
  vpc_security_group_ids = [data.aws_security_group.generator.id]
  iam_instance_profile   = "${var.name}-generator"

  # A public address is needed to reach package servers and AWS APIs (no NAT gateway).
  # With no inbound rule it is not reachable from outside.
  associate_public_ip_address = true

  metadata_options {
    http_endpoint = "enabled"
    http_tokens   = "required" # IMDSv2 only
    # 2, so the container can read this server's role credentials (the uploader
    # and the producer run inside it).
    http_put_response_hop_limit = 2
  }

  root_block_device {
    volume_size = var.volume_gb
    volume_type = "gp3"
    encrypted   = true
  }

  # The script runs only at first boot, so a changed script means a new server. The plan
  # shows it before you approve.
  user_data_replace_on_change = true
  # Linux needs Unix line endings, whatever machine this is applied from.
  user_data = replace(templatefile("${path.module}/user_data.sh.tftpl", {
    region     = var.region
    registry   = "${data.aws_caller_identity.current.account_id}.dkr.ecr.${var.region}.amazonaws.com"
    repository = "${var.name}-generator"
    bucket     = "${var.name}-data-${data.aws_caller_identity.current.account_id}"
    cluster    = var.kafka_cluster_name
  }), "\r\n", "\n")

  # Airflow finds the server, and may control it, by this name.
  tags = { Name = "${var.name}-generator" }

  lifecycle {
    ignore_changes = [
      ami,                         # a newer image must not replace a working server
      associate_public_ip_address, # a stopped server has no public address
    ]
  }
}
