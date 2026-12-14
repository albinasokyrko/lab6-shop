import os
import pymysql

DB_CONFIG = {
    "host": os.getenv("DB_HOST", "127.0.0.1"),
    "port": int(os.getenv("DB_PORT", "3306")),
    "user": os.environ["DB_USER"],
    "password": os.environ["DB_PASSWORD"],
    "database": "warehouse",
    "autocommit": True,
    "cursorclass": pymysql.cursors.DictCursor,
}


def get_conn():
    return pymysql.connect(**DB_CONFIG)


def init_db():
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS products (
                    id VARCHAR(32) PRIMARY KEY,
                    name VARCHAR(100) NOT NULL,
                    price INT NOT NULL,
                    stock INT NOT NULL
                );
            """)

            cur.execute("""
                CREATE TABLE IF NOT EXISTS transactions (
                    tx_id VARCHAR(64) PRIMARY KEY,
                    product_id VARCHAR(32) NOT NULL,
                    qty INT NOT NULL,
                    state VARCHAR(20) NOT NULL
                );
            """)
    finally:
        conn.close()