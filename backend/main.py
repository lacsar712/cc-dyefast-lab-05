# -*- coding: utf-8 -*-
"""色牢度染厂台 Falcon entry."""
from __future__ import annotations

import os
from waitress import serve

from app_factory import create_app
from seed import seed_data
from services import recipe_svc

seed_data()
# df_f05：旧库中已存在的定方配方也要补写定方切流锁（幂等对账）。
recipe_svc.ensure_fixed_locks()
PORT = int(os.environ.get("DYEFAST_PORT", "13400"))


def main() -> None:
    app = create_app()
    serve(app, host="0.0.0.0", port=PORT, threads=4)


if __name__ == "__main__":
    main()
