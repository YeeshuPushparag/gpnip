# Platform stack: the Kafka cluster (Amazon MSK) and its topics.
#
# Created and destroyed by the manual Jenkins job, never from a laptop. MSK cannot
# be stopped, only destroyed, so this stack holds nothing that has to survive:
# every event in Kafka can be published again from S3.

# ---- What the foundation stack built, found by name ----

data "aws_vpc" "this" {
  tags = { Name = "${var.name}-vpc" }
}

# Public subnets, because MSK allows public access only there. The brokers still have
# private addresses only until public_access is turned on (ADR 0026).
data "aws_subnets" "public" {
  filter {
    name   = "vpc-id"
    values = [data.aws_vpc.this.id]
  }

  tags = { Name = "${var.name}-public-*" }
}

data "aws_security_group" "generator" {
  name   = "${var.name}-generator"
  vpc_id = data.aws_vpc.this.id
}

# ---- Who can reach the brokers ----

# The rule is written inside the group, so this is the complete list: a rule added
# by hand in the console is removed at the next apply.
resource "aws_security_group" "kafka" {
  name        = "${var.name}-kafka"
  description = "Kafka brokers"
  vpc_id      = data.aws_vpc.this.id

  ingress {
    description     = "Kafka with IAM login over TLS, from the generator server"
    protocol        = "tcp"
    from_port       = 9098
    to_port         = 9098
    security_groups = [data.aws_security_group.generator.id]
  }

  # Databricks Free Edition has no fixed addresses, so the port is open to all while
  # public access is on. Kafka still refuses everyone without an allowed IAM role.
  dynamic "ingress" {
    for_each = var.public_access ? [1] : []

    content {
      description = "Kafka with IAM login over TLS, public access"
      protocol    = "tcp"
      from_port   = 9198
      to_port     = 9198
      cidr_blocks = ["0.0.0.0/0"]
    }
  }

  tags = { Name = "${var.name}-kafka" }
}

# ---- The cluster ----

resource "aws_msk_configuration" "this" {
  name        = "${var.name}-kafka"
  description = "Two brokers, two copies, topics created only by Terraform"

  # min.insync.replicas = 1: with two brokers, 2 would stop all writes whenever one
  # broker restarts (AWS maintenance does this). See ADR 0022.
  server_properties = <<-EOT
    auto.create.topics.enable=false
    default.replication.factor=2
    min.insync.replicas=1
    num.partitions=${var.topic_partitions}
    log.retention.hours=${var.topic_retention_hours}
    offsets.topic.replication.factor=2
    transaction.state.log.replication.factor=2
    transaction.state.log.min.isr=1
    unclean.leader.election.enable=false
  EOT
}

resource "aws_msk_cluster" "this" {
  cluster_name = "${var.name}-kafka"

  # The version without ".kraft" uses ZooKeeper, which kafka.t3.small requires. AWS
  # runs ZooKeeper and includes it in the price.
  kafka_version          = "3.9.x"
  number_of_broker_nodes = 2
  enhanced_monitoring    = "DEFAULT" # the free level

  broker_node_group_info {
    instance_type   = var.broker_instance_type
    client_subnets  = sort(data.aws_subnets.public.ids)
    security_groups = [aws_security_group.kafka.id]

    # AWS refuses this while a cluster is being created, so it is a second step: the
    # job's action "public" (ci/platform.sh).
    connectivity_info {
      public_access {
        type = var.public_access ? "SERVICE_PROVIDED_EIPS" : "DISABLED"
      }
    }

    storage_info {
      ebs_storage_info {
        volume_size = var.broker_volume_gb
      }
    }
  }

  configuration_info {
    arn      = aws_msk_configuration.this.arn
    revision = aws_msk_configuration.this.latest_revision
  }

  # IAM is the only way to log in: no passwords and no anonymous access.
  client_authentication {
    unauthenticated = false

    sasl {
      iam = true
    }
  }

  # Disks are encrypted with the AWS-managed MSK key.
  encryption_info {
    encryption_in_transit {
      client_broker = "TLS"
      in_cluster    = true
    }
  }

  lifecycle {
    precondition {
      condition     = length(data.aws_subnets.public.ids) == 2
      error_message = "Expected the foundation's two public subnets. Apply terraform/ first."
    }
  }
}
