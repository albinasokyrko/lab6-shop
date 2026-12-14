#!/bin/bash
set -euo pipefail
exec > >(tee /var/log/user-data.log|logger -t user-data -s 2>/dev/console) 2>&1

dnf update -y
dnf install -y git python3-pip mariadb105

umask 077
cat <<'EOF' > /etc/app.env
DB_HOST=${db_host}
DB_PORT=3306
DB_USER=${db_user}
DB_PASSWORD=${db_password}
WAREHOUSE_URL=${warehouse_url}
BANK_URL=${bank_url}
S3_BUCKET=${s3_bucket}
DECISION_DELAY=0
MODE=2PC
EOF
chmod 600 /etc/app.env

# Клонування репозиторію та встановлення залежностей
git clone "${repo_url}" /opt/app
/usr/bin/python3 -m venv /opt/venv

/opt/venv/bin/python -m pip install --upgrade pip

/opt/venv/bin/python -m pip install \
    -r /opt/app/services/${service_name}/requirements.txt

chmod -R a+rX /opt/venv

# Реєстрація служби systemd з Restart=always
cat <<EOF > /etc/systemd/system/${service_name}.service
[Unit]
Description=Lab6 ${service_name} microservice
After=network.target

[Service]
Type=simple
WorkingDirectory=/opt/app/services/${service_name}
EnvironmentFile=/etc/app.env
ExecStart=/opt/venv/bin/python /opt/app/services/${service_name}/main.py
Restart=always
RestartSec=2

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable ${service_name}
systemctl start --no-block ${service_name}
