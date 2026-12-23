# Generator server: runs the gpnip-generator image from ECR and uploads the result
# to S3. No SSH key and no inbound port: open a shell with Session Manager
# (EC2 console -> Connect -> Session Manager), then run `sudo gpnip-generate`.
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

locals {
  registry   = split("/", var.image_repository_url)[0]
  repository = split("/", var.image_repository_url)[1]
}

resource "aws_security_group" "generator" {
  name        = "${var.name}-generator"
  description = "Generator server. No inbound."
  vpc_id      = var.vpc_id

  tags = { Name = "${var.name}-generator" }
}

resource "aws_vpc_security_group_egress_rule" "all" {
  security_group_id = aws_security_group.generator.id
  description       = "Outbound to the internet (packages, ECR, S3, AWS APIs)"
  ip_protocol       = "-1"
  cidr_ipv4         = "0.0.0.0/0"
}

# The server's own identity. It can pull images, write the data bucket and open a
# Session Manager shell, and nothing else.
data "aws_iam_policy_document" "assume" {
  statement {
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["ec2.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "generator" {
  name               = "${var.name}-generator"
  assume_role_policy = data.aws_iam_policy_document.assume.json
}

resource "aws_iam_role_policy_attachment" "ssm" {
  role       = aws_iam_role.generator.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
}

data "aws_iam_policy_document" "access" {
  statement {
    sid       = "EcrLogin"
    actions   = ["ecr:GetAuthorizationToken"]
    resources = ["*"]
  }

  # Pull only: this server never pushes images.
  statement {
    sid = "EcrPull"
    actions = [
      "ecr:BatchCheckLayerAvailability",
      "ecr:BatchGetImage",
      "ecr:DescribeImages",
      "ecr:GetDownloadUrlForLayer",
    ]
    resources = var.ecr_repository_arns
  }

  # What simulation.upload needs: list, check an existing object, write. No delete.
  statement {
    sid       = "DataBucketList"
    actions   = ["s3:ListBucket", "s3:GetBucketLocation"]
    resources = [var.bucket_arn]
  }

  statement {
    sid       = "DataBucketWrite"
    actions   = ["s3:PutObject", "s3:GetObject", "s3:AbortMultipartUpload"]
    resources = ["${var.bucket_arn}/*"]
  }
}

resource "aws_iam_role_policy" "access" {
  name   = "ecr-pull-and-data-bucket"
  role   = aws_iam_role.generator.id
  policy = data.aws_iam_policy_document.access.json
}

resource "aws_iam_instance_profile" "generator" {
  name = "${var.name}-generator"
  role = aws_iam_role.generator.name
}

resource "aws_instance" "generator" {
  ami                    = data.aws_ami.al2023.id
  instance_type          = var.instance_type
  subnet_id              = var.subnet_id
  vpc_security_group_ids = [aws_security_group.generator.id]
  iam_instance_profile   = aws_iam_instance_profile.generator.name

  # A public address is needed to reach package servers and AWS APIs (no NAT gateway).
  # With no inbound rule it is not reachable from outside.
  associate_public_ip_address = true

  metadata_options {
    http_endpoint = "enabled"
    http_tokens   = "required" # IMDSv2 only
    # 2, so the container can read this server's role credentials (the uploader
    # runs inside it). The role is limited to ECR pull and the data bucket.
    http_put_response_hop_limit = 2
  }

  root_block_device {
    volume_size = var.volume_gb
    volume_type = "gp3"
    encrypted   = true
  }

  # Changing the script later does not rebuild the server.
  user_data_replace_on_change = false
  user_data = templatefile("${path.module}/user_data.sh.tftpl", {
    region     = var.region
    registry   = local.registry
    repository = local.repository
    bucket     = var.bucket_name
  })

  tags = { Name = "${var.name}-generator" }

  lifecycle {
    ignore_changes = [ami] # a newer AMI must not replace a working server
  }
}

# Stop the server when it is not needed (you still pay for the disk, not the compute).
resource "aws_ec2_instance_state" "generator" {
  instance_id = aws_instance.generator.id
  state       = var.running ? "running" : "stopped"
}
