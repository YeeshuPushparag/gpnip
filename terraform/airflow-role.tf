# The role Airflow (MWAA) runs with. It is in the foundation because it outlives every
# environment, and because the Jenkins role may hand it over but not change it.
locals {
  airflow_name = "gpnip-airflow"
}

data "aws_iam_policy_document" "airflow_trust" {
  statement {
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["airflow.amazonaws.com", "airflow-env.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "airflow" {
  name               = local.airflow_name
  assume_role_policy = data.aws_iam_policy_document.airflow_trust.json
}

data "aws_iam_policy_document" "airflow" {
  # ---- What MWAA itself needs (from the AWS user guide) ----

  statement {
    sid       = "Metrics"
    actions   = ["airflow:PublishMetrics"]
    resources = ["arn:aws:airflow:${var.region}:${data.aws_caller_identity.current.account_id}:environment/${local.airflow_name}"]
  }

  statement {
    sid     = "ReadWorkflows"
    actions = ["s3:GetObject*", "s3:GetBucket*", "s3:List*"]
    resources = [
      "arn:aws:s3:::gpnip-airflow-${data.aws_caller_identity.current.account_id}",
      "arn:aws:s3:::gpnip-airflow-${data.aws_caller_identity.current.account_id}/*",
    ]
  }

  statement {
    sid = "WriteLogs"
    actions = [
      "logs:CreateLogStream",
      "logs:CreateLogGroup",
      "logs:PutLogEvents",
      "logs:GetLogEvents",
      "logs:GetLogRecord",
      "logs:GetLogGroupFields",
      "logs:GetQueryResults",
      "logs:DescribeLogStreams",
    ]
    # MWAA names its log groups airflow-<environment name>-Task and so on.
    resources = ["arn:aws:logs:${var.region}:${data.aws_caller_identity.current.account_id}:log-group:airflow-${local.airflow_name}-*"]
  }

  statement {
    sid = "AccountWide"
    actions = [
      "cloudwatch:PutMetricData",
      "logs:DescribeLogGroups",
      "s3:GetAccountPublicAccessBlock",
    ]
    resources = ["*"]
  }

  # MWAA's own task queue, in an AWS account, encrypted with an AWS-owned key.
  statement {
    sid = "TaskQueue"
    actions = [
      "sqs:ChangeMessageVisibility",
      "sqs:DeleteMessage",
      "sqs:GetQueueAttributes",
      "sqs:GetQueueUrl",
      "sqs:ReceiveMessage",
      "sqs:SendMessage",
    ]
    resources = ["arn:aws:sqs:${var.region}:*:airflow-celery-*"]
  }

  statement {
    sid           = "TaskQueueEncryption"
    actions       = ["kms:Decrypt", "kms:DescribeKey", "kms:GenerateDataKey*", "kms:Encrypt"]
    not_resources = ["arn:aws:kms:*:${data.aws_caller_identity.current.account_id}:key/*"]

    condition {
      test     = "StringLike"
      variable = "kms:ViaService"
      values   = ["sqs.${var.region}.amazonaws.com"]
    }
  }

  # ---- What our workflows do ----

  # Run the gpnip-* commands on the generator server, and only there.
  statement {
    sid       = "RunCommandDocument"
    actions   = ["ssm:SendCommand"]
    resources = ["arn:aws:ssm:${var.region}::document/AWS-RunShellScript"]
  }

  statement {
    sid       = "RunCommandOnGenerator"
    actions   = ["ssm:SendCommand"]
    resources = ["arn:aws:ec2:${var.region}:${data.aws_caller_identity.current.account_id}:instance/*"]

    condition {
      test     = "StringEquals"
      variable = "aws:ResourceTag/Name"
      values   = ["gpnip-generator"]
    }
  }

  statement {
    sid       = "SwitchGeneratorOnAndOff"
    actions   = ["ec2:StartInstances", "ec2:StopInstances"]
    resources = ["arn:aws:ec2:${var.region}:${data.aws_caller_identity.current.account_id}:instance/*"]

    condition {
      test     = "StringEquals"
      variable = "aws:ResourceTag/Name"
      values   = ["gpnip-generator"]
    }
  }

  # AWS does not allow limiting these to one server.
  statement {
    sid = "SeeServersAndResults"
    actions = [
      "ec2:DescribeInstances",
      "ssm:DescribeInstanceInformation",
      "ssm:GetCommandInvocation",
    ]
    resources = ["*"]
  }

  # The login for Databricks, written by the Jenkins job. It is encrypted with AWS' own key
  # for Parameter Store, which needs no permission of its own.
  statement {
    sid       = "ReadDatabricksLogin"
    actions   = ["ssm:GetParameter"]
    resources = ["arn:aws:ssm:${var.region}:${data.aws_caller_identity.current.account_id}:parameter/gpnip/airflow/databricks"]
  }

  # Check that a batch arrived in the data bucket. Reading only.
  statement {
    sid       = "ReadData"
    actions   = ["s3:GetObject", "s3:ListBucket"]
    resources = [module.s3.bucket_arn, "${module.s3.bucket_arn}/*"]
  }
}

resource "aws_iam_role_policy" "airflow" {
  name   = "run-gpnip-workflows"
  role   = aws_iam_role.airflow.id
  policy = data.aws_iam_policy_document.airflow.json
}
