resource "aws_ssm_parameter" "vpc_id" {
  name  = "/${var.prefix}/vpc_id"
  type  = "String"
  value = aws_vpc.main.id
}

resource "aws_ssm_parameter" "subnet_ids" {
  name  = "/${var.prefix}/subnet_ids"
  type  = "StringList"
  value = join(",", aws_subnet.public[*].id)
}

resource "aws_ssm_parameter" "contestant_sg_id" {
  name  = "/${var.prefix}/contestant_sg_id"
  type  = "String"
  value = aws_security_group.contestant.id
}
