import os
import json
import uuid
import time
import threading
import logging
import requests
import boto3
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from flask import Flask, request, jsonify
from db import get_conn, init_db

logging.basicConfig(level=logging.INFO, format="%(asctime)s [SHOP] %(message)s")
app = Flask(__name__)

WAREHOUSE_URL = os.getenv("WAREHOUSE_URL", "http://127.0.0.1:8081")
BANK_URL = os.getenv("BANK_URL", "http://127.0.0.1:8082")
S3_BUCKET = os.getenv("S3_BUCKET", "")
UNIT_PRICE = 1000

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


def order_input():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return None
    user = data.get("user")
    product = data.get("product")
    qty = data.get("qty", 1)
    if (not isinstance(user, str) or not 1 <= len(user) <= 32
            or not isinstance(product, str) or not 1 <= len(product) <= 32
            or type(qty) is not int or not 1 <= qty <= 2147483):
        return None
    return user, product, qty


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

def ensure_receipt(order_data):
    try:
        save_receipt(order_data)
    except Exception:
        logging.exception("Receipt write failed for order %s; will retry", order_data["order_id"])


def recover_receipts():
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("""SELECT o.order_id, o.user_id AS user,
                o.product_id AS product, o.qty, o.total_price, o.status, t.tx_id
                FROM orders o LEFT JOIN tx_log t ON t.order_id = o.order_id
                WHERE o.status = 'CONFIRMED'""")
            rows = cur.fetchall()
    finally:
        conn.close()
    from botocore.exceptions import ClientError
    s3 = boto3.client("s3", region_name="us-east-1") if S3_BUCKET else None
    for row in rows:
        if row["tx_id"] is None:
            row.pop("tx_id")
        key = f"receipts/{row['order_id']}.json"
        if s3:
            try:
                s3.head_object(Bucket=S3_BUCKET, Key=key)
                continue
            except ClientError as exc:
                if exc.response["Error"]["Code"] not in ("404", "NoSuchKey", "NotFound"):
                    raise
        elif os.path.isfile(os.path.join("local_receipts", row["order_id"] + ".json")):
            continue
        ensure_receipt(row)


def deliver_decision(tx_id: str, decision: str):
    """Надсилає рішення (commit/abort) обом учасникам і позначає підтвердження в tx_log."""
    action = "commit" if decision == "COMMIT" else "abort"
    expected = "COMMITTED" if decision == "COMMIT" else "ABORTED"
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
                    if r.status_code == 200 and r.json().get("state") == expected:
                        cur.execute("UPDATE tx_log SET warehouse_ack = TRUE WHERE tx_id = %s", (tx_id,))
                        logging.info(f"tx={tx_id} Warehouse ACK {decision}")
                except requests.RequestException:
                    logging.warning(f"tx={tx_id} Warehouse unreachable for {decision}, will retry")

            if not row["bank_ack"]:
                try:
                    r = requests.post(f"{BANK_URL}/tx/{tx_id}/{action}", timeout=3)
                    if r.status_code == 200 and r.json().get("state") == expected:
                        cur.execute("UPDATE tx_log SET bank_ack = TRUE WHERE tx_id = %s", (tx_id,))
                        logging.info(f"tx={tx_id} Bank ACK {decision}")
                except requests.RequestException:
                    logging.warning(f"tx={tx_id} Bank unreachable for {decision}, will retry")
    finally:
        conn.close()

def recover_started():
    """Виконується до початку приймання HTTP-запитів."""
    with transaction() as cur:
        cur.execute("SELECT tx_id, order_id FROM tx_log WHERE decision = 'STARTED' FOR UPDATE")
        for row in cur.fetchall():
            logging.info(f"[RECOVERY] tx={row['tx_id']} was STARTED -> forcing ABORT")
            cur.execute("UPDATE tx_log SET decision = 'ABORT' WHERE tx_id = %s", (row['tx_id'],))
            cur.execute("UPDATE orders SET status = 'FAILED' WHERE order_id = %s", (row['order_id'],))


def recovery_and_retry_worker():
    """Повторна доставка остаточних рішень кожні 5 с."""
    while True:
        try:
            conn = get_conn()
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT tx_id, decision FROM tx_log WHERE decision IN ('COMMIT', 'ABORT') AND (warehouse_ack = FALSE OR bank_ack = FALSE)"
                    )
                    pending_deliveries = cur.fetchall()
            finally:
                conn.close()

            for r in pending_deliveries:
                deliver_decision(r["tx_id"], r["decision"])
        except Exception as e:
            logging.error(f"Retry worker error: {e}")
        try:
            recover_receipts()
        except Exception:
            logging.exception("Receipt recovery failed; will retry")
        time.sleep(5)

