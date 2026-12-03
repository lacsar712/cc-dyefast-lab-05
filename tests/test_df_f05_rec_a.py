# -*- coding: utf-8 -*-
"""df_f05 · 失败测甲（rec_a）。

LOT-秋香03 / RC-秋香-C 已是「定方」，调液席点「回改试配」后：
  1. 回改写口必须拒（任何调用方都不能把定方改回试配）；
  2. 试配行数不增、配方表总行数（正式列）不涨；
  3. 拒因必须持久化并停在配方详情条（dye_recipe.reject_reason），列表也读得到；
  4. 配方记录始终保持「定方」；
  5. 只挡「定方 -> 试配」这一条回改：用新配方号建试配改版仍然允许。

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
from services import recipe_svc  # noqa: E402


QIUXIANG_LOT = "LOT-秋香03"
QIUXIANG_RECIPE_NO = "RC-秋香-C"


@pytest.fixture()
def lab(tmp_path, monkeypatch):
    """每个用例一个全新 SQLite 库（直接改 db 模块路径，兼容导入期绑定）。"""
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("DYEFAST_DATA", str(data_dir))
    monkeypatch.setattr(db, "DATA_DIR", data_dir)
    monkeypatch.setattr(db, "DB_PATH", data_dir / "dyefast.sqlite3")
    db.ensure_db()
    seed_data()
    return {"data_dir": data_dir}


def _qiuxiang() -> dict:
    row = next(r for r in recipe_svc.list_items(500) if r.get("recipe_no") == QIUXIANG_RECIPE_NO)
    return row


def _status_hist() -> dict[str, int]:
    return db.table_status_histogram("dye_recipe")


def test_rec_a01_定方走通用状态口回改试配必须被拒(lab):
    rc = _qiuxiang()
    assert rc["status"] == "定方"  # 夹具前提：秋香03 是定方
    before_hist = _status_hist()
    before_total = db.count_table("dye_recipe")

    with pytest.raises(ValueError) as excinfo:
        recipe_svc.update_status(rc["id"], "试配", "调液员甲")

    msg = str(excinfo.value)
    assert "定方" in msg and "试配" in msg, f"拒因必须点明定方禁回改试配：{msg!r}"

    after = recipe_svc.get_item(rc["id"])
    assert after["status"] == "定方", "配方详情必须对定方态"
    assert (after.get("reject_reason") or "").strip(), "拒因须停在配方详情条（reject_reason）"
    assert _status_hist() == before_hist, "试配行数不得增加"
    assert db.count_table("dye_recipe") == before_total, "配方册总行数（正式列）不得上涨"


def test_rec_a02_配方列表读得到拒因且连续回改不叠行(lab):
    rc = _qiuxiang()
    for actor in ("调液员甲", "调液员乙"):
        with pytest.raises(ValueError):
            recipe_svc.update_status(rc["id"], "试配", actor)

    listed = next(r for r in recipe_svc.list_items(500) if r["id"] == rc["id"])
    assert listed["status"] == "定方"
    assert (listed.get("reject_reason") or "").strip(), "配方列表必须读得到拒因"
    assert int(listed.get("reject_count") or 0) >= 2, "每次拒回都应计数留痕"

    audits = db.recent_audit(50)
    assert any(
        a.get("entity") == "dye_recipe" and "回改" in (a.get("detail") or "")
        for a in audits
    ), "回改被拒必须写审计留痕"

    # 两次拒回后仍然只有原来那一条秋香配方，没有叠出试配
    qiuxiang_rows = [r for r in recipe_svc.list_items(500) if r.get("lot_no") == QIUXIANG_LOT]
    assert len(qiuxiang_rows) == 1
    assert qiuxiang_rows[0]["recipe_no"] == QIUXIANG_RECIPE_NO
    assert qiuxiang_rows[0]["status"] == "定方"


def test_rec_a03_专用回改口同样拒并携带结构化拒因(lab):
    rc = _qiuxiang()
    revert = getattr(recipe_svc, "revert_to_trial", None)
    assert callable(revert), "recipe_svc 必须提供专用回改写口 revert_to_trial"

    with pytest.raises(ValueError) as excinfo:
        revert(rc["id"], "调液员甲")

    err = excinfo.value
    reason = getattr(err, "reason", None) or str(err)
    assert "定方" in reason and "试配" in reason
    after = recipe_svc.get_item(rc["id"])
    assert after["status"] == "定方"
    assert (after.get("reject_reason") or "").strip()


def test_rec_a04_只挡定方回改_新配方号建试配改版仍允许(lab):
    """配方席只挡「定方记录回改试配」；合法改版是新建试配配方号，不得误伤。"""
    item = recipe_svc.create_item(
        {
            "recipe_no": "RC-秋香-C2",
            "lot_no": QIUXIANG_LOT,
            "dye_code": "OLIVE-C-REV",
            "status": "试配",
            "note": "定方后改版试配（新配方号）",
        },
        "调液员甲",
    )
    assert item["id"] and item["status"] == "试配"
    got = recipe_svc.get_item(item["id"])
    assert got["status"] == "试配"
    # 原定方条不受影响
    assert _qiuxiang()["status"] == "定方"
