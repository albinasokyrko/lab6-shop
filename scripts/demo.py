import json
import shlex
import subprocess
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INFRA_DIR = ROOT / "infra"
PEM_PATH = Path.home() / ".ssh" / "labsuser.pem"

_KEY_UPLOADED = False


def get_tf_outputs():
    raw = subprocess.check_output(["terraform", "output", "-json"], cwd=INFRA_DIR, text=True)
    data = json.loads(raw)
    return {
        "shop_ip": data["shop_public_ip"]["value"],
        "wh_ip": data["warehouse_private_ip"]["value"],
        "bank_ip": data["bank_private_ip"]["value"],
        "bucket": data["s3_bucket_name"]["value"],
    }


CFG = get_tf_outputs()
BASE_URL = f"http://{CFG['shop_ip']}:8080"


def http_req(method, path, payload=None, timeout=30):
    body = json.dumps(payload).encode() if payload is not None else None
    headers = {"Content-Type": "application/json"} if payload is not None else {}
    req = urllib.request.Request(f"{BASE_URL}{path}", data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode())
    except Exception as e:
        return 0, {"error": str(e)}


def wait_until_ready(max_wait=180):
    if not PEM_PATH.exists():
        raise FileNotFoundError(f"SSH-ключ не знайдено: {PEM_PATH}")
    print(f"Очікування готовності сервісу {BASE_URL} ...")
    deadline = time.time() + max_wait
    while time.time() < deadline:
        code, _ = http_req("GET", "/state", timeout=5)
        if code == 200:
            print("Сервіс Shop готовий до роботи!\n")
            return
        time.sleep(4)
    raise TimeoutError("Сервіс Shop не відповів за 180 с. Перевірте cloud-init-output.log на EC2.")


def ssh_shop(cmd):
    full = [
        "ssh", "-i", str(PEM_PATH),
        "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null",
        "-o", "LogLevel=ERROR",
        f"ec2-user@{CFG['shop_ip']}", cmd,
    ]
    return subprocess.check_output(full, text=True).strip()


def _ssh_internal(private_ip, cmd):
    global _KEY_UPLOADED
    base_ssh = [
        "ssh", "-i", str(PEM_PATH),
        "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null",
        "-o", "LogLevel=ERROR",
        f"ec2-user@{CFG['shop_ip']}",
    ]
    if not _KEY_UPLOADED:
        key_data = PEM_PATH.read_text(encoding="utf-8")
        subprocess.run(
            base_ssh + ["cat > /tmp/lab6.pem && chmod 600 /tmp/lab6.pem"],
            input=key_data,
            text=True,
            check=True,
        )
        _KEY_UPLOADED = True

    inner = (
        f"ssh -i /tmp/lab6.pem -o StrictHostKeyChecking=no "
        f"-o UserKnownHostsFile=/dev/null -o LogLevel=ERROR "
        f"ec2-user@{private_ip} {shlex.quote(cmd)}"
    )
    return subprocess.check_output(base_ssh + [inner], text=True).strip()


def ssh_wh(cmd):
    return _ssh_internal(CFG["wh_ip"], cmd)


def ssh_bank(cmd):
    return _ssh_internal(CFG["bank_ip"], cmd)


def set_delay(seconds):
    ssh_shop(
        f"sudo sed -i 's/^DECISION_DELAY=.*/DECISION_DELAY={seconds}/' /etc/app.env && sudo systemctl restart shop"
    )
    time.sleep(2)


def get_all_tx():
    _, data = http_req("GET", "/tx_log")
    return data if isinstance(data, list) else data.get("tx_log", [])


def wait_new_tx(known_ids):
    for _ in range(5):
        for row in get_all_tx():
            if row.get("tx_id") not in known_ids:
                return row
        time.sleep(0.3)
    return {}


def get_tx_by_id(tx_id):
    for row in get_all_tx():
        if row.get("tx_id") == tx_id:
            return row
    return {}


