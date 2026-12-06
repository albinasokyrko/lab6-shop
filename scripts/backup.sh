#!/bin/bash
source /etc/app.env
BACKUP_FILE="backup_$(date +%Y%m%d_%H%M%S).sql"
mysqldump -h "$DB_HOST" -u "$DB_USER" -p"$DB_PASSWORD" --databases shop warehouse bank > "/tmp/$BACKUP_FILE"
aws s3 cp "/tmp/$BACKUP_FILE" "s3://$S3_BUCKET/backups/$BACKUP_FILE" --region us-east-1
echo "Backup uploaded to s3://$S3_BUCKET/backups/$BACKUP_FILE"