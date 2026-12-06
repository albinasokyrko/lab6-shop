import os
import pymysql

DB_CONFIG = {
    "host": os.getenv("DB_HOST", "127.0.0.1"),
    "port": int(os.getenv("DB_PORT", "3306")),
    "user": os.getenv("DB_USER", "root"),
    "password": os.getenv("DB_PASSWORD", "root"),
    "autocommit": True,
    "cursorclass": pymysql.cursors.DictCursor,
}

def get_conn(use_db=True):
    cfg = DB_CONFIG.copy()
    if use_db:
        cfg["database"] = "shop"
    return pymysql.connect(**cfg)

def init_db():
    conn = get_conn(use_db=False)
    with conn.cursor() as cur:
        cur.execute("CREATE DATABASE IF NOT EXISTS shop;")
    conn.close()

    conn = get_conn(use_db=True)
    with conn.cursor() as cur:
        cur.execute("""
            CREATE TABLE IF NOT EXISTS orders (
                order_id VARCHAR(64) PRIMARY KEY,
                user_id VARCHAR(32) NOT NULL,
                product_id VARCHAR(32) NOT NULL,
                qty INT NOT NULL,
                total_price INT NOT NULL,
                status VARCHAR(20) NOT NULL
            );
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS tx_log (
                tx_id VARCHAR(64) PRIMARY KEY,
                order_id VARCHAR(64) NOT NULL,
                decision VARCHAR(20) NOT NULL,
                warehouse_ack BOOLEAN DEFAULT FALSE,
                bank_ack BOOLEAN DEFAULT FALSE
            );
        """)
    conn.close()