from flask import Flask, request, jsonify
from db import get_conn, init_db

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
            cur.execute("DELETE FROM accounts")
            users = [(f"u{i}", 1500) for i in range(1, 21)]
            cur.executemany("INSERT INTO accounts (user_id, balance) VALUES (%s, %s)", users)
        return jsonify({"status": "ok"}), 200
    finally:
        conn.close()

if __name__ == "__main__":
    init_db()
    app.run(host="0.0.0.0", port=8082, threaded=True)