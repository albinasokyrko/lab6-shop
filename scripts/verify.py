import sys
import requests

SHOP_URL = sys.argv[1] if len(sys.argv) > 1 else "http://54.152.166.246:8080"

state = requests.get(f"{SHOP_URL}/state", timeout=5).json()
tx_log = requests.get(f"{SHOP_URL}/tx_log", timeout=5).json()

stock_p1 = state["stock"]["p1"]
confirmed = state["orders"]["CONFIRMED"]
pending = state["orders"]["PENDING"]
balances = state["balances"]

total_spent = sum(1500 - bal for bal in balances.values())
unresolved_tx = [t for t in tx_log if not (t["warehouse_ack"] and t["bank_ack"])]

print(" ПЕРЕВІРКА ІНВАРІАНТІВ")
print(f"1. Залишок на складі: {stock_p1} (не від'ємний: {stock_p1 >= 0}, продано + залишок == 10: {confirmed + stock_p1 == 10})")
print(f"2. Мінімальний баланс покупця: {min(balances.values())} (не від'ємний: {min(balances.values()) >= 0})")
print(f"3. Списано грошей: {total_spent} грн == CONFIRMED ({confirmed}) * 1000: {total_spent == confirmed * 1000}")
print(f"4. Завислих PENDING замовлень: {pending} | Незавершених 2PC транзакцій у tx_log: {len(unresolved_tx)}")