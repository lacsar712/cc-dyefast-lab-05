# -*- coding: utf-8 -*-
"""色牢度染厂台 · 轧染开车（纺织印染主链，非冷链/坞检/矿样同骨）。

df_f05 开车旁锁：轧染推进到「轧染中/已落布」时，pad_svc 不依赖配方页单方面结论，
自己再走 dye_gate.recipe_gate_for_pad 联读一遍——坯布已点收且挂的是正式定方配方
（带定方切流锁号）才放行；试配/被回改的配方一律拒在开车口。
开车落锁时把 recipe_flow_lock.pad_run_no 绑到本开车物化包，账实跨表可联剔。
"""
from __future__ import annotations

from typing import Any

from db import audit, connect, now_iso
from services.policy import transition_note, validate_status

DRIVE_STATUSES = ("轧染中", "已落布")


def _recipe_side_lock(lot_no: str) -> dict[str, Any]:
    """开车旁锁：复用 dye_gate 联读判定（延迟导入避免包初始化顺序问题）。"""
    from services import dye_gate
    return dye_gate.recipe_gate_for_pad(lot_no)


def _annotate_pad(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if not row:
        return row
    item = dict(row)
    try:
        from services import dye_gate
        recipe = dye_gate.latest_formal_recipe(item.get("lot_no") or "") or dye_gate.latest_recipe(item.get("lot_no") or "")
        lock = dye_gate.latest_flow_lock_for_recipe(int(recipe["id"]) if recipe else None)
    except Exception:  # noqa: BLE001 - 注解失败不得拖垮开车列表
        recipe = None
        lock = None
    item["recipe_status"] = (recipe or {}).get("status") or ""
    item["recipe_no_formal"] = (recipe or {}).get("recipe_no") or ""
    item["lock_state"] = "锁定" if (recipe and recipe.get("status") == "定方") else ""
    item["lock_no"] = (lock or {}).get("lock_no") or (recipe or {}).get("lock_no") or ""
    item["recipe_reject_reason"] = (recipe or {}).get("reject_reason") or ""
    item["recipe_reject_count"] = int((recipe or {}).get("reject_count") or 0)
    return item


def list_items(limit: int = 200) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM pad_run ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [_annotate_pad(dict(r)) for r in rows]


def get_item(item_id: int) -> dict[str, Any] | None:
    with connect() as conn:
        r = conn.execute("SELECT * FROM pad_run WHERE id=?", (item_id,)).fetchone()
    return _annotate_pad(dict(r) if r else None)


def create_item(payload: dict[str, Any], actor: str) -> dict[str, Any]:
    data = dict(payload or {})
    data.setdefault("status", '待开')
    data.setdefault("note", '')
    data.setdefault("actor", 'system')
    if data.get("run_no") in (None, ""):
        raise ValueError("run_no不能为空")
    if data.get("lot_no") in (None, ""):
        raise ValueError("lot_no不能为空")
    if data.get("recipe_no") in (None, ""):
        raise ValueError("recipe_no不能为空")
    if data.get("speed_mpm") in (None, ""):
        raise ValueError("speed_mpm不能为空")
    if data.get("status") in (None, ""):
        raise ValueError("status不能为空")
    validate_status("pad_run", str(data["status"]))
    data["speed_mpm"] = float(data["speed_mpm"])

    # 直接以开车态建单也要过开车旁锁（待开建单不拦，后续 update_status 再锁）。
    if str(data["status"]) in DRIVE_STATUSES:
        gate = _recipe_side_lock(str(data.get("lot_no") or ""))
        if not gate.get("ok"):
            raise ValueError(f"轧染开车旁锁拒绝：{gate.get('reason') or '配方未定方'}")

    data["created_at"] = now_iso()
    data["updated_at"] = now_iso()
    if 'actor' in ['run_no', 'lot_no', 'recipe_no', 'speed_mpm', 'status', 'note', 'actor', 'created_at', 'updated_at']:
        data["actor"] = actor or data.get("actor") or "system"
    cols = ['run_no', 'lot_no', 'recipe_no', 'speed_mpm', 'status', 'note', 'actor', 'created_at', 'updated_at']
    values = [data.get(c) for c in cols]
    ph = ", ".join("?" for _ in cols)
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO pad_run (" + ", ".join(cols) + ") VALUES (" + ph + ")",
            values,
        )
        item_id = int(cur.lastrowid)
        if str(data["status"]) in DRIVE_STATUSES:
            conn.execute(
                "UPDATE recipe_flow_lock SET pad_run_no=? WHERE state='锁定' AND pad_run_no='' AND recipe_no=?",
                (data["run_no"], data["recipe_no"]),
            )
        conn.commit()
    audit("pad_run", item_id, "create", "轧染开车写入", actor)
    item = get_item(item_id)
    if not item:
        raise ValueError("写入后读取失败")
    return item


def update_status(item_id: int, status: str, actor: str) -> dict[str, Any]:
    if not status:
        raise ValueError("状态不能为空")
    validate_status("pad_run", status)
    old = get_item(item_id)
    if not old:
        raise ValueError("记录不存在")

    # 开车旁锁：进入轧染中/已落布前，独立联读配方定方与切流锁。
    if status in DRIVE_STATUSES:
        gate = _recipe_side_lock(str(old.get("lot_no") or ""))
        if not gate.get("ok"):
            raise ValueError(f"轧染开车旁锁拒绝：{gate.get('reason') or '配方未定方'}")

    with connect() as conn:
        conn.execute(
            "UPDATE pad_run SET status=?, updated_at=? WHERE id=?",
            (status, now_iso(), item_id),
        )
        if status in DRIVE_STATUSES:
            # 切流锁回绑本开车物化包（若锁先于开车建立）。
            conn.execute(
                "UPDATE recipe_flow_lock SET pad_run_no=? WHERE state='锁定' AND pad_run_no='' AND recipe_no=?",
                (old.get("run_no"), old.get("recipe_no")),
            )
        conn.commit()
    audit("pad_run", item_id, "status", transition_note("pad_run", str(old.get("status")), status), actor)
    item = get_item(item_id)
    if not item:
        raise ValueError("记录不存在")
    return item


