import os
import time
import logging
from flask import Flask, request, jsonify
from db import get_conn, init_db
from contextlib import contextmanager
import pymysql

logging.basicConfig(level=logging.INFO, format="%(asctime)s [WAREHOUSE] %(message)s")
app = Flask(__name__)

def read_product():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return None
    product_id, qty = data.get("product"), data.get("qty")
    if not isinstance(product_id, str) or not 1 <= len(product_id) <= 32:
        return None
    if type(qty) is not int or not 1 <= qty <= 2147483647:
        return None
    return product_id, qty


@contextmanager
def transaction():
    conn = get_conn()
    try:
        conn.begin()
        with conn.cursor() as cur:
            yield cur
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@app.errorhandler(pymysql.MySQLError)
def database_error(exc):
    logging.exception("Database operation failed")
    return jsonify({"error": "service_unavailable"}), 503


@app.route("/reserve", methods=["POST"])
def reserve():
    payload = read_product()
    if payload is None:
        return jsonify({"error": "invalid_product_or_quantity"}), 400
    product_id, qty = payload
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
    payload = read_product()
    if payload is None:
        return jsonify({"error": "invalid_product_or_quantity"}), 400
    product_id, qty = payload
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("UPDATE products SET stock = stock + %s WHERE id = %s", (qty, product_id))
            if cur.rowcount == 0:
                return jsonify({"error": "unknown_product"}), 404
        return jsonify({"status": "released"}), 200
    finally:
        conn.close()

@app.route("/tx/<tx_id>/prepare", methods=["POST"])
def tx_prepare(tx_id):
    payload = read_product()
    if payload is None or not 1 <= len(tx_id) <= 64:
        return jsonify({"error": "invalid_request"}), 400
    product_id, qty = payload

    # Claim the unique transaction ID before touching stock.
    # INIT is transient: it is never committed to the database.
    with transaction() as cur:
        cur.execute(
            "INSERT INTO transactions (tx_id, product_id, qty, state) "
            "VALUES (%s, %s, %s, 'INIT') ON DUPLICATE KEY UPDATE tx_id = tx_id",
            (tx_id, product_id, qty),
        )
        cur.execute(
            "SELECT product_id, qty, state FROM transactions WHERE tx_id = %s FOR UPDATE",
            (tx_id,),
        )
        row = cur.fetchone()
        if row["state"] == "ABORTED":
            reason = "already_aborted" if row["qty"] == 0 else "out_of_stock"
            return jsonify({"vote": "NO", "reason": reason}), 200
        if row["product_id"] != product_id or row["qty"] != qty:
            return jsonify({"error": "transaction_payload_mismatch"}), 409
        if row["state"] in ("PREPARED", "COMMITTED"):
            return jsonify({"vote": "YES"}), 200
        if row["state"] != "INIT":
            raise RuntimeError("Unexpected transaction state")

        cur.execute(
            "UPDATE products SET stock = stock - %s WHERE id = %s AND stock >= %s",
            (qty, product_id, qty),
        )
        accepted = cur.rowcount == 1
        cur.execute(
            "UPDATE transactions SET state = %s WHERE tx_id = %s",
            ("PREPARED" if accepted else "ABORTED", tx_id),
        )
    if accepted:
        logging.info(f"tx={tx_id} PREPARE -> YES (reserved {qty} of {product_id})")
        return jsonify({"vote": "YES"}), 200
    logging.info(f"tx={tx_id} PREPARE -> NO (out_of_stock)")
    return jsonify({"vote": "NO", "reason": "out_of_stock"}), 200


@app.route("/tx/<tx_id>/commit", methods=["POST"])
def tx_commit(tx_id):
    with transaction() as cur:
        cur.execute("SELECT state FROM transactions WHERE tx_id = %s FOR UPDATE", (tx_id,))
        row = cur.fetchone()
        if not row:
            return jsonify({"error": "unknown_transaction"}), 404
        state = row["state"]
        if state == "PREPARED":
            cur.execute("UPDATE transactions SET state = 'COMMITTED' WHERE tx_id = %s", (tx_id,))
            state = "COMMITTED"
    logging.info(f"tx={tx_id} COMMIT -> {state}")
    return jsonify({"state": state}), 200


@app.route("/tx/<tx_id>/abort", methods=["POST"])
def tx_abort(tx_id):
    if not 1 <= len(tx_id) <= 64:
        return jsonify({"error": "invalid_request"}), 400
    with transaction() as cur:
        # A durable early-abort marker rejects any later PREPARE.
        cur.execute(
            "INSERT INTO transactions (tx_id, product_id, qty, state) "
            "VALUES (%s, '', 0, 'ABORTED') ON DUPLICATE KEY UPDATE tx_id = tx_id",
            (tx_id,),
        )
        cur.execute(
            "SELECT product_id, qty, state FROM transactions WHERE tx_id = %s FOR UPDATE",
            (tx_id,),
        )
        row = cur.fetchone()
        state = row["state"]
        if state == "PREPARED":
            cur.execute(
                "UPDATE products SET stock = stock + %s WHERE id = %s",
                (row["qty"], row["product_id"]),
            )
            if cur.rowcount != 1:
                raise RuntimeError("Reserved product missing")
            cur.execute("UPDATE transactions SET state = 'ABORTED' WHERE tx_id = %s", (tx_id,))
            state = "ABORTED"
    logging.info(f"tx={tx_id} ABORT -> {state}")
    return jsonify({"state": state}), 200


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
    # Administrative test operation: run only when no requests are in flight.
    with transaction() as cur:
        cur.execute("DELETE FROM transactions")
        cur.execute("DELETE FROM products")
        cur.execute("INSERT INTO products (id, name, price, stock) VALUES ('p1', 'Зарядна станція', 1000, 10)")
    return jsonify({"status": "ok"}), 200


if __name__ == "__main__":
    init_db()
    app.run(host="0.0.0.0", port=8081, threaded=True)