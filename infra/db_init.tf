resource "terraform_data" "db_init" {
  triggers_replace = [
    aws_db_instance.mysql.id,
    aws_instance.shop.id,
    sha256(jsonencode([
      var.db_password,
      var.shop_db_password,
      var.warehouse_db_password,
      var.bank_db_password
    ])),
    filesha256("${path.module}/../scripts/init_db.py")
  ]

  lifecycle {
    precondition {
      condition = length(distinct([
        var.db_password,
        var.shop_db_password,
        var.warehouse_db_password,
        var.bank_db_password
      ])) == 4
      error_message = "Use four different database passwords."
    }
  }

  provisioner "local-exec" {
    command     = "${var.local_python} ../scripts/init_db.py"
    working_dir = path.module
    quiet       = true

    environment = {
      LAB6_SHOP_IP = aws_instance.shop.public_ip
      LAB6_SSH_KEY = var.ssh_private_key_path
      LAB6_DB_CONFIG = jsonencode({
        host           = aws_db_instance.mysql.address
        admin_password = var.db_password
        users = {
          shop      = var.shop_db_password
          warehouse = var.warehouse_db_password
          bank      = var.bank_db_password
        }
      })
    }
  }
}
