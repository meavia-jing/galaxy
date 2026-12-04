"""I10-T02 mixed-traffic load test (standard library + requests).

Runs from the Windows host against the WSL instance over the forwarded port, so
the load generator does not steal CPU from the 4 vCPU server under test.

Traffic mix per virtual user (weights):
  product list 30 / product detail 20 / taxonomy 10 / order list 10 / cart 5 /
  trade (create order + pay) 25

Latency classes:
  read  = list, detail, taxonomy, order list, cart       -> P95 <= 500 ms
  write = order create, mock payment                     -> P95 <= 1000 ms
  error rate = non-2xx or transport error / all requests -> < 1 %

Usage:
  python scripts/loadtest.py --base http://127.0.0.1:8080 --vu 100 \
      --warmup 120 --duration 600 --users 50 --out docs/testing/reports/perf-xxx.json
"""
from __future__ import annotations

import argparse
import json
import random
import statistics
import sys
import threading
import time
import uuid
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import requests

PASSWORD = "PerfPass123!"
WEIGHTS = [
    ("read_list", 30),
    ("read_detail", 20),
    ("read_taxonomy", 10),
    ("read_orders", 10),
    ("read_cart", 5),
    ("trade", 25),
]
READ_OPS = {"read_list", "read_detail", "read_taxonomy", "read_orders", "read_cart"}
WRITE_OPS = {"order_create", "payment"}
OPERATION_WEIGHTS = [(name, weight) for name, weight in WEIGHTS]
TOTAL_WEIGHT = sum(weight for _, weight in OPERATION_WEIGHTS)


def pick_op(rnd: random.Random) -> str:
    point = rnd.uniform(0, TOTAL_WEIGHT)
    upto = 0.0
    for name, weight in OPERATION_WEIGHTS:
        upto += weight
        if point <= upto:
            return name
    return OPERATION_WEIGHTS[-1][0]


def percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    k = (len(ordered) - 1) * p
    low = int(k)
    high = min(low + 1, len(ordered) - 1)
    if low == high:
        return ordered[low]
    return ordered[low] + (ordered[high] - ordered[low]) * (k - low)


class Stats:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.latencies: dict[str, list[float]] = defaultdict(list)
        self.status: dict[str, dict[int, int]] = defaultdict(lambda: defaultdict(int))
        self.errors: dict[str, list[str]] = defaultdict(list)

    def add(self, op: str, latency_ms: float, status: int, error: str = "") -> None:
        with self.lock:
            self.latencies[op].append(latency_ms)
            self.status[op][status] += 1
            if error and len(self.errors[op]) < 5:
                self.errors[op].append(error[:300])

    def summary(self, started: float, ended: float) -> dict:
        seconds = max(ended - started, 0.001)
        ops = {}
        total = errors = client_total = 0
        all_reads: list[float] = []
        all_writes: list[float] = []
        for op, values in self.latencies.items():
            codes = dict(sorted(self.status[op].items()))
            bad = sum(c for code, c in codes.items() if code >= 500 or code == 0)
            client_bad = sum(c for code, c in codes.items() if 400 <= code < 500)
            total += len(values)
            errors += bad + client_bad
            client_total += client_bad
            if op in WRITE_OPS:
                all_writes.extend(values)
            else:
                all_reads.extend(values)
            ops[op] = {
                "count": len(values),
                "qps": round(len(values) / seconds, 1),
                "p50_ms": round(percentile(values, 0.50), 1),
                "p95_ms": round(percentile(values, 0.95), 1),
                "p99_ms": round(percentile(values, 0.99), 1),
                "max_ms": round(max(values), 1),
                "avg_ms": round(statistics.fmean(values), 1),
                "status": codes,
                "server_errors": bad,
                "client_errors": client_bad,
                "error_samples": self.errors.get(op, []),
            }
        result = {
            "window_seconds": round(seconds, 1),
            "operations": ops,
            "totals": {
                "requests": total,
                "qps": round(total / seconds, 1),
                "server_errors": errors - client_total,
                "client_errors": client_total,
                "error_rate_pct": round(errors / total * 100, 3) if total else 0.0,
            },
            "classes": {
                "read": {
                    "count": len(all_reads),
                    "p95_ms": round(percentile(all_reads, 0.95), 1),
                    "p99_ms": round(percentile(all_reads, 0.99), 1),
                    "threshold_ms": 500,
                },
                "write": {
                    "count": len(all_writes),
                    "p95_ms": round(percentile(all_writes, 0.95), 1),
                    "p99_ms": round(percentile(all_writes, 0.99), 1),
                    "threshold_ms": 1000,
                },
            },
        }
        return result


