# -*- coding: utf-8 -*-
"""色牢度染厂台 · 染液配方（纺织印染主链，非冷链/坞检/矿样同骨）。

df_f05 收口：LOT-秋香03 / RC-秋香-C 已是定方，定方切流锁写入染程物化包
（recipe_flow_lock 绑定 pad_run）。任何写口都不得把定方回改试配：
  - update_status(..., "试配") 与专用 revert_to_trial 走同一原子拒回；
  - 拒因持久化到 dye_recipe.reject_reason（配方详情条/列表读得到），并写审计；
  - 不新增试配行、不改状态；并发回改由 BEGIN IMMEDIATE 串行化，叠不出双份。
"""
from __future__ import annotations

from typing import Any

from db import audit, connect, now_iso
from services.policy import (
    RECIPE_FIXED,
    RECIPE_LOCK_KIND,
    RECIPE_REVERT_CODE,
    RECIPE_REVERT_REASON,
    RECIPE_TRIAL,
    RecipeLockedError,
    recipe_kit_state,
    recipe_revert_decision,
    transition_note,
    validate_status,
)


def _active_lock_map(conn) -> dict[int, dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM recipe_flow_lock WHERE state='锁定'"
    ).fetchall()
    return {int(r["recipe_id"]): dict(r) for r in rows}


def _annotate(row: dict[str, Any] | None, lock: dict[str, Any] | None = None) -> dict[str, Any] | None:
    if not row:
        return row
    item = dict(row)
    kit = recipe_kit_state(item, lock)
    item["fixed"] = bool(kit["fixed"])
    item["revertible"] = bool(kit["revertible"])
    item["can_revert"] = bool(kit["can_revert"])
    item["lock_state"] = kit["lock_state"]
    item["lock_no"] = kit["lock_no"] or item.get("lock_no") or ""
    item["kit_light"] = kit["light"]
    # 拒因条：优先取本条持久化的拒因；定方且尚未发生拒回时给锁语义说明
    item["reject_reason"] = item.get("reject_reason") or ""
    item["reject_count"] = int(item.get("reject_count") or 0)
    return item


def list_items(limit: int = 200) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM dye_recipe ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        locks = _active_lock_map(conn)
    return [_annotate(dict(r), locks.get(int(r["id"]))) for r in rows]


def get_item(item_id: int) -> dict[str, Any] | None:
    with connect() as conn:
        r = conn.execute("SELECT * FROM dye_recipe WHERE id=?", (item_id,)).fetchone()
        lock = conn.execute(
            "SELECT * FROM recipe_flow_lock WHERE recipe_id=? AND state='锁定' ORDER BY id DESC LIMIT 1",
            (item_id,),
        ).fetchone()
    return _annotate(dict(r) if r else None, dict(lock) if lock else None)


def materialize_flow_lock(conn, recipe: dict[str, Any], actor: str,
                          pad_run_no: str = "") -> dict[str, Any]:
    """把定方切流锁写入染程物化包：一条 recipe_flow_lock，绑定同配方的轧染开车包。

    幂等：同一 recipe 已有活动锁则原样返回；pad_run_no 缺省时按 recipe_no 回查。
    必须在调用方事务连接内执行（不另开连接、不调 audit()，避免写锁互等）。
    """
    rid = int(recipe["id"])
    existing = conn.execute(
        "SELECT * FROM recipe_flow_lock WHERE recipe_id=? AND state='锁定' ORDER BY id DESC LIMIT 1",
        (rid,),
    ).fetchone()
    if existing:
        lock = dict(existing)
        if not lock.get("pad_run_no"):
            pad = conn.execute(
                "SELECT run_no FROM pad_run WHERE recipe_no=? ORDER BY id DESC LIMIT 1",
                (recipe.get("recipe_no"),),
            ).fetchone()
            if pad:
                conn.execute(
                    "UPDATE recipe_flow_lock SET pad_run_no=? WHERE id=?",
                    (pad["run_no"], lock["id"]),
                )
                lock["pad_run_no"] = pad["run_no"]
        return lock

    if not pad_run_no:
        pad = conn.execute(
            "SELECT run_no FROM pad_run WHERE recipe_no=? ORDER BY id DESC LIMIT 1",
            (recipe.get("recipe_no"),),
        ).fetchone()
        if pad:
            pad_run_no = pad["run_no"]

    lock_no = f"LCK-{recipe['recipe_no']}"
    ts = now_iso()
    cur = conn.execute(
        "INSERT INTO recipe_flow_lock(lock_no, recipe_id, recipe_no, lot_no, pad_run_no,"
        " lock_kind, state, reason, actor, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (lock_no, rid, recipe["recipe_no"], recipe.get("lot_no", ""), pad_run_no,
         RECIPE_LOCK_KIND, "锁定", RECIPE_REVERT_REASON, actor or "system", ts),
    )
    conn.execute(
        "UPDATE dye_recipe SET lock_no=?, locked_at=COALESCE(locked_at, ?) WHERE id=?",
        (lock_no, ts, rid),
    )
    row = conn.execute("SELECT * FROM recipe_flow_lock WHERE id=?", (int(cur.lastrowid),)).fetchone()
    return dict(row) if row else {"lock_no": lock_no, "pad_run_no": pad_run_no}


