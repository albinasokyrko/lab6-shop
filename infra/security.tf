data "aws_vpc" "default" {
  default = true
}

# для Магазину 
resource "aws_security_group" "sg_shop" {
  name                   = "lab6-sg-shop"
  description            = "Allow HTTP 8080 from internet and SSH from my_ip"
  vpc_id                 = data.aws_vpc.default.id
  revoke_rules_on_delete = true

  ingress {
    from_port   = 8080
    to_port     = 8080
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }

  ingress {
    from_port   = 22
    to_port     = 22
    protocol    = "tcp"
    cidr_blocks = [var.my_ip]
  }

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

# для Складу та Банку 
resource "aws_security_group" "sg_internal" {
  name                   = "lab6-sg-internal"
  description            = "Allow 8081-8082 only from sg_shop and SSH from my_ip and sg_shop"
  vpc_id                 = data.aws_vpc.default.id
  revoke_rules_on_delete = true

  ingress {
    from_port       = 8081
    to_port         = 8082
    protocol        = "tcp"
    security_groups = [aws_security_group.sg_shop.id]
  }

  ingress {
    from_port       = 22
    to_port         = 22
    protocol        = "tcp"
    cidr_blocks     = [var.my_ip]
    security_groups = [aws_security_group.sg_shop.id]
  }

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

# для Amazon RDS
resource "aws_security_group" "sg_rds" {
  name        = "lab6-sg-rds"
  description = "Allow MySQL 3306 only from service security groups"
  vpc_id      = data.aws_vpc.default.id

  ingress {
    from_port       = 3306
    to_port         = 3306
    protocol        = "tcp"
    security_groups = [aws_security_group.sg_shop.id, aws_security_group.sg_internal.id]
  }

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}