class Runner:
    def __init__(self, base: str, users: int, timeout: float = 10.0) -> None:
        self.base = base.rstrip("/")
        self.timeout = timeout
        self.tokens: list[str] = []
        self.addresses: list[dict] = []
        self.product_ids: list[str] = []
        self.sku_ids: list[str] = []
        self.users = users
        self.tokens_file = ""
        self.stats = Stats()
        self.stop_at = 0.0
        self.started_at = 0.0
        self.recording = False

    # --- setup -------------------------------------------------------------
    def login_all(self) -> None:
        if self.tokens_file:
            raw = Path(self.tokens_file).read_text(encoding="utf-8").split()
            self.tokens = [line.strip() for line in raw if line.strip()]
            if not self.tokens:
                raise SystemExit(f"token 文件为空: {self.tokens_file}")
            print(f"载入 {len(self.tokens)} 个离线 token: {self.tokens_file}")
            return
        for i in range(self.users):
            username = f"perf_user_{i:03d}"
            resp = requests.post(
                f"{self.base}/api/v1/auth/login/",
                json={"username": username, "password": PASSWORD},
                timeout=self.timeout,
            )
            if resp.status_code != 200:
                raise SystemExit(f"登录失败 {username}: {resp.status_code} {resp.text[:200]}")
            body = resp.json()
            data = body.get("data", body)
            self.tokens.append(data["access"])
        print(f"登录 {len(self.tokens)} 个压测用户")

    def discover(self) -> None:
        # 每个压测用户只能用自己的地址：逐个 token 拉取，不能共用。
        for token in self.tokens:
            headers = {"Authorization": f"Bearer {token}"}
            resp = requests.get(
                f"{self.base}/api/v1/addresses/", headers=headers, timeout=self.timeout
            )
            if resp.status_code != 200:
                raise SystemExit(f"地址读取失败: {resp.status_code} {resp.text[:200]}")
            payload = resp.json()
            payload = payload.get("data", payload)
            if isinstance(payload, list):
                rows = payload
            else:
                rows = payload.get("results") or payload.get("items") or []
            if not rows:
                raise SystemExit("压测用户没有地址")
            self.addresses.append({"id": str(rows[0]["id"]), "user": 0})
        if not self.addresses:
            raise SystemExit("压测用户没有地址")

        resp = requests.get(
            f"{self.base}/api/v1/products/?page=1&page_size=20", timeout=self.timeout
        )
        if resp.status_code != 200:
            raise SystemExit(f"商品列表失败: {resp.status_code}")
        payload = resp.json()
        payload = payload.get("data", payload)
        rows = payload.get("results") or payload.get("items") or []
        self.product_ids = [str(row["id"]) for row in rows]
        if not self.product_ids:
            raise SystemExit("商品列表为空，请先 seed_perf")
        for pid in self.product_ids[:20]:
            detail = requests.get(
                f"{self.base}/api/v1/products/{pid}/", timeout=self.timeout
            ).json()
            detail = detail.get("data", detail)
            for sku in detail.get("skus", []):
                if sku.get("is_active") and sku.get("stock_available", 0) > 10:
                    self.sku_ids.append(str(sku["id"]))
        if not self.sku_ids:
            raise SystemExit("没有可用 SKU")
        self.sku_ids = self.sku_ids[:200]
        print(
            f"发现 {len(self.product_ids)} 个商品 / {len(self.sku_ids)} 个 SKU / "
            f"{len(self.addresses)} 个地址"
        )

    # --- worker ------------------------------------------------------------
    def worker(self, index: int) -> None:
        rnd = random.Random(20261204 + index)
        session = requests.Session()
        token = self.tokens[index % len(self.tokens)]
        headers = {"Authorization": f"Bearer {token}"}
        address = self.addresses[index % len(self.addresses)]["id"]
        while time.monotonic() < self.stop_at:
            op = pick_op(rnd)
            started = time.perf_counter()
            status = 0
            error = ""
            try:
                if op == "read_list":
                    page = rnd.randint(1, 50)
                    resp = session.get(
                        f"{self.base}/api/v1/products/?page={page}&page_size=20",
                        timeout=self.timeout,
                    )
                    status = resp.status_code
                elif op == "read_detail":
                    pid = rnd.choice(self.product_ids)
                    resp = session.get(
                        f"{self.base}/api/v1/products/{pid}/", timeout=self.timeout
                    )
                    status = resp.status_code
                elif op == "read_taxonomy":
                    path = rnd.choice(["/api/v1/categories/", "/api/v1/banners/"])
                    resp = session.get(f"{self.base}{path}", timeout=self.timeout)
                    status = resp.status_code
                elif op == "read_orders":
                    resp = session.get(
                        f"{self.base}/api/v1/orders/?page=1", headers=headers,
                        timeout=self.timeout,
                    )
                    status = resp.status_code
                elif op == "read_cart":
                    resp = session.get(
                        f"{self.base}/api/v1/cart/", headers=headers, timeout=self.timeout
                    )
                    status = resp.status_code
                else:
                    status, error = self.trade(session, headers, address, rnd, started)
                    started = time.perf_counter()
            except Exception as exc:  # noqa: BLE001 - 记录后继续压测
                status = 0
                error = f"{type(exc).__name__}: {exc}"
            latency = (time.perf_counter() - started) * 1000
            if self.recording and op != "trade":
                self.stats.add(op, latency, status, error)

    def trade(self, session, headers, address, rnd, started) -> tuple[int, str]:
        """Create one order then pay it; both latencies are recorded."""
        sku = rnd.choice(self.sku_ids)
        key = uuid.uuid4().hex
        payload = {
            "items": [{"sku_id": sku, "quantity": 1}],
            "address_id": address,
            "idempotency_key": key,
        }
        resp = session.post(
            f"{self.base}/api/v1/checkout/orders/",
            json=payload,
            headers={**headers, "Idempotency-Key": key},
            timeout=self.timeout,
        )
        create_ms = (time.perf_counter() - started) * 1000
        if self.recording:
            self.stats.add("order_create", create_ms, resp.status_code,
                           "" if resp.ok else resp.text[:300])
        if resp.status_code not in (200, 201):
            return resp.status_code, resp.text[:300]
        order_no = resp.json().get("data", resp.json())["order_no"]

        pay_started = time.perf_counter()
        pay_key = uuid.uuid4().hex
        pay = session.post(
            f"{self.base}/api/v1/orders/{order_no}/mock-payments/",
            json={"result": "success"},
            headers={**headers, "Idempotency-Key": pay_key},
            timeout=self.timeout,
        )
        pay_ms = (time.perf_counter() - pay_started) * 1000
        if self.recording:
            self.stats.add("payment", pay_ms, pay.status_code,
                           "" if pay.ok else pay.text[:300])
        return pay.status_code, "" if pay.ok else pay.text[:300]

    # --- run ---------------------------------------------------------------
    def run(self, vu: int, warmup: int, duration: int) -> dict:
        self.login_all()
        self.discover()

        print(f"预热 {warmup}s，{max(vu // 2, 1)} VU……")
        self.stop_at = time.monotonic() + warmup
        threads = [
            threading.Thread(target=self.worker, args=(i,), daemon=True)
            for i in range(max(vu // 2, 1))
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        print(f"正式压测 {duration}s，{vu} VU……")
        self.stats = Stats()
        self.started_at = time.monotonic()
        self.stop_at = self.started_at + duration
        self.recording = True
        threads = [
            threading.Thread(target=self.worker, args=(i,), daemon=True) for i in range(vu)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        ended = time.monotonic()
        self.recording = False
        return self.stats.summary(self.started_at, ended)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8080")
    parser.add_argument("--vu", type=int, default=100)
    parser.add_argument("--warmup", type=int, default=120)
    parser.add_argument("--duration", type=int, default=600)
    parser.add_argument("--users", type=int, default=50)
    parser.add_argument("--tokens-file", default="")
    parser.add_argument("--out", default="")
    args = parser.parse_args()

    runner = Runner(args.base, args.users)
    runner.tokens_file = args.tokens_file
    started_wall = datetime.now(timezone.utc)
    result = runner.run(args.vu, args.warmup, args.duration)
    ended_wall = datetime.now(timezone.utc)

    report = {
        "generated_at": ended_wall.isoformat(),
        "started_at": started_wall.isoformat(),
        "config": {
            "base": args.base,
            "vu": args.vu,
            "warmup_seconds": args.warmup,
            "duration_seconds": args.duration,
            "users": args.users,
            "weights": dict(WEIGHTS),
        },
        "dataset": {
            "products_discovered": len(runner.product_ids),
            "skus": len(runner.sku_ids),
            "addresses": len(runner.addresses),
        },
        "result": result,
    }

    out = Path(args.out) if args.out else Path("docs/testing/reports") / (
        f"perf-{ended_wall.strftime('%Y%m%d-%H%M%S')}.json"
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    classes = result["classes"]
    print("\n== 结果 ==")
    print(f"总请求 {result['totals']['requests']}，QPS {result['totals']['qps']}，"
          f"错误率 {result['totals']['error_rate_pct']}%")
    print(f"读 P95 {classes['read']['p95_ms']} ms（阈值 500）")
    print(f"写 P95 {classes['write']['p95_ms']} ms（阈值 1000）")
    print(f"报告：{out.resolve()}")

    ok = (
        classes["read"]["p95_ms"] <= 500
        and classes["write"]["p95_ms"] <= 1000
        and result["totals"]["error_rate_pct"] < 1.0
    )
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
