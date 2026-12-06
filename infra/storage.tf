resource "random_id" "bucket_suffix" {
  byte_length = 4
}

locals {
  bucket_name = "lab6-shop-receipts-${random_id.bucket_suffix.hex}"
}

resource "null_resource" "s3_bucket" {
  triggers = {
    bucket_name = local.bucket_name
  }

  provisioner "local-exec" {
    command = "aws s3 mb s3://${self.triggers.bucket_name} --region us-east-1"
  }

  provisioner "local-exec" {
    when    = destroy
    command = "aws s3 rb s3://${self.triggers.bucket_name} --force --region us-east-1"
  }
}

resource "aws_db_instance" "mysql" {
  identifier             = "lab6-mysql-db"
  engine                 = "mysql"
  engine_version         = "8.0"
  instance_class         = "db.t3.micro"
  allocated_storage      = 20
  storage_type           = "gp2"
  username               = "admin"
  password               = var.db_password
  vpc_security_group_ids = [aws_security_group.sg_rds.id]
  multi_az               = false
  publicly_accessible    = false
  skip_final_snapshot    = true
}