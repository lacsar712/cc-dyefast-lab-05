# -*- coding: utf-8 -*-
"""染程只读联检（与 coldspan linkage / assay chain 语义正交）。

df_f05 读侧收口：配方读引用拆开「正式定方集合」与「试配集合」。
latest_recipe 正式定方优先，后插入的试配影子不得叠印定方；
recipe_kit_light 是配方齐套灯的唯一读模型：定方=绿但不可回改。
"""
from __future__ import annotations
from typing import Any
from db import connect
from services.policy import RECIPE_FIXED, RECIPE_TRIAL, recipe_kit_state

def _one(sql: str, args: tuple[Any, ...]) -> dict[str, Any] | None:
    with connect() as conn:
        r = conn.execute(sql, args).fetchone()
    return dict(r) if r else None

def latest_cloth(lot_no: str):
    return _one("SELECT * FROM cloth_lot WHERE lot_no=? ORDER BY id DESC LIMIT 1", (lot_no,))

def latest_formal_recipe(lot_no: str) -> dict[str, Any] | None:
    """正式集合：该批号下 status='定方' 的现行配方（定方切流锁对象）。"""
    return _one(
        "SELECT * FROM dye_recipe WHERE lot_no=? AND status=? ORDER BY id DESC LIMIT 1",
        (lot_no, RECIPE_FIXED),
    )

def latest_trial_recipe(lot_no: str) -> dict[str, Any] | None:
    """试配集合：该批号下最新一条试配（改版草稿/影子轨），永不顶掉正式定方。"""
    return _one(
        "SELECT * FROM dye_recipe WHERE lot_no=? AND status=? ORDER BY id DESC LIMIT 1",
        (lot_no, RECIPE_TRIAL),
    )

def latest_recipe(lot_no: str):
    """现行配方读引用：有定方取定方（正式集合），否则退回最新一行（纯试配批）。

    这是「取边后拆开定方与试配、不得叠印」的关键：旧实现 ORDER BY id DESC LIMIT 1
    会让一条更晚的试配影子把定方旗盖掉。
    """
    formal = latest_formal_recipe(lot_no)
    if formal:
        return formal
    return _one("SELECT * FROM dye_recipe WHERE lot_no=? ORDER BY id DESC LIMIT 1", (lot_no,))

def latest_flow_lock_for_recipe(recipe_id: int | None) -> dict[str, Any] | None:
    if not recipe_id:
        return None
    return _one(
        "SELECT * FROM recipe_flow_lock WHERE recipe_id=? AND state='锁定' ORDER BY id DESC LIMIT 1",
        (recipe_id,),
    )

def recipe_ledger_split(lot_no: str) -> dict[str, Any]:
    """配方册跨表账实拆分：formal=定方正式条，trials=全部试配条。"""
    with connect() as conn:
        formal = conn.execute(
            "SELECT * FROM dye_recipe WHERE lot_no=? AND status=? ORDER BY id DESC LIMIT 1",
            (lot_no, RECIPE_FIXED),
        ).fetchone()
        trials = conn.execute(
            "SELECT * FROM dye_recipe WHERE lot_no=? AND status=? ORDER BY id DESC",
            (lot_no, RECIPE_TRIAL),
        ).fetchall()
    formal_d = dict(formal) if formal else None
    trial_d = [dict(r) for r in trials]
    # 存在比定方更晚的试配行 = 旧轨影子/双写残留风险信号（读侧只标注，不自行改写）。
    overprint_risk = bool(formal_d and trial_d and int(trial_d[0]["id"]) > int(formal_d["id"]))
    return {
        "lot_no": lot_no,
        "formal": formal_d,
        "trials": trial_d,
        "formal_count": 1 if formal_d else 0,
        "trial_count": len(trial_d),
        "overprint_risk": overprint_risk,
        "read_rule": "formal(定方)优先；trial(试配)另列；最新行不叠印正式定方",
    }

def recipe_kit_light(lot_no: str) -> dict[str, Any]:
    """配方齐套灯：供配方列表/详情与开车详情对照。定方涂绿且回改开关锁死。"""
    r = latest_recipe(lot_no)
    lock = latest_flow_lock_for_recipe(int(r["id"]) if r else None)
    state = recipe_kit_state(r, lock)
    state.update({
        "lot_no": lot_no,
        "recipe_id": int(r["id"]) if r else None,
        "recipe_no": (r or {}).get("recipe_no"),
        "reject_reason": (r or {}).get("reject_reason") or "",
        "reject_count": int((r or {}).get("reject_count") or 0),
        "pad_run_no": (lock or {}).get("pad_run_no") or "",
        "overprint_risk": recipe_ledger_split(lot_no)["overprint_risk"],
    })
    return state