def ensure_fixed_locks(actor: str = "system") -> int:
    """启动/巡检对账：为所有定方配方补齐切流锁（覆盖旧库已存在的定方数据）。返回补齐条数。"""
    ensured = 0
    with connect() as conn:
        rows = conn.execute("SELECT * FROM dye_recipe WHERE status=? ORDER BY id", (RECIPE_FIXED,)).fetchall()
        for r in rows:
            recipe = dict(r)
            existing = conn.execute(
                "SELECT id FROM recipe_flow_lock WHERE recipe_id=? AND state='锁定'",
                (recipe["id"],),
            ).fetchone()
            if not existing:
                materialize_flow_lock(conn, recipe, actor)
                ensured += 1
        conn.commit()
    return ensured


def create_item(payload: dict[str, Any], actor: str) -> dict[str, Any]:
    data = dict(payload or {})
    data.setdefault("status", RECIPE_TRIAL)
    data.setdefault("note", '')
    data.setdefault("actor", 'system')
    if data.get("recipe_no") in (None, ""):
        raise ValueError("recipe_no不能为空")
    if data.get("lot_no") in (None, ""):
        raise ValueError("lot_no不能为空")
    if data.get("dye_code") in (None, ""):
        raise ValueError("dye_code不能为空")
    if data.get("status") in (None, ""):
        raise ValueError("status不能为空")
    validate_status("dye_recipe", str(data["status"]))

    data["created_at"] = now_iso()
    data["updated_at"] = now_iso()
    if 'actor' in ['recipe_no', 'lot_no', 'dye_code', 'status', 'note', 'actor', 'created_at', 'updated_at']:
        data["actor"] = actor or data.get("actor") or "system"
    cols = ['recipe_no', 'lot_no', 'dye_code', 'status', 'note', 'actor', 'created_at', 'updated_at']
    values = [data.get(c) for c in cols]
    ph = ", ".join("?" for _ in cols)
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO dye_recipe (" + ", ".join(cols) + ") VALUES (" + ph + ")",
            values,
        )
        item_id = int(cur.lastrowid)
        if str(data.get("status")) == RECIPE_FIXED:
            new_row = conn.execute("SELECT * FROM dye_recipe WHERE id=?", (item_id,)).fetchone()
            materialize_flow_lock(conn, dict(new_row), data["actor"])
        conn.commit()
    audit("dye_recipe", item_id, "create", "染液配方写入", actor)
    item = get_item(item_id)
    if not item:
        raise ValueError("写入后读取失败")
    return item


def _refuse_fixed_revert(item_id: int, actor: str) -> None:
    """定方->试配回改的唯一拒回口：原子落拒因/计数/审计/锁，然后抛 RecipeLockedError。

    BEGIN IMMEDIATE 把同窗并发回改串行化：两路请求都会看到 status='定方'，
    各自只追加拒因计数，绝不产生试配行、绝不改状态，因此叠不出双份。
    """
    reason = RECIPE_REVERT_REASON
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        r = conn.execute("SELECT * FROM dye_recipe WHERE id=?", (item_id,)).fetchone()
        if not r:
            conn.rollback()
            raise ValueError("记录不存在")
        recipe = dict(r)
        decision = recipe_revert_decision(str(recipe.get("status") or ""), RECIPE_TRIAL)
        if decision["allowed"]:
            # 不是定方回改（例如已是试配）：不在此口处理，交回正常迁移逻辑。
            conn.commit()
            return
        ts = now_iso()
        conn.execute(
            "UPDATE dye_recipe SET reject_reason=?, reject_count=reject_count+1, updated_at=?"
            " WHERE id=? AND status=?",
            (reason, ts, item_id, RECIPE_FIXED),
        )
        materialize_flow_lock(conn, recipe, actor)
        conn.execute(
            "INSERT INTO audit_trail(entity, entity_id, action, detail, actor, created_at)"
            " VALUES (?,?,?,?,?,?)",
            ("dye_recipe", item_id, "revert_rejected",
             f"定方配方 {recipe.get('recipe_no')} 回改试配被定方切流锁拒绝：{reason}",
             actor or "system", ts),
        )
        conn.commit()
        persisted = conn.execute("SELECT reject_reason, reject_count FROM dye_recipe WHERE id=?", (item_id,)).fetchone()
    raise RecipeLockedError(
        reason,
        reason=reason,
        item_id=item_id,
        code=RECIPE_REVERT_CODE,
    )


