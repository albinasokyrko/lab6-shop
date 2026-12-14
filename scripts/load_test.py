import sys
import time
import requests
from concurrent.futures import ThreadPoolExecutor

if len(sys.argv) < 2:
    sys.exit("Usage: python scripts/load_test.py SHOP_URL [sale|double]")
SHOP_URL = sys.argv[1].rstrip("/")
SCENARIO = sys.argv[2] if len(sys.argv) > 2 else "sale"  # "sale" (u1..u20) або "double" (u1 x2)

def buy(user):
    t0 = time.perf_counter()
    try:
        r = requests.post(f"{SHOP_URL}/orders", json={"user": user, "product": "p1", "qty": 1}, timeout=20  )
        dt = time.perf_counter() - t0
        return r.status_code, r.json(), dt
    except Exception as e:
        return 0, {"error": str(e)}, time.perf_counter() - t0

if __name__ == "__main__":
    if SCENARIO not in ("sale", "double"):
        sys.exit("Scenario must be sale or double")
    reset = requests.post(f"{SHOP_URL}/admin/reset", timeout=15)
    reset.raise_for_status()
    if reset.json().get("status") != "ok":
        sys.exit("Reset failed")
    users = [f"u{i}" for i in range(1, 21)] if SCENARIO == "sale" else ["u1", "u1"]

    t_start = time.perf_counter()
    with ThreadPoolExecutor(max_workers=len(users)) as pool:
        results = list(pool.map(buy, users))
    total_time = time.perf_counter() - t_start

    codes = {}
    latencies = []
    for code, body, dt in results:
        codes[code] = codes.get(code, 0) + 1
        latencies.append(dt)

    print(f"Сценарій: {SCENARIO} | Загальний час: {total_time:.3f} с | Середній час запиту: {sum(latencies)/len(latencies):.3f} с")
    print("Розподіл HTTP-кодів:", codes)
    for u, (code, body, dt) in zip(users, results):
        print(f"  {u}: {code} -> {body} ({dt:.3f}s)")