def latest_pad(lot_no: str):
    return _one("SELECT * FROM pad_run WHERE lot_no=? ORDER BY id DESC LIMIT 1", (lot_no,))

def latest_wash(lot_no: str):
    return _one("SELECT * FROM wash_fast WHERE lot_no=? ORDER BY id DESC LIMIT 1", (lot_no,))

def latest_rub(lot_no: str):
    return _one("SELECT * FROM rub_fast WHERE lot_no=? ORDER BY id DESC LIMIT 1", (lot_no,))

def latest_light(lot_no: str):
    return _one("SELECT * FROM light_fast WHERE lot_no=? ORDER BY id DESC LIMIT 1", (lot_no,))

def latest_grade(lot_no: str):
    return _one("SELECT * FROM delta_grade WHERE lot_no=? ORDER BY id DESC LIMIT 1", (lot_no,))

def latest_card(lot_no: str):
    return _one("SELECT * FROM shade_card WHERE lot_no=? ORDER BY id DESC LIMIT 1", (lot_no,))

def cloth_ready(lot_no: str) -> bool:
    c = latest_cloth(lot_no)
    return bool(c and c.get("status") == "已点收")

def recipe_fixed(lot_no: str) -> bool:
    r = latest_recipe(lot_no)
    return bool(r and r.get("status") == "定方")

def pad_fallen(lot_no: str) -> bool:
    p = latest_pad(lot_no)
    return bool(p and p.get("status") == "已落布")

def wash_ok(lot_no: str) -> bool:
    w = latest_wash(lot_no)
    return bool(w and w.get("status") == "达标")

def rub_ok(lot_no: str) -> bool:
    r = latest_rub(lot_no)
    return bool(r and r.get("status") == "达标")

def light_ok(lot_no: str) -> bool:
    l = latest_light(lot_no)
    return bool(l and l.get("status") == "达标")

def grade_pass(lot_no: str) -> bool:
    g = latest_grade(lot_no)
    return bool(g and g.get("status") == "已判" and g.get("rank") in ("A级", "B级"))

def explain_blockers(lot_no: str) -> list[str]:
    reasons: list[str] = []
    c = latest_cloth(lot_no)
    if not c:
        return ["坯布批号不存在"]
    if c.get("status") != "已点收":
        reasons.append("坯布仍待点收")
    r = latest_recipe(lot_no)
    if not r:
        reasons.append("尚无染液配方")
    elif r.get("status") != "定方":
        reasons.append("配方仍为试配")
    p = latest_pad(lot_no)
    if not p:
        reasons.append("尚无轧染开车")
    elif p.get("status") == "待开":
        reasons.append("轧染尚未开车")
    elif p.get("status") == "轧染中":
        reasons.append("轧染仍在开车中")
    for name, fn, ok_word in (
        ("皂洗", latest_wash, "达标"),
        ("摩擦", latest_rub, "达标"),
        ("日晒", latest_light, "达标"),
    ):
        row = fn(lot_no)
        if not row:
            reasons.append(f"尚无{name}牢度")
        elif row.get("status") == "未测":
            reasons.append(f"{name}牢度未测")
        elif row.get("status") != ok_word:
            reasons.append(f"{name}牢度未达标")
    g = latest_grade(lot_no)
    if not g:
        reasons.append("尚无色差判级")
    elif g.get("status") != "已判":
        reasons.append("色差仍待判")
    elif g.get("rank") == "退染":
        reasons.append("色差档为退染")
    return reasons

def can_seal_card(lot_no: str) -> dict[str, Any]:
    blockers = explain_blockers(lot_no)
    return {"ok": not blockers, "blockers": blockers, "lot_no": lot_no}

