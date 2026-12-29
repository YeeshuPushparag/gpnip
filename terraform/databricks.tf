# What Databricks may do in this account: read the payment topics in Kafka, and read
# the event and world files in the data bucket. One role for each.
#
# Databricks switches to these roles through Unity Catalog credentials, so no key or
# password is stored anywhere. See docs/operations/databricks-kafka.md and
# docs/operations/databricks-s3.md.
locals {
  databricks_role_name    = "gpnip-databricks"
  databricks_s3_role_name = "gpnip-databricks-s3"
  databricks_role_arn     = "arn:aws:iam::${data.aws_caller_identity.current.account_id}:role/${local.databricks_role_name}"
  databricks_s3_role_arn  = "arn:aws:iam::${data.aws_caller_identity.current.account_id}:role/${local.databricks_s3_role_name}"
  kafka_arn               = "arn:aws:kafka:${var.region}:${data.aws_caller_identity.current.account_id}"
}

data "aws_iam_policy_document" "databricks_trust" {
  for_each = {
    kafka = local.databricks_role_arn
    s3    = local.databricks_s3_role_arn
  }

  # The external id belongs to our Databricks account, so nobody else's Databricks can
  # use these roles.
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
      values   = [each.value]
    }
  }
}

resource "aws_iam_role" "databricks" {
  name               = local.databricks_role_name
  assume_role_policy = data.aws_iam_policy_document.databricks_trust["kafka"].json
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

# ---- The data bucket ----

resource "aws_iam_role" "databricks_s3" {
  name               = local.databricks_s3_role_name
  assume_role_policy = data.aws_iam_policy_document.databricks_trust["s3"].json
}

# Reading only, and only two folders: historical/, and labels/ for training the fraud
# model. In Databricks they are two external locations, so loading historical/ can never
# bring in a label by mistake (ADR 0031).
data "aws_iam_policy_document" "databricks_s3" {
  statement {
    sid       = "Itself"
    actions   = ["sts:AssumeRole"]
    resources = [local.databricks_s3_role_arn]
  }

  statement {
    sid       = "FindBucket"
    actions   = ["s3:GetBucketLocation"]
    resources = [module.s3.bucket_arn]
  }

  statement {
    sid       = "ListTheTwoFolders"
    actions   = ["s3:ListBucket"]
    resources = [module.s3.bucket_arn]

    condition {
      test     = "StringLike"
      variable = "s3:prefix"
      values   = ["historical", "historical/*", "labels", "labels/*"]
    }
  }

  statement {
    sid     = "ReadTheTwoFolders"
    actions = ["s3:GetObject"]
    resources = [
      "${module.s3.bucket_arn}/historical/*",
      "${module.s3.bucket_arn}/labels/*",
    ]
  }
}

resource "aws_iam_role_policy" "databricks_s3" {
  name   = "read-historical-files"
  role   = aws_iam_role.databricks_s3.id
  policy = data.aws_iam_policy_document.databricks_s3.json
}

output "databricks_s3_role_arn" {
  description = "Role for the Databricks storage credential."
  value       = aws_iam_role.databricks_s3.arn
}

output "databricks_role_arn" {
  description = "Role for the Databricks service credential."
  value       = aws_iam_role.databricks.arn
}
