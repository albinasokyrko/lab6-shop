import logging
from flask import Flask, request, jsonify
from db import get_conn, init_db
from contextlib import contextmanager
import pymysql

logging.basicConfig(level=logging.INFO, format="%(asctime)s [BANK] %(message)s")
app = Flask(__name__)

def read_payment():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return None
    user_id, amount = data.get("user"), data.get("amount")
    if not isinstance(user_id, str) or not 1 <= len(user_id) <= 32:
        return None
    if type(amount) is not int or not 1 <= amount <= 2147483647:
        return None
    return user_id, amount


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


@app.route("/charge", methods=["POST"])
def charge():
    payload = read_payment()
    if payload is None:
        return jsonify({"error": "invalid_user_or_amount"}), 400
    user_id, amount = payload
    with transaction() as cur:
        cur.execute(
            "UPDATE accounts SET balance = balance - %s WHERE user_id = %s AND balance >= %s",
            (amount, user_id, amount),
        )
        if cur.rowcount == 0:
            return jsonify({"error": "insufficient_funds"}), 402
    return jsonify({"status": "charged"}), 200


@app.route("/tx/<tx_id>/prepare", methods=["POST"])
def tx_prepare(tx_id):
    payload = read_payment()
    if payload is None or not 1 <= len(tx_id) <= 64:
        return jsonify({"error": "invalid_request"}), 400
    user_id, amount = payload

    with transaction() as cur:
        cur.execute(
            "INSERT INTO transactions (tx_id, user_id, amount, state) "
            "VALUES (%s, %s, %s, 'INIT') ON DUPLICATE KEY UPDATE tx_id = tx_id",
            (tx_id, user_id, amount),
        )
        cur.execute(
            "SELECT user_id, amount, state FROM transactions WHERE tx_id = %s FOR UPDATE",
            (tx_id,),
        )
        row = cur.fetchone()
        if row["state"] == "ABORTED":
            reason = "already_aborted" if row["amount"] == 0 else "insufficient_funds"
            return jsonify({"vote": "NO", "reason": reason}), 200
        if row["user_id"] != user_id or row["amount"] != amount:
            return jsonify({"error": "transaction_payload_mismatch"}), 409
        if row["state"] in ("PREPARED", "COMMITTED"):
            return jsonify({"vote": "YES"}), 200
        if row["state"] != "INIT":
            raise RuntimeError("Unexpected transaction state")

        cur.execute(
            "UPDATE accounts SET balance = balance - %s WHERE user_id = %s AND balance >= %s",
            (amount, user_id, amount),
        )
        accepted = cur.rowcount == 1
        cur.execute(
            "UPDATE transactions SET state = %s WHERE tx_id = %s",
            ("PREPARED" if accepted else "ABORTED", tx_id),
        )
    if accepted:
        logging.info(f"tx={tx_id} PREPARE -> YES (held {amount} from {user_id})")
        return jsonify({"vote": "YES"}), 200
    logging.info(f"tx={tx_id} PREPARE -> NO (insufficient_funds)")
    return jsonify({"vote": "NO", "reason": "insufficient_funds"}), 200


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
        cur.execute(
            "INSERT INTO transactions (tx_id, user_id, amount, state) "
            "VALUES (%s, '', 0, 'ABORTED') ON DUPLICATE KEY UPDATE tx_id = tx_id",
            (tx_id,),
        )
        cur.execute(
            "SELECT user_id, amount, state FROM transactions WHERE tx_id = %s FOR UPDATE",
            (tx_id,),
        )
        row = cur.fetchone()
        state = row["state"]
        if state == "PREPARED":
            cur.execute(
                "UPDATE accounts SET balance = balance + %s WHERE user_id = %s",
                (row["amount"], row["user_id"]),
            )
            if cur.rowcount != 1:
                raise RuntimeError("Reserved account missing")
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
            cur.execute("SELECT user_id, balance FROM accounts")
            balances = {r["user_id"]: r["balance"] for r in cur.fetchall()}
        return jsonify({"balances": balances}), 200
    finally:
        conn.close()

@app.route("/reset", methods=["POST"])
def reset():
    with transaction() as cur:
        cur.execute("DELETE FROM transactions")
        cur.execute("DELETE FROM accounts")
        cur.executemany("INSERT INTO accounts (user_id, balance) VALUES (%s, %s)", [(f"u{i}", 1500) for i in range(1, 21)])
    return jsonify({"status": "ok"}), 200


if __name__ == "__main__":
    init_db()
    app.run(host="0.0.0.0", port=8082, threaded=True)