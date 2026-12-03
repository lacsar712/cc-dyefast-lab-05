# -*- coding: utf-8 -*-
"""染程状态策略（纺织色牢度语义，非扣留/贯验）。"""
from __future__ import annotations
from typing import Any

ALLOWED_STATUS = {
    "cloth_lot": {"待点收", "已点收"},
    "dye_recipe": {"试配", "定方"},
    "pad_run": {"待开", "轧染中", "已落布"},
    "wash_fast": {"未测", "达标", "未达标"},
    "rub_fast": {"未测", "达标", "未达标"},
    "light_fast": {"未测", "达标", "未达标"},
    "delta_grade": {"待判", "已判"},
    "shade_card": {"草稿色卡", "已封样", "作废"},
}
RANKS = {"待定", "A级", "B级", "退染"}

# ---- df_f05：定方配方禁回改试配（recipe_svc / pad_svc / dye_gate 共用同一判定） ----
RECIPE_TRIAL = "试配"
RECIPE_FIXED = "定方"
RECIPE_REVERT_ACTION = "回改试配"
RECIPE_LOCK_KIND = "定方切流"
RECIPE_REVERT_REASON = (
    "定方配方已切流锁定并物化入染程（轧染开车包），禁止回改试配；"
    "配方册与定方旗不得分裂，如需改版请另立新配方号走试配。"
)
RECIPE_REVERT_CODE = "RECIPE_FIXED_LOCKED"

PAGE_HINTS = {
    "cloths": "待点收坯布不得挂定方配方。",
    "recipes": "试配可改；定方后才允许轧染开车；定方禁回改试配。",
    "pads": "轧染中禁止三项牢度写入；已落布才可测。",
    "washes": "皂洗未测阻断色差判级。",
    "rubs": "摩擦未测阻断色差判级。",
    "lights": "日晒未测阻断色差判级。",
    "grades": "退染不得封出厂色卡。",
    "cards": "草稿色卡不得冒充已封样对外。",
}

def validate_status(table: str, status: str) -> None:
    allowed = ALLOWED_STATUS.get(table)
    if not allowed:
        raise ValueError(f"未知表 {table}")
    if status not in allowed:
        raise ValueError(f"状态「{status}」非法，允许：{' / '.join(sorted(allowed))}")

def validate_rank(rank: str) -> None:
    if rank not in RANKS:
        raise ValueError("色差档只能是 待定 / A级 / B级 / 退染")

def transition_note(table: str, old: str, new: str) -> str:
    return f"{table} 从 {old} 改为 {new}；染程联读须重算。"


class RecipeLockedError(ValueError):
    """定方配方处于定方切流锁下，回改试配被拒。携带稳定拒因与配方 id。"""

    def __init__(self, message: str = RECIPE_REVERT_REASON, *, reason: str | None = None,
                 item_id: int | None = None, code: str = RECIPE_REVERT_CODE) -> None:
        super().__init__(message)
        self.reason = reason or message
        self.item_id = item_id
        self.code = code


def recipe_revert_decision(old_status: str | None, new_status: str | None) -> dict[str, Any]:
    """dye_recipe 状态迁移判定。

    唯一被钉死的回改方向：定方 -> 试配。其余迁移（试配->定方确认、同态、新建）放行。
    """
    if old_status == RECIPE_FIXED and new_status == RECIPE_TRIAL:
        return {"allowed": False, "code": RECIPE_REVERT_CODE, "reason": RECIPE_REVERT_REASON}
    return {"allowed": True, "code": "", "reason": ""}


def recipe_kit_state(row: dict[str, Any] | None, lock: dict[str, Any] | None = None) -> dict[str, Any]:
    """配方齐套灯 / 回改开关的唯一读模型判定（列表、详情、dye_gate 联读共用）。

    - 定方：齐套灯绿（可用于轧染开车），但「回改试配」永远不可用，锁态=锁定；
    - 试配：齐套灯黄（未定方不可开车），本就不是回改目标；
    - 无记录：红灯。
    """
    if not row:
        return {
            "present": False, "fixed": False, "status": "",
            "revertible": False, "can_revert": False,
            "lock_state": "无配方", "lock_no": "", "light": "red",
            "reason": "尚无染液配方",
        }
    status = str(row.get("status") or "")
    fixed = status == RECIPE_FIXED
    lock_no = str((lock or {}).get("lock_no") or row.get("lock_no") or "")
    if fixed:
        return {
            "present": True, "fixed": True, "status": status,
            "revertible": False, "can_revert": False,
            "lock_state": "锁定", "lock_no": lock_no, "light": "green",
            "reason": RECIPE_REVERT_REASON,
        }
    return {
        "present": True, "fixed": False, "status": status,
        "revertible": False, "can_revert": False,
        "lock_state": status or "未知", "lock_no": "", "light": "amber",
        "reason": "配方仍为试配；确认定方后才允许轧染开车",
    }


def seal_gate_text() -> list[str]:
    return [
        "坯布须已点收",
        "配方须定方",
        "轧染须已落布",
        "皂洗/摩擦/日晒均须达标",
        "色差须已判且非退染",
    ]

def policy_bundle() -> dict[str, Any]:
    return {
        "allowed_status": {k: sorted(v) for k, v in ALLOWED_STATUS.items()},
        "ranks": sorted(RANKS),
        "page_hints": [{"slug": k, "hint": v} for k, v in PAGE_HINTS.items()],
        "seal_gates": seal_gate_text(),
        "recipe_revert_lock": {
            "blocked_transition": f"{RECIPE_FIXED}->{RECIPE_TRIAL}",
            "code": RECIPE_REVERT_CODE,
            "reason": RECIPE_REVERT_REASON,
            "form": "定方切流锁写入染程物化包（recipe_flow_lock 绑定 pad_run），配方册读正式集合",
        },
        "note": "本仓不使用扣留匣/齐套贯验/放行证语义；定方回改试配由切流锁硬拒。",
    }