def check_participants(tx_id):
    wh = ssh_shop(f"curl -s http://{CFG['wh_ip']}:8081/tx/{tx_id}")
    bk = ssh_shop(f"curl -s http://{CFG['bank_ip']}:8082/tx/{tx_id}")
    print(f"  Warehouse GET /tx/{tx_id}: {wh}")
    print(f"  Bank      GET /tx/{tx_id}: {bk}")


def run_2_1():
    print("Сценарій 1.1 & 2.1: Успішна покупка (201) та голос NO (402)")
    http_req("POST", "/admin/reset")
    for i in (1, 2):
        known = {r["tx_id"] for r in get_all_tx()}
        code, body = http_req("POST", "/orders", {"user": "u1", "product": "p1", "qty": 1})
        tx = wait_new_tx(known)
        tx_id = tx.get("tx_id")
        print(f"Запит #{i}: HTTP {code} -> {body} | tx_log: tx_id={tx_id}, decision={tx.get('decision')}")
        check_participants(tx_id)
    print("Логи Warehouse (останні 4 рядки):\n", ssh_wh("sudo journalctl -u warehouse -n 4 --no-pager"))
    print("Логи Bank (останні 4 рядки):\n", ssh_bank("sudo journalctl -u bank -n 4 --no-pager"))
    print("S3 receipts:\n", ssh_shop(f"aws s3 ls s3://{CFG['bucket']}/receipts/ || echo '(empty)'"))
    print("GET /state:", http_req("GET", "/state")[1])


def run_2_2():
    print("\nСценарій 2.2: Відмова Банку на Фазі 1 (503 + ABORT)")
    http_req("POST", "/admin/reset")
    ssh_bank("sudo systemctl stop bank")
    try:
        known = {r["tx_id"] for r in get_all_tx()}
        code, body = http_req("POST", "/orders", {"user": "u1", "product": "p1", "qty": 1})
        tx = wait_new_tx(known)
        tx_id = tx.get("tx_id")
        print(f"Відповідь Магазину: HTTP {code} -> {body}")
        print(f"Warehouse GET /tx/{tx_id}:", ssh_shop(f"curl -s http://{CFG['wh_ip']}:8081/tx/{tx_id}"))
        print("GET /state:", http_req("GET", "/state")[1])
    finally:
        ssh_bank("sudo systemctl start bank")
        time.sleep(2)


def run_2_3():
    print("\nСценарій 2.3: Аварійний SIGKILL координатора до рішення")
    http_req("POST", "/admin/reset")
    set_delay(15)
    try:
        known = {r["tx_id"] for r in get_all_tx()}
        with ThreadPoolExecutor(max_workers=1) as ex:
            fut = ex.submit(http_req, "POST", "/orders", {"user": "u1", "product": "p1", "qty": 1})
            time.sleep(3)
            tx = wait_new_tx(known)
            tx_id = tx.get("tx_id")
            print(f"ДО SIGKILL -> tx_log: tx_id={tx_id}, decision={tx.get('decision')}")
            check_participants(tx_id)

            ssh_shop("sudo systemctl kill -s SIGKILL shop")
            time.sleep(3)

            print("Лог відновлення координатора:\n", ssh_shop("sudo journalctl -u shop -n 10 --no-pager | grep RECOVERY || true"))
            tx_after = get_tx_by_id(tx_id)
            print(f"ПІСЛЯ рестарту -> tx_log: tx_id={tx_id}, decision={tx_after.get('decision')}")
            check_participants(tx_id)
            print("GET /state після відновлення:", http_req("GET", "/state")[1])
            fut.result()
    finally:
        set_delay(0)


