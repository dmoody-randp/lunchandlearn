# VPC with two public subnets (no NAT): Fargate contestant tasks get public IPs.

resource "aws_vpc" "main" {
  cidr_block           = var.vpc_cidr
  enable_dns_support   = true
  enable_dns_hostnames = true

  tags = {
    Name = var.prefix
  }
}

resource "aws_internet_gateway" "main" {
  vpc_id = aws_vpc.main.id

  tags = {
    Name = var.prefix
  }
}

resource "aws_subnet" "public" {
  count = 2

  vpc_id                  = aws_vpc.main.id
  availability_zone       = local.azs[count.index]
  cidr_block              = cidrsubnet(var.vpc_cidr, 8, count.index)
  map_public_ip_on_launch = true

  tags = {
    Name = "${var.prefix}-public-${local.azs[count.index]}"
  }
}

resource "aws_route_table" "public" {
  vpc_id = aws_vpc.main.id

  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.main.id
  }

  tags = {
    Name = "${var.prefix}-public"
  }
}

resource "aws_route_table_association" "public" {
  count = 2

  subnet_id      = aws_subnet.public[count.index].id
  route_table_id = aws_route_table.public.id
}

# Contestant tasks: no ingress, HTTPS egress only (Bedrock, S3, DynamoDB, ECR, logs).
resource "aws_security_group" "contestant" {
  name        = "${var.prefix}-contestant"
  description = "LLM Arena contestant tasks: egress 443 only, no ingress"
  vpc_id      = aws_vpc.main.id

  tags = {
    Name = "${var.prefix}-contestant"
  }
}

resource "aws_vpc_security_group_egress_rule" "contestant_https" {
  security_group_id = aws_security_group.contestant.id
  description       = "HTTPS out"
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
  cidr_ipv4         = "0.0.0.0/0"
}
