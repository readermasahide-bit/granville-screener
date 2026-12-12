import io
import os
import sys
import json
import time
import requests
import re
import math
import pandas as pd
import yfinance as yf
from datetime import datetime, timedelta, timezone

# ==========================================
# ★ 設定パラメータ
# ==========================================
SYSTEM_TYPE = "mid"
portfolio_path = "portfolio.csv"
data_dir = "data"
os.makedirs(data_dir, exist_ok=True)
results_json_path = os.path.join(data_dir, "results.json")
meta_json_path = os.path.join(data_dir, "meta.json")
portfolio_json_path = os.path.join(data_dir, "portfolio.json")
tse_margin_json_path = os.path.join(data_dir, "tse_margin.json")
tse_history_json_path = os.path.join(data_dir, "tse_margin_history.json")
shadow_trades_json_path = os.path.join(data_dir, "shadow_trades.json")
tracker_summary_json_path = os.path.join(data_dir, "tracker_summary.json")
trade_notes_json_path = os.path.join(data_dir, "trade_notes.json")
# ==========================================

JST = timezone(timedelta(hours=+9))
now_jst = datetime.now(JST)
current_time_str = now_jst.strftime("%Y-%m-%d %H:%M:%S")
today_date = now_jst.date()
today_str = today_date.strftime("%Y-%m-%d")

if SYSTEM_TYPE == "short":
    short_window = 5
    long_window = 25
    system_title = "短期（5日線/25日線）"
else:
    short_window = 25
    long_window = 75
    system_title = "中期（25日線/75日線）"


def clean_val(val):
    if val is None:
        return None
    if isinstance(val, bytes):
        try:
            return val.decode('utf-8')
        except Exception:
            return str(val)
    if hasattr(val, 'item'):
        try:
            val = val.item()
        except Exception:
            pass
    try:
        if pd.isna(val):
            return None
    except Exception:
        pass
    if isinstance(val, float) and (math.isnan(val) or math.isinf(val)):
        return None
    return val


def sanitize_for_json(obj):
    if isinstance(obj, dict):
        return {k: sanitize_for_json(v) for k, v in obj.items()}
    elif isinstance(obj, (list, tuple)):
        return [sanitize_for_json(v) for v in obj]
    return clean_val(obj)


def safe_json_dump(data, filepath, ensure_ascii=False, indent=None, separators=None):
    cleaned = sanitize_for_json(data)
    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(
            cleaned,
            f,
            ensure_ascii=ensure_ascii,
            indent=indent,
            separators=separators,
            allow_nan=False
        )


def safe_float(val, default=0.0):
    try:
        if pd.isna(val):
            return default
        s = str(val).replace(',', '').strip()
        if not s or s == '-':
            return default
        f = float(s)
        return default if (math.isnan(f) or math.isinf(f)) else f
    except Exception:
        return default


def build_score_table(trades_pool, return_key):
    scores_def = [10, 9, 8, 7, 6, 5]
    table_rows = []

    for sc in scores_def:
        if sc == 5:
            matched = [t for t in trades_pool if t.get("score", 5) <= 5 and return_key in t]
            label = "★5以下"
        else:
            matched = [t for t in trades_pool if t.get("score") == sc and return_key in t]
            label = f"★{sc}"

        count = len(matched)
        if count == 0:
            table_rows.append({
                "score": sc, "label": label, "count": 0, "winRate": 0.0,
                "avgGain": 0.0, "avgLoss": 0.0, "profitFactor": 0.0, "expectedValue": 0.0
            })
            continue

        returns = [float(t[return_key]) for t in matched]
        wins = [r for r in returns if r > 0]
        losses = [r for r in returns if r <= 0]

        win_rate = round((len(wins) / count) * 100, 1)
        avg_gain = round(float(pd.Series(wins).mean()), 1) if wins else 0.0
        avg_loss = round(float(pd.Series(losses).mean()), 1) if losses else 0.0

        if abs(avg_loss) > 0:
            pf = round(avg_gain / abs(avg_loss), 2)
        else:
            pf = 99.0 if avg_gain > 0 else 0.0

        expected_val = round(float(pd.Series(returns).mean()), 1)

        table_rows.append({
            "score": sc, "label": label, "count": count, "winRate": win_rate,
            "avgGain": avg_gain, "avgLoss": avg_loss, "profitFactor": pf, "expectedValue": expected_val
        })
    return table_rows


MIN_FACTOR_SAMPLE_COUNT = 10
RETIRED_FACTOR_KEYS = {"特級踏み上げ"}


def evaluate_factor_stats(f_key, f_name, f_role, f_points, trades_with_t5, base_win_rate):
    active_pool = [t for t in trades_with_t5 if f_key in t.get("factor_keys", [])]
    inactive_pool = [t for t in trades_with_t5 if f_key not in t.get("factor_keys", [])]

    act_count = len(active_pool)
    if act_count == 0:
        return {
            "key": f_key, "name": f_name, "role": f_role, "points": f_points,
            "count": 0, "activeWinRate": 0.0, "inactiveWinRate": base_win_rate,
            "contribution": 0.0, "evaluation": "－ 蓄積中",
            "actionAdvice": f"現在データを蓄積中です（0/{MIN_FACTOR_SAMPLE_COUNT}件・サンプル不足）。"
        }

    act_wins = len([t for t in active_pool if float(t["return_T5"]) > 0])
    act_rate = round((act_wins / act_count) * 100, 1)

    inact_wins = len([t for t in inactive_pool if float(t["return_T5"]) > 0])
    inact_rate = round((inact_wins / len(inactive_pool)) * 100, 1) if inactive_pool else base_win_rate

    contrib = round(act_rate - inact_rate, 1)

    if act_count < MIN_FACTOR_SAMPLE_COUNT:
        eval_badge = "🆕 未登録(蓄積中)" if f_role == "UNREGISTERED" else "－ 蓄積中"
        advice = (
            f"カタログ未登録のfactor_keyです（{act_count}/{MIN_FACTOR_SAMPLE_COUNT}件・参考寄与 {contrib:+}%）。"
            if f_role == "UNREGISTERED"
            else f"現在データを蓄積中です（{act_count}/{MIN_FACTOR_SAMPLE_COUNT}件・参考寄与 {contrib:+}%）。"
        )
    elif f_role == "BONUS":
        if contrib >= 15.0:
            eval_badge = "◎ 極めて優秀"
            advice = f"加点ルールとして勝率寄与 +{contrib}% と極めて強力です。現在の配点を維持、または増点を推奨します。"
        elif contrib >= 5.0:
            eval_badge = "◯ 有効"
            advice = f"加点ルールとして勝率寄与 +{contrib}% で良好です。現状維持を推奨します。"
        elif contrib >= -5.0:
            eval_badge = "△ 寄与小"
            advice = f"加点ルールですが勝率寄与 {contrib:+}% で中立です。条件の厳格化や参考指標化を検討してください。"
        else:
            eval_badge = "✕ 要見直し"
            advice = f"加点ルールですが勝率寄与 {contrib:+}% と全体平均を下回っています（逆効果）。条件の見直しまたは除外を推奨します。"
    elif f_role == "PENALTY":
        if contrib <= -15.0:
            eval_badge = "◎ 減点極めて有効"
            advice = f"減点ルールとして勝率寄与 {contrib:+}% の銘柄を的確に抑止できています。現状維持を推奨します。"
        elif contrib <= -5.0:
            eval_badge = "◯ 減点有効"
            advice = f"減点ルールとして勝率寄与 {contrib:+}% で想定通り機能しています。現状維持を推奨します。"
        elif contrib < 5.0:
            eval_badge = "△ 寄与小"
            advice = f"減点ルールですが勝率寄与 {contrib:+}% で中立です。条件の厳格化や廃止を検討してください。"
        else:
            eval_badge = "✕ 要見直し"
            advice = f"減点ルールですが勝率寄与 +{contrib}% と非点灯を上回っています（過剰減点）。減点条件の緩和または廃止を推奨します。"
    elif f_role == "EXEMPT":
        if contrib >= 5.0:
            eval_badge = "📈 優位傾向"
            advice = f"減点免除ルールが機能し勝率寄与 +{contrib}% です（配点±0）。"
        elif contrib <= -5.0:
            eval_badge = "📉 劣後傾向"
            advice = f"減点免除対象ですが勝率寄与 {contrib:+}% です。免除条件が甘すぎないか確認を検討してください。"
        else:
            eval_badge = "➡️ 中立傾向"
            advice = f"勝率寄与 {contrib:+}% で中立的です（配点±0）。"
    elif f_role == "ATTR":
        if contrib >= 5.0:
            eval_badge = "📈 優位傾向"
            advice = f"参考属性として勝率寄与 +{contrib}% の優位傾向があります（配点なし）。"
        elif contrib <= -5.0:
            eval_badge = "📉 劣後傾向"
            advice = f"参考属性として勝率寄与 {contrib:+}% の劣後傾向があります（配点なし・フィルター検討余地あり）。"
        else:
            eval_badge = "➡️ 中立傾向"
            advice = f"勝率寄与 {contrib:+}% で中立的な属性帯です（配点なし）。"
    else:
        eval_badge = "🆕 未登録(要分類)"
        advice = f"カタログ未登録のfactor_key（勝率寄与 {contrib:+}%）を自動検出しました。app.py側のカタログ登録を推奨します。"

    return {
        "key": f_key, "name": f_name, "role": f_role, "points": f_points,
        "count": act_count, "activeWinRate": act_rate, "inactiveWinRate": inact_rate,
        "contribution": contrib, "evaluation": eval_badge, "actionAdvice": advice
    }


def build_tracker_block(valid_pool, target_factors_list):
    trades_with_t5 = [t for t in valid_pool if "return_T5" in t]
    base_win_rate = round(len([t for t in trades_with_t5 if float(t["return_T5"]) > 0]) / len(trades_with_t5) * 100, 1) if trades_with_t5 else 50.0

    known_keys = set()
    all_factor_rows = []
    for f_key, f_name, f_role, f_points in target_factors_list:
        known_keys.add(f_key)
        all_factor_rows.append(
            evaluate_factor_stats(f_key, f_name, f_role, f_points, trades_with_t5, base_win_rate)
        )

    # カタログ未登録の factor_keys を履歴から自動検出して網羅する（廃止済みキーは除外）
    unregistered_keys = sorted({
        k
        for t in trades_with_t5
        for k in (t.get("factor_keys") or [])
        if k and k not in known_keys and k not in RETIRED_FACTOR_KEYS
    })
    for u_key in unregistered_keys:
        all_factor_rows.append(
            evaluate_factor_stats(u_key, f"{u_key}（自動検出）", "UNREGISTERED", "?", trades_with_t5, base_win_rate)
        )

    scored_factor_rows = [r for r in all_factor_rows if r["role"] in ("BONUS", "PENALTY")]

    return {
        "regimes": {
            "ALL": {
                "label": "🌐 全地合い通算",
                "T5": build_score_table(valid_pool, "return_T5"),
                "T10": build_score_table(valid_pool, "return_T10")
            },
            "BUY_AGGRESSIVE": {
                "label": "🟢 買い向かい時",
                "T5": build_score_table([t for t in valid_pool if t.get("regime") == "BUY_AGGRESSIVE"], "return_T5"),
                "T10": build_score_table([t for t in valid_pool if t.get("regime") == "BUY_AGGRESSIVE"], "return_T10")
            },
            "SELECTIVE": {
                "label": "🟡 選別時",
                "T5": build_score_table([t for t in valid_pool if t.get("regime") == "SELECTIVE"], "return_T5"),
                "T10": build_score_table([t for t in valid_pool if t.get("regime") == "SELECTIVE"], "return_T10")
            },
            "DIVERGENT": {
                "label": "⚡ 局地戦",
                "T5": build_score_table([t for t in valid_pool if t.get("regime") == "DIVERGENT"], "return_T5"),
                "T10": build_score_table([t for t in valid_pool if t.get("regime") == "DIVERGENT"], "return_T10")
            },
            "RISK_OFF": {
                "label": "🛑 買い控え時",
                "T5": build_score_table([t for t in valid_pool if t.get("regime") == "RISK_OFF"], "return_T5"),
                "T10": build_score_table([t for t in valid_pool if t.get("regime") == "RISK_OFF"], "return_T10")
            }
        },
        "factors": scored_factor_rows,
        "allFactors": all_factor_rows
    }


common_attr_factors = [
    ("ATR低(<1.5%)", "ボラ帯: ATR低(<1.5%)", "ATTR", "±0"),
    ("ATR中(1.5-4.0%)", "ボラ帯: ATR中(1.5-4.0%)", "ATTR", "±0"),
    ("ATR高(>4.0%)", "ボラ帯: ATR高(>4.0%)", "ATTR", "±0"),
    ("代金1億未満", "売買代金: 1億円未満", "ATTR", "±0"),
    ("代金1-5億", "売買代金: 1〜5億円", "ATTR", "±0"),
    ("代金5-30億", "売買代金: 5〜30億円", "ATTR", "±0"),
    ("代金30億以上", "売買代金: 30億円以上", "ATTR", "±0"),
]

buy_target_factors = [
    ("週足上昇同調", "週足上昇同調(13週線上向き)", "BONUS", "+1"),
    ("市場リーダーRS上位", "市場リーダー株(RS上位)", "BONUS", "+1"),
    ("上値真空地帯", "上値真空地帯(頭上出来高<25%)", "BONUS", "+1"),
    ("通常踏み上げ", "ショートスクイーズ(厳格版)", "BONUS", "+1"),
    ("アク抜け完了", "アク抜け完了(買残減少)", "BONUS", "+1"),
    ("機関アキュムレーション", "機関アキュムレーション", "BONUS", "+1"),
    ("陽線出来高急増", "陽線で出来高急増(1.5倍)", "BONUS", "+1"),
    ("長期線加速", "長期線トレンド加速", "BONUS", "+1"),
    ("支持線極近", "支持線極近(1.0%実体反発)", "BONUS", "+1"),
    ("大陽線反発", "大陽線反発(実体3%以上)", "BONUS", "+1"),
    ("RSIゾーン反発", "RSIゾーン反発", "BONUS", "+1"),
    ("RSIダブルボトム", "RSIダブルボトム", "BONUS", "+1"),
    ("RSIダイバージェンス", "強気ダイバージェンス", "BONUS", "+1"),
    ("Pre本発射", "Preからの本発射", "BONUS", "+1"),
    ("決算直前", "決算発表直前(4日以内)", "PENALTY", "-5"),
    ("権利落ち直前", "権利落ち直前(3日以内)", "PENALTY", "-5"),
    ("信用裏付シコリ", "信用裏付シコリ壁(VAP×買残)", "PENALTY", "-1"),
    ("ナンピン地獄", "ナンピン地獄(調整時買残急増)", "PENALTY", "-1"),
    ("シコり玉過多", "東証買残シコり玉(3日分以上)", "PENALTY", "-1"),
    ("RSI過熱警戒", "RSI過熱警戒", "PENALTY", "-1"),
    ("流動性極低", "流動性極低(売買代金2000万未満)", "PENALTY", "-1"),
    ("出来高枯渇", "出来高枯渇(中央値0.5倍以下)", "PENALTY", "-1"),
    ("陰線出来高急増", "陰線で出来高急増(1.5倍)", "PENALTY", "-1"),
    ("上髭超過", "上髭超過(40%以上)", "PENALTY", "-1"),
    ("飛びすぎ警戒", "短期的な飛びすぎ警戒(乖離+5%以上)", "PENALTY", "-1"),
    ("反発実体極小", "反発実体極小(BUY1/4)", "PENALTY", "-1"),
    ("反発実体小", "反発実体小(BUY3)", "PENALTY", "-1"),
    ("シコり消化", "出来高急増シコり消化(減点免除)", "EXEMPT", "±0"),
    ("頭上シコリ注意", "頭上シコリ注意(買残軽微・参考)", "ATTR", "±0"),
] + common_attr_factors

