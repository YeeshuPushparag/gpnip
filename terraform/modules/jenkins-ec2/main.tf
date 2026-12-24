# Jenkins server (CI/CD). No SSH key and no inbound port by default: open a shell
# with Session Manager (EC2 console -> Connect -> Session Manager). The Jenkins web
# page (port 8080) is reached by port forwarding, or by setting ui_cidr.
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

resource "aws_security_group" "jenkins" {
  name        = "${var.name}-jenkins"
  description = "Jenkins server. No inbound unless ui_cidr is set."
  vpc_id      = var.vpc_id

  tags = { Name = "${var.name}-jenkins" }
}

resource "aws_vpc_security_group_egress_rule" "all" {
  security_group_id = aws_security_group.jenkins.id
  description       = "Outbound to the internet (packages, GitHub, AWS APIs)"
  ip_protocol       = "-1"
  cidr_ipv4         = "0.0.0.0/0"
}

resource "aws_vpc_security_group_ingress_rule" "ui" {
  count = var.ui_cidr == null ? 0 : 1

  security_group_id = aws_security_group.jenkins.id
  description       = "Jenkins web page from one trusted address"
  ip_protocol       = "tcp"
  from_port         = 8080
  to_port           = 8080
  cidr_ipv4         = var.ui_cidr
}

# The server's own identity: Session Manager access, ECR push/pull for gpnip-* images,
# and permission to switch to the platform Terraform role.
data "aws_iam_policy_document" "assume" {
  statement {
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["ec2.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "jenkins" {
  name               = "${var.name}-jenkins"
  assume_role_policy = data.aws_iam_policy_document.assume.json
}

resource "aws_iam_role_policy_attachment" "ssm" {
  role       = aws_iam_role.jenkins.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
}

data "aws_iam_policy_document" "ecr" {
  statement {
    sid       = "EcrLogin"
    actions   = ["ecr:GetAuthorizationToken"]
    resources = ["*"]
  }

  statement {
    sid = "EcrPushPull"
    actions = [
      "ecr:BatchCheckLayerAvailability",
      "ecr:BatchGetImage",
      "ecr:CompleteLayerUpload",
      "ecr:DescribeImages",
      "ecr:GetDownloadUrlForLayer",
      "ecr:InitiateLayerUpload",
      "ecr:PutImage",
      "ecr:UploadLayerPart",
    ]
    resources = var.ecr_repository_arns
  }
}

resource "aws_iam_role_policy" "ecr" {
  name   = "ecr-push-pull"
  role   = aws_iam_role.jenkins.id
  policy = data.aws_iam_policy_document.ecr.json
}

# Jenkins itself cannot create infrastructure. The manual platform job switches to
# this role for the length of one run (temporary credentials, one hour at most).
data "aws_iam_policy_document" "platform" {
  statement {
    sid       = "AssumePlatformTerraformRole"
    actions   = ["sts:AssumeRole"]
    resources = [var.platform_role_arn]
  }
}

resource "aws_iam_role_policy" "platform" {
  name   = "assume-platform-terraform-role"
  role   = aws_iam_role.jenkins.id
  policy = data.aws_iam_policy_document.platform.json
}

resource "aws_iam_instance_profile" "jenkins" {
  name = "${var.name}-jenkins"
  role = aws_iam_role.jenkins.name
}

resource "aws_instance" "jenkins" {
  ami                    = data.aws_ami.al2023.id
  instance_type          = var.instance_type
  subnet_id              = var.subnet_id
  vpc_security_group_ids = [aws_security_group.jenkins.id]
  iam_instance_profile   = aws_iam_instance_profile.jenkins.name

  # A public address is needed to reach package servers and AWS APIs (no NAT gateway).
  # With no inbound rule it is not reachable from outside.
  associate_public_ip_address = true

  metadata_options {
    http_endpoint = "enabled"
    http_tokens   = "required" # IMDSv2 only
  }

  root_block_device {
    volume_size = var.volume_gb
    volume_type = "gp3"
    encrypted   = true
  }

  # Changing the script later does not rebuild the server.
  user_data_replace_on_change = false
  user_data                   = file("${path.module}/user_data.sh")

  tags = { Name = "${var.name}-jenkins" }

  lifecycle {
    ignore_changes = [ami] # a newer AMI must not replace a working server
  }
}

# Stop the server when it is not needed (you still pay for the disk, not the compute).
resource "aws_ec2_instance_state" "jenkins" {
  instance_id = aws_instance.jenkins.id
  state       = var.running ? "running" : "stopped"
}
