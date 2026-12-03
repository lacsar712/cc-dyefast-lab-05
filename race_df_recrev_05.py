#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""race_df_recrev_05 入口垫片：实际实现位于 scripts/race_df_recrev_05.py。

任务登记名 race_df_recrev_05；保留仓库根入口以便两路并发回改争用脚本被直接发现/调用。
用法：python race_df_recrev_05.py --base-url http://127.0.0.1:13404
"""
from __future__ import annotations

import runpy
import sys
from pathlib import Path

TARGET = Path(__file__).resolve().parent / "scripts" / "race_df_recrev_05.py"

if __name__ == "__main__":
    sys.argv[0] = str(TARGET)
    runpy.run_path(str(TARGET), run_name="__main__")