sell_target_factors = [
    ("週足下降同調", "週足下降同調(13週線下向き)", "BONUS", "+1"),
    ("頭上シコリ天井", "頭上シコリ天井(戻り壁)", "BONUS", "+1"),
    ("大陰線・上髭天井", "大陰線/上髭天井反落", "BONUS", "+1"),
    ("市場劣後RS下位", "市場劣後株(RS60<=35＆RS20<=25)", "BONUS", "+1"),
    ("RSI天井反落", "RSI天井圏反落", "BONUS", "+1"),
    ("買長投げ連鎖", "買長＆シコり投げ連鎖", "BONUS", "+1"),
    ("陰線出来高急増", "陰線で出来高急増(1.5倍)", "BONUS", "+1"),
    ("抵抗線極近", "抵抗線極近の戻り売り", "BONUS", "+1"),
    ("Pre本発射", "Preからの本発射", "BONUS", "+1"),
    ("地合い逆行安", "地合い逆行安", "BONUS", "+1"),
    ("決算直前", "決算発表直前(4日以内)", "PENALTY", "-5"),
    ("空売り買戻圧力", "下値空売り買戻圧力(厳格版)", "PENALTY", "-1"),
    ("流動性極低", "流動性極低(売買代金2000万未満)", "PENALTY", "-1"),
    ("出来高枯渇", "出来高枯渇(中央値0.5倍以下)", "PENALTY", "-1"),
    ("陽線出来高急増", "陽線で出来高急増(1.5倍・踏上警戒)", "PENALTY", "-1"),
    ("下髭超過", "下髭超過(40%以上)", "PENALTY", "-1"),
    ("RSI売られすぎ警戒", "RSI売られすぎ警戒", "PENALTY", "-1"),
    ("突っ込みすぎ警戒", "短期突っ込みすぎ警戒(乖離-7%以下)", "PENALTY", "-1"),
    ("下落実体極小", "下落実体極小(SELL5/8)", "PENALTY", "-1"),
    ("下落実体小", "下落実体小(SELL7限定)", "ATTR", "±0"),
    ("下値真空地帯", "下値真空地帯(下値出来高<25%)", "ATTR", "±0"),
    ("長期線下降加速", "長期線下降加速(SELL5-7)", "ATTR", "±0"),
    ("個人ナンピン増", "個人ナンピン増(調整時買残急増)", "ATTR", "±0"),
    ("弱気ダイバージェンス", "弱気ダイバージェンス(RSI逆行)", "ATTR", "±0"),
] + common_attr_factors


def build_tracker_summary(trades):
    valid_buy = [t for t in trades if t.get("entryStatus") == "ENTERED" and t.get("direction", "BUY") == "BUY"]
    valid_sell = [t for t in trades if t.get("entryStatus") == "ENTERED" and t.get("direction") == "SELL"]
    summary = build_tracker_block(valid_buy, buy_target_factors)
    summary["sell"] = build_tracker_block(valid_sell, sell_target_factors)
    return valid_buy, valid_sell, summary


if "--recalc-tracker" in sys.argv:
    if os.path.exists(shadow_trades_json_path):
        with open(shadow_trades_json_path, "r", encoding="utf-8") as f:
            existing_trades = json.load(f)
        valid_buy_trades, valid_sell_trades, tracker_summary = build_tracker_summary(existing_trades)
        safe_json_dump(tracker_summary, tracker_summary_json_path, ensure_ascii=False, indent=2)
        print(f" -> tracker_summary.json をオフライン再計算しました: 買い {len(valid_buy_trades)} 件 / 売り {len(valid_sell_trades)} 件")
    else:
        print(f"⚠️ {shadow_trades_json_path} が存在しないため再計算をスキップしました。")
    sys.exit(0)


# --- 前回更新日時の確認（同日再実行時の連続日数二重カウント防止用） ---
is_same_day_rerun = False
if os.path.exists(meta_json_path):
    try:
        with open(meta_json_path, "r", encoding="utf-8") as f:
            prev_meta = json.load(f)
            prev_last_update = str(prev_meta.get("lastUpdate", ""))
            if prev_last_update[:10] == today_str:
                is_same_day_rerun = True
                print(f" -> 本日({today_str})の再実行を検出しました（連続日数の重複加算を抑制します）")
    except Exception:
        pass

# --- 前日データの読み込み ---
prev_counts = {
    "short": {"BUY1": 0, "BUY1_PRE": 0, "BUY2": 0, "BUY2_PRE": 0, "BUY3": 0, "BUY3_PRE": 0, "BUY4": 0, "SELL5": 0, "SELL5_PRE": 0, "SELL6": 0, "SELL6_PRE": 0, "SELL7": 0, "SELL7_PRE": 0, "SELL8": 0, "TOTAL": 0, "TOTAL_ACTIVE": 0},
    "mid": {"BUY1": 0, "BUY1_PRE": 0, "BUY2": 0, "BUY2_PRE": 0, "BUY3": 0, "BUY3_PRE": 0, "BUY4": 0, "SELL5": 0, "SELL5_PRE": 0, "SELL6": 0, "SELL6_PRE": 0, "SELL7": 0, "SELL7_PRE": 0, "SELL8": 0, "TOTAL": 0, "TOTAL_ACTIVE": 0}
}
prev_results_by_ticker = {}

if os.path.exists(results_json_path):
    print("前回の results.json から集計データを自動解析中...")
    try:
        with open(results_json_path, "r", encoding="utf-8") as f:
            prev_results = json.load(f)

        for item in prev_results:
            for sys_key in ["short", "mid"]:
                cat = item.get(sys_key, {}).get("category", "NONE")
                if cat in prev_counts[sys_key]:
                    prev_counts[sys_key][cat] += 1
            ticker_key = item.get("ticker")
            if ticker_key:
                prev_results_by_ticker[ticker_key] = item

        for sys_key in ["short", "mid"]:
            prev_counts[sys_key]["TOTAL"] = len(prev_results)
            total_active = sum(prev_counts[sys_key].get(cat, 0) for cat in [
                "BUY1", "BUY1_PRE", "BUY2", "BUY2_PRE", "BUY3", "BUY3_PRE", "BUY4",
                "SELL5", "SELL5_PRE", "SELL6", "SELL6_PRE", "SELL7", "SELL7_PRE", "SELL8"
            ])
            prev_counts[sys_key]["TOTAL_ACTIVE"] = total_active
        print(f" -> 前日データの読み込みに成功しました。（対象: {len(prev_results_by_ticker)} 銘柄）")
    except Exception as e:
        print(f" -> 前日データの読み込みに失敗: {e}")

# 前回の保有銘柄データの読み込み
prev_portfolio_by_code = {}
if os.path.exists(portfolio_json_path):
    try:
        with open(portfolio_json_path, "r", encoding="utf-8") as f:
            prev_port_list = json.load(f)
            for p_item in prev_port_list:
                c_k = p_item.get("code")
                if c_k:
                    prev_portfolio_by_code[c_k] = p_item
        print(f" -> 前回の保有ポートフォリオ履歴: {len(prev_portfolio_by_code)} 銘柄をロード完了")
    except Exception as e:
        print(f"⚠️ 前回の保有ポートフォリオ読み込みスキップ: {e}")

# 東証日次信用残高＆時系列履歴のロード
tse_margin_dict = {}
tse_history_dict = {}

if os.path.exists(tse_margin_json_path):
    try:
        with open(tse_margin_json_path, "r", encoding="utf-8") as f:
            tse_payload = json.load(f)
            tse_margin_dict = tse_payload.get("data", {})
        print(f" -> 東証日次信用残高: {len(tse_margin_dict)} 銘柄ロード完了 (公表日: {tse_payload.get('date', '不明')})")
    except Exception as e:
        print(f"⚠️ 東証日次信用データの読み込みスキップ: {e}")

if os.path.exists(tse_history_json_path):
    try:
        with open(tse_history_json_path, "r", encoding="utf-8") as f:
            tse_history_dict = json.load(f)
        print(f" -> 東証信用時系列履歴: {len(tse_history_dict)} 営業日分をロード完了")
    except Exception as e:
        print(f"⚠️ 東証信用履歴の読み込みスキップ: {e}")

# 1. JPXから上場銘柄一覧をダウンロード
jpx_url = "https://www.jpx.co.jp/markets/statistics-equities/misc/tvdivq0000001vg2-att/data_j.xlsx"
print("JPXから銘柄一覧をダウンロード中...")
headers = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
}
response = requests.get(jpx_url, headers=headers, timeout=30)
response.raise_for_status()

df_jpx = pd.read_excel(io.BytesIO(response.content))
df_tse = df_jpx[df_jpx["市場・商品区分"].str.contains("プライム|スタンダード|グロース", na=False)].copy()
df_tse["コード"] = df_tse["コード"].astype(str).str.strip().str.upper().str.zfill(4)
df_tse["ticker"] = df_tse["コード"] + ".T"

ticker_to_name = dict(zip(df_tse['ticker'], df_tse['銘柄名']))
ticker_to_market = dict(zip(df_tse['ticker'], df_tse['市場・商品区分']))
ticker_to_sector = dict(zip(df_tse['ticker'], df_tse['33業種区分']))

tickers = list(df_tse['ticker'])
print(f"東証3市場の個別株 合計 {len(tickers)} 銘柄のスキャンを開始します。")

# JPX公式 決算発表予定日一覧
print("JPXから決算発表予定日一覧を動的取得中...")
earnings_dates = {}
try:
    kessan_page_url = "https://www.jpx.co.jp/listing/event-schedules/financial-results/index.html"
    res_kpage = requests.get(kessan_page_url, headers=headers, timeout=10)
    kessan_excel_url = None
    if res_kpage.status_code == 200:
        match = re.search(r'href=["\']([^"\']*kessan[^"\']*\.xlsx?)["\']', res_kpage.text, re.IGNORECASE)
        if match:
            link = match.group(1)
            kessan_excel_url = link if link.startswith('http') else requests.compat.urljoin(kessan_page_url, link)

    if kessan_excel_url:
        res_kexcel = requests.get(kessan_excel_url, headers=headers, timeout=15)
        if res_kexcel.status_code == 200:
            df_kessan = pd.read_excel(io.BytesIO(res_kexcel.content))
            code_col = [c for c in df_kessan.columns if 'コード' in str(c)]
            date_col = [c for c in df_kessan.columns if '予定日' in str(c) or '決算発表日' in str(c)]
            if code_col and date_col:
                c_col, d_col = code_col[0], date_col[0]
                for _, row in df_kessan.dropna(subset=[c_col, d_col]).iterrows():
                    c_str = str(row[c_col]).strip().upper().zfill(4)
                    try:
                        d_val = pd.to_datetime(row[d_col]).date()
                        earnings_dates[f"{c_str}.T"] = d_val
                    except Exception:
                        pass
                print(f" -> 決算発表予定日: {len(earnings_dates)} 銘柄を登録完了")
except Exception as e:
    print(f"⚠️ 決算予定日データの取得スキップ: {e}")

# JPX公式 配当落・権利落等情報（直近2週間分の権利落日一覧）
print("JPXから配当落・権利落予定日一覧を動的取得中...")
ex_rights_dates = {}
try:
    ex_page_url = "https://www.jpx.co.jp/listing/others/ex-rights/index.html"
    res_expage = requests.get(ex_page_url, headers=headers, timeout=10)
    ex_excel_url = None
    if res_expage.status_code == 200:
        match = re.search(r'href=["\']([^"\']*(?:ex-rights|tvdivq)[^"\']*\.xlsx?)["\']', res_expage.text, re.IGNORECASE)
        if not match:
            match = re.search(r'href=["\']([^"\']+\.xlsx?)["\']', res_expage.text, re.IGNORECASE)
        if match:
            link = match.group(1)
            ex_excel_url = link if link.startswith('http') else requests.compat.urljoin(ex_page_url, link)

    if ex_excel_url:
        res_exexcel = requests.get(ex_excel_url, headers=headers, timeout=15)
        if res_exexcel.status_code == 200:
            sheets_dict = pd.read_excel(io.BytesIO(res_exexcel.content), sheet_name=None, header=None)
            for s_name, df_ex_raw in sheets_dict.items():
                header_idx = None
                for idx_r, row_r in df_ex_raw.head(15).iterrows():
                    row_strs = [str(v) for v in row_r.values if pd.notna(v)]
                    if any('コード' in s for s in row_strs) and any(('権利落ち' in s or '権利落' in s or '配当落' in s) for s in row_strs):
                        header_idx = idx_r
                        break

                if header_idx is not None:
                    df_ex = df_ex_raw.iloc[header_idx + 1:].copy()
                    df_ex.columns = [str(v).strip() for v in df_ex_raw.iloc[header_idx].values]
                    code_cols = [c for c in df_ex.columns if 'コード' in c]
                    ex_cols = [c for c in df_ex.columns if ('権利落ち' in c or '権利落' in c or '配当落' in c)]
                    note_cols = [c for c in df_ex.columns if '備考' in c or '内容' in c]

                    if code_cols and ex_cols:
                        c_col, e_col = code_cols[0], ex_cols[0]
                        n_col = note_cols[0] if note_cols else None
                        for _, row in df_ex.dropna(subset=[c_col, e_col]).iterrows():
                            c_str = str(row[c_col]).strip().upper().split('.')[0].zfill(4)
                            if not c_str or len(c_str) > 5:
                                continue
                            note_str = str(row[n_col]).strip() if n_col and pd.notna(row[n_col]) else "配当等"
                            if ("議決権" in note_str or "総会" in note_str) and not any(k in note_str for k in ["配当", "分割", "新株", "無償"]):
                                continue
                            try:
                                d_val = pd.to_datetime(row[e_col]).date()
                                t_key = f"{c_str}.T"
                                existing_ex = ex_rights_dates.get(t_key)
                                if existing_ex is None or ("配当" in note_str or "分割" in note_str):
                                    ex_rights_dates[t_key] = {"date": d_val, "note": note_str or "配当等"}
                            except Exception:
                                pass
            print(f" -> 配当・権利落ち予定日(JPX公式): {len(ex_rights_dates)} 銘柄を登録完了")
except Exception as e:
    print(f"⚠️ 権利落ち予定日データの取得スキップ: {e}")

# 日証金公式 貸借銘柄＆日次残高
print("日証金から貸借取引対象銘柄（空売り可能銘柄）を取得中...")
margin_shortable_tickers = set()
margin_balance_dict = {}

try:
    data_page_url = "https://www.taisyaku.jp/data/"
    res_page = requests.get(data_page_url, headers=headers, timeout=10)
    csv_url = None
    if res_page.status_code == 200:
        match = re.search(r'href=["\']([^"\']*meigara\.csv[^"\']*)["\']', res_page.text)
        if match:
            link = match.group(1)
            csv_url = link if link.startswith('http') else requests.compat.urljoin(data_page_url, link)
    if not csv_url:
        csv_url = "https://www.taisyaku.jp/data/data-file/meigara.csv"

    res_csv = requests.get(csv_url, headers=headers, timeout=10)
    if res_csv.status_code == 200:
        try:
            df_margin = pd.read_csv(io.BytesIO(res_csv.content), encoding='cp932')
        except Exception:
            df_margin = pd.read_csv(io.BytesIO(res_csv.content), encoding='utf-8', errors='ignore')

        code_col = [c for c in df_margin.columns if 'コード' in str(c) or 'Code' in str(c)]
        type_col = [c for c in df_margin.columns if '貸借' in str(c) or '区分' in str(c)]

        if code_col and type_col:
            shortable_df = df_margin[df_margin[type_col[0]].astype(str).str.contains('1')]
            for code in shortable_df[code_col[0]]:
                code_str = str(code).strip().upper().zfill(4)
                margin_shortable_tickers.add(f"{code_str}.T")
        else:
            shortable_df = df_margin[df_margin.iloc[:, 3].astype(str).str.contains('1')]
            for code in shortable_df.iloc[:, 1]:
                code_str = str(code).strip().upper().zfill(4)
                margin_shortable_tickers.add(f"{code_str}.T")
