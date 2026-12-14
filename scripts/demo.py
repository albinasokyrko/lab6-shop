import json
import os
from datetime import datetime, timezone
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
PEM_PATH = Path(os.getenv("LAB6_SSH_KEY", str(Path.home() / ".ssh" / "labsuser.pem"))).expanduser().resolve()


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


def http_req(method, path, payload=None, timeout=100):
    body = json.dumps(payload).encode() if payload is not None else None
    headers = {"Content-Type": "application/json"} if payload is not None else {}
    req = urllib.request.Request(f"{BASE_URL}{path}", data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        raw_err = e.read().decode(errors="replace")
        try:
            return e.code, json.loads(raw_err)
        except Exception:
            return e.code, {"raw": raw_err}


def wait_until_ready(max_wait=180):
    if not PEM_PATH.exists():
        raise FileNotFoundError(f"SSH-ключ не знайдено: {PEM_PATH}")
    print(f"Очікування готовності сервісу {BASE_URL} ...")
    deadline = time.time() + max_wait
    while time.time() < deadline:
        try:
            code, _ = http_req("GET", "/state", timeout=5)
        except (OSError, urllib.error.URLError):
            code = 0
        if code == 200:
            print("Сервіс Shop готовий до роботи!\n")
            return
        time.sleep(4)
    raise TimeoutError("Сервіс Shop не відповів за 180 с. Перевірте cloud-init-output.log на EC2.")


def ssh_args(host, internal=False):
    args = [
        "ssh", "-T", "-i", str(PEM_PATH),
        "-o", "BatchMode=yes",
        "-o", "IdentitiesOnly=yes",
        "-o", "StrictHostKeyChecking=accept-new",
        "-o", "ConnectTimeout=10",
    ]
    if internal:
        # ProxyCommand forwards TCP through Shop; the key stays local.
        key = PEM_PATH.as_posix()
        proxy = (
            f'ssh -i "{key}" -o BatchMode=yes -o IdentitiesOnly=yes '
            f'-o StrictHostKeyChecking=accept-new -W %h:%p '
            f'ec2-user@{CFG["shop_ip"]}'
        )
        args += ["-o", f"ProxyCommand={proxy}"]
    return args + [f"ec2-user@{host}"]


def ssh_shop(cmd):
    return subprocess.check_output(
        ssh_args(CFG["shop_ip"]) + [cmd], text=True, encoding="utf-8"
    ).strip()


def _ssh_internal(private_ip, cmd):
    return subprocess.check_output(
        ssh_args(private_ip, internal=True) + [cmd],
        text=True, encoding="utf-8"
    ).strip()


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


def wait_prepared(tx_id, timeout=15):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        states = [
            json.loads(ssh_shop(
                f"curl -sS --max-time 5 http://{CFG[key]}:{port}/tx/{tx_id}"
            )).get("state")
            for key, port in (("wh_ip", 8081), ("bank_ip", 8082))
        ]
        if states == ["PREPARED", "PREPARED"]:
            return
        time.sleep(0.5)
    raise RuntimeError(f"Participants did not reach PREPARED: {tx_id}")


def prepared_count(remote, schema):
    code = (
        "import os,pymysql; "
        "c=pymysql.connect(host=os.environ['DB_HOST'],"
        "user=os.environ['DB_USER'],password=os.environ['DB_PASSWORD'],"
        f"database={schema!r}); "
        "cur=c.cursor(); "
        "cur.execute(\"SELECT COUNT(*) FROM transactions WHERE state='PREPARED'\"); "
        "print(cur.fetchone()[0]); c.close()"
    )
    cmd = f"set -a; source /etc/app.env; set +a; /opt/venv/bin/python -c {shlex.quote(code)}"
    return int(remote(f"sudo bash -c {shlex.quote(cmd)}"))


def backup_all():
    # Execute each dump with the owning service's credentials.
    # Store in memory locally; upload only when every dump succeeds.
    cmd = "sudo bash /opt/app/scripts/backup.sh"
    chunks = []
    for host, internal in ((CFG["shop_ip"], False), (CFG["wh_ip"], True),
                           (CFG["bank_ip"], True)):
        chunks.append(subprocess.check_output(ssh_args(host, internal) + [cmd]))
    name = datetime.now(timezone.utc).strftime("backup_%Y%m%d_%H%M%S_%f.sql")
    uri = f"s3://{CFG['bucket']}/backups/{name}"
    subprocess.run(
        ssh_args(CFG["shop_ip"]) +
        [f"aws s3 cp - {shlex.quote(uri)} --region us-east-1 --only-show-errors"],
        input=b"\n".join(chunks), check=True
    )
    print("Backup uploaded:", uri)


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
        print("Warehouse GET /state (поки Банк вимкнений):", ssh_shop(f"curl -s http://{CFG['wh_ip']}:8081/state"))
    finally:
        ssh_bank("sudo systemctl start bank")
        time.sleep(2)
    print("Shop GET /state (після відновлення Банку):", http_req("GET", "/state")[1])


def run_2_3():
    print("\nСценарій 2.3: Аварійний SIGKILL координатора до рішення")
    http_req("POST", "/admin/reset")
    set_delay(30)
    try:
        known = {r["tx_id"] for r in get_all_tx()}
        with ThreadPoolExecutor(max_workers=1) as ex:
            fut = ex.submit(http_req, "POST", "/orders", {"user": "u1", "product": "p1", "qty": 1})
            time.sleep(3)
            tx = wait_new_tx(known)
            tx_id = tx.get("tx_id")
            wait_prepared(tx_id)
            print(f"ДО SIGKILL -> tx_log: tx_id={tx_id}, decision={tx.get('decision')}")
            check_participants(tx_id)

            ssh_shop("sudo systemctl kill -s SIGKILL shop")
            time.sleep(3)

            print("Лог відновлення координатора:\n", ssh_shop("sudo journalctl -u shop -n 10 --no-pager | grep RECOVERY || true"))
            tx_after = get_tx_by_id(tx_id)
            print(f"ПІСЛЯ рестарту -> tx_log: tx_id={tx_id}, decision={tx_after.get('decision')}")
            check_participants(tx_id)
            print("GET /state після відновлення:", http_req("GET", "/state")[1])
            try:
                fut.result()
            except Exception:
                pass
    finally:
        set_delay(0)


def run_2_4():
    print("\nСценарій 2.4: Падіння Банку після голосування YES (доставка COMMIT)")
    ssh_bank("sudo systemctl start bank")
    time.sleep(1)
    http_req("POST", "/admin/reset")
    set_delay(30)
    try:
        known = {r["tx_id"] for r in get_all_tx()}
        with ThreadPoolExecutor(max_workers=1) as ex:
            fut = ex.submit(http_req, "POST", "/orders", {"user": "u1", "product": "p1", "qty": 1})
            time.sleep(3)
            tx = wait_new_tx(known)
            tx_id = tx.get("tx_id")
            wait_prepared(tx_id)
            ssh_bank("sudo systemctl stop bank")
            code, body = fut.result()
            tx = get_tx_by_id(tx_id)
            print(f"Поки Банк ЗУПИНЕНИЙ -> Відповідь клієнту: HTTP {code} -> {body}")
            print(f"tx_log: decision={tx.get('decision')}, warehouse_ack={tx.get('warehouse_ack')}, bank_ack={tx.get('bank_ack')}")
            print("Warehouse GET /tx:", ssh_shop(f"curl -s http://{CFG['wh_ip']}:8081/tx/{tx_id}"))

            py_code = (
                "import os, pymysql; "
                "c=pymysql.connect(host=os.environ['DB_HOST'],user=os.environ['DB_USER'],password=os.environ['DB_PASSWORD'],database='bank'); "
                "cur=c.cursor(); cur.execute('SELECT tx_id, user_id, amount, state FROM transactions WHERE tx_id=%s', (os.environ['CHECK_TX_ID'],)); "
                "print('RDS bank.transactions:', cur.fetchone())"
            )
            inner_sh = f"set -a; source /etc/app.env; set +a; CHECK_TX_ID={shlex.quote(str(tx_id))} /opt/venv/bin/python -c {shlex.quote(py_code)}"
            print(" ", ssh_bank(f"sudo bash -c {shlex.quote(inner_sh)}"))

            ssh_bank("sudo systemctl start bank")
            time.sleep(7)
            tx_after = get_tx_by_id(tx_id)
            print(f"ПІСЛЯ запуску Банку -> tx_log: bank_ack={tx_after.get('bank_ack')}")
            check_participants(tx_id)
    finally:
        ssh_bank("sudo systemctl start bank")
        set_delay(0)


def run_2_5():
    print("\nСценарій 2.5: Проблема блокування ресурсів у PREPARED")
    http_req("POST", "/admin/reset")
    for i in range(1, 10):
        http_req("POST", "/orders", {"user": f"u{i}", "product": "p1", "qty": 1})
    set_delay(60)
    try:
        known = {r["tx_id"] for r in get_all_tx()}
        with ThreadPoolExecutor(max_workers=1) as ex:
            fut = ex.submit(http_req, "POST", "/orders", {"user": "u10", "product": "p1", "qty": 1})
            time.sleep(3)
            tx = wait_new_tx(known)
            tx_id = tx.get("tx_id")
            wait_prepared(tx_id)
            print(f"u10 утримує останню станцію (tx_id={tx_id}):")
            check_participants(tx_id)

            c11, b11 = http_req("POST", "/orders", {"user": "u11", "product": "p1", "qty": 1})
            print(f"Запит u11 під час блокування: HTTP {c11} -> {b11}")
            if c11 != 409 or fut.done():
                raise RuntimeError("Expected 409 while u10 is still waiting; check DECISION_DELAY handling.")

            c10, b10 = fut.result()
            print(f"Завершення u10 після затримки: HTTP {c10} -> {b10}")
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

    for remote, schema in ((ssh_wh, "warehouse"), (ssh_bank, "bank")):
        count = prepared_count(remote, schema)
        print(f"{schema}.transactions PREPARED: {count}")
        if count != 0:
            raise RuntimeError(f"Unresolved transactions in {schema}")
    backup_all()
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
        if sys.argv[1] == "backup":
            backup_all()
        else:
            SCENARIOS[sys.argv[1]]()
    else:
        for name, fn in SCENARIOS.items():
            fn()
            input(f"\n[Пауза після {name}] Натисни Enter для продовження...")