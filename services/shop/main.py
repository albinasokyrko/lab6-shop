import os
import json
import uuid
import time
import threading
import logging
import requests
import boto3
from concurrent.futures import ThreadPoolExecutor
from flask import Flask, request, jsonify
from db import get_conn, init_db

logging.basicConfig(level=logging.INFO, format="%(asctime)s [SHOP] %(message)s")
app = Flask(__name__)

WAREHOUSE_URL = os.getenv("WAREHOUSE_URL", "http://127.0.0.1:8081")
BANK_URL = os.getenv("BANK_URL", "http://127.0.0.1:8082")
S3_BUCKET = os.getenv("S3_BUCKET", "")
UNIT_PRICE = 1000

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

def deliver_decision(tx_id: str, decision: str):
    """Надсилає рішення (commit/abort) обом учасникам і позначає підтвердження в tx_log."""
    action = "commit" if decision == "COMMIT" else "abort"
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT warehouse_ack, bank_ack FROM tx_log WHERE tx_id = %s", (tx_id,))
            row = cur.fetchone()
            if not row:
                return

            if not row["warehouse_ack"]:
                try:
                    r = requests.post(f"{WAREHOUSE_URL}/tx/{tx_id}/{action}", timeout=10)
                    if r.status_code == 200:
                        cur.execute("UPDATE tx_log SET warehouse_ack = TRUE WHERE tx_id = %s", (tx_id,))
                        logging.info(f"tx={tx_id} Warehouse ACK {decision}")
                except requests.RequestException:
                    logging.warning(f"tx={tx_id} Warehouse unreachable for {decision}, will retry")

            if not row["bank_ack"]:
                try:
                    r = requests.post(f"{BANK_URL}/tx/{tx_id}/{action}", timeout=3)
                    if r.status_code == 200:
                        cur.execute("UPDATE tx_log SET bank_ack = TRUE WHERE tx_id = %s", (tx_id,))
                        logging.info(f"tx={tx_id} Bank ACK {decision}")
                except requests.RequestException:
                    logging.warning(f"tx={tx_id} Bank unreachable for {decision}, will retry")
    finally:
        conn.close()

def recovery_and_retry_worker():
    """Відновлення після перезапуску координатора + повторна доставка рішення кожні 5 с."""
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT tx_id, order_id FROM tx_log WHERE decision = 'STARTED'")
            started_rows = cur.fetchall()
            for r in started_rows:
                logging.info(f"[RECOVERY] tx={r['tx_id']} was STARTED -> forcing ABORT")
                cur.execute("UPDATE tx_log SET decision = 'ABORT' WHERE tx_id = %s", (r["tx_id"],))
                cur.execute("UPDATE orders SET status = 'FAILED' WHERE order_id = %s", (r["order_id"],))
    finally:
        conn.close()

    while True:
        try:
            conn = get_conn()
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT tx_id, decision FROM tx_log WHERE decision IN ('COMMIT', 'ABORT') AND (warehouse_ack = FALSE OR bank_ack = FALSE)"
                )
                pending_deliveries = cur.fetchall()
            conn.close()

            for r in pending_deliveries:
                deliver_decision(r["tx_id"], r["decision"])
        except Exception as e:
            logging.error(f"Retry worker error: {e}")
        time.sleep(5)