except Exception as e:
    print(f"⚠️ 日証金データ取得の通信警告: {e}")

try:
    zandaka_url = "https://www.taisyaku.jp/data/data-file/zandaka.csv"
    res_zan = requests.get(zandaka_url, headers=headers, timeout=10)
    if res_zan.status_code == 200:
        try:
            df_zan = pd.read_csv(io.BytesIO(res_zan.content), encoding='cp932')
        except Exception:
            df_zan = pd.read_csv(io.BytesIO(res_zan.content), encoding='utf-8', errors='ignore')

        c_cols = [c for c in df_zan.columns if 'コード' in str(c)]
        r_cols = [c for c in df_zan.columns if '倍率' in str(c)]
        b_cols = [c for c in df_zan.columns if '融資' in str(c) and '残' in str(c)]
        s_cols = [c for c in df_zan.columns if '貸株' in str(c) and '残' in str(c)]

        c_col = c_cols[0] if c_cols else df_zan.columns[1]
        r_col = r_cols[0] if r_cols else None
        b_col = b_cols[0] if b_cols else None
        s_col = s_cols[0] if s_cols else None

        for _, row in df_zan.iterrows():
            try:
                c_str = str(row[c_col]).strip().upper().zfill(4)
                t_key = f"{c_str}.T"
                ratio_val = safe_float(row[r_col], 1.0) if r_col else 1.0
                buy_val = safe_float(row[b_col], 0.0) if b_col else 0.0
                short_val = safe_float(row[s_col], 0.0) if s_col else 0.0
                margin_balance_dict[t_key] = {
                    'ratio': ratio_val,
                    'buy_balance': buy_val,
                    'short_balance': short_val
                }
            except Exception:
                pass
        print(f" -> 日証金日次残高データ: {len(margin_balance_dict)} 銘柄を解析完了")
except Exception as e:
    print(f"⚠️ 日次残高解析スキップ: {e}")

if len(margin_shortable_tickers) == 0:
    print(" -> ⚠️ 日証金が0件のため、プライム市場全銘柄を空売り可能対象として自動救済適用します。")
    margin_shortable_tickers = {t for t, m in ticker_to_market.items() if "プライム" in m}
else:
    print(f" -> 貸借銘柄（空売り可能）: {len(margin_shortable_tickers)} 銘柄を正常登録完了")


# 2. クレンジング関数（NaN全除外）
def clean_stock_df(df: pd.DataFrame) -> pd.DataFrame:
    if df is None or df.empty:
        return None
    required_cols = ['Open', 'High', 'Low', 'Close', 'Volume']
    if not all(c in df.columns for c in required_cols):
        return None
    df = df.dropna(subset=required_cols).copy()
    df = df[df['Close'] > 0].copy()
    if df.empty:
        return None
    if isinstance(df.index, pd.DatetimeIndex) and df.index.tz is not None:
        df.index = df.index.tz_convert('Asia/Tokyo').tz_localize(None)
    return df


def extract_chunk_to_bulk(data, chunk_list, target_dict):
    if data is None or data.empty:
        return
    for ticker in chunk_list:
        ticker_bare = ticker.replace(".T", "")
        df_single = None
        if isinstance(data.columns, pd.MultiIndex):
            l0 = data.columns.get_level_values(0)
            l1 = data.columns.get_level_values(1)
            if ticker in l0:
                df_single = data[ticker].copy()
            elif ticker_bare in l0:
                df_single = data[ticker_bare].copy()
            elif ticker in l1:
                df_single = data.xs(ticker, axis=1, level=1).copy()
            elif ticker_bare in l1:
                df_single = data.xs(ticker_bare, axis=1, level=1).copy()
        else:
            if len(chunk_list) == 1:
                df_single = data.copy()

        cleaned = clean_stock_df(df_single)
        if cleaned is not None:
            target_dict[ticker] = cleaned


# 3. 2段階ダウンロードパイプライン（actions=True で過去配当落ち履歴も同時取得）
bulk_data = {}
chunk_size = 100

print("株価データ(2年分)を一括ダウンロード中...")
start_time = time.time()

for i in range(0, len(tickers), chunk_size):
    chunk = tickers[i:i+chunk_size]
    print(f" -> ダウンロード中: {i + 1} 〜 {min(i + chunk_size, len(tickers))} / {len(tickers)} 銘柄...")

    try:
        data = yf.download(
            chunk,
            period="2y",
            interval="1d",
            group_by="ticker",
            auto_adjust=False,
            actions=True,
            progress=False,
            threads=True
        )
        extract_chunk_to_bulk(data, chunk, bulk_data)
    except Exception:
        pass

    missing_in_chunk = [t for t in chunk if t not in bulk_data]
    if len(missing_in_chunk) > 30:
        time.sleep(2.0)
        try:
            retry_data = yf.download(
                missing_in_chunk,
                period="2y",
                interval="1d",
                group_by="ticker",
                auto_adjust=False,
                actions=True,
                progress=False,
                threads=False
            )
            extract_chunk_to_bulk(retry_data, missing_in_chunk, bulk_data)
        except Exception:
            pass
        missing_in_chunk = [t for t in chunk if t not in bulk_data]

    if missing_in_chunk and len(missing_in_chunk) <= 25:
        consecutive_fails = 0
        for ticker in missing_in_chunk:
            if consecutive_fails >= 5:
                break
            try:
                df_single = yf.Ticker(ticker).history(period="2y", interval="1d", auto_adjust=False, actions=True)
                cleaned = clean_stock_df(df_single)
                if cleaned is not None:
                    bulk_data[ticker] = cleaned
                    consecutive_fails = 0
                else:
                    consecutive_fails += 1
            except Exception:
                consecutive_fails += 1
            time.sleep(0.25)

    time.sleep(0.5)

elapsed_sec = time.time() - start_time
print(f"\n==========================================")
print(f"ダウンロード完了: 所要時間 {elapsed_sec/60:.1f} 分 ({elapsed_sec:.1f} 秒)")
print(f"対象銘柄数: {len(tickers)} / 正常取得銘柄数: {len(bulk_data)} ({len(bulk_data)/len(tickers)*100:.1f}%)")
print(f"==========================================")

# 東証市場全体の相場レジーム判定 ＆ 全市場RS（相対的強さ）ランキング算出
print("東証全上場銘柄の騰落動向・RSランク・相場レジームを完全解析中...")
all_market_changes = []
advance_count = 0
decline_count = 0
unchanged_count = 0
ret_20_raw = {}
ret_60_raw = {}

for ticker, df_st in bulk_data.items():
    if df_st is not None and len(df_st) >= 2:
        try:
            c_today = float(df_st['Close'].iloc[-1])
            c_prev = float(df_st['Close'].iloc[-2])
            if c_prev > 0:
                pct = ((c_today - c_prev) / c_prev) * 100
                if not (math.isnan(pct) or math.isinf(pct)):
                    all_market_changes.append(pct)
                    if pct > 0:
                        advance_count += 1
                    elif pct < 0:
                        decline_count += 1
                    else:
                        unchanged_count += 1
            if len(df_st) >= 21:
                c_20 = float(df_st['Close'].iloc[-21])
                if c_20 > 0:
                    ret_20_raw[ticker] = ((c_today - c_20) / c_20) * 100
            if len(df_st) >= 61:
                c_60 = float(df_st['Close'].iloc[-61])
                if c_60 > 0:
                    ret_60_raw[ticker] = ((c_today - c_60) / c_60) * 100
        except Exception:
            pass

rs_20_rank = (pd.Series(ret_20_raw).rank(pct=True) * 100).round(1).to_dict() if ret_20_raw else {}
rs_60_rank = (pd.Series(ret_60_raw).rank(pct=True) * 100).round(1).to_dict() if ret_60_raw else {}


# 過去配当実績に基づく月末権利落ち日の自動バックアップ計算
def estimate_month_end_ex_date(ref_date):
    next_m = (ref_date.replace(day=28) + timedelta(days=4)).replace(day=1)
    last_d = next_m - timedelta(days=1)
    biz_days = []
    cur = last_d
    while cur.month == ref_date.month and len(biz_days) < 3:
        if cur.weekday() < 5 and not (cur.month == 12 and cur.day == 31):
            biz_days.append(cur)
        cur -= timedelta(days=1)
    return biz_days[1] if len(biz_days) >= 2 else last_d


est_month_ex_date = estimate_month_end_ex_date(today_date)
historical_div_months = {}
for t_k, df_st_d in bulk_data.items():
    if df_st_d is not None and 'Dividends' in df_st_d.columns:
        try:
            div_rows = df_st_d[df_st_d['Dividends'] > 0]
            if not div_rows.empty:
                already_ex_this_month = ((div_rows.index.year == today_date.year) & (div_rows.index.month == today_date.month)).any()
                if not already_ex_this_month:
                    month_end_divs = div_rows[div_rows.index.day >= 24]
                    if not month_end_divs.empty:
                        historical_div_months[t_k] = set(month_end_divs.index.month.tolist())
        except Exception:
            pass
print(f" -> 過去配当実績月マップ(月末権利): {len(historical_div_months)} 銘柄を抽出完了 (今月末想定権利落日: {est_month_ex_date})")

total_valid_stocks = len(all_market_changes)
all_market_median = float(pd.Series(all_market_changes).median()) if all_market_changes else 0.0
if math.isnan(all_market_median) or math.isinf(all_market_median):
    all_market_median = 0.0
advance_ratio = (advance_count / total_valid_stocks * 100) if total_valid_stocks > 0 else 50.0

if advance_ratio >= 60.0 and all_market_median >= 0.3:
    regime_status = "BUY_AGGRESSIVE"
    regime_label = "🟢 積極買い向かい (リスクオン)"
    regime_badge = "bg-emerald-950/80 text-emerald-300 border border-emerald-500/40"
    regime_advice = "市場の6割以上が上昇。個別株へ資金が広く流入しており、買いシグナルに従って積極的にエントリー可能なボーナス局面です。"
elif advance_ratio < 40.0 and all_market_median <= -0.4:
    regime_status = "RISK_OFF"
    regime_label = "🛑 警戒・買い控え (全面安リスクオフ)"
    regime_badge = "bg-rose-950/80 text-rose-300 border border-rose-500/40"
    regime_advice = "市場の6割以上が下落。全面安に巻き込まれやすいため、新規買いは打診(30〜40万)スタートを徹底し、強い逆行銘柄に絞る局面です。"
elif 40.0 <= advance_ratio <= 60.0:
    regime_status = "SELECTIVE"
    regime_label = "🟡 個別選別 (押し目狙い)"
    regime_badge = "bg-amber-950/80 text-amber-300 border border-amber-500/40"
    regime_advice = "市場は強弱まちまち。★7以上の高需給銘柄や支持線反発（買い3）に絞った丁寧な指値エントリーが推奨される局面です。"
else:
    regime_status = "DIVERGENT"
    regime_label = "⚡ 局地戦 (需給偏重相場)"
    regime_badge = "bg-purple-950/80 text-purple-300 border border-purple-500/40"
    regime_advice = "特定セクターや材料株のみに資金が偏在。インデックスに惑わされず、選ばれた強い個別銘柄のみに絞る局面です。"

print(f" -> 東証完全集計(母集団: {total_valid_stocks}銘柄): 値上がり {advance_count}銘柄({advance_ratio:.1f}%) / 値下がり {decline_count}銘柄 / 変わらず {unchanged_count}銘柄")
print(f" -> 東証全銘柄の真の騰落率中央値: {all_market_median:+.2f}%")
print(f" -> 本日の相場レジーム: {regime_label}")


def calculate_rsi(series, period=14):
    delta = series.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1/period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1/period, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0, 1e-10)
    rsi = 100 - (100 / (1 + rs))
    return rsi.fillna(50.0)


def find_swing_lows(series, window=25):
    n = len(series)
    low_indices = []
    start_idx = max(2, n - window)
    end_idx = n - 2
    for i in range(start_idx, end_idx):
        val = series.iloc[i]
        if (val < series.iloc[i-1] and val < series.iloc[i-2] and
                val < series.iloc[i+1] and val < series.iloc[i+2]):
            low_indices.append(i)
    return low_indices


def find_swing_highs(series, window=25):
    n = len(series)
    high_indices = []
    start_idx = max(2, n - window)
    end_idx = n - 2
    for i in range(start_idx, end_idx):
        val = series.iloc[i]
        if (val > series.iloc[i-1] and val > series.iloc[i-2] and
                val > series.iloc[i+1] and val > series.iloc[i+2]):
            high_indices.append(i)
    return high_indices


def make_stars(score_val):
    s = max(1, min(10, int(score_val)))
    return "★" * min(5, s) + "☆" * max(0, 5 - min(5, s))


