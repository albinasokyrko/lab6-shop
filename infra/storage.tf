resource "random_id" "bucket_suffix" {
  byte_length = 4
}

resource "aws_s3_bucket" "receipts" {
  bucket        = "lab6-shop-receipts-${random_id.bucket_suffix.hex}"
  force_destroy = true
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