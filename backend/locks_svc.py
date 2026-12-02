"""窑次写口争用锁。

检选落级唯一入口：正式检选必须持有「检选落级互斥」锁，
且持锁令牌、generation 与正式优级行号必须同窗。
落败方只写争用痕（contention_traces），正式检选位零新行。
"""
from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from backend import auth, db

router = APIRouter(prefix="/api/locks", tags=["locks"])

# 检选落级唯一互斥键：服务端钉死，不接受调用方换键绕过。
INSPECT_LOCK_KEY = "检选落级互斥"


class AcquireIn(BaseModel):
    lock_key: str
    ttl_seconds: int = 120


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _expires_active(value: str | None, now: datetime) -> bool:
    if not value:
        return False
    try:
        return datetime.fromisoformat(value) > now
    except ValueError:
        return False


def record_trace(
    conn,
    lock_key: str,
    actor: str,
    result: str,
    *,
    token: str | None = None,
    attempted_lot_id: int | None = None,
    note: str = "",
) -> int:
    """争用痕：唯一副作用。败方不得借道此函数落正式级。"""
    cur = conn.execute(
        """
        INSERT INTO contention_traces(lock_key, actor, result, token, attempted_lot_id, note, created_at)
        VALUES (?,?,?,?,?,?,?)
        """,
        (lock_key, actor, result, token, attempted_lot_id, note, _now().isoformat()),
    )
    return int(cur.lastrowid)


@router.get("")
def list_locks(_user=Depends(auth.current_user)):
    conn = db.connect()
    try:
        return {
            "holders": db.rows(conn, "SELECT * FROM lock_holders"),
            "traces": db.rows(conn, "SELECT * FROM contention_traces ORDER BY id DESC LIMIT 100"),
        }
    finally:
        conn.close()


@router.post("/acquire")
def acquire(body: AcquireIn, user=Depends(auth.current_user)):
    conn = db.connect()
    try:
        now = _now()
        # 读-改-写必须一体，否则两路会同时读到旧行再各自升 generation。
        conn.execute("BEGIN IMMEDIATE")
        holder = db.one(conn, "SELECT * FROM lock_holders WHERE lock_key=?", (body.lock_key,))
        if holder and holder["holder"] != user["username"] and _expires_active(holder.get("expires_at"), now):
            record_trace(
                conn,
                body.lock_key,
                user["username"],
                "lost",
                token=holder.get("token"),
                note="锁被占用，落败方只留争用痕",
            )
            conn.commit()
            raise HTTPException(status_code=409, detail="锁被占用")
        gen = (holder["generation"] + 1) if holder else 1
        expires = (now + timedelta(seconds=body.ttl_seconds)).isoformat()
        token = f"{body.lock_key}#{gen}#{secrets.token_hex(8)}"
        conn.execute(
            """
            INSERT INTO lock_holders(lock_key, holder, generation, token, expires_at)
            VALUES (?,?,?,?,?)
            ON CONFLICT(lock_key) DO UPDATE SET holder=excluded.holder,
              generation=excluded.generation, token=excluded.token, expires_at=excluded.expires_at
            """,
            (body.lock_key, user["username"], gen, token, expires),
        )
        record_trace(conn, body.lock_key, user["username"], "won", token=token, note="")
        conn.commit()
        return {
            "lock_key": body.lock_key,
            "holder": user["username"],
            "generation": gen,
            "token": token,
            "expires_at": expires,
        }
    finally:
        conn.close()


@router.post("/release")
def release(lock_key: str, user=Depends(auth.current_user)):
    conn = db.connect()
    try:
        holder = db.one(conn, "SELECT * FROM lock_holders WHERE lock_key=?", (lock_key,))
        if not holder:
            return {"ok": True}
        if holder["holder"] != user["username"]:
            raise HTTPException(status_code=403, detail="非持锁人")
        conn.execute("DELETE FROM lock_holders WHERE lock_key=?", (lock_key,))
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()


def require_holder(
    conn,
    lock_key: str,
    username: str,
    *,
    generation: int | None = None,
    token: str | None = None,
    attempted_lot_id: int | None = None,
) -> dict:
    """持锁校验（甲路径）：未持锁 / 锁过期 / 令牌不符一律不落正式级。

    失败路径先写争用痕并提交，再抛 409，保证痕不被外层事务回滚吞掉。
    """
    now = _now()
    holder = db.one(conn, "SELECT * FROM lock_holders WHERE lock_key=?", (lock_key,))
    reason = ""
    if not holder or holder["holder"] != username:
        reason = "未持锁不得写正式"
    elif not _expires_active(holder.get("expires_at"), now):
        reason = "锁已过期，须重新抢锁"
    elif generation is not None and int(holder["generation"]) != int(generation):
        reason = "持锁令牌代次不符"
    elif token is not None and holder.get("token") != token:
        reason = "持锁令牌不符"
    if reason:
        record_trace(
            conn,
            lock_key,
            username,
            "denied",
            token=token or (holder.get("token") if holder else None),
            attempted_lot_id=attempted_lot_id,
            note=reason,
        )
        conn.commit()
        raise HTTPException(
            status_code=409,
            detail={
                "message": reason,
                "lock_key": lock_key,
                "lock_token": token,
                "attempted_lot_id": attempted_lot_id,
            },
        )
    assert holder is not None
    return holder
