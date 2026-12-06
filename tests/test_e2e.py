"""E2E and data-contract smoke tests for granville-screener."""

import functools
import http.server
import json
import os
import shutil
import socketserver
import tempfile
import threading
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT_DIR = Path(__file__).resolve().parent.parent
ARTIFACT_DIR = ROOT_DIR / "test-artifacts"


class QuietHTTPHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format, *args):
        pass


def start_static_server(directory: Path):
    handler = functools.partial(QuietHTTPHandler, directory=str(directory))
    httpd = socketserver.TCPServer(("127.0.0.1", 0), handler)
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    return httpd, port


def reject_nan_inf(constant: str):
    raise ValueError(f"Invalid JSON constant detected: {constant}")


def validate_json_directory(data_dir: Path):
    """Ensure every JSON file in data_dir is valid UTF-8 JSON without NaN/Infinity."""
    json_files = sorted(data_dir.glob("*.json"))
    assert json_files, f"No JSON files found in {data_dir}"
    for path in json_files:
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw, parse_constant=reject_nan_inf)
        if path.name == "tracker_summary.json":
            for side_name, block in [("buy", data), ("sell", data.get("sell"))]:
                assert isinstance(block, dict), f"Missing {side_name} block in tracker_summary.json"
                factors = block.get("factors", [])
                all_factors = block.get("allFactors", [])
                assert all(f.get("role") in ("BONUS", "PENALTY") for f in factors), (
                    f"[{side_name}] Non-scored factor found in factors"
                )
                factor_keys = {f.get("key") for f in factors}
                all_keys = {f.get("key") for f in all_factors}
                assert factor_keys.issubset(all_keys), (
                    f"[{side_name}] factors keys are not a subset of allFactors"
                )


