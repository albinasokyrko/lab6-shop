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
        cfg["database"] = "bank"
    return pymysql.connect(**cfg)

def init_db():
    conn = get_conn(use_db=False)
    with conn.cursor() as cur:
        cur.execute("CREATE DATABASE IF NOT EXISTS bank;")
    conn.close()

    conn = get_conn(use_db=True)
    with conn.cursor() as cur:
        cur.execute("""
            CREATE TABLE IF NOT EXISTS accounts (
                user_id VARCHAR(32) PRIMARY KEY,
                balance INT NOT NULL
            );
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS transactions (
                tx_id VARCHAR(64) PRIMARY KEY,
                user_id VARCHAR(32) NOT NULL,
                amount INT NOT NULL,
                state VARCHAR(20) NOT NULL
            );
        """)
    conn.close()