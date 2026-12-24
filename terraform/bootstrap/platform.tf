# Role for the platform stack (MSK). Only the Jenkins server can switch to it, so
# Kafka is created and destroyed through the manual Jenkins job and nowhere else.
locals {
  account_id         = data.aws_caller_identity.current.account_id
  platform_role_name = "gpnip-terraform-platform"
  platform_state_key = "gpnip/platform.tfstate"

  # Every security group the platform stack creates carries this tag, and the role
  # can change only groups that have it (so not the Jenkins or generator groups).
  platform_tag = { key = "stack", value = "platform" }
}

# The account is the principal and the condition names the one role that may use
# it. Naming the Jenkins role directly would fail before that role exists, and
# would silently stop working if the role were ever deleted and created again.
data "aws_iam_policy_document" "platform_trust" {
  statement {
    actions = ["sts:AssumeRole"]

    principals {
      type        = "AWS"
      identifiers = ["arn:aws:iam::${local.account_id}:root"]
    }

    condition {
      test     = "ArnEquals"
      variable = "aws:PrincipalArn"
      values   = ["arn:aws:iam::${local.account_id}:role/gpnip-jenkins"]
    }
  }
}

resource "aws_iam_role" "platform" {
  name                 = local.platform_role_name
  description          = "Terraform for the platform stack (MSK), used by Jenkins only"
  assume_role_policy   = data.aws_iam_policy_document.platform_trust.json
  max_session_duration = 3600
}

