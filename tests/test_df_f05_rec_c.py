# -*- coding: utf-8 -*-
"""df_f05 · 争用失败测（rec_c）。

同一配方 RC-秋香-C（LOT-秋香03，定方）两名调液员在同一刻发起「回改试配」：
  - 修复前：两个请求都能把定方改成试配（双成），若回改走影子/新建档还会叠出双份试配；
  - 修复后：两路都必须被定方切流锁挡下，配方保持定方，试配行数与配方总行数不增，
    拒绝计数为 2（同窗回改档禁止叠成双份）。

HTTP 双请求版本由 scripts/race_df_recrev_05.py 对活服务执行；
本文件在服务层用屏障 + 线程池复现同一争用（每线程独立 sqlite 连接）。

本文件先于修复运行，对当前快照必须是红的。
"""
from __future__ import annotations

import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND))

import db  # noqa: E402
from seed import seed_data  # noqa: E402
from services import recipe_svc  # noqa: E402


QIUXIANG_RECIPE_NO = "RC-秋香-C"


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


def _qiuxiang_id() -> int:
    return next(r["id"] for r in recipe_svc.list_items(500) if r["recipe_no"] == QIUXIANG_RECIPE_NO)


def _concurrent_revert(target, id_: int, actors: list[str]) -> list[tuple[str, str]]:
    """所有线程在屏障处齐发，模拟同刻双请求。"""
    barrier = threading.Barrier(len(actors))
    outcomes: list[tuple[str, str]] = []
    lock = threading.Lock()

    def attempt(actor: str) -> None:
        barrier.wait()
        try:
            target(id_, "试配", actor) if target.__name__ == "update_status" else target(id_, actor)
            with lock:
                outcomes.append(("ok", ""))
        except Exception as exc:  # noqa: BLE001 - 争用下任何拒绝都要记录
            with lock:
                outcomes.append(("refused", f"{type(exc).__name__}: {exc}"))

    with ThreadPoolExecutor(max_workers=len(actors)) as pool:
        futs = [pool.submit(attempt, actor) for actor in actors]
        for f in futs:
            f.result()
    return outcomes


def test_rec_c01_两名调液员同刻回改_双双被挡不双成(lab):
    rid = _qiuxiang_id()
    before_hist = db.table_status_histogram("dye_recipe")
    before_total = db.count_table("dye_recipe")

    outcomes = _concurrent_revert(
        recipe_svc.update_status, rid, ["调液员甲", "调液员乙"]
    )

    assert len(outcomes) == 2
    assert all(kind == "refused" for kind, _ in outcomes), f"争用回改不得双成：{outcomes}"

    item = recipe_svc.get_item(rid)
    assert item["status"] == "定方"
    assert (item.get("reject_reason") or "").strip()
    assert int(item.get("reject_count") or 0) >= 2

    assert db.table_status_histogram("dye_recipe") == before_hist
    assert db.count_table("dye_recipe") == before_total

    # 秋香批号下仍只有原定方一条，没有叠出任何试配档
    rows = [r for r in recipe_svc.list_items(500) if r["lot_no"] == "LOT-秋香03"]
    assert len(rows) == 1
    assert rows[0]["status"] == "定方"


def test_rec_c02_专用回改口并发同样单轨(lab):
    revert = getattr(recipe_svc, "revert_to_trial", None)
    assert callable(revert), "recipe_svc 必须提供专用回改写口 revert_to_trial"
    rid = _qiuxiang_id()
    before_hist = db.table_status_histogram("dye_recipe")

    outcomes = _concurrent_revert(revert, rid, ["调液员甲", "调液员乙"])

    assert all(kind == "refused" for kind, _ in outcomes), f"专用回改口争用不得双成：{outcomes}"
    item = recipe_svc.get_item(rid)
    assert item["status"] == "定方"
    assert db.table_status_histogram("dye_recipe") == before_hist


def test_rec_c03_四路并发回改也只留一份定方(lab):
    rid = _qiuxiang_id()
    before_total = db.count_table("dye_recipe")
    outcomes = _concurrent_revert(
        recipe_svc.update_status, rid, ["调液员甲", "调液员乙", "调液员丙", "调液员丁"]
    )
    assert len(outcomes) == 4
    assert all(kind == "refused" for kind, _ in outcomes)
    assert recipe_svc.get_item(rid)["status"] == "定方"
    assert db.count_table("dye_recipe") == before_total