@app.route("/orders", methods=["POST"])
def create_order():
    if os.getenv("MODE", "2PC") == "LEVEL1":
        return create_order_level1()

    data = request.get_json()
    user_id = data["user"]
    product_id = data["product"]
    qty = int(data.get("qty", 1))
    total_price = UNIT_PRICE * qty

    order_id = str(uuid.uuid4())[:8]
    tx_id = f"tx-{order_id}"

    conn = get_conn()
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO orders (order_id, user_id, product_id, qty, total_price, status) VALUES (%s, %s, %s, %s, %s, 'PENDING')",
            (order_id, user_id, product_id, qty, total_price),
        )
        cur.execute(
            "INSERT INTO tx_log (tx_id, order_id, decision) VALUES (%s, %s, 'STARTED')",
            (tx_id, order_id),
        )
    conn.close()
    logging.info(f"tx={tx_id} STARTED for user={user_id}, product={product_id}, qty={qty}")

    def call_prepare(url, payload):
        try:
            r = requests.post(url, json=payload, timeout=10)
            if r.status_code == 200:
                return r.json()
            return {"vote": "ERROR"}
        except requests.RequestException:
            return {"vote": "UNREACHABLE"}

    with ThreadPoolExecutor(max_workers=2) as pool:
        f_w = pool.submit(call_prepare, f"{WAREHOUSE_URL}/tx/{tx_id}/prepare", {"product": product_id, "qty": qty})
        f_b = pool.submit(call_prepare, f"{BANK_URL}/tx/{tx_id}/prepare", {"user": user_id, "amount": total_price})
        w_res = f_w.result()
        b_res = f_b.result()

    delay = int(os.getenv("DECISION_DELAY", "0"))
    if delay > 0:
        logging.info(f"tx={tx_id} sleeping DECISION_DELAY={delay}s before decision...")
        time.sleep(delay)

    all_yes = (w_res.get("vote") == "YES") and (b_res.get("vote") == "YES")
    decision = "COMMIT" if all_yes else "ABORT"
    order_status = "CONFIRMED" if all_yes else "FAILED"

    conn = get_conn()
    with conn.cursor() as cur:
        cur.execute("UPDATE tx_log SET decision = %s WHERE tx_id = %s", (decision, tx_id))
        cur.execute("UPDATE orders SET status = %s WHERE order_id = %s", (order_status, order_id))
    conn.close()
    logging.info(f"tx={tx_id} DECISION={decision} (w={w_res}, b={b_res})")

    deliver_decision(tx_id, decision)

    if all_yes:
        save_receipt({
            "order_id": order_id,
            "tx_id": tx_id,
            "user": user_id,
            "product": product_id,
            "qty": qty,
            "total_price": total_price,
            "status": "CONFIRMED",
        })
        return jsonify({"order_id": order_id, "tx_id": tx_id, "status": "CONFIRMED"}), 201

    if "UNREACHABLE" in (w_res.get("vote"), b_res.get("vote")) or "ERROR" in (w_res.get("vote"), b_res.get("vote")):
        return jsonify({"error": "service_unavailable"}), 503
    if w_res.get("reason") == "out_of_stock":
        return jsonify({"error": "out_of_stock"}), 409
    return jsonify({"error": "insufficient_funds"}), 402

def create_order_level1():
    """Спрощений потік Рівня 1 для порівняння часу виконання в сценарії 2.6."""
    data = request.get_json()
    user_id, product_id, qty = data["user"], data["product"], int(data.get("qty", 1))
    order_id = str(uuid.uuid4())[:8]
    w_resp = requests.post(f"{WAREHOUSE_URL}/reserve", json={"product": product_id, "qty": qty}, timeout=10)
    if w_resp.status_code == 409:
        return jsonify({"error": "out_of_stock"}), 409
    total_price = w_resp.json()["price"] * qty
    b_resp = requests.post(f"{BANK_URL}/charge", json={"user": user_id, "amount": total_price}, timeout=10)
    if b_resp.status_code == 402:
        requests.post(f"{WAREHOUSE_URL}/release", json={"product": product_id, "qty": qty}, timeout=10)
        return jsonify({"error": "insufficient_funds"}), 402
    conn = get_conn()
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO orders (order_id, user_id, product_id, qty, total_price, status) VALUES (%s, %s, %s, %s, %s, 'CONFIRMED')",
            (order_id, user_id, product_id, qty, total_price),
        )
    conn.close()
    save_receipt({"order_id": order_id, "user": user_id, "product": product_id, "qty": qty, "total_price": total_price, "status": "CONFIRMED"})
    return jsonify({"order_id": order_id, "status": "CONFIRMED"}), 201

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

@app.route("/tx_log", methods=["GET"])
def get_tx_log():
    """Допоміжний ендпоінт для швидкого перегляду журналу координатора під час звітів 2.1-2.5."""
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM tx_log")
            rows = cur.fetchall()
        return jsonify(rows), 200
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
            cur.execute("DELETE FROM tx_log")
            cur.execute("DELETE FROM orders")
    finally:
        conn.close()
    return jsonify({"status": "ok"}), 200

if __name__ == "__main__":
    init_db()
    threading.Thread(target=recovery_and_retry_worker, daemon=True).start()
    app.run(host="0.0.0.0", port=8080, threaded=True)