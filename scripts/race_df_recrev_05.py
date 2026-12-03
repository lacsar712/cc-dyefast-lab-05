#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""race_df_recrev_05 · 两路并发「回改试配」争用脚本（df_f05）。

场景：LOT-秋香03 / RC-秋香-C 已是定方。两名调液员在同一刻各发一个
「回改试配」HTTP 请求（专用口 /api/recipes/{id}/revert，或通用状态口
/api/recipes/{id}/status {"status":"试配"}）。

收口断言（任一不满足则退出码 1）：
  1. 两路请求都被定方切流锁拒绝（HTTP 409，body.code=RECIPE_FIXED_LOCKED），不得双成；
  2. 配方详情仍为「定方」，拒因持久化在 reject_reason 且非空；
  3. 该批号试配行数不增、dye_recipe 总行数不增（叠不出双份试配）；
  4. 联读报告 recipe_gate.ok=True、recipe_kit.revertible=False。

用法：
  python scripts/race_df_recrev_05.py --base-url http://127.0.0.1:13404
  python scripts/race_df_recrev_05.py --base-url http://127.0.0.1:13405 --via status
仅依赖标准库。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

DEFAULT_BASE = os.environ.get("RACE_DF_RECREV_BASE", "http://127.0.0.1:13404")
REASON_KEYWORDS = ("定方", "试配")


