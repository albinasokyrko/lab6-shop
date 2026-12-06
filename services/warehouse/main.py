import os
import time
from flask import Flask, request, jsonify
from db import get_conn, init_db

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
            price = cur.fetchone()["price"]
            return jsonify({"status": "reserved", "price": price}), 200
    finally:
        conn.close()

@app.route("/release", methods=["POST"])
def release():
    data = request.get_json()
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE products SET stock = stock + %s WHERE id = %s",
                (int(data["qty"]), data["product"]),
            )
        return jsonify({"status": "released"}), 200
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
            cur.execute("DELETE FROM products")
            cur.execute(
                "INSERT INTO products (id, name, price, stock) VALUES ('p1', 'Зарядна станція', 1000, 10)"
            )
        return jsonify({"status": "ok"}), 200
    finally:
        conn.close()

if __name__ == "__main__":
    init_db()
    app.run(host="0.0.0.0", port=8081, threaded=True)