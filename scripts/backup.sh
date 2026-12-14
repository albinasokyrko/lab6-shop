#!/bin/bash
set -euo pipefail
umask 077
source /etc/app.env

case "$DB_USER" in
    shop_user) SCHEMA=shop ;;
    warehouse_user) SCHEMA=warehouse ;;
    bank_user) SCHEMA=bank ;;
    *) echo "Unexpected database user" >&2; exit 1 ;;
esac

# Emit only the local schema's SQL dump to stdout.
# The administrator's demo.py collects all three dumps.
MYSQL_PWD="$DB_PASSWORD" mysqldump \
    -h "$DB_HOST" -P "${DB_PORT:-3306}" -u "$DB_USER" \
    --single-transaction --quick --skip-lock-tables --no-tablespaces \
    --databases "$SCHEMA"
