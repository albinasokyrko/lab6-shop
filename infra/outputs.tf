output "shop_public_ip" {
  description = "Публічна IP-адреса сервісу Магазин"
  value       = aws_instance.shop.public_ip
}

output "shop_url" {
  description = "Базовий URL Магазину"
  value       = "http://${aws_instance.shop.public_ip}:8080"
}

output "warehouse_private_ip" {
  description = "Приватна IP-адреса Складу (для перевірки з інстансу Магазину)"
  value       = aws_instance.warehouse.private_ip
}

output "bank_private_ip" {
  description = "Приватна IP-адреса Банку (для перевірки з інстансу Магазину)"
  value       = aws_instance.bank.private_ip
}

output "rds_endpoint" {
  description = "Ендпоінт бази даних Amazon RDS"
  value       = aws_db_instance.mysql.address
}

output "s3_bucket_name" {
  description = "Ім'я створеного S3-бакета"
  value       = aws_s3_bucket.receipts.bucket
}