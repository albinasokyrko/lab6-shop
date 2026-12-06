import os
import time
import logging
from flask import Flask, request, jsonify
from db import get_conn, init_db

logging.basicConfig(level=logging.INFO, format="%(asctime)s [WAREHOUSE] %(message)s")
app = Flask(__name__)

@app.route("/reserve", methods=["POST"])
def reserve():
    data = request.get_json()
    product_id = data["product"]
    qty = int(data["qty"])
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            if os.getenv("NAIVE_MODE", "0") == "1":
                cur.execute("SELECT stock, price FROM products WHERE id = %s", (product_id,))
                row = cur.fetchone()
                if not row or row["stock"] < qty:
                    return jsonify({"error": "out_of_stock"}), 409
                time.sleep(0.2)
                cur.execute("UPDATE products SET stock = stock - %s WHERE id = %s", (qty, product_id))
                return jsonify({"status": "reserved", "price": row["price"]}), 200

            cur.execute(
                "UPDATE products SET stock = stock - %s WHERE id = %s AND stock >= %s",
                (qty, product_id, qty),
            )
            if cur.rowcount == 0:
                return jsonify({"error": "out_of_stock"}), 409
            cur.execute("SELECT price FROM products WHERE id = %s", (product_id,))
            return jsonify({"status": "reserved", "price": cur.fetchone()["price"]}), 200
    finally:
        conn.close()

@app.route("/release", methods=["POST"])
def release():
    data = request.get_json()
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("UPDATE products SET stock = stock + %s WHERE id = %s", (int(data["qty"]), data["product"]))
        return jsonify({"status": "released"}), 200
    finally:
        conn.close()

@app.route("/tx/<tx_id>/prepare", methods=["POST"])
def tx_prepare(tx_id):
    data = request.get_json()
    product_id = data["product"]
    qty = int(data["qty"])

    conn = get_conn()
    conn.autocommit(False)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT state FROM transactions WHERE tx_id = %s FOR UPDATE", (tx_id,))
            existing = cur.fetchone()
            if existing:
                conn.commit()
                if existing["state"] in ("PREPARED", "COMMITTED"):
                    return jsonify({"vote": "YES"}), 200
                return jsonify({"vote": "NO", "reason": "already_aborted"}), 200

            cur.execute(
                "UPDATE products SET stock = stock - %s WHERE id = %s AND stock >= %s",
                (qty, product_id, qty),
            )
            if cur.rowcount == 0:
                cur.execute(
                    "INSERT INTO transactions (tx_id, product_id, qty, state) VALUES (%s, %s, %s, 'ABORTED')",
                    (tx_id, product_id, qty),
                )
                conn.commit()
                logging.info(f"tx={tx_id} PREPARE -> NO (out_of_stock)")
                return jsonify({"vote": "NO", "reason": "out_of_stock"}), 200

            cur.execute(
                "INSERT INTO transactions (tx_id, product_id, qty, state) VALUES (%s, %s, %s, 'PREPARED')",
                (tx_id, product_id, qty),
            )
            conn.commit()
            logging.info(f"tx={tx_id} PREPARE -> YES (reserved {qty} of {product_id})")
            return jsonify({"vote": "YES"}), 200
    except Exception as e:
        conn.rollback()
        raise e
    finally:
        conn.close()

@app.route("/tx/<tx_id>/commit", methods=["POST"])
def tx_commit(tx_id):
    conn = get_conn()
    conn.autocommit(False)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT state FROM transactions WHERE tx_id = %s FOR UPDATE", (tx_id,))
            row = cur.fetchone()
            if not row:
                conn.commit()
                return jsonify({"error": "unknown_transaction"}), 404
            if row["state"] == "PREPARED":
                cur.execute("UPDATE transactions SET state = 'COMMITTED' WHERE tx_id = %s", (tx_id,))
                logging.info(f"tx={tx_id} COMMITTED")
            conn.commit()
            cur.execute("SELECT state FROM transactions WHERE tx_id = %s", (tx_id,))
            return jsonify({"state": cur.fetchone()["state"]}), 200
    finally:
        conn.close()

@app.route("/tx/<tx_id>/abort", methods=["POST"])
def tx_abort(tx_id):
    conn = get_conn()
    conn.autocommit(False)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT product_id, qty, state FROM transactions WHERE tx_id = %s FOR UPDATE", (tx_id,))
            row = cur.fetchone()
            if not row:
                cur.execute(
                    "INSERT INTO transactions (tx_id, product_id, qty, state) VALUES (%s, '', 0, 'ABORTED')",
                    (tx_id,),
                )
                conn.commit()
                logging.info(f"tx={tx_id} ABORTED (early abort)")
                return jsonify({"state": "ABORTED"}), 200

            if row["state"] == "PREPARED":
                cur.execute(
                    "UPDATE products SET stock = stock + %s WHERE id = %s",
                    (row["qty"], row["product_id"]),
                )
                cur.execute("UPDATE transactions SET state = 'ABORTED' WHERE tx_id = %s", (tx_id,))
                logging.info(f"tx={tx_id} ABORTED (released {row['qty']} of {row['product_id']})")

            conn.commit()
            cur.execute("SELECT state FROM transactions WHERE tx_id = %s", (tx_id,))
            return jsonify({"state": cur.fetchone()["state"]}), 200
    finally:
        conn.close()

@app.route("/tx/<tx_id>", methods=["GET"])
def tx_status(tx_id):
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT state FROM transactions WHERE tx_id = %s", (tx_id,))
            row = cur.fetchone()
        if not row:
            return jsonify({"error": "unknown_transaction"}), 404
        return jsonify({"state": row["state"]}), 200
    finally:
        conn.close()

@app.route("/state", methods=["GET"])
def state():
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT id, stock FROM products")
            stock = {r["id"]: r["stock"] for r in cur.fetchall()}
        return jsonify({"stock": stock}), 200
    finally:
        conn.close()

@app.route("/reset", methods=["POST"])
def reset():
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM transactions")
            cur.execute("DELETE FROM products")
            cur.execute("INSERT INTO products (id, name, price, stock) VALUES ('p1', 'Зарядна станція', 1000, 10)")
        return jsonify({"status": "ok"}), 200
    finally:
        conn.close()

if __name__ == "__main__":
    init_db()
    app.run(host="0.0.0.0", port=8081, threaded=True)