class Client:
    """标准库 HTTP 客户端，手工维护会话 Cookie。

    不依赖 CookieJar 的 Secure 策略：实验台为裸 HTTP，而 Falcon 3.1.3
    编译构建在未显式传 secure=False 时会给会话 Cookie 加 Secure，
    CookieJar 于是不在 http://127.0.0.1 上回传，登录态对并发脚本静默
    失效。手工 Cookie 头同时保证多线程共用同一登录会话。
    """

    def __init__(self, base_url: str) -> None:
        self.base = base_url.rstrip("/")
        self.cookies: dict[str, str] = {}
        self._cookie_lock = threading.Lock()
        self.opener = urllib.request.build_opener()

    def _store_cookies(self, headers) -> None:
        for raw in headers.get_all("Set-Cookie") or []:
            pair = raw.split(";", 1)[0].strip()
            if not pair or "=" not in pair:
                continue
            key, value = pair.split("=", 1)
            key = key.strip()
            if key:
                with self._cookie_lock:
                    self.cookies[key] = value.strip()

    def _cookie_header(self) -> str:
        with self._cookie_lock:
            return "; ".join(f"{k}={v}" for k, v in self.cookies.items())

    def request(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
        data = None
        headers = {"Accept": "application/json"}
        cookie = self._cookie_header()
        if cookie:
            headers["Cookie"] = cookie
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        req = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with self.opener.open(req, timeout=20) as resp:
                self._store_cookies(resp.headers)
                raw = resp.read().decode("utf-8")
                return resp.status, json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            self._store_cookies(exc.headers)
            raw = exc.read().decode("utf-8", "replace")
            try:
                payload = json.loads(raw) if raw else {}
            except json.JSONDecodeError:
                payload = {"detail": raw}
            return exc.code, payload
        except Exception as exc:  # noqa: BLE001
            return 0, {"detail": f"{type(exc).__name__}: {exc}"}

    def login(self, username: str, password: str) -> dict:
        status, payload = self.request("POST", "/api/login", {"username": username, "password": password})
        if status != 200 or not payload.get("ok"):
            raise RuntimeError(f"登录失败 status={status} payload={payload}")
        return payload


def _baseline(client: Client, recipe_no: str, lot: str) -> dict:
    status, data = client.request("GET", "/api/recipes")
    if status != 200:
        raise RuntimeError(f"读取配方列表失败 status={status} data={data}")
    items = data.get("items") or []
    target = next((r for r in items if r.get("recipe_no") == recipe_no), None)
    if not target:
        raise RuntimeError(f"未找到配方 {recipe_no}；列表={[r.get('recipe_no') for r in items]}")
    lot_rows = [r for r in items if r.get("lot_no") == lot]
    return {
        "target_id": target["id"],
        "target_status_before": target.get("status"),
        "total_before": len(items),
        "lot_trial_before": sum(1 for r in lot_rows if r.get("status") == "试配"),
        "lot_rows_before": len(lot_rows),
    }


def _fire_one(client: Client, cid: int, via: str, barrier: threading.Barrier, actor: str) -> dict:
    barrier.wait()
    if via == "status":
        path, body = f"/api/recipes/{cid}/status", {"status": "试配"}
    else:
        path, body = f"/api/recipes/{cid}/revert", {}
    status, payload = client.request("POST", path, body)
    return {"actor": actor, "via": via, "status": status, "payload": payload}


def run_race(base_url: str, username: str, password: str, recipe_no: str, lot: str,
             workers: int, via: str) -> tuple[bool, dict]:
    client = Client(base_url)
    login_info = client.login(username, password)
    base = _baseline(client, recipe_no, lot)
    cid = base["target_id"]

    barrier = threading.Barrier(workers)
    actors = [f"调液员{i+1}" for i in range(workers)]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(
            lambda a: _fire_one(client, cid, via, barrier, a), actors
        ))

    # 赛后重读账实
    _, list_data = client.request("GET", "/api/recipes")
    items = list_data.get("items") or []
    target = next((r for r in items if r.get("id") == cid), None) or {}
    lot_rows = [r for r in items if r.get("lot_no") == lot]
    _, report = client.request("GET", f"/api/dye/report/{urllib.parse.quote(lot)}")
    kit = (report.get("recipe_kit") or {})
    gate = (report.get("recipe_gate") or {})

    checks: list[dict] = []

    def check(name: str, ok: bool, detail: str) -> None:
        checks.append({"check": name, "ok": bool(ok), "detail": detail})

    refused_all = all(r["status"] == 409 and (r["payload"] or {}).get("code") == "RECIPE_FIXED_LOCKED"
                     for r in results)
    check("两路并发回改均被409切流锁拒绝（不得双成）", refused_all,
          json.dumps([{"actor": r["actor"], "status": r["status"], "code": r["payload"].get("code"),
                      "detail": (r["payload"].get("detail") or "")[:60]} for r in results], ensure_ascii=False))

    check("配方赛后仍为定方（详情对定方态）", target.get("status") == "定方",
          f"status={target.get('status')!r}")

    reason = target.get("reject_reason") or ""
    check("拒因停在配方详情条且含定方/试配语义",
          bool(reason) and all(k in reason for k in REASON_KEYWORDS), reason[:120])

    lot_trial_after = sum(1 for r in lot_rows if r.get("status") == "试配")
    check("该批号试配行数不增（不叠双份试配）", lot_trial_after == base["lot_trial_before"],
          f"before={base['lot_trial_before']} after={lot_trial_after}")
    check("配方册总行数不增（正式列不涨）", len(items) == base["total_before"],
          f"before={base['total_before']} after={len(items)}")
    check("秋香批号配方条数不变（仍单条定方）", len(lot_rows) == base["lot_rows_before"]
          and all(r.get("status") == "定方" for r in lot_rows),
          f"lot_rows={[(r.get('recipe_no'), r.get('status')) for r in lot_rows]}")
    check("联读齐套灯：定方且不可回改", kit.get("fixed") is True and kit.get("revertible") is False
          and kit.get("can_revert") is False and kit.get("lock_state") == "锁定",
          json.dumps({k: kit.get(k) for k in ("fixed", "revertible", "can_revert", "lock_state", "lock_no")}, ensure_ascii=False))
    check("开车旁锁联读仍放行定方且带锁号", gate.get("ok") is True and gate.get("recipe_no") == recipe_no and bool(gate.get("lock_no")),
          json.dumps(gate, ensure_ascii=False)[:160])
    check("拒回计数等于并发路数（逐路留痕但不叠行）", int(target.get("reject_count") or 0) >= workers,
          f"reject_count={target.get('reject_count')}")

    ok = all(c["ok"] for c in checks)
    summary = {
        "script": "race_df_recrev_05",
        "base_url": base_url,
        "via": via,
        "workers": workers,
        "login_user": login_info.get("user", {}).get("username"),
        "recipe_no": recipe_no,
        "lot_no": lot,
        "baseline": base,
        "responses": results,
        "after": {
            "target_status": target.get("status"),
            "reject_reason": reason,
            "reject_count": target.get("reject_count"),
            "total_after": len(items),
            "lot_trial_after": lot_trial_after,
        },
        "checks": checks,
        "passed": ok,
    }
    return ok, summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="df_f05 两路并发回改试配争用脚本")
    parser.add_argument("--base-url", default=DEFAULT_BASE, help=f"服务地址（默认 {DEFAULT_BASE}）")
    parser.add_argument("--username", default=os.environ.get("DYEFAST_USER", "dispatcher"))
    parser.add_argument("--password", default=os.environ.get("DYEFAST_PASS", "dyefast"))
    parser.add_argument("--recipe-no", default="RC-秋香-C")
    parser.add_argument("--lot", default="LOT-秋香03")
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--via", choices=("revert", "status"), default="revert",
                        help="revert=专用回改口 /api/recipes/{id}/revert；status=通用状态口")
    parser.add_argument("--json-out", default="", help="把完整 JSON 报告写入该文件")
    args = parser.parse_args(argv)

    try:
        ok, summary = run_race(args.base_url, args.username, args.password,
                                args.recipe_no, args.lot, args.workers, args.via)
    except Exception as exc:  # noqa: BLE001
        print(f"[race_df_recrev_05] 执行异常：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 2

    print("=" * 72)
    print(f"race_df_recrev_05 · {args.workers} 路并发回改 {args.recipe_no}（{args.lot}） via={args.via}")
    print("=" * 72)
    for c in summary["checks"]:
        print(f"[{'PASS' if c['ok'] else 'FAIL'}] {c['check']}")
        if not c["ok"] or os.environ.get("RACE_VERBOSE"):
            print(f"       -> {c['detail']}")
    print("-" * 72)
    print("并发响应：")
    for r in summary["responses"]:
        print(f"  {r['actor']}: HTTP {r['status']} code={r['payload'].get('code')} "
              f"detail={str(r['payload'].get('detail') or '')[:80]}")
    print("-" * 72)
    print("RESULT:", "PASS — 定方未被回改、试配零增长、争用无双份" if ok
          else "FAIL — 见上方 FAIL 项")
    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as fh:
            json.dump(summary, fh, ensure_ascii=False, indent=2)
        print(f"JSON 报告已写入 {args.json_out}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
