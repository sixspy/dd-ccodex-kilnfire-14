#!/usr/bin/env python3
"""kilnfire-14 并发双请求压枪：两路同时抢「检选落级互斥」。

用法：
  python scripts/race_kf_f14_grade.py [--n 8] [--db path]

口径：只允许一笔正式级落库；落败方只留争用痕，正式检选位零新行。
退出码 0 = 单笔唯一正式级；1 = 出现双成或零成。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

INSPECT_LOCK_KEY = "检选落级互斥"


def _sealed_firing(client: TestClient, headers: dict) -> int:
    r = client.post(
        "/api/firings",
        headers=headers,
        json={"kiln_id": 1, "cart_id": 3, "glaze_batch_id": 1, "run_no": "F-RACE-F14", "target_peak_c": 1250},
    )
    fid = r.json()["id"]
    for minute, temp in [(0, 30), (60, 500), (180, 1250)]:
        client.post(f"/api/curves/{fid}/points", headers=headers, json={"minute_offset": minute, "temp_c": temp})
    client.post("/api/locks/acquire", headers=headers, json={"lock_key": "curve-seal", "ttl_seconds": 180})
    client.post(f"/api/curves/{fid}/seal", headers=headers, json={"lock_key": "curve-seal"})
    return fid


def run(n: int) -> int:
    from backend import auth, db
    from app import create_app, seed_if_empty

    conn = db.connect()
    db.init_schema(conn)
    auth.ensure_users(conn)
    seed_if_empty(conn)
    conn.commit()
    conn.close()

    with TestClient(create_app()) as client:
        headers = {"Authorization": "Bearer kiln-chief"}
        fid = _sealed_firing(client, headers)
        barrier = threading.Barrier(n)

        def worker(_i: int):
            barrier.wait()
            ac = client.post(
                "/api/locks/acquire",
                headers=headers,
                json={"lock_key": INSPECT_LOCK_KEY, "ttl_seconds": 180},
            )
            gen = ac.json().get("generation") if ac.status_code == 200 else None
            tok = ac.json().get("token") if ac.status_code == 200 else None
            return client.post(
                "/api/inspect",
                headers=headers,
                json={
                    "firing_id": fid,
                    "grade": "优等",
                    "qty": 1,
                    "lock_key": INSPECT_LOCK_KEY,
                    "lock_generation": gen,
                    "lock_token": tok,
                },
            )

        with ThreadPoolExecutor(max_workers=n) as pool:
            results = list(pool.map(worker, range(n)))

        lots = [
            x for x in client.get("/api/inspect", headers=headers).json()["formal_lots"] if x["firing_id"] == fid
        ]
        traces = [
            t
            for t in client.get("/api/locks", headers=headers).json()["traces"]
            if t["lock_key"] == INSPECT_LOCK_KEY
        ]
        codes = sorted({r.status_code for r in results})
        print(f"requests={n} status_codes={codes} formal_lots={len(lots)} traces={len(traces)}")
        print(json.dumps({"lots": lots, "traces": traces}, ensure_ascii=False, indent=2))
        return 0 if len(lots) == 1 else 1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=8)
    ap.add_argument("--db", default=str(Path(ROOT / "data" / "kf_f14_race.db")))
    args = ap.parse_args()
    if Path(args.db).exists():
        Path(args.db).unlink()
    os.environ["KILNFIRE_DB"] = args.db
    return run(args.n)


if __name__ == "__main__":
    raise SystemExit(main())
