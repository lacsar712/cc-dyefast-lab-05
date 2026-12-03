# -*- coding: utf-8 -*-
"""df_f05 · 失败测乙（rec_b）。

看「配方齐套灯」与染程联读：
  1. LOT-秋香03 的齐套灯必须把 RC-秋香-C 标为「定方切流锁定 / 不可回改」，
     绝不能把定方涂成「可回改试配」；
  2. 即使账里被塞入一条更晚的试配影子行（定方偷回试配、双写两轨的旧落点），
     dye_gate 的正式读引用仍必须拆开定方与试配：正式集合取定方，试配只入 trial 集合，
     不得叠印（latest_recipe 不得被后插入的试配行顶掉）；
  3. 配方列表与轧染开车详情对照：PAD-02 对照 RC-秋香-C 必须显示定方+切流锁；
     PAD-04 挂的是试配 RC-朱红-B，开车旁锁必须拒绝把它推进到「轧染中」。

本文件先于修复运行，对当前快照必须是红的。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND))

import db  # noqa: E402
from seed import seed_data  # noqa: E402
from services import cloth_svc, dye_gate, pad_svc, recipe_svc  # noqa: E402


QIUXIANG_LOT = "LOT-秋香03"
QIUXIANG_RECIPE_NO = "RC-秋香-C"
SHADOW_RECIPE_NO = "RC-秋香-C-SHADOW"


@pytest.fixture()
def lab(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("DYEFAST_DATA", str(data_dir))
    monkeypatch.setattr(db, "DATA_DIR", data_dir)
    monkeypatch.setattr(db, "DB_PATH", data_dir / "dyefast.sqlite3")
    db.ensure_db()
    seed_data()
    return {"data_dir": data_dir}


def _insert_shadow_trial() -> None:
    """直接跨表/跨写口塞一条更晚的试配影子，模拟旧轨双写。"""
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO dye_recipe(recipe_no, lot_no, dye_code, status, note, actor, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (SHADOW_RECIPE_NO, QIUXIANG_LOT, "OLIVE-C", "试配", "影子旧轨", "rogue",
             db.now_iso(), db.now_iso()),
        )
        conn.commit()


def test_rec_b01_齐套灯不得把定方涂成可回改(lab):
    lamp_fn = getattr(dye_gate, "recipe_kit_light", None)
    assert callable(lamp_fn), "dye_gate 必须提供配方齐套灯 recipe_kit_light"

    lamp = lamp_fn(QIUXIANG_LOT)
    assert lamp["recipe_no"] == QIUXIANG_RECIPE_NO
    assert lamp["fixed"] is True
    assert lamp["lock_state"] == "锁定"
    # 核心：定方态绝不可回改
    assert lamp["revertible"] is False
    assert lamp["can_revert"] is False
    assert "定方" in lamp["reason"] and "试配" in lamp["reason"]
    # 齐套灯对开车而言是齐的（绿），但回改入口必须是锁死的
    assert lamp["light"] in ("green", "ok")


def test_rec_b02_试配影子不得叠印正式定方读引用(lab):
    _insert_shadow_trial()

    # 旧的「最新行获胜」读法会把影子试配当成现行配方 —— 这正是叠印
    latest = dye_gate.latest_recipe(QIUXIANG_LOT)
    assert latest is not None
    assert latest["recipe_no"] == QIUXIANG_RECIPE_NO, "正式读引用必须取定方集合，不得被试配影子顶掉"
    assert latest["status"] == "定方"

    split_fn = getattr(dye_gate, "recipe_ledger_split", None)
    assert callable(split_fn), "dye_gate 必须把定方/试配读引用拆开（recipe_ledger_split）"
    split = split_fn(QIUXIANG_LOT)
    assert split["formal"]["recipe_no"] == QIUXIANG_RECIPE_NO
    assert {t["recipe_no"] for t in split["trials"]} >= {SHADOW_RECIPE_NO}

    blockers = dye_gate.explain_blockers(QIUXIANG_LOT)
    assert not any("配方仍为试配" in b for b in blockers), (
        "存在试配影子时联读阻断不得把正式定方误判为试配：%s" % blockers
    )

    report = dye_gate.dye_report(QIUXIANG_LOT)
    assert report["recipe_gate"]["ok"] is True
    assert report["recipe_gate"]["recipe_no"] == QIUXIANG_RECIPE_NO


def test_rec_b03_配方列表与开车详情对照_定方锁随物化包可见(lab):
    pads = pad_svc.list_items(500)
    pad02 = next(p for p in pads if p["run_no"] == "PAD-02")
    detail = pad_svc.get_item(pad02["id"])
    assert detail["lot_no"] == QIUXIANG_LOT
    assert detail["recipe_no"] == QIUXIANG_RECIPE_NO
    # 开车详情必须对照出配方定方态与切流锁（账实跨表联剔）
    assert detail.get("recipe_status") == "定方"
    assert detail.get("lock_state") == "锁定"

    gate = dye_gate.recipe_gate_for_pad(QIUXIANG_LOT)
    assert gate["ok"] is True
    assert gate["recipe_no"] == QIUXIANG_RECIPE_NO
    assert gate.get("lock_no"), "开车旁锁应回带切流锁号"

    # 配方列表行同样带锁态/拒因字段
    listed = next(r for r in recipe_svc.list_items(500) if r["recipe_no"] == QIUXIANG_RECIPE_NO)
    assert listed["status"] == "定方"
    assert listed.get("lock_state") == "锁定"


def test_rec_b04_试配配方的开车被pad旁锁拒绝且状态不动(lab):
    # LOT-朱红12 坯布先点收，把变量收敛到配方态：RC-朱红-B 仍是试配
    cloth = next(c for c in cloth_svc.list_items(500) if c["lot_no"] == "LOT-朱红12")
    cloth_svc.update_status(cloth["id"], "已点收", "调度")

    pad04 = next(p for p in pad_svc.list_items(500) if p["run_no"] == "PAD-04")
    assert pad04["status"] == "待开"
    assert pad04["recipe_no"] == "RC-朱红-B"

    with pytest.raises(ValueError, match="试配|定方|锁"):
        pad_svc.update_status(pad04["id"], "轧染中", "调液员乙")

    assert pad_svc.get_item(pad04["id"])["status"] == "待开", "被旁锁拒绝后开车状态不得推进"