def snapshot(lot_no: str) -> dict[str, Any]:
    return {
        "lot_no": lot_no,
        "cloth": latest_cloth(lot_no),
        "recipe": latest_recipe(lot_no),
        "recipe_split": recipe_ledger_split(lot_no),
        "recipe_kit": recipe_kit_light(lot_no),
        "pad": latest_pad(lot_no),
        "wash": latest_wash(lot_no),
        "rub": latest_rub(lot_no),
        "light": latest_light(lot_no),
        "grade": latest_grade(lot_no),
        "card": latest_card(lot_no),
        "flags": {
            "cloth_ok": cloth_ready(lot_no),
            "recipe_ok": recipe_fixed(lot_no),
            "pad_ok": pad_fallen(lot_no),
            "wash_ok": wash_ok(lot_no),
            "rub_ok": rub_ok(lot_no),
            "light_ok": light_ok(lot_no),
            "grade_ok": grade_pass(lot_no),
        },
        "blockers": explain_blockers(lot_no),
    }

def lab_overview() -> dict[str, Any]:
    with connect() as conn:
        lots = [dict(r) for r in conn.execute("SELECT lot_no, status FROM cloth_lot ORDER BY id DESC LIMIT 40").fetchall()]
        pending_pad = int(conn.execute("SELECT COUNT(*) AS c FROM pad_run WHERE status!='已落布'").fetchone()["c"])
        fail_wash = int(conn.execute("SELECT COUNT(*) AS c FROM wash_fast WHERE status='未达标'").fetchone()["c"])
        draft_cards = int(conn.execute("SELECT COUNT(*) AS c FROM shade_card WHERE status='草稿色卡'").fetchone()["c"])
        reject = int(conn.execute("SELECT COUNT(*) AS c FROM delta_grade WHERE rank='退染'").fetchone()["c"])
        locked_recipes = int(conn.execute("SELECT COUNT(*) AS c FROM recipe_flow_lock WHERE state='锁定'").fetchone()["c"])
        revert_refused = int(conn.execute("SELECT COALESCE(SUM(reject_count),0) AS c FROM dye_recipe").fetchone()["c"])
    risky = [{"lot_no": x["lot_no"], "blockers": explain_blockers(x["lot_no"])} for x in lots[:15] if explain_blockers(x["lot_no"])]
    return {
        "lots": lots,
        "pending_pad": pending_pad,
        "fail_wash": fail_wash,
        "draft_cards": draft_cards,
        "reject_grades": reject,
        "locked_recipes": locked_recipes,
        "revert_refused_count": revert_refused,
        "risky": risky,
        "note": "总览只读；定方切流锁与回改拒因跨表联剔。",
    }

def evaluate(lot_no: str) -> dict[str, Any]:
    return {"snapshot": snapshot(lot_no), "seal": can_seal_card(lot_no), "blockers": explain_blockers(lot_no)}

def refusal_examples() -> list[str]:
    return [
        "待点收坯布不得定方",
        "试配配方不得轧染开车",
        "定方配方禁回改试配（切流锁硬拒，拒因落配方详情条）",
        "轧染中禁止测三项牢度",
        "三项牢度未测不得判色差",
        "退染色差不得封出厂色卡",
        "草稿色卡不得冒充已封样",
    ]

def self_check() -> dict[str, Any]:
    return {"helpers": ["cloth_ready", "recipe_fixed", "latest_formal_recipe", "latest_trial_recipe",
                        "recipe_ledger_split", "recipe_kit_light", "pad_fallen", "wash_ok", "rub_ok",
                        "light_ok", "grade_pass", "explain_blockers", "can_seal_card"],
            "refusals": refusal_examples()}


def stage_matrix(lot_no: str) -> list[dict[str, Any]]:
    """八工序可读矩阵，供色卡页与验收脚本对照。"""
    rows = [
        ("坯布入厂", latest_cloth(lot_no), "已点收"),
        ("染液配方", latest_recipe(lot_no), "定方"),
        ("轧染开车", latest_pad(lot_no), "已落布"),
        ("皂洗牢度", latest_wash(lot_no), "达标"),
        ("摩擦牢度", latest_rub(lot_no), "达标"),
        ("日晒牢度", latest_light(lot_no), "达标"),
        ("色差判级", latest_grade(lot_no), "已判"),
        ("出厂色卡", latest_card(lot_no), "已封样"),
    ]
    out: list[dict[str, Any]] = []
    for name, row, expect in rows:
        st = str((row or {}).get("status") or "缺失")
        out.append({
            "stage": name,
            "status": st,
            "expect": expect,
            "ok": bool(row) and (st == expect or (name == "色差判级" and st == "已判" and (row or {}).get("rank") in ("A级", "B级"))),
            "present": bool(row),
        })
    return out