def run_2_4():
    print("\nСценарій 2.4: Падіння Банку після голосування YES (доставка COMMIT)")
    http_req("POST", "/admin/reset")
    set_delay(15)
    try:
        known = {r["tx_id"] for r in get_all_tx()}
        with ThreadPoolExecutor(max_workers=1) as ex:
            fut = ex.submit(http_req, "POST", "/orders", {"user": "u1", "product": "p1", "qty": 1})
            time.sleep(3)
            ssh_bank("sudo systemctl stop bank")
            code, body = fut.result()
            tx = wait_new_tx(known)
            tx_id = tx.get("tx_id")
            print(f"Поки Банк ЗУПИНЕНИЙ -> Відповідь клієнту: HTTP {code} -> {body}")
            print(f"tx_log: decision={tx.get('decision')}, warehouse_ack={tx.get('warehouse_ack')}, bank_ack={tx.get('bank_ack')}")
            print("Warehouse GET /tx:", ssh_shop(f"curl -s http://{CFG['wh_ip']}:8081/tx/{tx_id}"))

            py_code = (
                "import os, pymysql; "
                "c=pymysql.connect(host=os.environ['DB_HOST'],user=os.environ['DB_USER'],password=os.environ['DB_PASSWORD'],database='bank'); "
                "cur=c.cursor(); cur.execute('SELECT tx_id, user_id, amount, state FROM transactions WHERE tx_id=%s', (os.environ['CHECK_TX_ID'],)); "
                "print('RDS bank.transactions:', cur.fetchone())"
            )
            remote_cmd = f"set -a; source /etc/app.env; set +a; CHECK_TX_ID={shlex.quote(str(tx_id))} python3 -c {shlex.quote(py_code)}"
            print(" ", ssh_shop(remote_cmd))

            ssh_bank("sudo systemctl start bank")
            time.sleep(6)
            tx_after = get_tx_by_id(tx_id)
            print(f"ПІСЛЯ запуску Банку -> tx_log: bank_ack={tx_after.get('bank_ack')}")
            check_participants(tx_id)
    finally:
        set_delay(0)


def run_2_5():
    print("\nСценарій 2.5: Проблема блокування ресурсів у PREPARED")
    http_req("POST", "/admin/reset")
    for i in range(1, 10):
        http_req("POST", "/orders", {"user": f"u{i}", "product": "p1", "qty": 1})
    set_delay(15)
    try:
        known = {r["tx_id"] for r in get_all_tx()}
        with ThreadPoolExecutor(max_workers=1) as ex:
            fut = ex.submit(http_req, "POST", "/orders", {"user": "u10", "product": "p1", "qty": 1})
            time.sleep(3)
            tx = wait_new_tx(known)
            tx_id = tx.get("tx_id")
            print(f"u10 утримує останню станцію (tx_id={tx_id}):")
            check_participants(tx_id)

            c11, b11 = http_req("POST", "/orders", {"user": "u11", "product": "p1", "qty": 1})
            print(f"Запит u11 під час блокування: HTTP {c11} -> {b11}")

            c10, b10 = fut.result()
            print(f"Завершення u10 після тайм-ауту: HTTP {c10} -> {b10}")
    finally:
        set_delay(0)


def run_2_6():
    print("\nСценарії 1.3 та 2.6: Конкурентні тести та бекап у S3")
    http_req("POST", "/admin/reset")
    subprocess.run([sys.executable, str(ROOT / "scripts/load_test.py"), BASE_URL, "double"], check=True)
    print("GET /state після double:", http_req("GET", "/state")[1])

    http_req("POST", "/admin/reset")
    subprocess.run([sys.executable, str(ROOT / "scripts/load_test.py"), BASE_URL, "sale"], check=True)
    subprocess.run([sys.executable, str(ROOT / "scripts/verify.py"), BASE_URL], check=True)

    ssh_shop("bash /opt/lab6-shop/scripts/backup.sh")
    print("S3 backups:\n", ssh_shop(f"aws s3 ls s3://{CFG['bucket']}/backups/ || echo '(empty)'"))


SCENARIOS = {
    "2.1": run_2_1,
    "2.2": run_2_2,
    "2.3": run_2_3,
    "2.4": run_2_4,
    "2.5": run_2_5,
    "2.6": run_2_6,
}

if __name__ == "__main__":
    wait_until_ready()
    if len(sys.argv) > 1:
        SCENARIOS[sys.argv[1]]()
    else:
        for name, fn in SCENARIOS.items():
            fn()
            input(f"\n[Пауза після {name}] Натисни Enter для продовження...")