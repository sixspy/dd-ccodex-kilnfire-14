"""kilnfire-14 失败测乙：出窑检选页把双成映成单笔成功假绿。

盯点：争用下两路同抢「检选落级互斥」，页面/接口不得把「落败方只留争用痕」
渲染成两笔均成功的假绿；落败方正式检选位必须零新行。
"""
from __future__ import annotations

import json

from tests.conftest import INSPECT_LOCK_KEY


def test_page_snapshot_shows_single_winner_not_fake_green(f14):
    """页面快照必须能分辨落败方（争用痕），不能把双成渲染成单笔成功。"""
    fid = f14.prepare_sealed("B1")

    # 先持锁，再让另一路在争用中落败
    ac = f14.acquire_direct(INSPECT_LOCK_KEY, ttl=180, username="chief")
    assert ac["ok"] is True
    gen = ac["res"]["generation"]
    win = f14.submit_direct(fid, INSPECT_LOCK_KEY, gen, username="chief")
    assert win["ok"] is True, f"持锁正式检选应成功: {win}"

    lose = f14.submit_direct(fid, INSPECT_LOCK_KEY, gen, username="inspector")
    assert lose["ok"] is False, f"非持锁人竟然成功: {lose}"
    assert lose["status"] == 409

    lots = f14.formal_lots(fid)
    assert len(lots) == 1, f"正式级应仅一笔: {lots}"

    # 页面快照：检选列表 + 争用痕分册对读
    snap = f14.client.get("/api/inspect", headers=f14.headers)
    assert snap.status_code == 200
    data = snap.json()
    # 页面必须单独给出争用痕/正式级分册，不能把双成映成单笔成功
    assert "formal_lots" in data and "contention_traces" in data, (
        f"检选页缺少正式级/争用痕分册字段，双成会被映成假绿: keys={sorted(data)}"
    )
    assert data["formal_lots"].count == 1 or len(data["formal_lots"]) == 1, f"正式级分册不符: {data}"
    traces = data.get("contention_traces") or []
    lost = [t for t in traces if t["result"] in ("lost", "denied") and t["lock_key"] == INSPECT_LOCK_KEY]
    assert lost, f"落败方未留争用痕: traces={traces}"
    assert data["formal_lots"][0]["firing_id"] == fid


def test_inspect_page_does_not_double_render_success(f14):
    """出窑检选页只有「持锁窗口内一笔升正」才能显示成功，不得只改文案。"""
    fid = f14.prepare_sealed("B2")
    ac = f14.acquire_direct(INSPECT_LOCK_KEY, ttl=180, username="chief")
    gen = ac["res"]["generation"]
    win = f14.submit_direct(fid, INSPECT_LOCK_KEY, gen, username="chief")
    assert win["ok"] is True
    lose = f14.submit_direct(fid, INSPECT_LOCK_KEY, gen, username="firer")
    assert lose["ok"] is False

    assert len(f14.formal_lots(fid)) == 1
    # 争用痕必须同时能按锁键检索，且与正式级分册对读不混
    traces = [t for t in f14.traces() if t["lock_key"] == INSPECT_LOCK_KEY]
    assert any(t["result"] in ("lost", "denied") for t in traces), f"缺争用痕: {traces}"

    # 正式级行号与落败痕不得同窗混写
    formal = f14.formal_lots(fid)[0]
    for t in traces:
        if t["result"] in ("lost", "denied"):
            assert not json.dumps(t, ensure_ascii=False).startswith(str(formal["id"])), "争用痕混进正式级"


def test_shadow_mode_not_counted_as_formal(f14):
    """影子检选意图不得被页面计为正式级，正式区升正前保持零行。"""
    fid = f14.prepare_sealed("B3")
    r = f14.client.post(
        "/api/inspect",
        headers=f14.headers,
        json={"firing_id": fid, "grade": "优等", "qty": 5, "mode": "shadow"},
    )
    assert r.status_code == 200, r.text
    assert r.json().get("status") == "pending"
    assert len(f14.formal_lots(fid)) == 0, "影子意图被误计正式级"
