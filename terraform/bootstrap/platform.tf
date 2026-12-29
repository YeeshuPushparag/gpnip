# Role for the stacks that are created and destroyed often: Kafka (terraform/platform),
# Airflow (terraform/airflow) and the generator server (terraform/generator). Only the
# Jenkins server can switch to it, so all three are managed through their manual Jenkins
# jobs and nowhere else.
locals {
  account_id         = data.aws_caller_identity.current.account_id
  platform_role_name = "gpnip-terraform-platform"
  platform_state_key = "gpnip/platform.tfstate"
  airflow_state_key  = "gpnip/airflow.tfstate"
  server_state_key   = "gpnip/generator.tfstate"
  ec2_arn            = "arn:aws:ec2:${var.region}:${data.aws_caller_identity.current.account_id}"

  # Everything these stacks create in the network carries this tag, and the role can
  # change only what has it (so not the Jenkins or generator groups, for example).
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
  # ---- Terraform state: these stacks' files only ----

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
      "${aws_s3_bucket.state.arn}/${local.airflow_state_key}",
      "${aws_s3_bucket.state.arn}/${local.airflow_state_key}.tflock",
      "${aws_s3_bucket.state.arn}/${local.server_state_key}",
      "${aws_s3_bucket.state.arn}/${local.server_state_key}.tflock",
    ]
  }

  # Only the lock is ever deleted; the state itself cannot be.
  statement {
    sid     = "ReleaseStateLock"
    actions = ["s3:DeleteObject"]
    resources = [
      "${aws_s3_bucket.state.arn}/${local.platform_state_key}.tflock",
      "${aws_s3_bucket.state.arn}/${local.airflow_state_key}.tflock",
      "${aws_s3_bucket.state.arn}/${local.server_state_key}.tflock",
    ]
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
      "${local.ec2_arn}:elastic-ip/*",
      "${local.ec2_arn}:instance/*",
      "${local.ec2_arn}:natgateway/*",
      "${local.ec2_arn}:route-table/*",
      "${local.ec2_arn}:subnet/*",
      "${local.ec2_arn}:volume/*",
    ]

    condition {
      test     = "StringEquals"
      variable = "ec2:CreateAction"
      values = [
        "AllocateAddress",
        "AuthorizeSecurityGroupEgress",
        "AuthorizeSecurityGroupIngress",
        "CreateNatGateway",
        "CreateRouteTable",
        "CreateSecurityGroup",
        "CreateSubnet",
        "RunInstances",
      ]
    }
  }

  # ---- The generator server ----

  # A new server must be tagged as ours and must run as gpnip-generator, so this cannot
  # start a server with any other role.
  statement {
    sid       = "StartNewGenerator"
    actions   = ["ec2:RunInstances"]
    resources = ["${local.ec2_arn}:instance/*"]

    condition {
      test     = "StringEquals"
      variable = "aws:RequestTag/${local.platform_tag.key}"
      values   = [local.platform_tag.value]
    }

    condition {
      test     = "ArnEquals"
      variable = "ec2:InstanceProfile"
      values   = ["arn:aws:iam::${local.account_id}:instance-profile/gpnip-generator"]
    }
  }

  # What a new server is made from.
  statement {
    sid     = "NewGeneratorParts"
    actions = ["ec2:RunInstances"]
    resources = [
      "arn:aws:ec2:${var.region}::image/*",
      "${local.ec2_arn}:network-interface/*",
      "${local.ec2_arn}:security-group/*",
      "${local.ec2_arn}:subnet/*",
      "${local.ec2_arn}:volume/*",
    ]
  }

  statement {
    sid       = "GeneratorRole"
    actions   = ["iam:PassRole"]
    resources = ["arn:aws:iam::${local.account_id}:role/gpnip-generator"]

    condition {
      test     = "StringEquals"
      variable = "iam:PassedToService"
      values   = ["ec2.amazonaws.com"]
    }
  }

  # Only servers with our tag, so not the Jenkins server this runs on.
  statement {
    sid = "ChangeOwnServer"
    actions = [
      "ec2:ModifyInstanceAttribute",
      "ec2:ModifyInstanceMetadataOptions",
      "ec2:StartInstances",
      "ec2:StopInstances",
      "ec2:TerminateInstances",
    ]
    resources = ["${local.ec2_arn}:instance/*"]

    condition {
      test     = "StringEquals"
      variable = "aws:ResourceTag/${local.platform_tag.key}"
      values   = [local.platform_tag.value]
    }
  }

  # ---- Airflow (Amazon MWAA) ----

  statement {
    sid       = "AirflowEnvironment"
    actions   = ["airflow:*"]
    resources = ["arn:aws:airflow:${var.region}:${local.account_id}:environment/gpnip-*"]
  }

  # The bucket that holds the workflows, created and deleted with the environment.
  statement {
    sid     = "AirflowBucket"
    actions = ["s3:*"]
    resources = [
      "arn:aws:s3:::gpnip-airflow-${local.account_id}",
      "arn:aws:s3:::gpnip-airflow-${local.account_id}/*",
    ]
  }

  # Hands Airflow its login for Databricks. Can write and delete it, not read it.
  statement {
    sid       = "AirflowLogin"
    actions   = ["ssm:PutParameter", "ssm:DeleteParameter"]
    resources = ["arn:aws:ssm:${var.region}:${local.account_id}:parameter/gpnip/airflow/*"]
  }

  # Hands Airflow the one role it runs with; cannot create or change roles.
  statement {
    sid       = "AirflowRole"
    actions   = ["iam:PassRole"]
    resources = ["arn:aws:iam::${local.account_id}:role/gpnip-airflow"]

    condition {
      test     = "StringLike"
      variable = "iam:PassedToService"
      values   = ["airflow.amazonaws.com", "airflow-env.amazonaws.com"]
    }
  }

  statement {
    sid       = "AirflowServiceRole"
    actions   = ["iam:CreateServiceLinkedRole"]
    resources = ["arn:aws:iam::*:role/aws-service-role/airflow.amazonaws.com/*"]
  }

  # MWAA makes its own private endpoints with the caller's permission.
  statement {
    sid     = "AirflowEndpoints"
    actions = ["ec2:CreateVpcEndpoint", "ec2:CreateNetworkInterface"]
    resources = [
      "${local.ec2_arn}:network-interface/*",
      "${local.ec2_arn}:security-group/*",
      "${local.ec2_arn}:subnet/*",
      "${local.ec2_arn}:vpc-endpoint/*",
      "${local.ec2_arn}:vpc/*",
    ]
  }

  # ---- Airflow's own private subnets and NAT gateway ----

  # As for security groups: the new thing must be tagged as ours...
  statement {
    sid = "CreateTaggedNetwork"
    actions = [
      "ec2:AllocateAddress",
      "ec2:CreateNatGateway",
      "ec2:CreateRouteTable",
      "ec2:CreateSubnet",
    ]
    resources = [
      "${local.ec2_arn}:elastic-ip/*",
      "${local.ec2_arn}:natgateway/*",
      "${local.ec2_arn}:route-table/*",
      "${local.ec2_arn}:subnet/*",
    ]

    condition {
      test     = "StringEquals"
      variable = "aws:RequestTag/${local.platform_tag.key}"
      values   = [local.platform_tag.value]
    }
  }

  # ...and what it is put into already exists.
  statement {
    sid       = "CreateNetworkInVpc"
    actions   = ["ec2:CreateRouteTable", "ec2:CreateSubnet"]
    resources = ["${local.ec2_arn}:vpc/*"]
  }

  statement {
    sid       = "PlaceNatGateway"
    actions   = ["ec2:CreateNatGateway"]
    resources = ["${local.ec2_arn}:elastic-ip/*", "${local.ec2_arn}:subnet/*"]
  }

  # Deleting the gateway already detaches its address, and Terraform then detaches it
  # again. AWS no longer knows which address is meant, so it checks "*/*" and a rule for
  # single addresses or for our tag does not match. Deleting an address needs our tag.
  statement {
    sid       = "DetachAddress"
    actions   = ["ec2:DisassociateAddress"]
    resources = ["${local.ec2_arn}:*/*"]
  }

  statement {
    sid = "ChangeOwnNetwork"
    actions = [
      "ec2:AssociateRouteTable",
      "ec2:CreateRoute",
      "ec2:DeleteNatGateway",
      "ec2:DeleteRoute",
      "ec2:DeleteRouteTable",
      "ec2:DeleteSubnet",
      "ec2:DisassociateRouteTable",
      "ec2:ModifySubnetAttribute",
      "ec2:ReleaseAddress",
    ]
    resources = [
      "${local.ec2_arn}:elastic-ip/*",
      "${local.ec2_arn}:natgateway/*",
      "${local.ec2_arn}:route-table/*",
      "${local.ec2_arn}:subnet/*",
    ]

    condition {
      test     = "StringEquals"
      variable = "aws:ResourceTag/${local.platform_tag.key}"
      values   = [local.platform_tag.value]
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