# 判定および採点ロジック関数
def evaluate_logic(ticker, df_temp, short_window, long_window, market_type, is_margin_tradable=False, yesterday_cat="NONE", tse_info=None, tse_ticker_hist=None, rs_20=50.0, rs_60=50.0):
    df_temp = df_temp.copy()
    if isinstance(df_temp.columns, pd.MultiIndex):
        df_temp.columns = df_temp.columns.get_level_values(0)

    is_weekly_up = False
    is_weekly_down = False
    if isinstance(df_temp.index, pd.DatetimeIndex) and len(df_temp) >= 75:
        try:
            df_w = df_temp['Close'].resample('W-FRI').last().dropna()
            if len(df_w) >= 15:
                w13 = df_w.rolling(13).mean()
                w13_now = float(w13.iloc[-1])
                w13_prev = float(w13.iloc[-2])
                c_now_w = float(df_w.iloc[-1])
                if pd.notna(w13_now) and pd.notna(w13_prev):
                    is_weekly_up = (w13_now > w13_prev) and (c_now_w > w13_now)
                    is_weekly_down = (w13_now < w13_prev) and (c_now_w < w13_now)
        except Exception:
            pass

    high_low = df_temp['High'] - df_temp['Low']
    high_close = (df_temp['High'] - df_temp['Close'].shift(1)).abs()
    low_close = (df_temp['Low'] - df_temp['Close'].shift(1)).abs()
    tr_series = pd.concat([high_low, high_close, low_close], axis=1).max(axis=1)
    df_temp['atr14'] = tr_series.rolling(14).mean()

    df_temp['rsi'] = calculate_rsi(df_temp['Close'], 14)
    df_temp['short_ma'] = df_temp['Close'].rolling(window=short_window).mean()
    df_temp['long_ma'] = df_temp['Close'].rolling(window=long_window).mean()
    df_temp = df_temp.dropna(subset=['short_ma', 'long_ma']).reset_index(drop=True)

    min_len = 45 if long_window <= 25 else 130
    if len(df_temp) < min_len:
        return {
            "category": "NONE", "categoryName": "データ不足",
            "badgeClass": "bg-slate-800 text-slate-500 border border-slate-700",
            "diffRate": 0.0, "reason": "データが不足しています。",
            "ma_short": 0.0, "ma_long": 0.0, "score": 1,
            "stars": "★☆☆☆☆", "stop_loss_price": 0, "atr_pct": 0.0, "atr_sl_buy": 0,
            "vap_warning": False, "rs_20": 50.0, "rs_60": 50.0,
            "rsi": 50.0,
            "score_reasons": [], "factor_keys": []
        }

    today = df_temp.iloc[-1]
    yesterday = df_temp.iloc[-2]

    price_today = float(today['Close'])
    price_yesterday = float(yesterday['Close'])
    open_today = float(today['Open'])
    high_today = float(today['High'])
    low_today = float(today['Low'])

    short_ma_today = float(today['short_ma'])
    short_ma_yesterday = float(yesterday['short_ma'])
    long_ma_today = float(today['long_ma'])
    long_ma_yesterday = float(yesterday['long_ma'])

    if long_ma_today <= 0 or short_ma_today <= 0 or long_ma_yesterday <= 0:
        return {
            "category": "NONE", "categoryName": "異常値除外",
            "badgeClass": "bg-slate-800 text-slate-500 border border-slate-700",
            "diffRate": 0.0, "reason": "移動平均値が無効です。",
            "ma_short": 0.0, "ma_long": 0.0, "score": 1,
            "stars": "★☆☆☆☆", "stop_loss_price": 0, "atr_pct": 0.0, "atr_sl_buy": 0,
            "vap_warning": False, "rs_20": 50.0, "rs_60": 50.0,
            "rsi": 50.0,
            "score_reasons": [], "factor_keys": []
        }

    diff_rate = ((price_today - long_ma_today) / long_ma_today) * 100

    atr14_val = float(today['atr14']) if pd.notna(today['atr14']) else (price_today * 0.025)
    atr_pct = round((atr14_val / price_today) * 100, 2) if price_today > 0 else 0.0
    atr_sl_buy = math.floor(max(1.0, price_today - atr14_val * 1.5))

    trading_val_series = df_temp['Close'] * df_temp['Volume']
    val_ma25 = float(trading_val_series.iloc[-26:-1].mean()) if len(df_temp) >= 26 else float(trading_val_series.mean())

    df_vap = df_temp.tail(120)
    total_vap_vol = float(df_vap['Volume'].sum())
    above_vap_vol = float(df_vap[df_vap['Close'] > price_today * 1.01]['Volume'].sum())
    above_vap_ratio = (above_vap_vol / total_vap_vol * 100) if total_vap_vol > 0 else 50.0
    wall_vap_vol = float(df_vap[(df_vap['Close'] > price_today * 1.01) & (df_vap['Close'] <= price_today * 1.12)]['Volume'].sum())
    wall_vap_ratio = (wall_vap_vol / total_vap_vol * 100) if total_vap_vol > 0 else 0.0
    has_vap_wall = wall_vap_ratio >= 35.0
    is_vap_vacuum = above_vap_ratio < 25.0

    below_vap_vol = float(df_vap[df_vap['Close'] < price_today * 0.99]['Volume'].sum())
    below_vap_ratio = (below_vap_vol / total_vap_vol * 100) if total_vap_vol > 0 else 50.0
    is_below_vap_vacuum = below_vap_ratio < 25.0

    is_yang_candle = price_today > open_today
    is_yin_candle = price_today < open_today
    is_price_up = price_today > price_yesterday
    is_price_down = price_today < price_yesterday

    rsi_series = df_temp['rsi']
    price_low_series = df_temp['Low']
    price_high_series = df_temp['High']
    rsi_today = float(rsi_series.iloc[-1])
    rsi_yesterday = float(rsi_series.iloc[-2])

    is_rsi_sell_warning = False
    if rsi_today >= 70:
        is_rsi_sell_warning = True
    else:
        recent_rsi_5d = rsi_series.iloc[-6:-1]
        if (recent_rsi_5d > 70).any() and (rsi_yesterday >= 70) and (rsi_today < 70) and (rsi_today < rsi_yesterday):
            is_rsi_sell_warning = True

    is_rsi_buy_warning = False
    if rsi_today <= 30:
        is_rsi_buy_warning = True
    else:
        recent_rsi_5d_low = rsi_series.iloc[-6:-1]
        if (recent_rsi_5d_low < 30).any() and (rsi_yesterday <= 30) and (rsi_today > 30) and (rsi_today > rsi_yesterday):
            is_rsi_buy_warning = True

    is_rsi_buy_reversal = False
    recent_rsi_3d = rsi_series.iloc[-4:-1]
    if (recent_rsi_3d <= 30).any():
        if (rsi_today >= rsi_yesterday + 2.0) or is_yang_candle:
            is_rsi_buy_reversal = True

    is_rsi_double_bottom = False
    rsi_lows = find_swing_lows(rsi_series, 25)
    rsi_lows_30 = [i for i in rsi_lows if rsi_series.iloc[i] <= 30]
    if len(rsi_lows_30) >= 2:
        t1 = rsi_lows_30[-2]
        t2 = rsi_lows_30[-1]
        if (5 <= (t2 - t1) <= 20) and (rsi_series.iloc[t2] > rsi_series.iloc[t1]):
            if (rsi_today > rsi_series.iloc[t2]) and (rsi_today > rsi_yesterday):
                is_rsi_double_bottom = True

    is_rsi_divergence = False
    price_lows = find_swing_lows(price_low_series, 25)
    if len(price_lows) >= 2:
        d1 = price_lows[-2]
        d2 = price_lows[-1]
        if (5 <= (d2 - d1) <= 20) and (price_low_series.iloc[d2] < price_low_series.iloc[d1]):
            if rsi_series.iloc[d2] > rsi_series.iloc[d1]:
                if (rsi_today <= 45) and (rsi_today > rsi_yesterday):
                    is_rsi_divergence = True

    is_bearish_rsi_divergence = False
    price_highs = find_swing_highs(price_high_series, 25)
    if len(price_highs) >= 2:
        h1 = price_highs[-2]
        h2 = price_highs[-1]
        if (5 <= (h2 - h1) <= 20) and (price_high_series.iloc[h2] > price_high_series.iloc[h1]):
            if rsi_series.iloc[h2] < rsi_series.iloc[h1]:
                if (rsi_today >= 55) and (rsi_today < rsi_yesterday):
                    is_bearish_rsi_divergence = True

    df_recent_40d = df_temp.tail(40)
    max_price_40d = df_recent_40d['Close'].max()
    min_price_40d = df_recent_40d['Close'].min()
    price_surge_ratio = max_price_40d / min_price_40d if min_price_40d > 0 else 1.0
    is_surged_stock = price_surge_ratio >= 1.50

    warning_suffix = ""
    if market_type == "東Ｐ":
        if is_surged_stock:
            oversold_threshold = -15.0 if long_window <= 25 else -20.0
            overbought_threshold = 18.0 if long_window <= 25 else 22.0
            warning_suffix = " (⚠️直近急騰につき警戒基準を適用)"
        else:
            oversold_threshold = -8.0 if long_window <= 25 else -12.0
            overbought_threshold = 12.0 if long_window <= 25 else 16.0
    elif market_type == "東Ｓ":
        oversold_threshold = -12.0 if long_window <= 25 else -18.0
        overbought_threshold = 18.0 if long_window <= 25 else 22.0
    elif market_type == "東Ｇ":
        oversold_threshold = -15.0 if long_window <= 25 else -20.0
        overbought_threshold = 20.0 if long_window <= 25 else 25.0
    else:
        oversold_threshold = -10.0 if long_window <= 25 else -15.0
        overbought_threshold = 15.0 if long_window <= 25 else 20.0

    recent_volumes = df_temp['Volume'].iloc[-26:-1]
    vol_ma25 = float(recent_volumes.mean()) if len(recent_volumes) > 0 else 0.0
    vol_ratio = float(today['Volume']) / vol_ma25 if vol_ma25 > 0 else 1.0
    vol_median25 = float(recent_volumes.median()) if len(recent_volumes) > 0 else 0.0
    vol_median_ratio = float(today['Volume']) / vol_median25 if vol_median25 > 0 else 1.0

    ma_change_series = df_temp['long_ma'].pct_change().fillna(0.0)
    ma_change_today = ma_change_series.iloc[-1]
    baseline_change_120d = ma_change_series.abs().tail(120).mean()
    is_slope_strong_relative = (ma_change_today > 0) and (ma_change_today > baseline_change_120d)
    is_slope_falling_strong_relative = (ma_change_today < 0) and (abs(ma_change_today) > baseline_change_120d)

    candle_body_pct = ((price_today - open_today) / open_today) * 100 if open_today > 0 else 0.0
    max_body = max(price_today, open_today)
    upper_shadow = high_today - max_body
    total_range = high_today - low_today
    upper_shadow_pct = (upper_shadow / total_range) * 100 if total_range > 0 else 0.0
    min_body = min(price_today, open_today)
    lower_shadow = max(0.0, min_body - low_today)
    lower_shadow_pct = (lower_shadow / total_range) * 100 if total_range > 0 else 0.0

    category = "NONE"
    category_name = "条件外"
    badge_class = "bg-slate-800 text-slate-500 border border-slate-700"
    reason = f"シグナル条件からは外れています(長期線乖離: {diff_rate:.1f}%)。"

    long_ma_3d_ago = df_temp.iloc[-4]['long_ma']
    long_ma_slope_3d = ((long_ma_today - long_ma_3d_ago) / long_ma_3d_ago) * 100 if long_ma_3d_ago > 0 else 0.0

    is_long_ma_flat_or_rising = (long_ma_today > long_ma_yesterday) or (long_ma_slope_3d >= -0.2)
    is_long_ma_rising = (long_ma_today > long_ma_yesterday) and (long_ma_slope_3d > 0.0)
    is_long_ma_flat_or_falling = (long_ma_today < long_ma_yesterday) or (long_ma_slope_3d <= 0.2)
    is_long_ma_falling = (long_ma_today < long_ma_yesterday) and (long_ma_slope_3d < 0.0)

    price_crossed_above = (price_yesterday < long_ma_yesterday) and (price_today >= long_ma_today)
    gc_occurred = (short_ma_yesterday < long_ma_yesterday) and (short_ma_today >= long_ma_today)
    price_crossed_below = (price_yesterday > long_ma_yesterday) and (price_today <= long_ma_today)
    dc_occurred = (short_ma_yesterday > long_ma_yesterday) and (short_ma_today <= long_ma_today)

    lookback_period = 40
    offset = 10
    if len(df_temp) >= lookback_period + offset + 1:
        price_below_count_past = (df_temp.iloc[-lookback_period-offset-1:-offset-1]['Close'] < df_temp.iloc[-lookback_period-offset-1:-offset-1]['long_ma']).sum()
        is_long_bottoming_past = (price_below_count_past >= lookback_period * 0.8)

        price_above_count_past = (df_temp.iloc[-lookback_period-offset-1:-offset-1]['Close'] > df_temp.iloc[-lookback_period-offset-1:-offset-1]['long_ma']).sum()
        is_long_topping_past = (price_above_count_past >= lookback_period * 0.8)
    else:
        is_long_bottoming_past = False
        is_long_topping_past = False

    # 買い4：逆張りリバ
    if diff_rate <= oversold_threshold and is_long_ma_falling and (is_yang_candle or is_price_up):
        category = "BUY4"
        category_name = "買い4：逆張りリバ"
        badge_class = "bg-purple-500/15 text-purple-300 border border-purple-500/30"
        reason = f"下落中の{long_window}日移動平均線({long_ma_today:,.0f}円)から下方に大きく乖離({diff_rate:.1f}%)。本日反発しました。{warning_suffix}"

    # 買い1：新規買い ＆ 買い1-Pre
    price_below_count = (df_temp.iloc[-lookback_period-1:-1]['Close'] < df_temp.iloc[-lookback_period-1:-1]['long_ma']).sum()
    is_long_bottoming = price_below_count >= (lookback_period * 0.7)
    past_max_diff = ((df_temp.iloc[-lookback_period-1:-1]['Close'] - df_temp.iloc[-lookback_period-1:-1]['long_ma']) / df_temp.iloc[-lookback_period-1:-1]['long_ma'] * 100).max()
    is_not_range_bound = past_max_diff < 5.0
    short_long_diff = ((short_ma_today - long_ma_today) / long_ma_today) * 100
    is_trend_reversing = short_long_diff >= -2.0
    is_resting_under_ma_1 = -1.5 <= diff_rate < 0.0
    is_pre_rebound = is_yang_candle or is_price_up

    if category == "NONE" and is_long_ma_flat_or_rising and is_long_bottoming and is_not_range_bound and is_trend_reversing:
        if (price_crossed_above or gc_occurred) and (diff_rate <= 5.0):
            category = "BUY1"
            category_name = "買い1：新規買い"
            badge_class = "bg-emerald-500/15 text-emerald-300 border border-emerald-500/30"
            cross_type = "ゴールデンクロス" if gc_occurred else "価格の突き抜け"
            reason = f"底練りを経て、横這い〜上昇傾向の長期線({long_window}日線)に対して本日{cross_type}が発生。トレンド転換の兆しです。"
        elif is_resting_under_ma_1 and is_pre_rebound:
            category = "BUY1_PRE"
            category_name = "買い1-Pre：突破前夜仕込み"
            badge_class = "bg-emerald-600/10 text-emerald-400 border border-emerald-500/20"
            reason = f"底練りを経て、長期線({long_window}日線)の直下まで肉薄。本日下げ止まりを見せており上抜け直前の仕込み状態です。"

    # 買い2：再突き抜け ＆ 買い2-Pre
    below_count_15d = (df_temp.iloc[-16:-1]['Close'] < df_temp.iloc[-16:-1]['long_ma']).sum()
    is_temp_dip = 1 <= below_count_15d <= 3
    was_above_recently = (df_temp.iloc[-21:-1]['Close'] >= df_temp.iloc[-21:-1]['long_ma']).any()
    is_initial_dip_crossed = is_long_bottoming_past and was_above_recently and price_crossed_above
    is_resting_under_ma_2 = -2.0 <= diff_rate < 0.0

    if category == "NONE":
        if (diff_rate <= 5.0) and price_crossed_above and is_long_ma_rising and is_temp_dip:
            category = "BUY2"
            category_name = "買い2：再突き抜け"
            badge_class = "bg-sky-500/15 text-sky-300 border border-sky-500/30"
            reason = f"力強い上昇トレンド中、長期線をわずか数日下抜け後、本日素早く上方に復帰しました。"
        elif (diff_rate <= 5.0) and is_long_ma_flat_or_rising and is_initial_dip_crossed:
            category = "BUY2"
            category_name = "買い2：初押し(下抜け復帰)"
            badge_class = "bg-sky-500/15 text-sky-300 border border-sky-500/30"
            reason = f"長期の底練りから脱却後、最初の押し目で長期線を一度下抜け、本日再び上方に復帰しました。"
        elif is_long_ma_rising and is_temp_dip and is_resting_under_ma_2:
            category = "BUY2_PRE"
            category_name = "買い2-Pre：復帰前夜仕込み"
            badge_class = "bg-sky-600/10 text-sky-400 border border-sky-500/20"
            reason = f"上昇トレンド中、長期線を一時下抜け後に直下で踏み止まり。本日中に再上抜けが期待される状態です。"

    # 買い3：押し目反発 ＆ 買い3-Pre
    short_diff_rate = ((price_today - short_ma_today) / short_ma_today) * 100
    is_mid_trend_sound = True
    if long_window > 25:
        is_mid_trend_sound = (short_ma_today >= long_ma_today) and (short_diff_rate >= -6.0)

    max_diff_15d = ((df_temp.iloc[-16:-1]['Close'] - df_temp.iloc[-16:-1]['long_ma']) / df_temp.iloc[-16:-1]['long_ma'] * 100).max()
    has_pulled_back = max_diff_15d >= 4.0
    is_close_to_ma = 0.0 < diff_rate <= 3.5
    is_rebound = is_yang_candle and is_price_up and (candle_body_pct >= 0.8)

    not_crossed_below_recent = (df_temp.iloc[-6:-1]['Close'] >= df_temp.iloc[-6:-1]['long_ma']).all()
    is_initial_dip_rebound = is_long_bottoming_past and was_above_recently and is_close_to_ma and is_rebound and not_crossed_below_recent
    is_resting_on_ma = -0.5 <= diff_rate <= 1.5
    is_initial_dip_resting = is_long_bottoming_past and was_above_recently and is_resting_on_ma and not_crossed_below_recent

    if category == "NONE" and not_crossed_below_recent and is_long_ma_rising and is_mid_trend_sound:
        if has_pulled_back and is_close_to_ma and is_rebound:
            category = "BUY3"
            category_name = "買い3：押し目反発"
            badge_class = "bg-amber-500/15 text-amber-300 border border-amber-500/30"
            reason = f"上向き長期線を支持線とした、教科書通りの綺麗な陽線反発を観測しました。"
        elif is_initial_dip_rebound:
            category = "BUY3"
            category_name = "買い3：初押し(支持線反発)"
            badge_class = "bg-amber-500/15 text-amber-300 border border-amber-500/30"
            reason = f"長期の底練りから脱却後、最初の押し目で長期線に接近し、下抜けることなく本日反発しました。"
        elif has_pulled_back and is_resting_on_ma:
            category = "BUY3_PRE"
            category_name = "買い3-Pre：押し目待ち伏せ"
            badge_class = "bg-amber-600/10 text-amber-400 border border-amber-500/20"
            reason = f"長期上昇トレンド中、支持線接触まで十分に引き付けた仕込み待ち伏せ状態です。"
        elif is_initial_dip_resting:
            category = "BUY3_PRE"
            category_name = "買い3-Pre：初押し(待ち伏せ)"
            badge_class = "bg-amber-600/10 text-amber-400 border border-amber-500/20"
            reason = f"長期の底練りから脱却後の最初の押し目で、長期線の支持線付近まで十分に引き付けた状態です。"

    # 信用売りシグナル判定（買い1・買い2の厳格な完全鏡像 ＋ SELL6_PRE新設）
    if category == "NONE" and is_margin_tradable:
        # 売り8：過熱売り
        if diff_rate >= overbought_threshold and is_long_ma_rising and (is_yin_candle or is_price_down):
            category = "SELL8"
            category_name = "売り8：過熱売り"
            badge_class = "bg-fuchsia-500/15 text-fuchsia-300 border border-fuchsia-500/30"
            reason = f"上昇中の長期線から上方に異常なほど急騰乖離({diff_rate:.1f}%)。本日天井反落を確認しました。"

        # 売り5 / 売り5-Pre（買い1 / 買い1-Pre の完全鏡像）
        price_above_count = (df_temp.iloc[-lookback_period-1:-1]['Close'] > df_temp.iloc[-lookback_period-1:-1]['long_ma']).sum()
        is_long_topping = price_above_count >= (lookback_period * 0.7)
        past_min_diff = ((df_temp.iloc[-lookback_period-1:-1]['Close'] - df_temp.iloc[-lookback_period-1:-1]['long_ma']) / df_temp.iloc[-lookback_period-1:-1]['long_ma'] * 100).min()
        is_not_range_bound_sell = past_min_diff > -5.0
        short_long_diff_sell = ((short_ma_today - long_ma_today) / long_ma_today) * 100
        is_trend_falling_entry = short_long_diff_sell <= 2.0
        is_resting_above_ma_sell = 0.0 < diff_rate <= 1.5
        is_pre_fall = is_yin_candle or is_price_down

        if category == "NONE" and is_long_ma_flat_or_falling and is_long_topping and is_not_range_bound_sell and is_trend_falling_entry:
            if (price_crossed_below or dc_occurred) and (diff_rate >= -5.0):
                category = "SELL5"
                category_name = "売り5：新規売り"
                badge_class = "bg-rose-500/15 text-rose-300 border border-rose-500/30"
                cross_type_sell = "デッドクロス" if dc_occurred else "価格の割り込み"
                reason = f"高値圏を経て、横這い〜下降傾向の長期線({long_window}日線)に対し本日{cross_type_sell}が発生。下落トレンド入りの初動です。"
            elif is_resting_above_ma_sell and is_pre_fall:
                category = "SELL5_PRE"
                category_name = "売り5-Pre：割込前夜仕込み"
                badge_class = "bg-rose-900/40 text-rose-300 border border-rose-500/20"
                reason = f"高値圏を経て、長期線({long_window}日線)の直上まで失速。本日陰線・反落を見せており、下抜け直前の弱気仕込み状態です。"

        # 売り6 / 売り6-Pre（買い2 / 買い2-Pre の完全鏡像）
        above_count_15d = (df_temp.iloc[-16:-1]['Close'] > df_temp.iloc[-16:-1]['long_ma']).sum()
        is_temp_pump = 1 <= above_count_15d <= 3
        was_below_recently = (df_temp.iloc[-21:-1]['Close'] <= df_temp.iloc[-21:-1]['long_ma']).any()
        is_initial_pump_crossed = is_long_topping_past and was_below_recently and price_crossed_below
        is_resting_above_ma_6 = 0.0 < diff_rate <= 2.0

        if category == "NONE":
            if (diff_rate >= -5.0) and price_crossed_below and is_long_ma_falling and is_temp_pump:
                category = "SELL6"
                category_name = "売り6：再下抜け"
                badge_class = "bg-orange-500/15 text-orange-300 border border-orange-500/30"
                reason = f"力強い下降トレンド中、長期線をわずか数日上抜けるダマシの上昇後、本日素早く割り込んで下落トレンドに復帰しました。"
            elif (diff_rate >= -5.0) and is_long_ma_flat_or_falling and is_initial_pump_crossed:
                category = "SELL6"
                category_name = "売り6：初戻り(再下抜け)"
                badge_class = "bg-orange-500/15 text-orange-300 border border-orange-500/30"
                reason = f"天井圏から脱却後、最初の戻りで長期線を一度上抜け、本日再び割り込んで下落トレンドを再開しました。"
            elif is_long_ma_falling and is_temp_pump and is_resting_above_ma_6:
                category = "SELL6_PRE"
                category_name = "売り6-Pre：再割込前夜仕込み"
                badge_class = "bg-orange-900/40 text-orange-300 border border-orange-500/20"
                reason = f"下降トレンド中、長期線を一時上抜け後に直上で頭を押さえられ、本日中に再割り込みが期待される弱気仕込み状態です。"

        # 売り7 / 売り7-Pre（戻り売り）
        min_diff_15d = ((df_temp.iloc[-16:-1]['Close'] - df_temp.iloc[-16:-1]['long_ma']) / df_temp.iloc[-16:-1]['long_ma'] * 100).min()
        has_dropped_deep = min_diff_15d <= -2.5
        is_close_under_ma = -4.0 <= diff_rate <= 0.5
        is_rebound_fall = is_yin_candle and is_price_down
        not_crossed_above_recent = (df_temp.iloc[-6:-1]['Close'] <= df_temp.iloc[-6:-1]['long_ma'] * 1.005).all()
        is_resting_under_ma_sell = -2.0 <= diff_rate <= 0.0

        is_initial_pump_rebound = is_long_topping_past and was_below_recently and is_close_under_ma and is_rebound_fall and not_crossed_above_recent
        is_initial_pump_resting = is_long_topping_past and was_below_recently and is_resting_under_ma_sell and not_crossed_above_recent

        if category == "NONE" and not_crossed_above_recent and is_long_ma_flat_or_falling:
            if has_dropped_deep and is_close_under_ma and is_rebound_fall:
                category = "SELL7"
                category_name = "売り7：戻り売り"
                badge_class = "bg-red-600/15 text-red-400 border border-red-500/30"
                reason = f"下向き〜横ばい長期線に頭を押さえられて戻り天井を形成。陰線反落を観測しました。"
            elif is_initial_pump_rebound:
                category = "SELL7"
                category_name = "売り7：初戻り(抵抗線反落)"
                badge_class = "bg-red-600/15 text-red-400 border border-red-500/30"
                reason = f"天井圏から脱却後、最初の戻りで長期線に接近し、上抜けることなく本日反落しました。"
            elif has_dropped_deep and is_resting_under_ma_sell:
                category = "SELL7_PRE"
                category_name = "売り7-Pre：戻り待ち伏せ"
                badge_class = "bg-red-900/40 text-red-300 border border-red-500/20"
                reason = f"下降トレンド中、長期線の直下まで引き付けた戻り売りの待ち伏せ仕込み状態です。"
            elif is_initial_pump_resting:
                category = "SELL7_PRE"
                category_name = "売り7-Pre：初戻り(待ち伏せ)"
                badge_class = "bg-red-900/40 text-red-300 border border-red-500/20"
                reason = f"天井圏から脱却後の最初の戻りで、長期線の抵抗線直下まで引き付けた状態です。"

    stop_loss_price = 0
    if category in ["BUY1", "BUY1_PRE"]:
        low_20d = float(df_temp['Low'].tail(20).min())
        stop_loss_price = math.floor(low_20d * 0.98)
    elif category in ["BUY2", "BUY2_PRE"]:
        low_5d = float(df_temp['Low'].tail(5).min())
        stop_loss_price = math.floor(low_5d * 0.98)
    elif category in ["BUY3", "BUY3_PRE"]:
        stop_loss_price = math.floor(long_ma_today * 0.98)
    elif category == "BUY4":
        stop_loss_price = math.floor(low_today * 0.98)
    elif category in ["SELL5", "SELL5_PRE"]:
        high_20d = float(df_temp['High'].tail(20).max())
        stop_loss_price = math.ceil(high_20d * 1.02)
    elif category in ["SELL6", "SELL6_PRE"]:
        high_5d = float(df_temp['High'].tail(5).max())
        stop_loss_price = math.ceil(high_5d * 1.02)
    elif category in ["SELL7", "SELL7_PRE"]:
        stop_loss_price = math.ceil(long_ma_today * 1.02)
    elif category == "SELL8":
        stop_loss_price = math.ceil(high_today * 1.02)

    score = 5
    score_reasons = []
    factor_keys = []
    is_real_vap_wall = False

    if category != "NONE":
        # 検証用共通タグ（減点なし）
        if atr_pct < 1.5:
            factor_keys.append("ATR低(<1.5%)")
        elif atr_pct <= 4.0:
            factor_keys.append("ATR中(1.5-4.0%)")
        else:
            factor_keys.append("ATR高(>4.0%)")

        if val_ma25 < 100_000_000:
            factor_keys.append("代金1億未満")
        elif val_ma25 < 500_000_000:
            factor_keys.append("代金1-5億")
        elif val_ma25 < 3_000_000_000:
            factor_keys.append("代金5-30億")
        else:
            factor_keys.append("代金30億以上")

        if ticker in earnings_dates:
            e_date = earnings_dates[ticker]
            delta_days = (e_date - today_date).days
            if 0 <= delta_days <= 4:
                score -= 5
                score_reasons.append(f"⚠️ 決算発表直前({e_date.strftime('%m/%d')}): -5")
                factor_keys.append("決算直前")

        # 権利落ち日の2段階ガード（JPX公式優先 ＋ 過去配当月実績バックアップ）
        is_near_ex_rights = False
        ex_info = ex_rights_dates.get(ticker)
        if not ex_info and (today_date.month in historical_div_months.get(ticker, set())):
            ex_info = {"date": est_month_ex_date, "note": "配当(前年実績)"}
        if ex_info:
            ex_date = ex_info["date"]
            ex_note = ex_info["note"]
            delta_ex = (ex_date - today_date).days
            if 0 <= delta_ex <= 7:
                is_near_ex_rights = True
            if 0 <= delta_ex <= 3:
                if category.startswith("BUY"):
                    score -= 5
                    score_reasons.append(f"⚠️ 権利落ち直前({ex_date.strftime('%m/%d')} {ex_note}): -5")
                    factor_keys.append("権利落ち直前")
                else:
                    score_reasons.append(f"⚠️ 権利落ち跨ぎ注意({ex_date.strftime('%m/%d')} {ex_note}・配当落調整金注意)")

        tse_buy_balance = safe_float(tse_info.get("buy_balance", 0)) if tse_info else 0.0
        tse_sell_balance = safe_float(tse_info.get("sell_balance", 0)) if tse_info else 0.0
        diff_buy = safe_float(tse_info.get("diff_buy", 0)) if tse_info else 0.0
        diff_sell = safe_float(tse_info.get("diff_sell", 0)) if tse_info else 0.0
        tse_ratio = safe_float(tse_info.get("ratio", 999.0), 999.0) if tse_info else 999.0
        if tse_sell_balance <= 0.0 and tse_info and (0.0 < tse_ratio < 999.0) and tse_buy_balance > 0.0:
            tse_sell_balance = tse_buy_balance / tse_ratio
        tse_buy_days = (tse_buy_balance / vol_ma25) if vol_ma25 > 0 else 0.0
        tse_sell_days = (tse_sell_balance / vol_ma25) if vol_ma25 > 0 else 0.0

        is_multi_day_buy_decrease = False
        is_multi_day_sell_increase = False
        if tse_ticker_hist and len(tse_ticker_hist) >= 2:
            recent_diff_buys = [safe_float(h.get("diff_buy", 0)) for h in tse_ticker_hist[:3]]
            recent_diff_sells = [safe_float(h.get("diff_sell", 0)) for h in tse_ticker_hist[:3]]
            is_multi_day_buy_decrease = any(d != 0 for d in recent_diff_buys) and all(d < 0 for d in recent_diff_buys if d != 0)
            is_multi_day_sell_increase = (
                vol_ma25 > 0
                and len(recent_diff_sells) >= 2
                and recent_diff_sells[0] > 0
                and recent_diff_sells[1] > 0
                and (recent_diff_sells[0] + recent_diff_sells[1]) >= (vol_ma25 * 0.03)
            )

        m_info = margin_balance_dict.get(ticker, {'ratio': 1.0, 'buy_balance': 0, 'short_balance': 0})
        jsf_short_days = (m_info['short_balance'] / vol_ma25) if vol_ma25 > 0 else 0
        jsf_ratio = m_info['ratio']

        is_margin_relieving = (diff_buy < 0) or is_multi_day_buy_decrease
        is_volume_breakout = (not is_near_ex_rights) and (vol_ratio >= 2.0) and is_yang_candle
        is_low_vol_relative = (vol_median25 > 0) and (vol_median_ratio <= 0.5) and (not category.endswith("_PRE"))

        if category.startswith("BUY"):
            if category in ["BUY2", "BUY2_PRE", "BUY3", "BUY3_PRE"]:
                if is_weekly_up:
                    score += 1
                    score_reasons.append("📅 週足上昇同調(13週線上向き): +1")
                    factor_keys.append("週足上昇同調")
                if rs_60 >= 75.0 and rs_20 >= 65.0:
                    score += 1
                    score_reasons.append(f"👑 市場リーダー株(RS60:{rs_60:.0f}位/RS20:{rs_20:.0f}位): +1")
                    factor_keys.append("市場リーダーRS上位")

            if is_vap_vacuum:
                score += 1
                score_reasons.append(f"🚀 上値真空地帯(頭上出来高{above_vap_ratio:.0f}%): +1")
                factor_keys.append("上値真空地帯")
            elif has_vap_wall:
                factor_keys.append("頭上シコリ注意")
                if is_volume_breakout:
                    score_reasons.append(f"🌊 頭上VAP壁を出来高突破中(直上出来高{wall_vap_ratio:.0f}%・減点なし)")
                elif is_margin_relieving:
                    score_reasons.append(f"🧱 頭上VAP壁あるが買残減少中(直上出来高{wall_vap_ratio:.0f}%・減点なし)")
                elif tse_buy_days >= 1.5:
                    is_real_vap_wall = True
                    score -= 1
                    score_reasons.append(f"🧱 信用裏付シコリ壁(頭上出来高{wall_vap_ratio:.0f}%＆東証買残{tse_buy_days:.1f}日分): -1")
                    factor_keys.append("信用裏付シコリ")
                else:
                    score_reasons.append(f"🧱 頭上シコリ注意(直上出来高{wall_vap_ratio:.0f}%・買残軽微のため減点なし)")

            if category in ["BUY1", "BUY1_PRE", "BUY3", "BUY3_PRE"]:
                if (diff_buy < 0 or is_multi_day_buy_decrease) and (is_yang_candle or is_price_up):
                    score += 1
                    reason_txt = "🛡️ アク抜け完了(連日買残減少局面の陽線反発): +1" if is_multi_day_buy_decrease else "🛡️ アク抜け完了(買残減少局面の陽線反発): +1"
                    score_reasons.append(reason_txt)
                    factor_keys.append("アク抜け完了")

            elif category in ["BUY2", "BUY2_PRE"]:
                if (diff_buy < 0 or is_multi_day_buy_decrease) and is_yang_candle:
                    score += 1
                    score_reasons.append("💎 機関アキュムレーション(強上昇中の買残引き締まり・青天井): +1")
                    factor_keys.append("機関アキュムレーション")

            if (diff_buy > (vol_ma25 * 0.05)) and (not is_yang_candle or is_price_down):
                score -= 1
                score_reasons.append("⚠️ ナンピン地獄(調整局面での買残急増・シコり蓄積): -1")
                factor_keys.append("ナンピン地獄")

            # 厳格化ショートスクイーズ判定（BUY1〜BUY3系限定・+1点に一本化）
            is_squeeze_target_cat = category in ["BUY1", "BUY1_PRE", "BUY2", "BUY2_PRE", "BUY3", "BUY3_PRE"]
            has_tse_squeeze_fuel = (
                (tse_info is not None)
                and (vol_ma25 > 0)
                and (tse_ratio <= 3.0)
                and (tse_sell_days >= 0.3)
                and ((diff_sell > (vol_ma25 * 0.03)) or is_multi_day_sell_increase)
            )
            has_jsf_squeeze_fuel = (
                is_margin_tradable
                and (jsf_ratio <= 0.7)
                and (jsf_short_days >= 0.5)
                and ((tse_info is None) or (tse_ratio <= 3.0))
            )
            has_short_squeeze_fuel = has_tse_squeeze_fuel or has_jsf_squeeze_fuel
            req_squeeze_vol_ratio = 1.3 if category in ["BUY3", "BUY3_PRE"] else 1.1

            if is_squeeze_target_cat and is_near_ex_rights:
                if has_short_squeeze_fuel:
                    score_reasons.append("⚠️ 権利落ち接近につきスクイーズ加点無効(クロス取引警戒)")
            elif (
                is_squeeze_target_cat
                and has_short_squeeze_fuel
                and is_yang_candle
                and is_price_up
                and (vol_ratio >= req_squeeze_vol_ratio)
            ):
                score += 1
                factor_keys.append("通常踏み上げ")
                if has_tse_squeeze_fuel:
                    score_reasons.append(f"🔥 ショートスクイーズ(東証倍率{tse_ratio:.1f}倍・売残{tse_sell_days:.1f}日分＆出来高{vol_ratio:.1f}倍): +1")
                else:
                    score_reasons.append(f"🔥 ショートスクイーズ(日証金倍率{jsf_ratio:.2f}倍・貸株{jsf_short_days:.1f}日分＆出来高{vol_ratio:.1f}倍): +1")

            if tse_buy_days >= 3.0:
                if is_volume_breakout:
                    score_reasons.append(f"🌊 出来高急増によるシコり消化(出来高{vol_ratio:.1f}倍で買残{tse_buy_days:.1f}日分を突破・減点免除)")
                    factor_keys.append("シコり消化")
                else:
                    score -= 1
                    score_reasons.append(f"⚠️ 東証買い残シコり玉({tse_buy_days:.1f}日分): -1")
                    factor_keys.append("シコり玉過多")

            if (yesterday_cat in ["BUY1_PRE", "BUY2_PRE", "BUY3_PRE"]) and (category in ["BUY1", "BUY2", "BUY3"]):
                score += 1
                score_reasons.append("🚀 パワー充填からの本発射: +1")
                factor_keys.append("Pre本発射")

            if is_rsi_sell_warning:
                score -= 1
                score_reasons.append("⚠️ RSI過熱警戒: -1")
                factor_keys.append("RSI過熱警戒")
            else:
                if is_rsi_divergence:
                    score += 1
                    score_reasons.append("🛡️ 強気ダイバージェンス: +1")
                    factor_keys.append("RSIダイバージェンス")
                elif is_rsi_double_bottom:
                    score += 1
                    score_reasons.append("🛡️ RSIダブルボトム: +1")
                    factor_keys.append("RSIダブルボトム")
                elif is_rsi_buy_reversal:
                    score += 1
                    score_reasons.append("🔄 RSIゾーン反発: +1")
                    factor_keys.append("RSIゾーン反発")

            if val_ma25 < 20_000_000:
                score -= 1
                score_reasons.append(f"⚠️ 流動性極低(平均売買代金{val_ma25/10000:,.0f}万円): -1")
                factor_keys.append("流動性極低")

            if is_low_vol_relative:
                score -= 1
                score_reasons.append(f"⚠️ 出来高枯渇(25日中央値比{vol_median_ratio:.2f}倍): -1")
                factor_keys.append("出来高枯渇")

            if vol_ratio >= 1.5:
                if is_yang_candle:
                    if is_near_ex_rights:
                        score_reasons.append("⚠️ 権利落ち接近につき出来高急増加点無効(権利売買警戒)")
                    else:
                        score += 1
                        score_reasons.append("📊 陽線で出来高急増(大口買い集め): +1")
                        factor_keys.append("陽線出来高急増")
                else:
                    score -= 1
                    score_reasons.append("⚠️ 陰線で出来高急増(売り抜け警戒): -1")
                    factor_keys.append("陰線出来高急増")

            if category not in ["BUY4", "BUY3_PRE"] and upper_shadow_pct >= 40.0:
                score -= 1
                score_reasons.append("🕯️ 上髭超過: -1")
                factor_keys.append("上髭超過")

            if category in ["BUY1", "BUY2"] and short_diff_rate >= 5.0:
                score -= 1
                score_reasons.append("🚀 短期的な飛びすぎ警戒: -1")
                factor_keys.append("飛びすぎ警戒")

            if category in ["BUY1", "BUY1_PRE"]:
                if is_slope_strong_relative:
                    score += 1
                    score_reasons.append("📈 長期線トレンド加速: +1")
                    factor_keys.append("長期線加速")
                if candle_body_pct < 0.5:
                    score -= 1
                    score_reasons.append("🕯️ 反発実体極小: -1")
                    factor_keys.append("反発実体極小")
            elif category in ["BUY2", "BUY2_PRE"]:
                if is_slope_strong_relative:
                    score += 1
                    score_reasons.append("📈 長期線トレンド加速: +1")
                    factor_keys.append("長期線加速")
            elif category in ["BUY3", "BUY3_PRE"]:
                if diff_rate <= 1.0 and is_yang_candle:
                    score += 1
                    score_reasons.append("📏 支持線極近(実体反発): +1")
                    factor_keys.append("支持線極近")
                if candle_body_pct < 1.0:
                    score -= 1
                    score_reasons.append("🕯️ 反発実体小: -1")
                    factor_keys.append("反発実体小")
            elif category == "BUY4":
                if candle_body_pct >= 3.0:
                    score += 1
                    score_reasons.append("📈 大陽線反発: +1")
                    factor_keys.append("大陽線反発")
                elif candle_body_pct < 0.5:
                    score -= 1
                    score_reasons.append("🕯️ 反発実体極小: -1")
                    factor_keys.append("反発実体極小")
        else:
            # 売り専用加点・減点・観察ロジック
            if category in ["SELL6", "SELL6_PRE", "SELL7", "SELL7_PRE"] and is_weekly_down:
                score += 1
                score_reasons.append("📅 週足下降同調(13週線下向き): +1")
                factor_keys.append("週足下降同調")

            if has_vap_wall and is_yin_candle:
                is_real_vap_wall = True
                score += 1
                score_reasons.append(f"🧱 頭上シコリ天井(戻り売り壁{wall_vap_ratio:.0f}%): +1")
                factor_keys.append("頭上シコリ天井")

            if candle_body_pct <= -1.5 or (upper_shadow_pct >= 40.0 and is_price_down):
                score += 1
                score_reasons.append("🕯️ 大陰線/上髭天井反落: +1")
                factor_keys.append("大陰線・上髭天井")

            if rs_60 <= 35.0 and rs_20 <= 25.0:
                score += 1
                score_reasons.append(f"📉 市場劣後株(RS60:{rs_60:.0f}位/RS20:{rs_20:.0f}位): +1")
                factor_keys.append("市場劣後RS下位")

            if is_rsi_sell_warning:
                score += 1
                score_reasons.append("🔥 RSI天井圏反落: +1")
                factor_keys.append("RSI天井反落")

            if is_rsi_buy_warning:
                score -= 1
                score_reasons.append("⚠️ RSI売られすぎ警戒(自律反発注意): -1")
                factor_keys.append("RSI売られすぎ警戒")

            if (jsf_ratio >= 5.0 or tse_buy_days >= 2.5) and is_yin_candle and is_price_down:
                score += 1
                score_reasons.append("📉 需給完全合致(買長＆シコり玉過多の投げ連鎖初動): +1")
                factor_keys.append("買長投げ連鎖")

            has_tse_cover_pressure = (
                (tse_info is not None)
                and (vol_ma25 > 0)
                and (tse_sell_days >= 0.3)
                and (tse_ratio <= 1.5)
            )
            has_jsf_cover_pressure = (
                (jsf_short_days >= 0.8)
                and ((tse_info is None) or (tse_ratio <= 3.0))
            )
            if has_jsf_cover_pressure or has_tse_cover_pressure:
                score -= 1
                score_reasons.append("⚠️ 下値に空売り買い戻し圧力(踏み上げ警戒): -1")
                factor_keys.append("空売り買戻圧力")

            if (yesterday_cat == "SELL7_PRE" and category == "SELL7") or (yesterday_cat == "SELL5_PRE" and category == "SELL5") or (yesterday_cat == "SELL6_PRE" and category == "SELL6"):
                score += 1
                score_reasons.append("🚀 パワー充填からの本発射: +1")
                factor_keys.append("Pre本発射")

            if vol_ratio >= 1.5:
                if is_yin_candle:
                    score += 1
                    score_reasons.append("📊 陰線で出来高急増(売り圧力): +1")
                    factor_keys.append("陰線出来高急増")
                elif is_yang_candle:
                    score -= 1
                    score_reasons.append("⚠️ 陽線で出来高急増(踏み上げ警戒): -1")
                    factor_keys.append("陽線出来高急増")

            if lower_shadow_pct >= 40.0:
                score -= 1
                score_reasons.append(f"🕯️ 下髭超過(下値支え警戒 {lower_shadow_pct:.0f}%): -1")
                factor_keys.append("下髭超過")

            if category in ["SELL5", "SELL6"] and short_diff_rate <= -7.0:
                score -= 1
                score_reasons.append(f"⚠️ 短期突っ込みすぎ警戒(短期線乖離{short_diff_rate:.1f}%): -1")
                factor_keys.append("突っ込みすぎ警戒")

            if category in ["SELL5", "SELL5_PRE", "SELL8"] and candle_body_pct > -0.5:
                score -= 1
                score_reasons.append(f"🕯️ 下落実体極小(実体{candle_body_pct:+.1f}%): -1")
                factor_keys.append("下落実体極小")

            if val_ma25 < 20_000_000:
                score -= 1
                score_reasons.append(f"⚠️ 流動性極低(平均売買代金{val_ma25/10000:,.0f}万円): -1")
                factor_keys.append("流動性極低")
            if is_low_vol_relative:
                score -= 1
                score_reasons.append(f"⚠️ 出来高枯渇(25日中央値比{vol_median_ratio:.2f}倍): -1")
                factor_keys.append("出来高枯渇")
            if category in ["SELL7", "SELL7_PRE"] and abs(diff_rate) <= 1.0 and is_yin_candle:
                score += 1
                score_reasons.append("📏 抵抗線極近の絶好戻り売り: +1")
                factor_keys.append("抵抗線極近")

            # 観察用属性（ATTR ±0点：score・score_reasonsには非影響）
            if category == "SELL7" and candle_body_pct > -1.0:
                factor_keys.append("下落実体小")
            if is_below_vap_vacuum:
                factor_keys.append("下値真空地帯")
            if category in ["SELL5", "SELL5_PRE", "SELL6", "SELL6_PRE", "SELL7", "SELL7_PRE"] and is_slope_falling_strong_relative:
                factor_keys.append("長期線下降加速")
            if (vol_ma25 > 0) and (diff_buy > (vol_ma25 * 0.05)) and (not is_yang_candle or is_price_down):
                factor_keys.append("個人ナンピン増")
            if is_bearish_rsi_divergence:
                factor_keys.append("弱気ダイバージェンス")

    score = max(1, min(10, score))

    return {
        "category": clean_val(category),
        "categoryName": clean_val(category_name),
        "badgeClass": clean_val(badge_class),
        "diffRate": clean_val(round(diff_rate, 2)),
        "reason": clean_val(reason),
        "ma_short": clean_val(round(short_ma_today, 1)),
        "ma_long": clean_val(round(long_ma_today, 1)),
        "score": clean_val(int(score)),
        "stars": clean_val(make_stars(score)),
        "stop_loss_price": clean_val(int(stop_loss_price)),
        "atr_pct": clean_val(atr_pct),
        "atr_sl_buy": clean_val(int(atr_sl_buy)),
        "vap_warning": bool(is_real_vap_wall),
        "rs_20": clean_val(rs_20),
        "rs_60": clean_val(rs_60),
        "rsi": clean_val(round(rsi_today, 1)),
        "score_reasons": score_reasons,
        "factor_keys": factor_keys
    }

