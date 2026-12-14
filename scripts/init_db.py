import base64
import json
import os
from pathlib import Path
import subprocess
import sys
import time

REMOTE = r'''
import time
import sys

for attempt in range(120):
    try:
        import pymysql
        break
    except ImportError:
        time.sleep(5)
else:
    print("PyMySQL not available on Shop EC2", file=sys.stderr)
    sys.exit(2)

for attempt in range(60):
    try:
        conn = pymysql.connect(
            host=CONFIG["host"], user="admin",
            password=CONFIG["admin_password"], autocommit=True,
            connect_timeout=5,
        )
        break
    except pymysql.MySQLError:
        time.sleep(5)
else:
    print("Cannot connect to RDS as administrator", file=sys.stderr)
    sys.exit(3)

try:
    with conn.cursor() as cur:
        for schema in ("shop", "warehouse", "bank"):
            account = schema + "_user"
            password = CONFIG["users"][schema]
            cur.execute(f"CREATE DATABASE IF NOT EXISTS `{schema}`")
            cur.execute("CREATE USER IF NOT EXISTS %s@'%%' IDENTIFIED BY %s",
                        (account, password))
            cur.execute("ALTER USER %s@'%%' IDENTIFIED BY %s",
                        (account, password))
            cur.execute("REVOKE ALL PRIVILEGES, GRANT OPTION FROM %s@'%%'",
                        (account,))
            cur.execute(f"GRANT ALL PRIVILEGES ON `{schema}`.* TO %s@'%%'",
                        (account,))
    print("Database schemas and scoped users initialized.")
except pymysql.MySQLError as exc:
    print(f"Database initialization failed (MySQL code {exc.args[0]})",
          file=sys.stderr)
    sys.exit(4)
finally:
    conn.close()
'''


def main():
    key = Path(os.environ["LAB6_SSH_KEY"]).expanduser().resolve()
    if not key.is_file():
        sys.exit("SSH private key not found; check ssh_private_key_path.")
    config = json.loads(os.environ["LAB6_DB_CONFIG"])
    encoded = base64.b64encode(json.dumps(config).encode()).decode()
    payload = ("import base64, json\n"
               f"CONFIG = json.loads(base64.b64decode({encoded!r}))\n"
               + REMOTE)
    command = ["ssh", "-T", "-i", str(key), "-o", "BatchMode=yes",
               "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=10",
               "-o", "StrictHostKeyChecking=accept-new",
               f"ec2-user@{os.environ['LAB6_SHOP_IP']}",
               "bash", "-c",
                "'until test -x /opt/venv/bin/python; do sleep 5; done; exec /opt/venv/bin/python -'"]
    for attempt in range(60):
        result = subprocess.run(command, input=payload, text=True)
        if result.returncode == 0:
            return
        if result.returncode != 255:
            sys.exit(result.returncode)
        time.sleep(5)
    sys.exit("SSH connection failed; check key, public IP and Security Group.")


if __name__ == "__main__":
    main()
