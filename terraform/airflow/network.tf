# Airflow (MWAA) runs only in private subnets that reach the internet through a NAT
# gateway. The gateway is billed by the hour, so it lives and dies with Airflow, in
# subnets of its own. The foundation's private subnets stay without internet access.

data "aws_caller_identity" "current" {}

data "aws_vpc" "this" {
  tags = { Name = "${var.name}-vpc" }
}

data "aws_subnets" "public" {
  filter {
    name   = "vpc-id"
    values = [data.aws_vpc.this.id]
  }

  tags = { Name = "${var.name}-public-*" }
}

data "aws_availability_zones" "available" {
  state = "available"
}

resource "aws_subnet" "airflow" {
  count = 2

  vpc_id            = data.aws_vpc.this.id
  cidr_block        = cidrsubnet(data.aws_vpc.this.cidr_block, 8, count.index + 20)
  availability_zone = data.aws_availability_zones.available.names[count.index]

  tags = { Name = "${var.name}-airflow-${data.aws_availability_zones.available.names[count.index]}" }
}

resource "aws_eip" "nat" {
  domain = "vpc"

  tags = { Name = "${var.name}-airflow-nat" }
}

# One gateway for both subnets. Two would survive the loss of a zone, at twice the cost.
resource "aws_nat_gateway" "this" {
  allocation_id = aws_eip.nat.id
  subnet_id     = sort(data.aws_subnets.public.ids)[0]

  tags = { Name = "${var.name}-airflow" }
}

resource "aws_route_table" "airflow" {
  vpc_id = data.aws_vpc.this.id

  tags = { Name = "${var.name}-airflow" }
}

resource "aws_route" "internet" {
  route_table_id         = aws_route_table.airflow.id
  destination_cidr_block = "0.0.0.0/0"
  nat_gateway_id         = aws_nat_gateway.this.id
}

resource "aws_route_table_association" "airflow" {
  count = 2

  subnet_id      = aws_subnet.airflow[count.index].id
  route_table_id = aws_route_table.airflow.id
}

# MWAA's parts talk to each other through this group; nothing else may connect.
resource "aws_security_group" "airflow" {
  name        = "${var.name}-airflow"
  description = "Airflow (MWAA)"
  vpc_id      = data.aws_vpc.this.id

  ingress {
    description = "Between the parts of Airflow"
    protocol    = "-1"
    from_port   = 0
    to_port     = 0
    self        = true
  }

  egress {
    description = "AWS and Databricks APIs"
    protocol    = "-1"
    from_port   = 0
    to_port     = 0
    cidr_blocks = ["0.0.0.0/0"]
  }

  tags = { Name = "${var.name}-airflow" }
}
