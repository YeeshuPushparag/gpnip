# One topic per domain. The list matches DOMAINS in simulation/driver/domains.py
# (a test checks it). Events are keyed by transaction_id, so the events of one
# transaction stay in order. Purchases (transactions) are keyed by card_id, so the
# payments of one card stay in order.
#
# They are created through the MSK API, so Jenkins needs no network path to the
# brokers.
locals {
  topic_domains = [
    "transactions",
    "authorizations",
    "clearing",
    "settlements",
    "refunds",
    "disputes",
    "fraud-signals",
  ]
}

resource "aws_msk_topic" "payment" {
  for_each = toset(local.topic_domains)

  cluster_arn        = aws_msk_cluster.this.arn
  name               = "payment.${each.key}"
  partition_count    = var.topic_partitions
  replication_factor = 2

  configs = jsonencode({
    "cleanup.policy"      = "delete"
    "min.insync.replicas" = "1"
    "retention.ms"        = tostring(var.topic_retention_hours * 60 * 60 * 1000)
  })
}
