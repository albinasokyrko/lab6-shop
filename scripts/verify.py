import sys
import requests

if len(sys.argv) < 2:
    sys.exit("Usage: python scripts/verify.py SHOP_URL")

url = sys.argv[1].rstrip("/")


def get_json(path):
    r = requests.get(url + path, timeout=15)
    r.raise_for_status()
    return r.json()


state = get_json("/state")
tx_log = get_json("/tx_log")
if isinstance(tx_log, dict):
    tx_log = tx_log["tx_log"]

stock = state["stock"]["p1"]
confirmed = state["orders"].get("CONFIRMED", 0)
pending = state["orders"].get("PENDING", 0)
balances = state["balances"]
spent = sum(1500 - b for b in balances.values())
unresolved = [
    t for t in tx_log
    if t["decision"] not in ("COMMIT", "ABORT")
    or not (t["warehouse_ack"] and t["bank_ack"])
]

checks = [
    ("Залишок >= 0, продано + залишок == 10", stock >= 0 and confirmed + stock == 10),
    ("Усі 20 балансів наявні та невід’ємні",
     set(balances) == {f"u{i}" for i in range(1, 21)}
     and all(b >= 0 for b in balances.values())),
    ("Списано == CONFIRMED * 1000", spent == confirmed * 1000),
    ("Немає PENDING", pending == 0),
    ("Немає незавершених записів tx_log", not unresolved),
]

print("ПЕРЕВІРКА ІНВАРІАНТІВ (замовлення по 1 одиниці)")
print(f"stock={stock}, CONFIRMED={confirmed}, PENDING={pending}, spent={spent}")
print(f"unresolved_tx_log={len(unresolved)}")
for name, passed in checks:
    print(f"{'PASS' if passed else 'FAIL'}: {name}")

print("PREPARED в БД учасників перевіряється окремо через demo.py 2.6.")
sys.exit(0 if all(passed for _, passed in checks) else 1)