data "aws_iam_policy_document" "platform_permissions" {
  # ---- Terraform state: this stack's file only ----

  # Bucket-wide, because Terraform lists the bucket to see whether a state exists.
  # It shows file names, not contents.
  statement {
    sid       = "ListStateBucket"
    actions   = ["s3:ListBucket"]
    resources = [aws_s3_bucket.state.arn]
  }

  statement {
    sid     = "OwnStateFile"
    actions = ["s3:GetObject", "s3:PutObject"]
    resources = [
      "${aws_s3_bucket.state.arn}/${local.platform_state_key}",
      "${aws_s3_bucket.state.arn}/${local.platform_state_key}.tflock",
    ]
  }

  # Only the lock is ever deleted; the state itself cannot be.
  statement {
    sid       = "ReleaseStateLock"
    actions   = ["s3:DeleteObject"]
    resources = ["${aws_s3_bucket.state.arn}/${local.platform_state_key}.tflock"]
  }

  # ---- Kafka cluster, configuration and topics named gpnip* ----

  statement {
    sid     = "KafkaClusters"
    actions = ["kafka:*"]
    resources = [
      "arn:aws:kafka:${var.region}:${local.account_id}:cluster/gpnip*/*",
      "arn:aws:kafka:${var.region}:${local.account_id}:configuration/gpnip*/*",
      "arn:aws:kafka:${var.region}:${local.account_id}:topic/gpnip*/*",
    ]
  }

  # These calls cannot be limited to one cluster.
  statement {
    sid = "KafkaReadOnly"
    actions = [
      "kafka:DescribeClusterOperation",
      "kafka:DescribeClusterOperationV2",
      "kafka:GetBootstrapBrokers",
      "kafka:GetCompatibleKafkaVersions",
      "kafka:ListClusters",
      "kafka:ListClustersV2",
      "kafka:ListConfigurations",
      "kafka:ListKafkaVersions",
    ]
    resources = ["*"]
  }

  # The topic APIs also check these. ReadData and WriteData are left out: this role
  # manages topics and never sees the payment events in them.
  statement {
    sid = "KafkaTopics"
    actions = [
      "kafka-cluster:Connect",
      "kafka-cluster:DescribeCluster",
      "kafka-cluster:CreateTopic",
      "kafka-cluster:DescribeTopic",
      "kafka-cluster:AlterTopic",
      "kafka-cluster:DeleteTopic",
      "kafka-cluster:DescribeTopicDynamicConfiguration",
      "kafka-cluster:AlterTopicDynamicConfiguration",
    ]
    resources = [
      "arn:aws:kafka:${var.region}:${local.account_id}:cluster/gpnip*/*",
      "arn:aws:kafka:${var.region}:${local.account_id}:topic/gpnip*/*",
    ]
  }

  # ---- What MSK needs while it creates a cluster ----

  # The AWS-owned Kafka role that attaches brokers to the subnets. Created once per
  # account, on the first cluster.
  statement {
    sid       = "KafkaServiceRole"
    actions   = ["iam:CreateServiceLinkedRole"]
    resources = ["arn:aws:iam::*:role/aws-service-role/kafka.amazonaws.com/*"]

    condition {
      test     = "StringEquals"
      variable = "iam:AWSServiceName"
      values   = ["kafka.amazonaws.com"]
    }
  }

  statement {
    sid       = "KafkaServiceRolePolicy"
    actions   = ["iam:AttachRolePolicy", "iam:PutRolePolicy"]
    resources = ["arn:aws:iam::*:role/aws-service-role/kafka.amazonaws.com/AWSServiceRoleForKafka*"]
  }

  # Disk encryption with the AWS-managed MSK key, only when MSK asks for it.
  statement {
    sid       = "KafkaDiskEncryption"
    actions   = ["kms:DescribeKey", "kms:CreateGrant"]
    resources = ["arn:aws:kms:${var.region}:${local.account_id}:key/*"]

    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["kafka.${var.region}.amazonaws.com"]
    }
  }

  # ---- Network: read everything, change only this stack's security group ----

  statement {
    sid       = "NetworkReadOnly"
    actions   = ["ec2:Describe*"]
    resources = ["*"]
  }

  # Creating a group is checked against the VPC and against the new group. The new
  # group must be tagged as this stack's.
  statement {
    sid       = "CreateSecurityGroupInVpc"
    actions   = ["ec2:CreateSecurityGroup"]
    resources = ["arn:aws:ec2:${var.region}:${local.account_id}:vpc/*"]
  }

  statement {
    sid       = "CreateTaggedSecurityGroup"
    actions   = ["ec2:CreateSecurityGroup"]
    resources = ["arn:aws:ec2:${var.region}:${local.account_id}:security-group/*"]

    condition {
      test     = "StringEquals"
      variable = "aws:RequestTag/${local.platform_tag.key}"
      values   = [local.platform_tag.value]
    }
  }

  statement {
    sid = "ChangeOwnSecurityGroup"
    actions = [
      "ec2:AuthorizeSecurityGroupEgress",
      "ec2:AuthorizeSecurityGroupIngress",
      "ec2:DeleteSecurityGroup",
      "ec2:ModifySecurityGroupRules",
      "ec2:RevokeSecurityGroupEgress",
      "ec2:RevokeSecurityGroupIngress",
    ]
    resources = ["arn:aws:ec2:${var.region}:${local.account_id}:security-group/*"]

    condition {
      test     = "StringEquals"
      variable = "aws:ResourceTag/${local.platform_tag.key}"
      values   = [local.platform_tag.value]
    }
  }

  # A rule change is checked against the group (above) and against the rule. Both
  # must pass, so this alone does not open other groups.
  statement {
    sid = "SecurityGroupRules"
    actions = [
      "ec2:AuthorizeSecurityGroupEgress",
      "ec2:AuthorizeSecurityGroupIngress",
      "ec2:ModifySecurityGroupRules",
      "ec2:RevokeSecurityGroupEgress",
      "ec2:RevokeSecurityGroupIngress",
    ]
    resources = ["arn:aws:ec2:${var.region}:${local.account_id}:security-group-rule/*"]
  }

  # Tags only at creation. Tagging an existing group is not allowed, because the
  # tag is what decides which groups this role may change.
  statement {
    sid     = "TagWhenCreating"
    actions = ["ec2:CreateTags"]
    resources = [
      "arn:aws:ec2:${var.region}:${local.account_id}:security-group/*",
      "arn:aws:ec2:${var.region}:${local.account_id}:security-group-rule/*",
    ]

    condition {
      test     = "StringEquals"
      variable = "ec2:CreateAction"
      values = [
        "AuthorizeSecurityGroupEgress",
        "AuthorizeSecurityGroupIngress",
        "CreateSecurityGroup",
      ]
    }
  }
}

resource "aws_iam_role_policy" "platform" {
  name   = "gpnip-terraform-platform-permissions"
  role   = aws_iam_role.platform.id
  policy = data.aws_iam_policy_document.platform_permissions.json
}

output "platform_role_arn" {
  description = "Role the Jenkins platform job switches to"
  value       = aws_iam_role.platform.arn
}