# 4. 全データの判定実行
results_list = []
print("各銘柄の判定ロジックを実行しています...", flush=True)

MIN_REQUIRED_DAYS = 69
sell_count_debug = 0
buy_count_debug = 0

sorted_hist_dates = sorted(tse_history_dict.keys(), reverse=True)

for ticker, df_stock in bulk_data.items():
    try:
        if df_stock.empty or len(df_stock) < MIN_REQUIRED_DAYS:
            continue

        today = df_stock.iloc[-1]
        yesterday = df_stock.iloc[-2]

        price_today = float(today['Close'])
        price_yesterday = float(yesterday['Close'])
        change = price_today - price_yesterday
        change_rate = (change / price_yesterday) * 100 if price_yesterday > 0 else 0.0

        volume_today = float(today['Volume'])
        yesterday_low = float(yesterday['Low'])
        yesterday_high = float(yesterday['High'])

        market_raw = ticker_to_market.get(ticker, "")
        if "プライム" in market_raw:
            market_short = "東Ｐ"
        elif "スタンダード" in market_raw:
            market_short = "東Ｓ"
        elif "グロース" in market_raw:
            market_short = "東Ｇ"
        else:
            market_short = "他"

        is_shortable = ticker in margin_shortable_tickers
        ticker_clean = ticker.replace(".T", "")
        yesterday_data = prev_results_by_ticker.get(ticker_clean)

        tse_info = tse_margin_dict.get(ticker_clean)
        tse_ticker_hist = []
        for d_str in sorted_hist_dates:
            day_data = tse_history_dict.get(d_str, {})
            if ticker_clean in day_data:
                tse_ticker_hist.append(day_data[ticker_clean])

        yes_cat_short = yesterday_data.get("short", {}).get("category", "NONE") if yesterday_data else "NONE"
        yes_cat_mid = yesterday_data.get("mid", {}).get("category", "NONE") if yesterday_data else "NONE"

        rs20_val = float(rs_20_rank.get(ticker, 50.0))
        rs60_val = float(rs_60_rank.get(ticker, 50.0))

        short_res = evaluate_logic(ticker, df_stock, 5, 25, market_short, is_shortable, yes_cat_short, tse_info, tse_ticker_hist, rs20_val, rs60_val)
        mid_res = evaluate_logic(ticker, df_stock, 25, 75, market_short, is_shortable, yes_cat_mid, tse_info, tse_ticker_hist, rs20_val, rs60_val)

        if short_res["category"] == "NONE" and mid_res["category"] == "NONE":
            continue

        if short_res["category"].startswith("SELL") or mid_res["category"].startswith("SELL"):
            sell_count_debug += 1
        if short_res["category"].startswith("BUY") or mid_res["category"].startswith("BUY"):
            buy_count_debug += 1

        for sys_key, sys_res in [("short", short_res), ("mid", mid_res)]:
            if sys_res["category"] != "NONE":
                consecutive = 1
                prev_cat_name = None

                if yesterday_data and sys_key in yesterday_data:
                    yes_sys = yesterday_data[sys_key]
                    yes_cat = yes_sys.get("category", "NONE")

                    if yes_cat != "NONE":
                        yes_consecutive = yes_sys.get("consecutiveDays", 1)
                        if is_same_day_rerun:
                            consecutive = yes_consecutive
                            if yes_cat == sys_res["category"]:
                                prev_cat_name = yes_sys.get("prevCategory")
                            else:
                                prev_cat_name = yes_sys.get("categoryName", yes_cat).split('：')[0]
                        else:
                            consecutive = yes_consecutive + 1
                            if yes_cat != sys_res["category"]:
                                prev_cat_name = yes_sys.get("categoryName", yes_cat).split('：')[0]

                sys_res["consecutiveDays"] = consecutive
                sys_res["prevCategory"] = prev_cat_name
            else:
                sys_res["consecutiveDays"] = 0
                sys_res["prevCategory"] = None

        stock_info = {
            "ticker": clean_val(ticker_clean),
            "name": clean_val(ticker_to_name.get(ticker, "不明な銘柄")),
            "market": market_short,
            "sector": clean_val(ticker_to_sector.get(ticker, "不明")),
            "price": clean_val(price_today),
            "change": clean_val(round(change, 2)),
            "changeRate": clean_val(round(change_rate, 2)),
            "volume": clean_val(volume_today),
            "isMarginTradable": bool(is_shortable),
            "yesterdayLow": clean_val(yesterday_low),
            "yesterdayHigh": clean_val(yesterday_high),
            "short": short_res,
            "mid": mid_res
        }
        results_list.append(stock_info)

    except Exception as e:
        print(f"⚠️ {ticker} の判定中にエラーが発生しスキップしました: {e}", flush=True)

