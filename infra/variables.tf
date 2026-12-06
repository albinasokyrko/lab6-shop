variable "my_ip" {
  description = "Поточна публічна IP-адреса для SSH"
  type        = string
}

variable "db_password" {
  description = "Пароль для Amazon RDS MySQL (мін 8 символів)"
  type        = string
  sensitive   = true
}

variable "repo_url" {
  description = "Публічний URL Git-репозиторію"
  type        = string
  default     = "https://github.com/albinasokyrko/lab6-shop.git"
}

variable "key_name" {
  description = "Назва SSH-пари ключів"
  type        = string
  default     = "vockey"
}