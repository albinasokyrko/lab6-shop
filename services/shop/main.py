import os
import json
import uuid
import requests
import boto3
from flask import Flask, request, jsonify
from db import get_conn, init_db

app = Flask(__name__)

WAREHOUSE_URL = os.getenv("WAREHOUSE_URL", "http://127.0.0.1:8081")
BANK_URL = os.getenv("BANK_URL", "http://127.0.0.1:8082")
S3_BUCKET = os.getenv("S3_BUCKET", "")

def save_receipt(order_data: dict):
    key = f"receipts/{order_data['order_id']}.json"
    body = json.dumps(order_data, ensure_ascii=False, indent=2)
    if S3_BUCKET:
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.put_object(Bucket=S3_BUCKET, Key=key, Body=body.encode("utf-8"), ContentType="application/json")
    else:
        os.makedirs("local_receipts", exist_ok=True)
        with open(f"local_receipts/{order_data['order_id']}.json", "w", encoding="utf-8") as f:
            f.write(body)

@app.route("/orders", methods=["POST"])
def create_order():
    data = request.get_json()
    user_id = data["user"]
    product_id = data["product"]
    qty = int(data.get("qty", 1))
    order_id = str(uuid.uuid4())[:8]

    conn = get_conn()
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO orders (order_id, user_id, product_id, qty, total_price, status) VALUES (%s, %s, %s, %s, 0, 'PENDING')",
            (order_id, user_id, product_id, qty),
        )
    conn.close()

    try:
        w_resp = requests.post(f"{WAREHOUSE_URL}/reserve", json={"product": product_id, "qty": qty}, timeout=3)
    except requests.RequestException:
        _set_order_status(order_id, "FAILED", 0)
        return jsonify({"error": "service_unavailable"}), 503

    if w_resp.status_code == 409:
        _set_order_status(order_id, "FAILED", 0)
        return jsonify({"error": "out_of_stock"}), 409

    total_price = w_resp.json()["price"] * qty

    try:
        b_resp = requests.post(f"{BANK_URL}/charge", json={"user": user_id, "amount": total_price}, timeout=3)
    except requests.RequestException:
        requests.post(f"{WAREHOUSE_URL}/release", json={"product": product_id, "qty": qty}, timeout=3)
        _set_order_status(order_id, "FAILED", total_price)
        return jsonify({"error": "service_unavailable"}), 503

    if b_resp.status_code == 402:
        requests.post(f"{WAREHOUSE_URL}/release", json={"product": product_id, "qty": qty}, timeout=3)
        _set_order_status(order_id, "FAILED", total_price)
        return jsonify({"error": "insufficient_funds"}), 402

    _set_order_status(order_id, "CONFIRMED", total_price)
    save_receipt({
        "order_id": order_id,
        "user": user_id,
        "product": product_id,
        "qty": qty,
        "total_price": total_price,
        "status": "CONFIRMED",
    })
    return jsonify({"order_id": order_id, "status": "CONFIRMED"}), 201

def _set_order_status(order_id: str, status: str, total_price: int):
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE orders SET status = %s, total_price = %s WHERE order_id = %s",
                (status, total_price, order_id),
            )
    finally:
        conn.close()

@app.route("/orders/<order_id>", methods=["GET"])
def get_order(order_id):
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT order_id, user_id AS user, product_id AS product, qty, status FROM orders WHERE order_id = %s", (order_id,))
            row = cur.fetchone()
        if not row:
            return jsonify({"error": "not_found"}), 404
        return jsonify(row), 200
    finally:
        conn.close()

@app.route("/state", methods=["GET"])
def get_state():
    stock = requests.get(f"{WAREHOUSE_URL}/state", timeout=3).json()["stock"]
    balances = requests.get(f"{BANK_URL}/state", timeout=3).json()["balances"]
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT status, COUNT(*) AS cnt FROM orders GROUP BY status")
            counts = {"CONFIRMED": 0, "FAILED": 0, "PENDING": 0}
            for r in cur.fetchall():
                counts[r["status"]] = r["cnt"]
    finally:
        conn.close()
    return jsonify({"stock": stock, "balances": balances, "orders": counts}), 200

@app.route("/admin/reset", methods=["POST"])
def admin_reset():
    requests.post(f"{WAREHOUSE_URL}/reset", timeout=3)
    requests.post(f"{BANK_URL}/reset", timeout=3)
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM orders")
    finally:
        conn.close()
    return jsonify({"status": "ok"}), 200

if __name__ == "__main__":
    init_db()
    app.run(host="0.0.0.0", port=8080, threaded=True)