print(f" -> 判定完了: 買い銘柄検知 {buy_count_debug} 件 / 売り銘柄検知 {sell_count_debug} 件 (総検出: {len(results_list)} 件)")

if all_market_median >= 0.4:
    for item in results_list:
        if item["changeRate"] <= (all_market_median - 1.5):
            for sys_key in ["short", "mid"]:
                sys_data = item[sys_key]
                if sys_data["category"].startswith("SELL"):
                    new_score = min(10, sys_data["score"] + 1)
                    sys_data["score"] = new_score
                    sys_data["stars"] = make_stars(new_score)
                    if "score_reasons" not in sys_data or sys_data["score_reasons"] is None:
                        sys_data["score_reasons"] = []
                    sys_data["score_reasons"].append("🌩️ 地合い逆行安: +1")
                    if "factor_keys" not in sys_data or sys_data["factor_keys"] is None:
                        sys_data["factor_keys"] = []
                    sys_data["factor_keys"].append("地合い逆行安")

# 履歴データ分割出力 (100分割シャーディング)
print("AI相談用の履歴データを分割出力しています...")
history_dir = "history_data"
os.makedirs(history_dir, exist_ok=True)
shards = {f"{i:02d}": {} for i in range(100)}

for ticker, df in bulk_data.items():
    if df.empty:
        continue
    code_clean = ticker.replace(".T", "").strip().upper()
    ticker_digits = ''.join(filter(str.isdigit, code_clean))
    if len(ticker_digits) < 2:
        continue
    shard_key = ticker_digits[-2:].zfill(2)

    df_calc = df.copy()
    df_calc['ma_short'] = df_calc['Close'].rolling(window=5).mean().round(1)
    df_calc['ma_mid'] = df_calc['Close'].rolling(window=25).mean().round(1)
    df_calc['ma_long'] = df_calc['Close'].rolling(window=75).mean().round(1)
    df_calc['rsi'] = calculate_rsi(df_calc['Close'], 14).round(1)

    df_recent = df_calc.tail(120)
    records = []
    for date, row in df_recent.iterrows():
        dt_str = date.strftime("%m/%d")
        c = clean_val(round(float(row['Close']), 1))
        m5 = clean_val(float(row['ma_short']))
        m25 = clean_val(float(row['ma_mid']))
        m75 = clean_val(float(row['ma_long']))
        rsi = clean_val(float(row['rsi']))
        diff = clean_val(round(((c - m25) / m25) * 100, 1)) if c and m25 and m25 > 0 else None
        records.append([dt_str, c, m5, m25, m75, diff, rsi])

    shards[shard_key][code_clean] = records