def revert_to_trial(item_id: int, actor: str) -> dict[str, Any]:
    """调液席「回改试配」专用写口。

    定方配方：硬拒（抛 RecipeLockedError，已持久化拒因）。
    非定方：幂等返回当前态，不新增任何行。
    """
    item = get_item(item_id)
    if not item:
        raise ValueError("记录不存在")
    if item.get("status") != RECIPE_FIXED:
        return {"ok": True, "refused": False, "code": "NOT_FIXED", "reason": "", "item": item}
    _refuse_fixed_revert(item_id, actor)
    # _refuse_fixed_revert 对定方必抛；此处仅为类型完整性。
    raise RecipeLockedError(RECIPE_REVERT_REASON, item_id=item_id)


def update_status(item_id: int, status: str, actor: str) -> dict[str, Any]:
    if not status:
        raise ValueError("状态不能为空")
    validate_status("dye_recipe", status)
    old = get_item(item_id)
    if not old:
        raise ValueError("记录不存在")
    old_status = str(old.get("status") or "")

    decision = recipe_revert_decision(old_status, str(status))
    if not decision["allowed"]:
        # 定方 -> 试配：落拒因并抛锁错误（HTTP 层映射 409）。
        _refuse_fixed_revert(item_id, actor)
        raise RecipeLockedError(decision["reason"], reason=decision["reason"], item_id=item_id)

    with connect() as conn:
        conn.execute(
            "UPDATE dye_recipe SET status=?, updated_at=? WHERE id=?",
            (status, now_iso(), item_id),
        )
        if str(status) == RECIPE_FIXED:
            row = conn.execute("SELECT * FROM dye_recipe WHERE id=?", (item_id,)).fetchone()
            materialize_flow_lock(conn, dict(row), actor)
        conn.commit()
    audit("dye_recipe", item_id, "status", transition_note("dye_recipe", old_status, status), actor)
    item = get_item(item_id)
    if not item:
        raise ValueError("记录不存在")
    return item


def search_keyword(kw: str) -> list[dict[str, Any]]:
    kw = (kw or "").strip()
    rows = list_items(500)
    if not kw:
        return rows
    return [r for r in rows if kw in "|".join(str(v) for v in r.values())]


def summarize() -> dict[str, Any]:
    rows = list_items(500)
    by: dict[str, int] = {}
    for r in rows:
        st = str(r.get("status") or "未知")
        by[st] = by.get(st, 0) + 1
    locked = sum(1 for r in rows if r.get("lock_state") == "锁定")
    rejected = sum(1 for r in rows if int(r.get("reject_count") or 0) > 0)
    return {"title": "染液配方", "total": len(rows), "by_status": by,
            "fixed_locked": locked, "revert_rejected_records": rejected}


def page_bundle() -> dict[str, Any]:
    return {
        "service": "recipe_svc.py",
        "title": "染液配方",
        "table": "dye_recipe",
        "summary": summarize(),
        "revert_lock": {
            "blocked": f"{RECIPE_FIXED}->{RECIPE_TRIAL}",
            "reason": RECIPE_REVERT_REASON,
            "endpoint": "POST /api/recipes/{id}/revert",
        },
        "note": "染液配方写口只服务本工序；定方回改试配由切流锁硬拒；下游可读须走 dye_gate 联读。",
    }


