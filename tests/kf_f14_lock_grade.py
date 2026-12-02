"""kilnfire-14 失败测甲：无锁仍双插 formal 检选级。

盯点：正式检选落库必须在「检选落级互斥」持锁窗口内，
无锁 / 锁过期 / 伪 generation 都不得在 inspect_lots 留下正式行。
"""
from __future__ import annotations

from tests.conftest import INSPECT_LOCK_KEY


def test_unlocked_formal_inspect_creates_no_row(f14):
    fid = f14.prepare_sealed("A1")
    before = len(f14.formal_lots(fid))

    # 完全不抢锁，直接交正式检选
    res = f14.submit_direct(fid, INSPECT_LOCK_KEY)
    assert res["ok"] is False, f"无锁正式检选竟然落库成功: {res}"
    assert res["status"] == 409

    after = len(f14.formal_lots(fid))
    assert after == before, f"无锁仍新增正式检选行: before={before} after={after}"


def test_expired_lock_formal_inspect_creates_no_row(f14):
    fid = f14.prepare_sealed("A2")
    before = len(f14.formal_lots(fid))

    # 抢到一把 ttl=0 的锁，窗口已过，再提交正式检选
    ac = f14.acquire_direct(INSPECT_LOCK_KEY, ttl=0)
    assert ac["ok"] is True
    gen = ac["res"]["generation"]
    res = f14.submit_direct(fid, INSPECT_LOCK_KEY, gen)
    assert res["ok"] is False, f"锁过期仍落正式行: {res}"
    assert res["status"] == 409

    after = len(f14.formal_lots(fid))
    assert after == before, f"锁过期仍新增正式检选行: before={before} after={after}"


def test_foreign_generation_formal_inspect_creates_no_row(f14):
    """持锁令牌与正式优级行号必须同窗：generation 必须与当前持锁令牌一致。"""
    fid = f14.prepare_sealed("A3")
    before = len(f14.formal_lots(fid))

    ac = f14.acquire_direct(INSPECT_LOCK_KEY, ttl=180)
    assert ac["ok"] is True
    same_gen = ac["res"]["generation"]
    forged_gen = same_gen + 7
    res = f14.submit_direct(fid, INSPECT_LOCK_KEY, forged_gen)
    assert res["ok"] is False, f"伪 generation 仍落正式行: {res}"
    assert res["status"] == 409

    after = len(f14.formal_lots(fid))
    assert after == before, f"伪 generation 仍新增正式检选行: before={before} after={after}"


def test_key_escape_formal_inspect_creates_no_row(f14):
    """换一把锁键不得绕过「检选落级互斥」这道唯一闸。"""
    fid = f14.prepare_sealed("A4")
    before = len(f14.formal_lots(fid))

    ac = f14.acquire_direct("旁路锁", ttl=180)
    assert ac["ok"] is True
    gen = ac["res"]["generation"]
    res = f14.submit_direct(fid, "旁路锁", gen)
    assert res["ok"] is False, f"旁路锁键仍落正式行: {res}"
    assert res["status"] == 409

    after = len(f14.formal_lots(fid))
    assert after == before, f"旁路锁键仍新增正式检选行: before={before} after={after}"