for shard_key, data_dict in shards.items():
    if data_dict:
        file_path = os.path.join(history_dir, f"data_{shard_key}.json")
        safe_json_dump(data_dict, file_path, ensure_ascii=True, separators=(',', ':'))
print(" -> AI履歴データの出力を完了しました")

# 保有銘柄ポートフォリオ判定（4フェーズ・エグジット＆ラチェットSL）
print("保有銘柄ポートフォリオの4フェーズ・エグジット判定を計算中...")
portfolio_records = []
if os.path.exists(portfolio_path):
    try:
        df_port = pd.read_csv(portfolio_path, dtype=str)
        c_cols = [c for c in df_port.columns if 'code' in str(c).lower() or 'コード' in str(c)]
        p_cols = [c for c in df_port.columns if 'price' in str(c).lower() or '買値' in str(c) or '単価' in str(c)]
        s_cols = [c for c in df_port.columns if 'share' in str(c).lower() or '株数' in str(c) or '数量' in str(c)]
        sl_cols = [c for c in df_port.columns if 'sl' in str(c).lower() or '損切' in str(c) or 'stop' in str(c)]
        d_cols = [c for c in df_port.columns if 'date' in str(c).lower() or '買付日' in str(c) or '登録日' in str(c)]
        ph_cols = [c for c in df_port.columns if 'phase' in str(c).lower() or '状態' in str(c)]

        sl_c = sl_cols[0] if sl_cols else None
        d_c = d_cols[0] if d_cols else None
        ph_c = ph_cols[0] if ph_cols else None

        if c_cols and p_cols and s_cols:
            c_c, p_c, s_c = c_cols[0], p_cols[0], s_cols[0]
            for _, row in df_port.dropna(subset=[c_c, p_c, s_c]).iterrows():
                c_str = ""
                try:
                    raw_code = str(row[c_c]).strip().upper().replace('.T', '')
                    if '.' in raw_code:
                        raw_code = raw_code.split('.')[0]
                    c_str = raw_code.zfill(4)
                    t_key = f"{c_str}.T"

                    buy_price = safe_float(row[p_c], 0.0)
                    shares = int(safe_float(row[s_c], 0.0))
                    if buy_price <= 0 or shares <= 0:
                        continue

                    manual_sl = None
                    if sl_c and pd.notna(row[sl_c]):
                        m_sl_val = safe_float(row[sl_c], 0.0)
                        if m_sl_val > 0:
                            manual_sl = m_sl_val

                    buy_date_str = ""
                    if d_c and pd.notna(row[d_c]):
                        raw_d = str(row[d_c]).strip()
                        if raw_d and raw_d.lower() != "nan":
                            try:
                                buy_date_str = pd.to_datetime(raw_d).strftime("%Y-%m-%d")
                            except Exception:
                                buy_date_str = raw_d

                    phase_str = "TRIAL"
                    if ph_c and pd.notna(row[ph_c]):
                        raw_ph = str(row[ph_c]).strip().upper()
                        if raw_ph in ["TRIAL", "FULL", "HALF_TP"]:
                            phase_str = raw_ph

                    if t_key in bulk_data and not bulk_data[t_key].empty and len(bulk_data[t_key]) >= 2:
                        df_p = bulk_data[t_key]
                        today_r = df_p.iloc[-1]
                        yesterday_r = df_p.iloc[-2]

                        current_price = float(today_r['Close'])
                        yesterday_price = float(yesterday_r['Close'])
                        open_p = float(today_r['Open'])

                        pl_amount = round((current_price - buy_price) * shares)
                        pl_rate = round(((current_price - buy_price) / buy_price) * 100, 2)

                        ma_short_today = float(df_p['Close'].tail(short_window).mean())
                        ma_long_today = float(df_p['Close'].tail(long_window).mean()) if len(df_p) >= long_window else ma_short_today
                        ma_long_yesterday = float(df_p['Close'].iloc[-long_window-1:-1].mean()) if len(df_p) >= long_window + 1 else ma_long_today

                        rsi_series_p = calculate_rsi(df_p['Close'], 14)
                        rsi_today_p = round(float(rsi_series_p.iloc[-1]), 1)

                        diff_ma_long = ((current_price - ma_long_today) / ma_long_today) * 100 if ma_long_today > 0 else 0.0

                        recent_low20 = float(df_p['Low'].tail(20).min())
                        recent_low10 = float(df_p['Low'].tail(10).min())
                        recent_low5 = float(df_p['Low'].tail(5).min())

                        high_40d = float(df_p['High'].iloc[-min(len(df_p), 41):-1].max()) if len(df_p) >= 2 else current_price
                        high_20d = float(df_p['High'].iloc[-min(len(df_p), 21):-1].max()) if len(df_p) >= 2 else current_price
                        high_5d = float(df_p['High'].iloc[-min(len(df_p), 6):-1].max()) if len(df_p) >= 2 else current_price

                        vol_5d_avg = float(df_p['Volume'].tail(5).mean())
                        vol_25d_avg = float(df_p['Volume'].tail(25).mean())

                        days_held = 0
                        if buy_date_str:
                            try:
                                days_held = int((df_p.index > pd.to_datetime(buy_date_str)).sum())
                            except Exception:
                                days_held = 0

                        prev_info = prev_portfolio_by_code.get(c_str, {})
                        prev_sl = prev_info.get("stopLossPrice", 0)
                        prev_initial_sl = prev_info.get("initialStopLoss", 0)
                        was_stop_loss_triggered = "損切り" in prev_info.get("statusLabel", "")

                        if manual_sl is not None and manual_sl > 0:
                            base_sl = math.floor(manual_sl)
                            initial_sl = math.floor(manual_sl)
                        else:
                            auto_sl = math.floor(max(recent_low20 * 0.98, buy_price * 0.925))
                            base_sl = max(auto_sl, prev_sl) if prev_sl > 0 else auto_sl
                            if prev_initial_sl and 0 < prev_initial_sl < buy_price:
                                initial_sl = int(prev_initial_sl)
                            else:
                                initial_sl = auto_sl

                        if initial_sl >= buy_price:
                            initial_sl = math.floor(buy_price * 0.95)

                        earnings_badge = ""
                        is_earnings_urgent = False
                        if t_key in earnings_dates:
                            e_date = earnings_dates[t_key]
                            delta_days = (e_date - today_date).days
                            if delta_days == 0:
                                earnings_badge = "🚨 本日決算"
                                is_earnings_urgent = True
                            elif 1 <= delta_days <= 5:
                                earnings_badge = f"📢 {e_date.strftime('%m/%d')}(あと{delta_days}日)"
                                is_earnings_urgent = True

                        ex_badge = ""
                        ex_info_p = ex_rights_dates.get(t_key)
                        if not ex_info_p and (today_date.month in historical_div_months.get(t_key, set())):
                            ex_info_p = {"date": est_month_ex_date, "note": "配当(前年実績)"}
                        if ex_info_p:
                            ex_d_p = ex_info_p["date"]
                            delta_ex_p = (ex_d_p - today_date).days
                            if 0 <= delta_ex_p <= 3:
                                ex_badge = f"💸 {ex_d_p.strftime('%m/%d')}権利落"

                        active_sys_res = None
                        for s_item in results_list:
                            if s_item["ticker"] == c_str:
                                active_sys_res = s_item.get(SYSTEM_TYPE, {})
                                break

                        current_sell_cat = active_sys_res.get("category", "NONE") if active_sys_res else "NONE"
                        is_system_sell_confirmed = current_sell_cat in ["SELL5", "SELL6", "SELL7", "SELL7_PRE", "SELL8"]
                        is_sell_pre = current_sell_cat in ["SELL5_PRE", "SELL6_PRE"]

                        is_crossed_below_long_ma = (yesterday_price >= ma_long_yesterday) and (current_price < ma_long_today)
                        is_yin = current_price < open_p

                        invest_amount = buy_price * shares
                        is_trial_size = (phase_str == "TRIAL") and (invest_amount <= 480000) and (buy_price <= 4000)

                        tp_target = 12.0 if regime_status == "BUY_AGGRESSIVE" else (7.0 if regime_status == "RISK_OFF" else 10.0)

                        status_label = "🟢 ホールド"
                        active_sl = base_sl
                        action_label = f"推奨逆指値: {active_sl:,} 円"
                        badge_class = "bg-emerald-950/80 text-emerald-300 border border-emerald-500/40"

                        is_zombie_loss = was_stop_loss_triggered and (current_price < buy_price)

                        if current_price <= base_sl or pl_rate <= -7.5 or is_zombie_loss:
                            status_label = "🛑 損切り執行"
                            action_label = "【現在値で即撤退】"
                            badge_class = "bg-rose-950/80 text-rose-300 border border-rose-500 animate-pulse font-bold"

                        elif is_system_sell_confirmed:
                            if current_sell_cat == "SELL5":
                                status_label = "🚨 売り5 (新規)"
                                action_label = "【トレンド転換につき決済推奨】"
                            elif current_sell_cat == "SELL6":
                                status_label = "🚨 売り6 (再下抜)"
                                action_label = "【下落復帰につき即手仕舞い】"
                            elif current_sell_cat == "SELL7":
                                status_label = "🚨 売り7 (戻り)"
                                action_label = "【戻り天井につき利益確定】"
                            elif current_sell_cat == "SELL7_PRE":
                                status_label = "🚨 売り7-Pre"
                                action_label = "【戻り天井警戒・手仕舞い準備】"
                            elif current_sell_cat == "SELL8":
                                status_label = "🏆 売り8 (過熱)"
                                action_label = "【大天井過熱につき全利確】"
                            badge_class = "bg-rose-950/80 text-rose-300 border border-rose-500 font-bold"

                        elif diff_ma_long >= 14.0 and is_yin and pl_rate >= 8.0:
                            status_label = "🏆 大天井利確"
                            action_label = "【全利確推奨】"
                            badge_class = "bg-amber-950/80 text-amber-300 border border-amber-500 font-bold"

                        elif pl_rate >= 2.0 and is_crossed_below_long_ma and buy_price >= ma_long_yesterday:
                            status_label = "🏁 トレンド終了"
                            action_label = "【長期線割れ・全決済】"
                            badge_class = "bg-purple-950/80 text-purple-300 border border-purple-500 font-bold"

                        elif phase_str == "HALF_TP":
                            active_sl = max(
                                math.floor(buy_price * 1.02),
                                math.floor(recent_low10 * 0.99),
                                math.floor(ma_long_today * 0.99),
                                base_sl
                            )
                            if prev_sl > 0:
                                active_sl = max(active_sl, int(prev_sl))
                            status_label = "💎 利益最大化中"
                            action_label = f"トレーリングSL: {active_sl:,} 円 (75日線割れ迄保持)"
                            badge_class = "bg-cyan-950/80 text-cyan-300 border border-cyan-500 font-bold"

                        elif (pl_rate >= tp_target) or (pl_rate >= 6.0 and current_price >= high_40d * 0.995 and regime_status != "BUY_AGGRESSIVE") or (pl_rate >= 5.0 and current_price >= high_20d * 0.98 and is_yin):
                            active_sl = max(math.floor(buy_price * 1.02), math.floor(recent_low5 * 0.995), base_sl)
                            if prev_sl > 0:
                                active_sl = max(active_sl, int(prev_sl))
                            status_label = "✂️ 半分利確推奨"
                            action_label = f"【半分利確＆SLを {active_sl:,} 円へ引上】"
                            badge_class = "bg-amber-950/80 text-amber-300 border border-amber-500 font-bold"

                        elif is_trial_size and (regime_status != "RISK_OFF") and (3.5 <= pl_rate <= 7.5) and (not is_yin) and (current_price > high_5d):
                            active_sl = max(math.floor(buy_price * 1.005), math.floor(recent_low5 * 0.995), base_sl)
                            if prev_sl > 0:
                                active_sl = max(active_sl, int(prev_sl))
                            est_avg = (buy_price + current_price) / 2.0
                            post_add_sl = max(math.floor(est_avg * 0.98), math.floor(recent_low5 * 0.99), active_sl)
                            status_label = "🚀 追撃買い増し可"
                            action_label = f"【本玉追加可 / 買増後SL: {post_add_sl:,} 円 (現SL: {active_sl:,} 円)】"
                            badge_class = "bg-indigo-950/80 text-indigo-300 border border-indigo-400 font-bold"

                        elif pl_rate >= 5.0 and recent_low5 >= buy_price:
                            active_sl = max(math.floor(buy_price * 1.005), math.floor(recent_low5 * 0.995), base_sl)
                            if prev_sl > 0:
                                active_sl = max(active_sl, int(prev_sl))
                            status_label = "🛡️ 安全圏"
                            action_label = f"【逆指値を {active_sl:,} 円に変更】"
                            badge_class = "bg-sky-950/80 text-sky-300 border border-sky-500 font-bold"

                        elif days_held >= 10 and pl_rate < 1.5 and current_price < ma_short_today and (vol_25d_avg > 0 and vol_5d_avg < vol_25d_avg * 0.7):
                            if prev_sl > 0:
                                active_sl = max(active_sl, int(prev_sl))
                            status_label = "⏳ 停滞・入替検討"
                            action_label = f"({days_held}営業日停滞) 推奨逆指値: {active_sl:,} 円"
                            badge_class = "bg-orange-950/80 text-orange-300 border border-orange-500/50"

                        elif pl_rate >= 3.0:
                            active_sl = max(base_sl, math.floor(recent_low10 * 0.995))
                            if prev_sl > 0:
                                active_sl = max(active_sl, int(prev_sl))
                            status_label = "🌱 巡航ホールド"
                            action_label = f"推奨逆指値: {active_sl:,} 円"
                            badge_class = "bg-emerald-950/80 text-emerald-300 border border-emerald-500/40"

                        elif pl_rate < 0 and current_price > base_sl:
                            if prev_sl > 0:
                                active_sl = max(active_sl, int(prev_sl))
                            status_label = "⏳ 押し目許容"
                            action_label = f"SL守り待機: {active_sl:,} 円"
                            badge_class = "bg-slate-800 text-slate-400 border border-slate-700"

                        else:
                            if prev_sl > 0:
                                active_sl = max(active_sl, int(prev_sl))
                            action_label = f"推奨逆指値: {active_sl:,} 円"

                        if is_sell_pre and "ホールド" in status_label:
                            status_label = "⚠️ 割込前夜警戒"

                        if earnings_badge:
                            status_label = f"{status_label} {earnings_badge}"
                            if is_earnings_urgent and "即撤退" not in action_label and "全利確" not in action_label:
                                action_label = f"【跨ぎ注意】{action_label}"

                        if ex_badge:
                            status_label = f"{status_label} {ex_badge}"

                        portfolio_records.append({
                            "code": c_str,
                            "name": clean_val(ticker_to_name.get(t_key, "不明")),
                            "shares": shares,
                            "buyPrice": clean_val(buy_price),
                            "buyDate": clean_val(buy_date_str),
                            "phase": phase_str,
                            "daysHeld": days_held,
                            "currentPrice": clean_val(current_price),
                            "plAmount": clean_val(pl_amount),
                            "plRate": clean_val(pl_rate),
                            "stopLossPrice": clean_val(active_sl),
                            "initialStopLoss": clean_val(initial_sl),
                            "maShort": clean_val(round(ma_short_today, 1)),
                            "maLong": clean_val(round(ma_long_today, 1)),
                            "diffRate": clean_val(round(diff_ma_long, 2)),
                            "rsi": clean_val(rsi_today_p),
                            "statusLabel": status_label,
                            "actionLabel": action_label,
                            "badgeClass": badge_class
                        })
                except Exception as e:
                    print(f"⚠️ 保有銘柄【{c_str}】の判定エラー: {e}")
        print(f" -> 保有ポートフォリオ: {len(portfolio_records)} 銘柄の判定完了")
    except Exception as e:
        print(f"⚠️ portfolio.csv の解析エラー（スキップ）: {e}")
