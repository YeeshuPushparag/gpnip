# Airflow stack: Amazon MWAA, its workflows bucket and its network.
#
# Created and destroyed by the manual Jenkins job. MWAA cannot be stopped, only
# destroyed, so nothing here has to survive: workflows and settings are in Git, data is
# in S3. The run history is lost with the environment.

locals {
  dags_folder = "${path.module}/../../airflow/dags"
}

# ---- The workflows ----

# MWAA requires a versioned bucket with all public access blocked.
resource "aws_s3_bucket" "airflow" {
  bucket        = "${var.name}-airflow-${data.aws_caller_identity.current.account_id}"
  force_destroy = true
}

resource "aws_s3_bucket_versioning" "airflow" {
  bucket = aws_s3_bucket.airflow.id

  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_public_access_block" "airflow" {
  bucket = aws_s3_bucket.airflow.id

  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_object" "dag" {
  for_each = fileset(local.dags_folder, "*.py")

  bucket      = aws_s3_bucket.airflow.id
  key         = "dags/${each.value}"
  source      = "${local.dags_folder}/${each.value}"
  source_hash = filemd5("${local.dags_folder}/${each.value}")

  depends_on = [aws_s3_bucket_versioning.airflow]
}

# ---- Airflow ----

resource "aws_mwaa_environment" "this" {
  name              = "${var.name}-airflow"
  airflow_version   = var.airflow_version
  environment_class = var.environment_class

  # Never adds workers by itself, so the hourly price is fixed.
  min_workers = 1
  max_workers = 1

  # The role is in the foundation (terraform/airflow-role.tf).
  execution_role_arn = "arn:aws:iam::${data.aws_caller_identity.current.account_id}:role/${var.name}-airflow"

  source_bucket_arn = aws_s3_bucket.airflow.arn
  dag_s3_path       = "dags/"

  # The page is on the internet, behind an AWS login. "Open Airflow UI" in the console.
  webserver_access_mode = "PUBLIC_ONLY"

  # Settings belong here, never in the Airflow screen: they must survive a destroy.
  airflow_configuration_options = {
    "core.dags_are_paused_at_creation" = "False"
    "core.load_examples"               = "False"
  }

  network_configuration {
    subnet_ids         = aws_subnet.airflow[*].id
    security_group_ids = [aws_security_group.airflow.id]
  }

  logging_configuration {
    dag_processing_logs {
      enabled   = true
      log_level = "WARNING"
    }

    scheduler_logs {
      enabled   = true
      log_level = "WARNING"
    }

    task_logs {
      enabled   = true
      log_level = "INFO"
    }

    webserver_logs {
      enabled   = true
      log_level = "WARNING"
    }

    worker_logs {
      enabled   = true
      log_level = "WARNING"
    }
  }

  # Without a working route to the internet, creation fails after a long wait.
  depends_on = [
    aws_route.internet,
    aws_route_table_association.airflow,
    aws_s3_bucket_public_access_block.airflow,
    aws_s3_bucket_versioning.airflow,
    aws_s3_object.dag,
  ]
}