def start_run(item_id: int, actor: str) -> dict[str, Any]:
    """显式「开车」动作：待开 -> 轧染中，旁锁与 update_status 同一道闸。"""
    return update_status(item_id, "轧染中", actor)


def search_keyword(kw: str) -> list[dict[str, Any]]:
    kw = (kw or "").strip()
    rows = list_items(500)
    if not kw:
        return rows
    return [r for r in rows if kw in "|".join(str(v) for v in r.values())]


def summarize() -> dict[str, Any]:
    rows = list_items(500)
    by: dict[str, int] = {}
    locked_bindings = 0
    for r in rows:
        st = str(r.get("status") or "未知")
        by[st] = by.get(st, 0) + 1
        if r.get("lock_state") == "锁定":
            locked_bindings += 1
    return {"title": "轧染开车", "total": len(rows), "by_status": by,
            "recipe_locked_bindings": locked_bindings}


def page_bundle() -> dict[str, Any]:
    return {
        "service": "pad_svc.py",
        "title": "轧染开车",
        "table": "pad_run",
        "summary": summarize(),
        "drive_side_lock": "推进轧染中/已落布前经 dye_gate.recipe_gate_for_pad 校验正式定方+切流锁",
        "note": "轧染开车写口只服务本工序；开车旁锁独立联读配方；下游可读须走 dye_gate 联读。",
    }


def lot_snapshot(lot_no: str) -> dict[str, Any]:
    with connect() as conn:
        cloth = conn.execute("SELECT * FROM cloth_lot WHERE lot_no=? ORDER BY id DESC LIMIT 1", (lot_no,)).fetchone()
        recipe = conn.execute("SELECT * FROM dye_recipe WHERE lot_no=? AND status='定方' ORDER BY id DESC LIMIT 1", (lot_no,)).fetchone()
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
        "recipe": dict(recipe) if recipe else None,
        "pad": _annotate_pad(dict(pad)) if pad else None,
        "wash": dict(wash) if wash else None,
        "rub": dict(rub) if rub else None,
        "light": dict(light) if light else None,
        "grade": dict(grade) if grade else None,
        "card": dict(card) if card else None,
    }


def loom_check_01() -> str:
    """织机值班核对 1：轧染开车与邻工序对照。"""
    s = summarize()
    return '轧染开车核对1 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def loom_check_02() -> str:
    """织机值班核对 2：轧染开车与邻工序对照。"""
    s = summarize()
    return '轧染开车核对2 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def loom_check_03() -> str:
    """织机值班核对 3：轧染开车与邻工序对照。"""
    s = summarize()
    return '轧染开车核对3 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def loom_check_04() -> str:
    """织机值班核对 4：轧染开车与邻工序对照。"""
    s = summarize()
    return '轧染开车核对4 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def loom_check_05() -> str:
    """织机值班核对 5：轧染开车与邻工序对照。"""
    s = summarize()
    return '轧染开车核对5 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def loom_check_06() -> str:
    """织机值班核对 6：轧染开车与邻工序对照。"""
    s = summarize()
    return '轧染开车核对6 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def loom_check_07() -> str:
    """织机值班核对 7：轧染开车与邻工序对照。"""
    s = summarize()
    return '轧染开车核对7 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def loom_check_08() -> str:
    """织机值班核对 8：轧染开车与邻工序对照。"""
    s = summarize()
    return '轧染开车核对8 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def loom_check_09() -> str:
    """织机值班核对 9：轧染开车与邻工序对照。"""
    s = summarize()
    return '轧染开车核对9 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def loom_check_10() -> str:
    """织机值班核对 10：轧染开车与邻工序对照。"""
    s = summarize()
    return '轧染开车核对10 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def loom_check_11() -> str:
    """织机值班核对 11：轧染开车与邻工序对照。"""
    s = summarize()
    return '轧染开车核对11 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def loom_check_12() -> str:
    """织机值班核对 12：轧染开车与邻工序对照。"""
    s = summarize()
    return '轧染开车核对12 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def loom_check_13() -> str:
    """织机值班核对 13：轧染开车与邻工序对照。"""
    s = summarize()
    return '轧染开车核对13 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def loom_check_14() -> str:
    """织机值班核对 14：轧染开车与邻工序对照。"""
    s = summarize()
    return '轧染开车核对14 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def loom_check_15() -> str:
    """织机值班核对 15：轧染开车与邻工序对照。"""
    s = summarize()
    return '轧染开车核对15 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def loom_check_16() -> str:
    """织机值班核对 16：轧染开车与邻工序对照。"""
    s = summarize()
    return '轧染开车核对16 total=' + str(s['total']) + ' by=' + str(s['by_status'])


def loom_bundle() -> list[str]:
    return [fn() for fn in [loom_check_01, loom_check_02, loom_check_03, loom_check_04, loom_check_05, loom_check_06, loom_check_07, loom_check_08, loom_check_09, loom_check_10, loom_check_11, loom_check_12, loom_check_13, loom_check_14, loom_check_15, loom_check_16]]