else:
    print(" -> portfolio.csv が存在しないため保有銘柄セクションは空で出力します")

# ======================================================================
# 電子株ノート（売買時期チャートの永久固定化スナップショット補完）
# ======================================================================
print("電子株ノート（売買カルテ・永久固定チャート）の更新処理中...")
trade_notes = []
if os.path.exists(trade_notes_json_path):
    try:
        with open(trade_notes_json_path, "r", encoding="utf-8") as f:
            trade_notes = json.load(f)
    except Exception as e:
        print(f"⚠️ trade_notes.json 読み込みスキップ: {e}")
        trade_notes = []

notes_updated = False
for note in trade_notes:
    if "chartSnapshot" not in note or not note["chartSnapshot"]:
        n_code = str(note.get("code", "")).strip().upper()
        n_key = f"{n_code}.T"
        if n_key in bulk_data and not bulk_data[n_key].empty:
            df_n = bulk_data[n_key].copy()
            df_n['ma5'] = df_n['Close'].rolling(window=5).mean().round(1)
            df_n['ma25'] = df_n['Close'].rolling(window=25).mean().round(1)
            df_n['ma75'] = df_n['Close'].rolling(window=75).mean().round(1)

            in_dt_str = note.get("inDate", "")
            out_dt_str = note.get("outDate", today_str)

            try:
                in_dt = pd.to_datetime(in_dt_str) if in_dt_str else df_n.index[-min(40, len(df_n))]
                out_dt = pd.to_datetime(out_dt_str) if out_dt_str else df_n.index[-1]
                if out_dt < in_dt:
                    out_dt = in_dt

                df_before = df_n[df_n.index <= in_dt].tail(25)
                df_during = df_n[(df_n.index > in_dt) & (df_n.index <= out_dt)]
                df_slice = pd.concat([df_before, df_during])
                if len(df_slice) < 5:
                    df_slice = df_n.tail(30)

                snapshot = []
                for dt_idx, r_val in df_slice.iterrows():
                    d_txt = dt_idx.strftime("%m/%d")
                    snapshot.append([
                        d_txt,
                        clean_val(float(r_val['Open'])),
                        clean_val(float(r_val['High'])),
                        clean_val(float(r_val['Low'])),
                        clean_val(float(r_val['Close'])),
                        clean_val(float(r_val['ma5'])) if pd.notna(r_val['ma5']) else None,
                        clean_val(float(r_val['ma25'])) if pd.notna(r_val['ma25']) else None,
                        clean_val(float(r_val['ma75'])) if pd.notna(r_val['ma75']) else None
                    ])
                note["chartSnapshot"] = snapshot
                notes_updated = True
            except Exception as e:
                print(f"⚠️ {n_code} のチャートスナップショット生成スキップ: {e}")

if notes_updated or not os.path.exists(trade_notes_json_path):
    safe_json_dump(trade_notes, trade_notes_json_path, ensure_ascii=False, indent=2)
print(f" -> 電子株ノート: 累計 {len(trade_notes)} 件のカルテを同期完了")

# 実績検証 Shadow Tracker 処理（BUY ＆ SELL 両対応）
print("スクリーナーシグナルの実績追跡（買い・売り両方向）を実行中...")
shadow_trades = []
if os.path.exists(shadow_trades_json_path):
    try:
        with open(shadow_trades_json_path, "r", encoding="utf-8") as f:
            shadow_trades = json.load(f)
    except Exception:
        shadow_trades = []

cutoff_date_str = (today_date - timedelta(days=60)).strftime("%Y-%m-%d")
updated_trades = []
for trade in shadow_trades:
    try:
        sig_date_str = trade.get("signalDate", "")
        if sig_date_str and sig_date_str < cutoff_date_str:
            continue

        direction = trade.get("direction", "BUY")
        t_code = trade.get("ticker", "")
        t_key = f"{t_code}.T"
        if t_key not in bulk_data or bulk_data[t_key].empty:
            updated_trades.append(trade)
            continue

        df_t = bulk_data[t_key]
        df_after = df_t[df_t.index > pd.to_datetime(sig_date_str)].copy()
        days_count = len(df_after)

        if trade.get("entryStatus") == "PENDING_ENTRY" and days_count >= 1:
            first_day = df_after.iloc[0]
            entry_open = float(first_day['Open'])
            sig_close = float(trade.get("signalClose", entry_open))
            yesterday_low = float(trade.get("yesterdayLow") or (entry_open * 0.98))
            yesterday_high = float(trade.get("yesterdayHigh") or (entry_open * 1.02))

            gap_rate = ((entry_open - sig_close) / sig_close) * 100 if sig_close > 0 else 0.0
            trade["entryOpen"] = entry_open
            trade["gapRate"] = round(gap_rate, 2)
            trade["entryDate"] = df_after.index[0].strftime("%Y-%m-%d")

            if direction == "SELL":
                if gap_rate < -2.0:
                    trade["entryStatus"] = "SKIPPED_GAP_DOWN"
                elif entry_open > yesterday_high:
                    trade["entryStatus"] = "SKIPPED_GAP_HIGH"
                else:
                    trade["entryStatus"] = "ENTERED"
            else:
                if gap_rate > 2.0:
                    trade["entryStatus"] = "SKIPPED_GAP_HIGH"
                elif entry_open < yesterday_low:
                    trade["entryStatus"] = "SKIPPED_GAP_LOW"
                else:
                    trade["entryStatus"] = "ENTERED"

        if trade.get("entryStatus") == "ENTERED" and days_count >= 1:
            entry_p = float(trade.get("entryOpen") or 1.0)
            if entry_p > 0:
                df_eval = df_after.head(10)
                trade["daysHeld"] = len(df_eval)
                trade["highestPrice"] = float(df_eval['High'].max())
                trade["lowestPrice"] = float(df_eval['Low'].min())

                mult = -1.0 if direction == "SELL" else 1.0

                if len(df_eval) >= 3 and "return_T3" not in trade:
                    c3 = float(df_eval.iloc[2]['Close'])
                    trade["return_T3"] = round(((c3 - entry_p) / entry_p) * 100 * mult, 2)

                if len(df_eval) >= 5 and "return_T5" not in trade:
                    c5 = float(df_eval.iloc[4]['Close'])
                    trade["return_T5"] = round(((c5 - entry_p) / entry_p) * 100 * mult, 2)

                if len(df_eval) >= 10 and "return_T10" not in trade:
                    c10 = float(df_eval.iloc[9]['Close'])
                    trade["return_T10"] = round(((c10 - entry_p) / entry_p) * 100 * mult, 2)
                    trade["isCompleted"] = True

        if str(trade.get("entryStatus", "")).startswith("SKIPPED_") and days_count > 7:
            continue

        updated_trades.append(trade)
    except Exception:
        updated_trades.append(trade)

existing_ids = {t.get("id") for t in updated_trades}
for item in results_list:
    sys_data = item.get(SYSTEM_TYPE, {})
    cat = sys_data.get("category", "NONE")
    if cat != "NONE" and (cat.startswith("BUY") or cat.startswith("SELL")):
        direction = "SELL" if cat.startswith("SELL") else "BUY"
        trade_id = f"{today_str}_{direction}_{item['ticker']}"
        legacy_id = f"{today_str}_{item['ticker']}"
        if trade_id not in existing_ids and legacy_id not in existing_ids:
            p_val = float(item["price"])
            y_low = item.get("yesterdayLow")
            y_high = item.get("yesterdayHigh")
            sl_val = sys_data.get("stop_loss_price")
            new_trade = {
                "id": trade_id,
                "signalDate": today_str,
                "direction": direction,
                "ticker": item["ticker"],
                "name": item["name"],
                "system": SYSTEM_TYPE,
                "category": cat,
                "score": int(sys_data.get("score", 5)),
                "signalClose": p_val,
                "yesterdayLow": float(y_low) if y_low is not None else round(p_val * 0.98, 2),
                "yesterdayHigh": float(y_high) if y_high is not None else round(p_val * 1.02, 2),
                "stopLossPrice": float(sl_val) if sl_val else round(p_val * (1.05 if direction == "SELL" else 0.95), 2),
                "regime": regime_status,
                "factor_keys": sys_data.get("factor_keys", []),
                "entryStatus": "PENDING_ENTRY"
            }
            updated_trades.append(new_trade)

updated_trades = updated_trades[-10000:]
safe_json_dump(updated_trades, shadow_trades_json_path, ensure_ascii=False, separators=(',', ':'))

valid_buy_trades, valid_sell_trades, tracker_summary = build_tracker_summary(updated_trades)

safe_json_dump(tracker_summary, tracker_summary_json_path, ensure_ascii=False, indent=2)
print(f" -> スクリーナー実績追跡完了: 買い {len(valid_buy_trades)} 件 / 売り {len(valid_sell_trades)} 件を評価")

# データ出力
print("最新データを data/ フォルダに出力中...")

safe_json_dump(results_list, results_json_path, ensure_ascii=False)
safe_json_dump(prev_counts, os.path.join(data_dir, "prev_counts.json"), ensure_ascii=False)
safe_json_dump(portfolio_records, portfolio_json_path, ensure_ascii=False)

meta_info = {
    "lastUpdate": current_time_str,
    "marketMedian": round(all_market_median, 2),
    "marketRegime": {
        "status": regime_status,
        "label": regime_label,
        "badgeClass": regime_badge,
        "advice": regime_advice,
        "advanceCount": advance_count,
        "declineCount": decline_count,
        "advanceRatio": round(advance_ratio, 1),
        "medianChange": round(all_market_median, 2)
    }
}
safe_json_dump(meta_info, meta_json_path, ensure_ascii=False)

print(f"\n--- データ更新およびファイル出力が完了しました ---")
print(f"👉 出力フォルダ: {data_dir}/ (自動更新時刻：{current_time_str})")
