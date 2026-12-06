import logging
from flask import Flask, request, jsonify
from db import get_conn, init_db

logging.basicConfig(level=logging.INFO, format="%(asctime)s [BANK] %(message)s")
app = Flask(__name__)


@app.route("/charge", methods=["POST"])
def charge():
    data = request.get_json()
    user_id = data["user"]
    amount = int(data["amount"])
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE accounts SET balance = balance - %s WHERE user_id = %s AND balance >= %s",
                (amount, user_id, amount),
            )
            if cur.rowcount == 0:
                return jsonify({"error": "insufficient_funds"}), 402
        return jsonify({"status": "charged"}), 200
    finally:
        conn.close()

@app.route("/tx/<tx_id>/prepare", methods=["POST"])
def tx_prepare(tx_id):
    data = request.get_json()
    user_id = data["user"]
    amount = int(data["amount"])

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
                "UPDATE accounts SET balance = balance - %s WHERE user_id = %s AND balance >= %s",
                (amount, user_id, amount),
            )
            if cur.rowcount == 0:
                cur.execute(
                    "INSERT INTO transactions (tx_id, user_id, amount, state) VALUES (%s, %s, %s, 'ABORTED')",
                    (tx_id, user_id, amount),
                )
                conn.commit()
                logging.info(f"tx={tx_id} PREPARE -> NO (insufficient_funds for {user_id})")
                return jsonify({"vote": "NO", "reason": "insufficient_funds"}), 200

            cur.execute(
                "INSERT INTO transactions (tx_id, user_id, amount, state) VALUES (%s, %s, %s, 'PREPARED')",
                (tx_id, user_id, amount),
            )
            conn.commit()
            logging.info(f"tx={tx_id} PREPARE -> YES (held {amount} from {user_id})")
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
            cur.execute("SELECT user_id, amount, state FROM transactions WHERE tx_id = %s FOR UPDATE", (tx_id,))
            row = cur.fetchone()
            if not row:
                cur.execute(
                    "INSERT INTO transactions (tx_id, user_id, amount, state) VALUES (%s, '', 0, 'ABORTED')",
                    (tx_id,),
                )
                conn.commit()
                logging.info(f"tx={tx_id} ABORTED (early abort)")
                return jsonify({"state": "ABORTED"}), 200

            if row["state"] == "PREPARED":
                cur.execute(
                    "UPDATE accounts SET balance = balance + %s WHERE user_id = %s",
                    (row["amount"], row["user_id"]),
                )
                cur.execute("UPDATE transactions SET state = 'ABORTED' WHERE tx_id = %s", (tx_id,))
                logging.info(f"tx={tx_id} ABORTED (refunded {row['amount']} to {row['user_id']})")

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
            cur.execute("SELECT user_id, balance FROM accounts")
            balances = {r["user_id"]: r["balance"] for r in cur.fetchall()}
        return jsonify({"balances": balances}), 200
    finally:
        conn.close()

@app.route("/reset", methods=["POST"])
def reset():
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM transactions")
            cur.execute("DELETE FROM accounts")
            users = [(f"u{i}", 1500) for i in range(1, 21)]
            cur.executemany("INSERT INTO accounts (user_id, balance) VALUES (%s, %s)", users)
        return jsonify({"status": "ok"}), 200
    finally:
        conn.close()

if __name__ == "__main__":
    init_db()
    app.run(host="0.0.0.0", port=8082, threaded=True)