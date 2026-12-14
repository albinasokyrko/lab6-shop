variable "my_ip" {
  description = "Поточна публічна IP-адреса для SSH"
  type        = string
}

variable "db_password" {
  description = "Пароль для Amazon RDS MySQL (мін 8 символів)"
  type        = string
  sensitive   = true
}

variable "shop_db_password" {
  description = "Password for shop DB user"
  type        = string
  sensitive   = true
  validation {
    condition     = can(regex("^[A-Za-z0-9_-]{16,128}$", var.shop_db_password))
    error_message = "Use 16–128 characters: A–Z, a–z, 0–9, underscore or hyphen."
  }
}

variable "warehouse_db_password" {
  description = "Password for warehouse DB user"
  type        = string
  sensitive   = true
  validation {
    condition     = can(regex("^[A-Za-z0-9_-]{16,128}$", var.warehouse_db_password))
    error_message = "Use 16–128 characters: A–Z, a–z, 0–9, underscore or hyphen."
  }
}

variable "bank_db_password" {
  description = "Password for bank DB user"
  type        = string
  sensitive   = true
  validation {
    condition     = can(regex("^[A-Za-z0-9_-]{16,128}$", var.bank_db_password))
    error_message = "Use 16–128 characters: A–Z, a–z, 0–9, underscore or hyphen."
  }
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

variable "ssh_private_key_path" {
  description = "Path to the existing EC2 SSH private key (.pem); never commit the key"
  type        = string
}

variable "local_python" {
  description = "Local Python 3 executable (python or python3)"
  type        = string
  default     = "python"
}