# Who the generator server is and what it may do. The server itself is a stack of its own
# (terraform/generator), run by Jenkins. This part stays in the foundation because it
# outlives the server: Kafka's firewall rule names this security group.

data "aws_caller_identity" "current" {}

locals {
  # "*" stands for the cluster's random id, which is new every time the cluster is
  # created. The cluster does not have to exist when this is applied.
  kafka_arn = "arn:aws:kafka:${var.region}:${data.aws_caller_identity.current.account_id}"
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

# The server's own identity. It can pull images, write the data bucket, use the
# payment topics and open a Session Manager shell, and nothing else.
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

# What producers.publish and producers.check need. This server uses topics; only the
# Jenkins platform role can create, change or delete them.
data "aws_iam_policy_document" "kafka" {
  # AWS does not allow limiting these two to one cluster.
  statement {
    sid       = "FindBrokers"
    actions   = ["kafka:ListClustersV2", "kafka:GetBootstrapBrokers"]
    resources = ["*"]
  }

  # WriteDataIdempotently: retries cannot duplicate events. It exists only for the
  # whole cluster; which topics can be written is decided below.
  statement {
    sid = "Connect"
    actions = [
      "kafka-cluster:Connect",
      "kafka-cluster:DescribeCluster",
      "kafka-cluster:WriteDataIdempotently",
    ]
    resources = ["${local.kafka_arn}:cluster/${var.kafka_cluster_name}/*"]
  }

  statement {
    sid = "PaymentTopics"
    actions = [
      "kafka-cluster:DescribeTopic",
      "kafka-cluster:ReadData",
      "kafka-cluster:WriteData",
    ]
    resources = ["${local.kafka_arn}:topic/${var.kafka_cluster_name}/*/payment.*"]
  }

  # MSK also checks this for idempotent writes, although no transactions are used.
  statement {
    sid       = "IdempotentWrites"
    actions   = ["kafka-cluster:WriteData"]
    resources = ["${local.kafka_arn}:transactional-id/${var.kafka_cluster_name}/*/*"]
  }

  # The name producers.check reads under. MSK requires it for any reading.
  statement {
    sid       = "CheckGroup"
    actions   = ["kafka-cluster:DescribeGroup", "kafka-cluster:AlterGroup"]
    resources = ["${local.kafka_arn}:group/${var.kafka_cluster_name}/*/gpnip-check"]
  }
}

resource "aws_iam_role_policy" "kafka" {
  name   = "use-payment-topics"
  role   = aws_iam_role.generator.id
  policy = data.aws_iam_policy_document.kafka.json
}

resource "aws_iam_instance_profile" "generator" {
  name = "${var.name}-generator"
  role = aws_iam_role.generator.name
}