def fastness_bundle(lot_no: str) -> dict[str, Any]:
    """三项牢度并读；任一未测则判级口应拒。"""
    wash = latest_wash(lot_no)
    rub = latest_rub(lot_no)
    light = latest_light(lot_no)
    missing = []
    if not wash or wash.get("status") == "未测":
        missing.append("皂洗")
    if not rub or rub.get("status") == "未测":
        missing.append("摩擦")
    if not light or light.get("status") == "未测":
        missing.append("日晒")
    failed = []
    if wash and wash.get("status") == "未达标":
        failed.append("皂洗")
    if rub and rub.get("status") == "未达标":
        failed.append("摩擦")
    if light and light.get("status") == "未达标":
        failed.append("日晒")
    return {
        "lot_no": lot_no,
        "wash": wash,
        "rub": rub,
        "light": light,
        "missing": missing,
        "failed": failed,
        "all_ok": not missing and not failed,
    }


def pad_gate_for_fastness(lot_no: str) -> dict[str, Any]:
    """轧染未落布时三项牢度写口应拒。"""
    pad = latest_pad(lot_no)
    if not pad:
        return {"ok": False, "reason": "尚无轧染开车"}
    if pad.get("status") == "待开":
        return {"ok": False, "reason": "轧染尚未开车"}
    if pad.get("status") == "轧染中":
        return {"ok": False, "reason": "轧染仍在开车中，禁止测牢度"}
    if pad.get("status") != "已落布":
        return {"ok": False, "reason": f"轧染状态异常：{pad.get('status')}"}
    return {"ok": True, "reason": "", "run_no": pad.get("run_no")}


def recipe_gate_for_pad(lot_no: str) -> dict[str, Any]:
    """轧染开车旁锁的联读判定：坯布点收 + 正式定方配方 + 切流锁号。"""
    if not cloth_ready(lot_no):
        return {"ok": False, "reason": "坯布未点收"}
    r = latest_formal_recipe(lot_no)
    if not r:
        # 没有定方正式条时，若只有试配也要给试配拒因
        trial = latest_trial_recipe(lot_no)
        if trial:
            return {"ok": False, "reason": "配方仍为试配"}
        return {"ok": False, "reason": "尚无染液配方"}
    if r.get("status") != "定方":
        return {"ok": False, "reason": "配方仍为试配"}
    lock = latest_flow_lock_for_recipe(int(r["id"]))
    lock_no = (lock or {}).get("lock_no") or r.get("lock_no") or ""
    return {"ok": True, "reason": "", "recipe_no": r.get("recipe_no"),
            "recipe_id": r.get("id"), "lock_no": lock_no,
            "pad_run_no": (lock or {}).get("pad_run_no") or ""}


def grade_gate_for_card(lot_no: str) -> dict[str, Any]:
    g = latest_grade(lot_no)
    if not g:
        return {"ok": False, "reason": "尚无色差判级"}
    if g.get("status") != "已判":
        return {"ok": False, "reason": "色差仍待判"}
    if g.get("rank") == "退染":
        return {"ok": False, "reason": "色差档为退染，不得封色卡"}
    if g.get("rank") not in ("A级", "B级"):
        return {"ok": False, "reason": f"色差档不可封样：{g.get('rank')}"}
    return {"ok": True, "reason": "", "grade_no": g.get("grade_no"), "rank": g.get("rank")}


def triage_queue(limit: int = 20) -> list[dict[str, Any]]:
    with connect() as conn:
        lots = [str(r["lot_no"]) for r in conn.execute(
            "SELECT lot_no FROM cloth_lot ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()]
    queue: list[dict[str, Any]] = []
    for lot in lots:
        blockers = explain_blockers(lot)
        if blockers:
            queue.append({"lot_no": lot, "blocker_count": len(blockers), "top": blockers[:3], "stages": stage_matrix(lot)})
    queue.sort(key=lambda x: (-x["blocker_count"], x["lot_no"]))
    return queue


def dye_report(lot_no: str) -> dict[str, Any]:
    return {
        "lot_no": lot_no,
        "stages": stage_matrix(lot_no),
        "fastness": fastness_bundle(lot_no),
        "pad_gate": pad_gate_for_fastness(lot_no),
        "recipe_gate": recipe_gate_for_pad(lot_no),
        "recipe_kit": recipe_kit_light(lot_no),
        "recipe_ledger": recipe_ledger_split(lot_no),
        "grade_gate": grade_gate_for_card(lot_no),
        "seal": can_seal_card(lot_no),
        "snapshot": snapshot(lot_no),
        "blockers": explain_blockers(lot_no),
    }
