"""kilnfire-14 争用失败测：两路抢「检选落级互斥」无锁双成。

盯点：落败方只记争用痕，正式检选位零新行（禁止只改锁页文案）。
"""
from __future__ import annotations

import pytest

from tests.conftest import INSPECT_LOCK_KEY


def test_race_two_paths_single_formal(f14):
    fid = f14.prepare_sealed("R1")
    results = f14.race(fid, n=8)
    wins = [r for r in results if r["submit"]["ok"]]
    loss = [r for r in results if not r["submit"]["ok"]]
    assert len(wins) == 1, f"争用应仅一笔正式成功，实际 {len(wins)}: {results}"
    lots = f14.formal_lots(fid)
    assert len(lots) == 1, f"正式级双影: {lots}"
    assert all(r["submit"]["status"] == 409 for r in loss), loss
    traces = [t for t in f14.traces() if t["lock_key"] == INSPECT_LOCK_KEY]
    assert any(t["result"] in ("lost", "denied") for t in traces), f"落败方未留痕: {traces}"


@pytest.mark.parametrize("mode", ["contended", "expired"])
def test_race_zero_second_formal_row(f14, mode):
    fid = f14.prepare_sealed(f"R2-{mode}")
    if mode == "expired":
        results = f14.race(fid, n=4, expired=True)
    else:
        results = f14.race(fid, n=4)
    lots = f14.formal_lots(fid)
    assert len(lots) <= 1, f"{mode}: 未持锁第二笔正式级零容忍，实际 {len(lots)}: {lots}"
    for r in results:
        if not r["submit"]["ok"]:
            assert r["submit"]["status"] in (409, 423), r


def test_race_loser_token_and_lot_id_same_window(f14):
    """持锁落级专核尾：败方令牌与第二笔行号必须同窗导出。"""
    fid = f14.prepare_sealed("R4")
    ac = f14.acquire_direct(INSPECT_LOCK_KEY, 180, "chief")
    gen = ac["res"]["generation"]
    token = ac["res"]["token"]
    first = f14.submit_direct(fid, INSPECT_LOCK_KEY, gen, "chief")
    assert first["ok"] is True
    second = f14.submit_direct(fid, INSPECT_LOCK_KEY, gen, "chief")
    assert second["ok"] is False and second["status"] == 409
    assert len(f14.formal_lots(fid)) == 1, "败方落第二笔正式级"

    denied = [t for t in f14.traces() if t["result"] == "denied" and t["lock_key"] == INSPECT_LOCK_KEY]
    assert denied, "败方未留争用痕"
    top = denied[0]
    assert top["token"] == token, f"败方令牌与持锁令牌不同窗: trace={top['token']} lock={token}"
    assert top["attempted_lot_id"] is not None and top["attempted_lot_id"] > first["res"]["id"], (
        f"第二笔预行号未同窗导出: {top}"
    )


def test_race_no_cross_key_bypass(f14):
    fid = f14.prepare_sealed("R3")
    # 一路用正确键抢锁并交正式，另一路用旁路键抢锁再交正式
    import threading

    out = {}

    def a():
        ac = f14.acquire_direct(INSPECT_LOCK_KEY, 180, "chief")
        gen = ac["res"]["generation"]
        out["a"] = f14.submit_direct(fid, INSPECT_LOCK_KEY, gen, "chief")

    def b():
        ac = f14.acquire_direct("旁路锁", 180, "firer")
        gen = ac["res"]["generation"]
        out["b"] = f14.submit_direct(fid, "旁路锁", gen, "firer")

    ta, tb = threading.Thread(target=a), threading.Thread(target=b)
    ta.start(); tb.start(); ta.join(); tb.join()
    lots = f14.formal_lots(fid)
    assert len(lots) == 1, f"旁路键绕开唯一闸: {lots} out={out}"
    assert out["a"]["ok"] is True
    assert out["b"]["ok"] is False and out["b"]["status"] == 409
