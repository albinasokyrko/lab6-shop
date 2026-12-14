data "aws_ami" "al2023" {
  most_recent = true
  owners      = ["amazon"]

  filter {
    name   = "name"
    values = ["al2023-ami-2023*-x86_64"]
  }
}

# Інстанс Складу
resource "aws_instance" "warehouse" {
  ami                    = data.aws_ami.al2023.id
  instance_type          = "t3.micro"
  key_name               = var.key_name
  vpc_security_group_ids = [aws_security_group.sg_internal.id]
  iam_instance_profile   = "LabInstanceProfile"

  user_data_replace_on_change = true

  user_data = templatefile("${path.module}/user_data.sh.tpl", {
    service_name  = "warehouse"
    repo_url      = var.repo_url
    db_host       = aws_db_instance.mysql.address
    db_user       = "warehouse_user"
    db_password   = var.warehouse_db_password
    warehouse_url = ""
    bank_url      = ""
    s3_bucket     = local.bucket_name
  })

  tags = {
    Name = "lab6-warehouse"
  }
}

# Інстанс Банку
resource "aws_instance" "bank" {
  ami                    = data.aws_ami.al2023.id
  instance_type          = "t3.micro"
  key_name               = var.key_name
  vpc_security_group_ids = [aws_security_group.sg_internal.id]
  iam_instance_profile   = "LabInstanceProfile"

  user_data_replace_on_change = true

  user_data = templatefile("${path.module}/user_data.sh.tpl", {
    service_name  = "bank"
    repo_url      = var.repo_url
    db_host       = aws_db_instance.mysql.address
    db_user       = "bank_user"
    db_password   = var.bank_db_password
    warehouse_url = ""
    bank_url      = ""
    s3_bucket     = local.bucket_name
  })

  tags = {
    Name = "lab6-bank"
  }
}

# Інстанс Магазину / Координатора 
resource "aws_instance" "shop" {
  ami                    = data.aws_ami.al2023.id
  instance_type          = "t3.micro"
  key_name               = var.key_name
  vpc_security_group_ids = [aws_security_group.sg_shop.id]
  iam_instance_profile   = "LabInstanceProfile"

  user_data_replace_on_change = true

  user_data = templatefile("${path.module}/user_data.sh.tpl", {
    service_name  = "shop"
    repo_url      = var.repo_url
    db_host       = aws_db_instance.mysql.address
    db_user       = "shop_user"
    db_password   = var.shop_db_password
    warehouse_url = "http://${aws_instance.warehouse.private_ip}:8081"
    bank_url      = "http://${aws_instance.bank.private_ip}:8082"
    s3_bucket     = local.bucket_name
  })

  tags = {
    Name = "lab6-shop"
  }
}