def build_synthetic_site(temp_dir: Path):
    """Create an isolated copy of index.html with deterministic synthetic JSON data."""
    shutil.copy2(ROOT_DIR / "index.html", temp_dir / "index.html")
    data_dir = temp_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)

    results = [
        {
            "ticker": "7203",
            "name": "テスト自動車",
            "market": "東P",
            "sector": "輸送用機器",
            "price": 2500,
            "change": 50,
            "changeRate": 2.04,
            "volume": 1200000,
            "isStrongRelative": True,
            "isMarginTradable": True,
            "yesterdayLow": 2440,
            "yesterdayHigh": 2480,
            "short": {
                "category": "BUY1",
                "categoryName": "買い1: ゴールデンクロス",
                "badgeClass": "bg-emerald-500/20 text-emerald-300",
                "reason": "テスト理由",
                "ma_short": 2480.0,
                "ma_long": 2420.0,
                "score": 8,
                "stars": "★★★★★★★★☆☆",
                "stop_loss_price": 2380,
                "diffRate": 0.81,
                "atr_pct": 2.2,
                "atr_sl_buy": 2390,
                "rs_20": 75.0,
                "rs_60": 80.0,
                "rsi": 54.0,
                "score_reasons": ["週足上昇同調: +1"],
                "factor_keys": ["週足上昇同調", "ATR中(1.5-4.0%)"],
                "consecutiveDays": 1,
                "prevCategory": "BUY1_PRE",
            },
            "mid": {
                "category": "BUY1",
                "categoryName": "買い1: ゴールデンクロス",
                "badgeClass": "bg-emerald-500/20 text-emerald-300",
                "reason": "テスト理由",
                "ma_short": 2460.0,
                "ma_long": 2400.0,
                "score": 8,
                "stars": "★★★★★★★★☆☆",
                "stop_loss_price": 2370,
                "diffRate": 1.63,
                "atr_pct": 2.2,
                "atr_sl_buy": 2390,
                "rs_20": 75.0,
                "rs_60": 80.0,
                "rsi": 54.0,
                "score_reasons": ["週足上昇同調: +1"],
                "factor_keys": ["週足上昇同調", "ATR中(1.5-4.0%)"],
                "consecutiveDays": 1,
                "prevCategory": "BUY1_PRE",
            },
        }
    ]

    meta = {
        "lastUpdate": "2026-12-05 15:30:00",
        "marketMedian": 0.45,
        "marketRegime": {
            "status": "BUY_AGGRESSIVE",
            "label": "🟢 買い向かい時",
            "badgeClass": "bg-emerald-950/80 text-emerald-300 border border-emerald-500/40",
            "advice": "テスト環境",
            "advanceCount": 2100,
            "advanceRatio": 60.0,
            "declineCount": 1300,
            "medianChange": 0.45,
        },
    }

    prev_counts = {
        "short": {"BUY1": 1, "TOTAL": 1, "TOTAL_ACTIVE": 1},
        "mid": {"BUY1": 1, "TOTAL": 1, "TOTAL_ACTIVE": 1},
    }

    portfolio = []

    tracker_block = {
        "regimes": {
            "ALL": {
                "label": "🌐 全地合い通算",
                "T5": [
                    {
                        "score": 8,
                        "label": "★8",
                        "count": 12,
                        "winRate": 66.7,
                        "avgGain": 3.4,
                        "avgLoss": -1.8,
                        "profitFactor": 1.89,
                        "expectedValue": 1.6,
                    }
                ],
                "T10": [
                    {
                        "score": 8,
                        "label": "★8",
                        "count": 12,
                        "winRate": 66.7,
                        "avgGain": 4.2,
                        "avgLoss": -2.1,
                        "profitFactor": 2.0,
                        "expectedValue": 2.1,
                    }
                ],
            }
        },
        "factors": [
            {
                "key": "週足上昇同調",
                "name": "週足上昇同調(13週線上向き)",
                "role": "BONUS",
                "points": "+1",
                "count": 15,
                "activeWinRate": 66.7,
                "inactiveWinRate": 50.0,
                "contribution": 16.7,
                "evaluation": "◎ 極めて優秀",
                "actionAdvice": "テストデータ(加点)",
            },
            {
                "key": "出来高枯渇",
                "name": "出来高枯渇(中央値0.5倍以下)",
                "role": "PENALTY",
                "points": "-1",
                "count": 12,
                "activeWinRate": 33.3,
                "inactiveWinRate": 55.0,
                "contribution": -21.7,
                "evaluation": "◎ 減点極めて有効",
                "actionAdvice": "テストデータ(減点)",
            },
        ],
        "allFactors": [
            {
                "key": "週足上昇同調",
                "name": "週足上昇同調(13週線上向き)",
                "role": "BONUS",
                "points": "+1",
                "count": 15,
                "activeWinRate": 66.7,
                "inactiveWinRate": 50.0,
                "contribution": 16.7,
                "evaluation": "◎ 極めて優秀",
                "actionAdvice": "テストデータ(加点)",
            },
            {
                "key": "出来高枯渇",
                "name": "出来高枯渇(中央値0.5倍以下)",
                "role": "PENALTY",
                "points": "-1",
                "count": 12,
                "activeWinRate": 33.3,
                "inactiveWinRate": 55.0,
                "contribution": -21.7,
                "evaluation": "◎ 減点極めて有効",
                "actionAdvice": "テストデータ(減点)",
            },
            {
                "key": "ATR中(1.5-4.0%)",
                "name": "ボラ帯: ATR中(1.5-4.0%)",
                "role": "ATTR",
                "points": "±0",
                "count": 20,
                "activeWinRate": 52.0,
                "inactiveWinRate": 50.0,
                "contribution": 2.0,
                "evaluation": "➡️ 中立傾向",
                "actionAdvice": "テストデータ(属性)",
            },
            {
                "key": "未知テストタグ",
                "name": "未知テストタグ（自動検出）",
                "role": "UNREGISTERED",
                "points": "?",
                "count": 5,
                "activeWinRate": 60.0,
                "inactiveWinRate": 50.0,
                "contribution": 10.0,
                "evaluation": "🆕 未登録(蓄積中)",
                "actionAdvice": "テストデータ(自動検出)",
            },
        ],
    }
    tracker_summary = {**tracker_block, "sell": tracker_block}

    trade_notes = [
        {
            "id": "note-1",
            "code": "7203",
            "name": "テスト自動車",
            "inDate": "2026-11-10",
            "outDate": "2026-11-18",
            "regimeLabel": "買い向かい時",
            "buyPrice": 2400,
            "sellPrice": 2520,
            "shares": 100,
            "plAmount": 12000,
            "plRate": 5.0,
            "rMultiple": 1.5,
            "evalEntry": "◎",
            "memoEntry": "テストエントリー",
            "evalExit": "◎",
            "memoExit": "テスト利確",
        }
    ]

    (data_dir / "results.json").write_text(json.dumps(results, ensure_ascii=False), encoding="utf-8")
    (data_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    (data_dir / "prev_counts.json").write_text(json.dumps(prev_counts, ensure_ascii=False), encoding="utf-8")
    (data_dir / "portfolio.json").write_text(json.dumps(portfolio, ensure_ascii=False), encoding="utf-8")
    (data_dir / "tracker_summary.json").write_text(json.dumps(tracker_summary, ensure_ascii=False), encoding="utf-8")
    (data_dir / "trade_notes.json").write_text(json.dumps(trade_notes, ensure_ascii=False), encoding="utf-8")


def run_browser_checks(serve_dir: Path, label: str, capture_screenshots: bool):
    httpd, port = start_static_server(serve_dir)
    base_url = f"http://127.0.0.1:{port}/index.html"
    console_errors = []
    page_errors = []
    http_errors = []

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(viewport={"width": 1440, "height": 900})

            page.on(
                "console",
                lambda msg: console_errors.append(msg.text) if msg.type == "error" else None,
            )
            page.on("pageerror", lambda err: page_errors.append(str(err)))
            page.on(
                "response",
                lambda res: http_errors.append(f"{res.status} {res.url}")
                if res.status >= 400 and "127.0.0.1" in res.url
                else None,
            )

            page.goto(base_url, wait_until="networkidle")
            page.wait_for_selector("#viewScreener:not(.hidden)")

            assert not page_errors, f"[{label}] Uncaught page errors on load: {page_errors}"
            assert not console_errors, f"[{label}] Console errors on load: {console_errors}"
            assert not http_errors, f"[{label}] HTTP >= 400 errors on load: {http_errors}"

            # Ensure all-score filter works and rows are rendered
            if page.locator("#btnFilterScoreAll").count() > 0:
                page.click("#btnFilterScoreAll")
                page.wait_for_timeout(300)

            screener_rows = (
                page.locator("#resultTableBody tr[data-ticker]").count()
                if label == "synthetic"
                else page.locator("#resultTableBody tr").count()
            )
            assert screener_rows > 0, f"[{label}] #resultTableBody has 0 rows!"

            if capture_screenshots:
                page.screenshot(path=str(ARTIFACT_DIR / "screener.png"), full_page=True)

            # Switch to Tracker view
            page.click("#navViewTracker")
            page.wait_for_selector("#viewTracker:not(.hidden)")
            page.wait_for_timeout(500)

            score_rows = page.locator("#trackerScoreTableBody tr").count()
            factor_rows = page.locator("#trackerFactorTableBody tr").count()
            assert score_rows > 0, f"[{label}] #trackerScoreTableBody has 0 rows!"
            assert factor_rows > 0, f"[{label}] #trackerFactorTableBody has 0 rows!"

            if capture_screenshots:
                page.screenshot(path=str(ARTIFACT_DIR / "tracker.png"), full_page=True)

            # Test factor mode sub-tabs (#btnFactorModeAll / #btnFactorModeScored)
            if page.locator("#btnFactorModeAll").count() > 0:
                page.click("#btnFactorModeAll")
                page.wait_for_timeout(200)
                all_factor_rows = page.locator("#trackerFactorTableBody tr").count()
                assert all_factor_rows > 0, f"[{label}] #trackerFactorTableBody has 0 rows in ALL mode!"
                if label == "synthetic":
                    assert all_factor_rows == 4, f"[{label}] expected 4 rows in ALL mode, got {all_factor_rows}"
                if capture_screenshots:
                    page.screenshot(path=str(ARTIFACT_DIR / "tracker_all.png"), full_page=True)
                page.click("#btnFactorModeScored")
                page.wait_for_timeout(200)
                scored_rows_after = page.locator("#trackerFactorTableBody tr").count()
                assert scored_rows_after == factor_rows, f"[{label}] SCORED mode row count mismatch after toggle!"

            # Test SELL direction tab (#btnDirSell)
            if page.locator("#btnDirSell").count() > 0:
                page.click("#btnDirSell")
                page.wait_for_timeout(200)
                sell_factor_rows = page.locator("#trackerFactorTableBody tr").count()
                assert sell_factor_rows > 0, f"[{label}] #trackerFactorTableBody has 0 rows in SELL mode!"
                if capture_screenshots:
                    page.screenshot(path=str(ARTIFACT_DIR / "tracker_sell.png"), full_page=True)
                page.click("#btnDirBuy")
                page.wait_for_timeout(200)

            # Switch to Trade Notes view
            page.click("#navViewNotes")
            page.wait_for_selector("#viewNotes:not(.hidden)")
            page.wait_for_timeout(500)

            if capture_screenshots:
                page.screenshot(path=str(ARTIFACT_DIR / "notes.png"), full_page=True)

            browser.close()
    finally:
        httpd.shutdown()
        httpd.server_close()

    assert not console_errors, f"[{label}] Console errors detected: {console_errors}"
    assert not page_errors, f"[{label}] Uncaught page errors detected: {page_errors}"
    assert not http_errors, f"[{label}] HTTP >= 400 errors detected: {http_errors}"
    print(f"[PASS] {label}: screener={screener_rows} rows, trackerScore={score_rows} rows, trackerFactor={factor_rows} rows")


def main():
    ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)

    # 1. Synthetic deterministic E2E check
    with tempfile.TemporaryDirectory() as tmp:
        temp_dir = Path(tmp)
        build_synthetic_site(temp_dir)
        validate_json_directory(temp_dir / "data")
        has_real_results = (ROOT_DIR / "data" / "results.json").exists()
        run_browser_checks(temp_dir, "synthetic", capture_screenshots=not has_real_results)

    # 2. Real repository data check (read-only) + preview screenshots
    real_data_dir = ROOT_DIR / "data"
    if (real_data_dir / "results.json").exists():
        validate_json_directory(real_data_dir)
        run_browser_checks(ROOT_DIR, "repo-data", capture_screenshots=True)


if __name__ == "__main__":
    main()
