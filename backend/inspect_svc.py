"""出窑检选：必须对齐已封存窑次。

甲路径（本仓择定，禁止与乙路径混写）：
  持锁校验与正式检选同事务；未持「检选落级互斥」锁则正式检选册零新行。
争用段：
  落败方只写 contention_traces，正式检选位禁写第二笔。
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from backend import auth, db
from backend import locks_svc

router = APIRouter(prefix="/api/inspect", tags=["inspect"])

FORMAL_LOT_GRADES = {"优等", "合格", "次品", "废品"}


class InspectIn(BaseModel):
    firing_id: int
    grade: str
    qty: int = Field(gt=0, le=100000)
    note: str = ""
    # 过渡兼容字段：服务端一律钉「检选落级互斥」，不接受调用方换键绕过。
    lock_key: str = ""
    mode: str = "formal"  # formal | shadow
    lock_generation: int | None = None
    lock_token: str | None = None


def _split_lots(conn) -> tuple[list[dict], list[dict]]:
    formal = db.rows(
        conn,
        """
        SELECT i.*, f.run_no, f.sealed
        FROM inspect_lots i JOIN firings f ON f.id=i.firing_id
        ORDER BY i.id DESC
        """,
    )
    shadow = db.rows(conn, "SELECT * FROM shadow_inspect ORDER BY id DESC LIMIT 50")
    return formal, shadow


@router.get("")
def list_lots(_user=Depends(auth.current_user)):
    """出窑检选页读数：正式级与争用痕分册对读，禁止把双成映成单笔成功假绿。"""
    conn = db.connect()
    try:
        formal, shadow = _split_lots(conn)
        traces = db.rows(conn, "SELECT * FROM contention_traces ORDER BY id DESC LIMIT 100")
        inspect_traces = [t for t in traces if t["lock_key"] == locks_svc.INSPECT_LOCK_KEY]
        return {
            "items": formal,
            "shadow": shadow,
            "formal_lots": formal,
            "contention_traces": inspect_traces,
            "formal_count": len(formal),
            "contention_count": len(inspect_traces),
        }
    finally:
        conn.close()


@router.post("")
def create_lot(body: InspectIn, user=Depends(auth.current_user)):
    if body.grade not in FORMAL_LOT_GRADES:
        raise HTTPException(status_code=400, detail="非法等级")
    conn = db.connect()
    try:
        firing = db.one(conn, "SELECT * FROM firings WHERE id=?", (body.firing_id,))
        if not firing:
            raise HTTPException(status_code=404, detail="窑次不存在")
        now = datetime.now(timezone.utc).isoformat()

        if body.mode == "shadow":
            # 乙路径只写影子意图；正式区升正前零新行。
            cur = conn.execute(
                "INSERT INTO shadow_inspect(firing_id, payload, created_at, status) VALUES (?,?,?,?)",
                (body.firing_id, json.dumps(body.model_dump(), ensure_ascii=False), now, "pending"),
            )
            db.audit(conn, user["username"], "inspect.shadow", f"firing:{body.firing_id}", body.model_dump())
            conn.commit()
            return {"shadow_id": cur.lastrowid, "status": "pending"}

        # 甲路径：唯一「检选落级互斥」锁键由服务端钉死。
        if body.lock_key and body.lock_key != locks_svc.INSPECT_LOCK_KEY:
            locks_svc.record_trace(
                conn,
                locks_svc.INSPECT_LOCK_KEY,
                user["username"],
                "denied",
                token=body.lock_token,
                note="换锁键不得绕过检选落级互斥",
            )
            conn.commit()
            raise HTTPException(status_code=409, detail="换锁键不得绕过检选落级互斥")

        # 持锁校验与正式检选同事务：同一 IMMEDIATE 窗口内校验、对齐、落库。
        conn.execute("BEGIN IMMEDIATE")
        holder = locks_svc.require_holder(
            conn,
            locks_svc.INSPECT_LOCK_KEY,
            user["username"],
            generation=body.lock_generation,
            token=body.lock_token,
        )

        if not firing["sealed"]:
            raise HTTPException(status_code=409, detail="窑次曲线未封存，正式检选禁止落库")
        seal = db.one(conn, "SELECT * FROM curve_seals WHERE firing_id=?", (body.firing_id,))
        if not seal:
            raise HTTPException(status_code=409, detail="缺少封存戳，账实不齐")

        # 同事务：持锁窗口内正式优级行号与锁令牌同窗写入。
        try:
            cur = conn.execute(
                """
                INSERT INTO inspect_lots(
                  firing_id, grade, qty, aligned_seal, created_at, operator, note,
                  lock_generation, lock_token
                )
                VALUES (?,?,?,1,?,?,?,?,?)
                """,
                (
                    body.firing_id,
                    body.grade,
                    body.qty,
                    now,
                    user["username"],
                    body.note,
                    holder["generation"],
                    holder.get("token"),
                ),
            )
        except sqlite3.IntegrityError:
            # 唯一正式级闸拦下第二笔：败方只留痕（令牌 + 第二笔预行号同窗导出）。
            predicted = db.one(conn, "SELECT COALESCE(MAX(id),0)+1 AS nid FROM inspect_lots")
            locks_svc.record_trace(
                conn,
                locks_svc.INSPECT_LOCK_KEY,
                user["username"],
                "denied",
                token=holder.get("token"),
                attempted_lot_id=int(predicted["nid"]) if predicted else None,
                note=f"正式级双影禁止：窑次 {body.firing_id} 等级 {body.grade} 已有正式行",
            )
            conn.commit()
            raise HTTPException(status_code=409, detail="正式级已存在，禁止第二笔")

        lid = cur.lastrowid
        db.audit(
            conn,
            user["username"],
            "inspect.formal",
            f"lot:{lid}",
            {
                **body.model_dump(),
                "lock_key": locks_svc.INSPECT_LOCK_KEY,
                "lock_generation": holder["generation"],
                "lock_token": holder.get("token"),
            },
        )
        conn.commit()
        return db.one(conn, "SELECT * FROM inspect_lots WHERE id=?", (lid,))
    finally:
        conn.close()
