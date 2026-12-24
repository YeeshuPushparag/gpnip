# What Databricks may do in this account: read the payment topics in Kafka.
#
# Databricks switches to this role through a Unity Catalog service credential, so no
# key or password is stored anywhere. See docs/operations/databricks-kafka.md.
locals {
  databricks_role_name = "gpnip-databricks"
  databricks_role_arn  = "arn:aws:iam::${data.aws_caller_identity.current.account_id}:role/${local.databricks_role_name}"
  kafka_arn            = "arn:aws:kafka:${var.region}:${data.aws_caller_identity.current.account_id}"
}

data "aws_iam_policy_document" "databricks_trust" {
  # The external id belongs to one credential in one Databricks account, so nobody
  # else's Databricks can use this role.
  statement {
    sid     = "UnityCatalog"
    actions = ["sts:AssumeRole"]

    principals {
      type        = "AWS"
      identifiers = [var.databricks_principal_arn]
    }

    condition {
      test     = "StringEquals"
      variable = "sts:ExternalId"
      values   = [var.databricks_external_id]
    }
  }

  # Databricks requires the role to be able to switch to itself. The account is the
  # principal because the role cannot be named here before it exists.
  statement {
    sid     = "Itself"
    actions = ["sts:AssumeRole"]

    principals {
      type        = "AWS"
      identifiers = ["arn:aws:iam::${data.aws_caller_identity.current.account_id}:root"]
    }

    condition {
      test     = "ArnEquals"
      variable = "aws:PrincipalArn"
      values   = [local.databricks_role_arn]
    }
  }
}

resource "aws_iam_role" "databricks" {
  name               = local.databricks_role_name
  assume_role_policy = data.aws_iam_policy_document.databricks_trust.json
}

data "aws_iam_policy_document" "databricks" {
  statement {
    sid       = "Itself"
    actions   = ["sts:AssumeRole"]
    resources = [local.databricks_role_arn]
  }

  # "*" is the cluster's random id, new every time the cluster is created.
  statement {
    sid       = "Connect"
    actions   = ["kafka-cluster:Connect", "kafka-cluster:DescribeCluster"]
    resources = ["${local.kafka_arn}:cluster/gpnip-kafka/*"]
  }

  statement {
    sid       = "ReadPaymentTopics"
    actions   = ["kafka-cluster:DescribeTopic", "kafka-cluster:ReadData"]
    resources = ["${local.kafka_arn}:topic/gpnip-kafka/*/payment.*"]
  }

  # Spark makes up a new consumer group name for every stream.
  statement {
    sid       = "ConsumerGroups"
    actions   = ["kafka-cluster:DescribeGroup", "kafka-cluster:AlterGroup"]
    resources = ["${local.kafka_arn}:group/gpnip-kafka/*/*"]
  }
}

resource "aws_iam_role_policy" "databricks" {
  name   = "read-payment-topics"
  role   = aws_iam_role.databricks.id
  policy = data.aws_iam_policy_document.databricks.json
}

output "databricks_role_arn" {
  description = "Role for the Databricks service credential."
  value       = aws_iam_role.databricks.arn
}
