# -*- coding: utf-8 -*-
from __future__ import annotations

import os
from typing import Any

from itsdangerous import BadSignature, URLSafeSerializer

SECRET = os.environ.get("DYEFAST_SECRET", "dyefast-dev-secret-key-32bytes!!")
COOKIE = "dyefast_session"
_ser = URLSafeSerializer(SECRET, salt="cc-dyefast-session")


def cookie_secure() -> bool:
    """会话 Cookie 是否带 Secure 属性。

    本实验台是 Waitress 裸 HTTP（容器内 13400 / 宿主映射 13404，无 TLS）。
    若默认带 Secure，标准库 CookieJar / requests 等客户端在
    http://127.0.0.1 上不会回传会话 Cookie，登录态对 API 客户端静默失效
    （race_df_recrev_05 两路并发脚本即踩此坑）。前置 TLS 代理时设
    DYEFAST_COOKIE_SECURE=1 强制开启。
    """
    flag = os.environ.get("DYEFAST_COOKIE_SECURE", "").strip().lower()
    if flag in ("1", "true", "yes", "on"):
        return True
    if flag in ("0", "false", "no", "off"):
        return False
    return False


def read_session(req) -> dict[str, Any]:
    raw = req.cookies.get(COOKIE)
    if not raw:
        return {}
    try:
        data = _ser.loads(raw)
        return data if isinstance(data, dict) else {}
    except BadSignature:
        return {}


def set_cookie(resp, data: dict[str, Any], *, secure: bool | None = None) -> None:
    resp.set_cookie(
        COOKIE,
        _ser.dumps(data),
        path="/",
        http_only=True,
        same_site="Lax",
        secure=cookie_secure() if secure is None else secure,
    )


def clear_cookie(resp) -> None:
    resp.unset_cookie(COOKIE, path="/")