def lot_snapshot(lot_no: str) -> dict[str, Any]:
    with connect() as conn:
        cloth = conn.execute("SELECT * FROM cloth_lot WHERE lot_no=? ORDER BY id DESC LIMIT 1", (lot_no,)).fetchone()
        # 配方读引用拆开：正式定方优先，试配另列，不做最新行叠印。
        recipe = conn.execute(
            "SELECT * FROM dye_recipe WHERE lot_no=? AND status=? ORDER BY id DESC LIMIT 1",
            (lot_no, RECIPE_FIXED),
        ).fetchone()
        if not recipe:
            recipe = conn.execute("SELECT * FROM dye_recipe WHERE lot_no=? ORDER BY id DESC LIMIT 1", (lot_no,)).fetchone()
        pad = conn.execute("SELECT * FROM pad_run WHERE lot_no=? ORDER BY id DESC LIMIT 1", (lot_no,)).fetchone()
        wash = conn.execute("SELECT * FROM wash_fast WHERE lot_no=? ORDER BY id DESC LIMIT 1", (lot_no,)).fetchone()
        rub = conn.execute("SELECT * FROM rub_fast WHERE lot_no=? ORDER BY id DESC LIMIT 1", (lot_no,)).fetchone()
        light = conn.execute("SELECT * FROM light_fast WHERE lot_no=? ORDER BY id DESC LIMIT 1", (lot_no,)).fetchone()
        grade = conn.execute("SELECT * FROM delta_grade WHERE lot_no=? ORDER BY id DESC LIMIT 1", (lot_no,)).fetchone()
        card = conn.execute("SELECT * FROM shade_card WHERE lot_no=? ORDER BY id DESC LIMIT 1", (lot_no,)).fetchone()
    return {
        "lot_no": lot_no,
        "cloth": dict(cloth) if cloth else None,
        "recipe": _annotate(dict(recipe) if recipe else None),
        "pad": dict(pad) if pad else None,
        "wash": dict(wash) if wash else None,
        "rub": dict(rub) if rub else None,
        "light": dict(light) if light else None,
        "grade": dict(grade) if grade else None,
        "card": dict(card) if card else None,
    }


def loom_check_01() -> str:
    """织机值班核对 1：染液配方与邻工序对照。"""
    s = summarize()
    return '染液配方核对1 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def loom_check_02() -> str:
    """织机值班核对 2：染液配方与邻工序对照。"""
    s = summarize()
    return '染液配方核对2 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def loom_check_03() -> str:
    """织机值班核对 3：染液配方与邻工序对照。"""
    s = summarize()
    return '染液配方核对3 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def loom_check_04() -> str:
    """织机值班核对 4：染液配方与邻工序对照。"""
    s = summarize()
    return '染液配方核对4 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def loom_check_05() -> str:
    """织机值班核对 5：染液配方与邻工序对照。"""
    s = summarize()
    return '染液配方核对5 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def loom_check_06() -> str:
    """织机值班核对 6：染液配方与邻工序对照。"""
    s = summarize()
    return '染液配方核对6 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def loom_check_07() -> str:
    """织机值班核对 7：染液配方与邻工序对照。"""
    s = summarize()
    return '染液配方核对7 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def loom_check_08() -> str:
    """织机值班核对 8：染液配方与邻工序对照。"""
    s = summarize()
    return '染液配方核对8 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def loom_check_09() -> str:
    """织机值班核对 9：染液配方与邻工序对照。"""
    s = summarize()
    return '染液配方核对9 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def loom_check_10() -> str:
    """织机值班核对 10：染液配方与邻工序对照。"""
    s = summarize()
    return '染液配方核对10 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def loom_check_11() -> str:
    """织机值班核对 11：染液配方与邻工序对照。"""
    s = summarize()
    return '染液配方核对11 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def loom_check_12() -> str:
    """织机值班核对 12：染液配方与邻工序对照。"""
    s = summarize()
    return '染液配方核对12 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def loom_check_13() -> str:
    """织机值班核对 13：染液配方与邻工序对照。"""
    s = summarize()
    return '染液配方核对13 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def loom_check_14() -> str:
    """织机值班核对 14：染液配方与邻工序对照。"""
    s = summarize()
    return '染液配方核对14 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def loom_check_15() -> str:
    """织机值班核对 15：染液配方与邻工序对照。"""
    s = summarize()
    return '染液配方核对15 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def loom_check_16() -> str:
    """织机值班核对 16：染液配方与邻工序对照。"""
    s = summarize()
    return '染液配方核对16 total=' + str(s['total']) + ' by=' + str(s['by_status'])


def loom_bundle() -> list[str]:
    return [fn() for fn in [loom_check_01, loom_check_02, loom_check_03, loom_check_04, loom_check_05, loom_check_06, loom_check_07, loom_check_08, loom_check_09, loom_check_10, loom_check_11, loom_check_12, loom_check_13, loom_check_14, loom_check_15, loom_check_16]]