@app.route("/orders", methods=["POST"])
def create_order():
    if os.getenv("MODE", "2PC") == "LEVEL1":
        return create_order_level1()

    values = order_input()
    if values is None:
        return jsonify({"error": "invalid_order"}), 400
    user_id, product_id, qty = values
    total_price = UNIT_PRICE * qty

    order_id = uuid.uuid4().hex
    tx_id = f"tx-{order_id}"

    with transaction() as cur:
        cur.execute(
            "INSERT INTO orders (order_id, user_id, product_id, qty, total_price, status) VALUES (%s, %s, %s, %s, %s, 'PENDING')",
            (order_id, user_id, product_id, qty, total_price),
        )
        cur.execute(
            "INSERT INTO tx_log (tx_id, order_id, decision) VALUES (%s, %s, 'STARTED')",
            (tx_id, order_id),
        )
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

    all_yes = (w_res.get("vote") == "YES") and (b_res.get("vote") == "YES")
    delay = int(os.getenv("DECISION_DELAY", "0"))
    if all_yes and delay > 0:
        logging.info(f"tx={tx_id} sleeping DECISION_DELAY={delay}s before decision...")
        time.sleep(delay)

    decision = "COMMIT" if all_yes else "ABORT"
    order_status = "CONFIRMED" if all_yes else "FAILED"

    with transaction() as cur:
        cur.execute("UPDATE tx_log SET decision = %s WHERE tx_id = %s", (decision, tx_id))
        cur.execute("UPDATE orders SET status = %s WHERE order_id = %s", (order_status, order_id))
    logging.info(f"tx={tx_id} DECISION={decision} (w={w_res}, b={b_res})")

    try:
        deliver_decision(tx_id, decision)
    except Exception:
        logging.exception("Decision delivery failed; will retry")

    if all_yes:
        ensure_receipt({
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
    values = order_input()
    if values is None:
        return jsonify({"error": "invalid_order"}), 400
    user_id, product_id, qty = values
    order_id = uuid.uuid4().hex
    try:
        w_resp = requests.post(f"{WAREHOUSE_URL}/reserve", json={"product": product_id, "qty": qty}, timeout=10)
    except requests.RequestException:
        return jsonify({"error": "service_unavailable"}), 503
    if w_resp.status_code == 409:
        return jsonify({"error": "out_of_stock"}), 409
    try:
        w_resp.raise_for_status()
        total_price = w_resp.json()["price"] * qty
        b_resp = requests.post(f"{BANK_URL}/charge", json={"user": user_id, "amount": total_price}, timeout=10)
    except (requests.RequestException, KeyError, ValueError):
        logging.exception("LEVEL1 outcome uncertain; use 2PC for crash recovery")
        return jsonify({"error": "service_unavailable"}), 503
    if b_resp.status_code == 402:
        try:
            requests.post(f"{WAREHOUSE_URL}/release", json={"product": product_id, "qty": qty}, timeout=10).raise_for_status()
        except requests.RequestException:
            return jsonify({"error": "service_unavailable"}), 503
        return jsonify({"error": "insufficient_funds"}), 402
    if b_resp.status_code >= 300:
        return jsonify({"error": "service_unavailable"}), 503
    with transaction() as cur:
        cur.execute(
            "INSERT INTO orders (order_id, user_id, product_id, qty, total_price, status) VALUES (%s, %s, %s, %s, %s, 'CONFIRMED')",
            (order_id, user_id, product_id, qty, total_price),
        )
    ensure_receipt({"order_id": order_id, "user": user_id, "product": product_id, "qty": qty, "total_price": total_price, "status": "CONFIRMED"})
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
    try:
        w = requests.get(f"{WAREHOUSE_URL}/state", timeout=3)
        b = requests.get(f"{BANK_URL}/state", timeout=3)
        w.raise_for_status()
        b.raise_for_status()
        stock = w.json()["stock"]
        balances = b.json()["balances"]
    except (requests.RequestException, ValueError, KeyError):
        return jsonify({"error": "service_unavailable"}), 503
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
    try:
        requests.post(f"{WAREHOUSE_URL}/reset", timeout=3).raise_for_status()
        requests.post(f"{BANK_URL}/reset", timeout=3).raise_for_status()
    except requests.RequestException:
        return jsonify({"error": "service_unavailable"}), 503
    with transaction() as cur:
        cur.execute("DELETE FROM tx_log")
        cur.execute("DELETE FROM orders")
    return jsonify({"status": "ok"}), 200

if __name__ == "__main__":
    init_db()
    recover_started()
    threading.Thread(target=recovery_and_retry_worker, daemon=True).start()
    app.run(host="0.0.0.0", port=8080, threaded=True)