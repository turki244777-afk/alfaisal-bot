# -*- coding: utf-8 -*-
"""
ROBOT ALFAISAL AI PRO - CLOUD READY + FARTHER/CHEAPER STRIKE SELECTION
مصادر مجانية: Yahoo Finance عبر yfinance + Telegram Bot API.
تنبيه: بيانات Yahoo Finance غير مضمونة وقد تتأخر أو تتوقف.
إشارات التحليل الفني ليست ضماناً للربح ولا تمثل توصية استثمارية.
"""

import os
import time
import html
import logging
from datetime import datetime
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import requests
import yfinance as yf


# ============================================================
# 1) الإعدادات الرئيسية
# ============================================================

NY_TZ = ZoneInfo("America/New_York")
SA_TZ = ZoneInfo("Asia/Riyadh")

TELEGRAM_BOT_TOKEN = os.getenv(
    "TELEGRAM_BOT_TOKEN",
    "9162921187:AAEy4Zglq10eLeJtwASqpn4yd7Bz9uVZt88"
).strip()
TELEGRAM_CHAT_ID = os.getenv(
    "TELEGRAM_CHAT_ID",
    "948930483"
).strip()

INTERVAL = "15m"
PERIOD = "15d"
SCAN_EVERY_SECONDS = 900          # 15 دقيقة عند تفعيل التشغيل المستمر
RUN_CONTINUOUS = False          # False = مثالي لجدولة GitHub Actions في السحابة
ONLY_DURING_ACTIVE_WINDOWS = False
STRICT_FRESHNESS_CHECK = False  # False = يحلل أحدث شمعة ويعرض عمرها
SEND_ALL_WATCHLIST = True       # True = يرسل بطاقة لكل أصل | False = يرسل الإشارات حسب MIN_SCORE فقط
MIN_SCORE = 65
MAX_DATA_AGE_MINUTES = 45
REQUEST_TIMEOUT = 20

# إزاحة السترايك للأبعد لتقليل سعر العقد (0 = قريب/غالي | 2 = أبعد خطوتين/أرخص | 3 = أبعد 3 خطوات)
FAR_STRIKE_STEPS = 2

# نسب توضيحية لإدارة صفقة العقد عند توفر عقد فعلي
OPTION_TARGET_PCTS = [0.10, 0.20, 0.30]
OPTION_STOP_PCT = 0.15
MAX_OPTION_SPREAD_PCT = 0.35
MIN_OPTION_VOLUME = 1
MIN_OPTION_OI = 1

# قائمة المتابعة الكاملة
WATCHLIST = [
    {"symbol": "ES=F",  "name": "ES سباكس",      "step": 5.0,  "option_symbol": None},
    {"symbol": "NQ=F",  "name": "NQ ناسداك",     "step": 25.0, "option_symbol": None},
    {"symbol": "SPY",   "name": "SPY",           "step": 1.0,  "option_symbol": "SPY"},
    {"symbol": "QQQ",   "name": "QQQ",           "step": 1.0,  "option_symbol": "QQQ"},
    {"symbol": "^GSPC", "name": "SPX كاش",       "step": 5.0,  "option_symbol": None},
    {"symbol": "^NDX",  "name": "NDX كاش",       "step": 25.0, "option_symbol": None},
    {"symbol": "NVDA",  "name": "نيفيديا NVDA",  "step": 2.0,  "option_symbol": "NVDA"},
    {"symbol": "META",  "name": "ميتا META",     "step": 5.0,  "option_symbol": "META"},
    {"symbol": "TSLA",  "name": "تسلا TSLA",     "step": 5.0,  "option_symbol": "TSLA"},
    {"symbol": "AAPL",  "name": "أبل AAPL",      "step": 2.0,  "option_symbol": "AAPL"},
    {"symbol": "AMZN",  "name": "أمازون AMZN",   "step": 2.0,  "option_symbol": "AMZN"},
    {"symbol": "MSFT",  "name": "مايكروسوفت",    "step": 2.5,  "option_symbol": "MSFT"},
]

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)


# ============================================================
# 2) أدوات الوقت والإرسال
# ============================================================

def now_ny():
    return datetime.now(NY_TZ)


def now_saudi():
    return datetime.now(SA_TZ)


def get_session_status_saudi():
    """البري ماركت يبدأ 12:00 ظهراً والافتتاح 5:30 مساءً بتوقيت السعودية."""
    current = now_saudi()
    if current.weekday() >= 5:
        return "🔴 عطلة نهاية الأسبوع", False

    minutes = current.hour * 60 + current.minute
    premarket_start = 12 * 60          # 12:00 PM KSA
    regular_open = 17 * 60 + 30        # 5:30 PM KSA
    regular_close = 24 * 60

    if premarket_start <= minutes < regular_open:
        return "🌅 بري ماركت (12:00 ظهراً - 5:30 مساءً)", True
    elif regular_open <= minutes < regular_close:
        return "🟢 السوق مفتوح (من 5:30 مساءً)", True
    else:
        return "🕒 خارج وقت البري ماركت والافتتاح", False


def is_us_market_window():
    _, active = get_session_status_saudi()
    return active


def send_telegram(message):
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        logging.warning("لم يتم ضبط TELEGRAM_BOT_TOKEN أو TELEGRAM_CHAT_ID.")
        return False

    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": message,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }

    try:
        response = requests.post(url, data=payload, timeout=REQUEST_TIMEOUT)
        response.raise_for_status()
        result = response.json()
        if not result.get("ok"):
            logging.error("Telegram API error: %s", result)
            return False
        return True
    except Exception as exc:
        logging.exception("فشل إرسال Telegram: %s", exc)
        return False


# ============================================================
# 3) جلب البيانات والتحقق منها
# ============================================================

def download_market_data(symbol):
    try:
        ticker = yf.Ticker(symbol)
        data = ticker.history(
            period=PERIOD,
            interval=INTERVAL,
            auto_adjust=False,
            prepost=True
        )
        if data is None or data.empty:
            return None

        data = data.copy()
        if isinstance(data.columns, pd.MultiIndex):
            data.columns = data.columns.get_level_values(0)

        data = data.dropna(subset=["Open", "High", "Low", "Close"])
        if len(data) < 35:
            return None

        return data, ticker
    except Exception as exc:
        logging.warning("تعذر جلب %s: %s", symbol, exc)
        return None


def data_is_fresh(data):
    try:
        last_time = data.index[-1]
        if getattr(last_time, "tzinfo", None) is None:
            last_time = last_time.tz_localize("UTC")
        last_time_utc = last_time.tz_convert("UTC")
        now_utc = datetime.now(ZoneInfo("UTC"))
        age = (now_utc - last_time_utc).total_seconds() / 60
        is_ok = True if not STRICT_FRESHNESS_CHECK else (age <= MAX_DATA_AGE_MINUTES)
        return is_ok, age
    except Exception:
        return (not STRICT_FRESHNESS_CHECK), None


# ============================================================
# 4) المؤشرات الفنية والتحليل
# ============================================================

def ema(series, length):
    return series.ewm(span=length, adjust=False).mean()


def rsi(series, length=14):
    delta = series.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1 / length, min_periods=length, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / length, min_periods=length, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    return 100 - (100 / (1 + rs))


def atr(data, length=14):
    high = data["High"]
    low = data["Low"]
    close = data["Close"]
    previous_close = close.shift(1)
    tr = pd.concat([
        high - low,
        (high - previous_close).abs(),
        (low - previous_close).abs()
    ], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / length, min_periods=length, adjust=False).mean()


def safe_float(value, default=np.nan):
    try:
        result = float(value)
        return result if np.isfinite(result) else default
    except Exception:
        return default


def analyze_market(data):
    df = data.copy()
    close = df["Close"]

    df["EMA9"] = ema(close, 9)
    df["EMA21"] = ema(close, 21)
    df["EMA50"] = ema(close, 50)
    df["EMA200"] = ema(close, 200)
    df["RSI"] = rsi(close)
    df["ATR"] = atr(df)

    macd_fast = ema(close, 12)
    macd_slow = ema(close, 26)
    df["MACD"] = macd_fast - macd_slow
    df["MACD_SIGNAL"] = ema(df["MACD"], 9)
    df["MACD_HIST"] = df["MACD"] - df["MACD_SIGNAL"]

    typical = (df["High"] + df["Low"] + df["Close"]) / 3
    volume = df["Volume"].fillna(0) if "Volume" in df.columns else pd.Series(0.0, index=df.index)
    if isinstance(df.index, pd.DatetimeIndex):
        local_index = df.index.tz_localize("UTC") if df.index.tz is None else df.index
        session_key = pd.Series(local_index.tz_convert(NY_TZ).date, index=df.index)
        pv = typical * volume
        cum_pv = pv.groupby(session_key).cumsum()
        cum_vol = volume.groupby(session_key).cumsum().replace(0, np.nan)
        df["VWAP"] = cum_pv / cum_vol
    else:
        df["VWAP"] = (typical * volume).rolling(24).sum() / volume.rolling(24).sum()

    row = df.iloc[-1]
    prev = df.iloc[-2]

    close_val = safe_float(row["Close"])
    atr_val = safe_float(row["ATR"])
    if not np.isfinite(atr_val) or atr_val <= 0:
        atr_val = max(close_val * 0.005, 0.01)

    vwap_val = safe_float(row["VWAP"], close_val)
    rsi_val = safe_float(row["RSI"], 50.0)
    macd_hist_val = safe_float(row["MACD_HIST"], 0.0)
    prev_hist_val = safe_float(prev["MACD_HIST"], 0.0)

    call_pts = 0
    put_pts = 0

    if safe_float(row["EMA9"]) > safe_float(row["EMA21"]):
        call_pts += 22
    else:
        put_pts += 22

    if safe_float(row["EMA21"]) > safe_float(row["EMA50"]):
        call_pts += 18
    else:
        put_pts += 18

    if close_val > safe_float(row["EMA200"], close_val):
        call_pts += 15
    else:
        put_pts += 15

    if close_val > vwap_val:
        call_pts += 15
    else:
        put_pts += 15

    if 50 <= rsi_val <= 78:
        call_pts += 15
    elif 22 <= rsi_val < 50:
        put_pts += 15

    if macd_hist_val > 0 and macd_hist_val >= prev_hist_val:
        call_pts += 15
    elif macd_hist_val < 0 and macd_hist_val <= prev_hist_val:
        put_pts += 15

    if call_pts >= put_pts + 10:
        direction = "CALL"
        score = min(100, call_pts)
    elif put_pts >= call_pts + 10:
        direction = "PUT"
        score = min(100, put_pts)
    else:
        direction = "CALL" if call_pts >= put_pts else "PUT"
        score = min(100, max(call_pts, put_pts))

    is_strong = score >= MIN_SCORE

    return {
        "direction": direction,
        "is_strong": is_strong,
        "score": int(score),
        "price": close_val,
        "atr": atr_val,
        "vwap": vwap_val,
        "rsi": rsi_val,
    }


# ============================================================
# 5) جلب عقد أبعد وأقل تكلفة من سلسلة Yahoo عند توفرها
# ============================================================

def get_option_contract(option_symbol, direction, underlying_price, step_size=1.0, far_steps=2):
    if not option_symbol or direction not in ("CALL", "PUT"):
        return None

    try:
        ticker = yf.Ticker(option_symbol)
        expirations = ticker.options
        if not expirations:
            return None

        today_ny = now_ny().date()
        valid_expiries = []
        for expiry in expirations:
            try:
                exp_date = datetime.strptime(expiry, "%Y-%m-%d").date()
                if exp_date >= today_ny:
                    valid_expiries.append((exp_date, expiry))
            except ValueError:
                continue

        if not valid_expiries:
            return None

        valid_expiries.sort(key=lambda x: x[0])
        _, expiry_string = valid_expiries[0]

        chain = ticker.option_chain(expiry_string)
        options = chain.calls.copy() if direction == "CALL" else chain.puts.copy()
        if options.empty:
            return None

        for col in ["strike", "bid", "ask", "volume", "openInterest"]:
            if col not in options.columns:
                options[col] = np.nan

        options["mid"] = (options["bid"].fillna(0) + options["ask"].fillna(0)) / 2
        options["spread_pct"] = np.where(
            options["mid"] > 0,
            (options["ask"] - options["bid"]).clip(lower=0) / options["mid"],
            np.inf
        )

        # حساب السترايك المستهدف الأبعد لتقليل التكلفة
        step_val = max(float(step_size or 1.0), 0.5)
        steps_num = max(0, int(far_steps))
        if direction == "CALL":
            target_strike = (np.ceil(underlying_price / step_val) * step_val) + (steps_num * step_val)
            directional = options[options["strike"] >= target_strike]
        else:
            target_strike = max(step_val, (np.floor(underlying_price / step_val) * step_val) - (steps_num * step_val))
            directional = options[options["strike"] <= target_strike]

        filtered = options[
            (options["bid"] > 0) &
            (options["ask"] >= options["bid"]) &
            (options["mid"] > 0) &
            (options["volume"].fillna(0) >= MIN_OPTION_VOLUME) &
            (options["openInterest"].fillna(0) >= MIN_OPTION_OI) &
            (options["spread_pct"] <= MAX_OPTION_SPREAD_PCT)
        ]

        pool = directional[directional.index.isin(filtered.index)] if not directional.empty else pd.DataFrame()
        if pool.empty:
            pool = filtered if not filtered.empty else options[options["mid"] > 0]
        if pool.empty:
            return None

        pool = pool.copy()
        pool["target_diff"] = (pool["strike"] - target_strike).abs()
        pool = pool.sort_values(
            ["target_diff", "mid", "spread_pct"],
            ascending=[True, True, True]
        )
        chosen = pool.iloc[0]

        return {
            "expiry": expiry_string,
            "strike": safe_float(chosen["strike"]),
            "mid": safe_float(chosen["mid"]),
        }
    except Exception:
        return None


# ============================================================
# 6) صياغة البطاقة القصيرة والمنسقة
# ============================================================

def fmt(value):
    if value is None or not np.isfinite(value):
        return "-"
    return f"{value:,.2f}"


def build_short_card(item, analysis, contract=None, age_minutes=None):
    direction = analysis["direction"]
    price = analysis["price"]
    atr_val = analysis["atr"]
    score = analysis["score"]
    is_strong = analysis["is_strong"]

    if not is_strong:
        banner = "🟦🟦🟦🟦🟦🟦🟦🟦🟦🟦"
        status_txt = f"⏳ مراقبة ({score}/100)"
    elif direction == "CALL":
        banner = "🟩🟩🟩🟩🟩🟩🟩🟩🟩🟩"
        status_txt = f"✅ CALL قوي ({score}/100)"
    else:
        banner = "🟥🟥🟥🟥🟥🟥🟥🟥🟥🟥"
        status_txt = f"✅ PUT قوي ({score}/100)"

    step_val = max(float(item.get("step", 1.0)), 0.5)
    if direction == "CALL":
        sl_price = price - 1.2 * atr_val
        tp1_price = price + 1.0 * atr_val
        tp2_price = price + 2.0 * atr_val
        tp3_price = price + 3.0 * atr_val
        fallback_strike = (np.ceil(price / step_val) * step_val) + (FAR_STRIKE_STEPS * step_val)
    else:
        sl_price = price + 1.2 * atr_val
        tp1_price = price - 1.0 * atr_val
        tp2_price = price - 2.0 * atr_val
        tp3_price = price - 3.0 * atr_val
        fallback_strike = max(step_val, (np.floor(price / step_val) * step_val) - (FAR_STRIKE_STEPS * step_val))

    if contract:
        strike_line = f"🎯 العقد (أبعد): <b>{direction} {fmt(contract['strike'])}</b> | انتهاء: <b>{contract['expiry']}</b>"
        entry_mid = contract["mid"]
        contract_targets_line = (
            f"💼 العقد (~{fmt(entry_mid)}): "
            f"SL {fmt(entry_mid * (1 - OPTION_STOP_PCT))} (-15%) | "
            f"TP1 {fmt(entry_mid * 1.10)} (+10%) | "
            f"TP2 {fmt(entry_mid * 1.20)} (+20%) | "
            f"TP3 {fmt(entry_mid * 1.30)} (+30%)"
        )
    else:
        strike_line = f"🎯 سترايك مرجعي (أبعد): <b>{direction} {fmt(fallback_strike)}</b>"
        contract_targets_line = None

    session_txt, _ = get_session_status_saudi()
    age_txt = f" | {age_minutes:.0f}د" if age_minutes is not None else ""

    lines = [
        banner,
        f"📌 <b>#{html.escape(item['name'])}</b> ({html.escape(item['symbol'])}) | {INTERVAL}",
        f"<i>{html.escape(session_txt)}{age_txt}</i>",
        f"⚡ الحالة: <b>{status_txt}</b>",
        strike_line,
        f"💵 السعر: <b>{fmt(price)}</b>",
        f"🛑 SL: <b>{fmt(sl_price)}</b>",
        f"🎯 TP1: <b>{fmt(tp1_price)}</b>  |  TP2: <b>{fmt(tp2_price)}</b>  |  TP3: <b>{fmt(tp3_price)}</b>",
    ]

    if contract_targets_line:
        lines.append(contract_targets_line)

    lines.append(f"🕒 {now_saudi().strftime('%H:%M')} السعودية")
    return "\n".join(lines)


# ============================================================
# 7) فحص وتشغيل القائمة
# ============================================================

def scan_one(item):
    symbol = item["symbol"]
    downloaded = download_market_data(symbol)
    if not downloaded:
        logging.info("لا توجد بيانات لـ %s", symbol)
        return

    data, _ticker = downloaded
    fresh, age = data_is_fresh(data)
    if not fresh:
        logging.info("تجاهل %s لقدم البيانات", symbol)
        return

    analysis = analyze_market(data)
    if not analysis:
        return

    if not SEND_ALL_WATCHLIST and not analysis["is_strong"]:
        logging.info("تخطي %s (درجة %s)", symbol, analysis["score"])
        return

    contract = None
    if analysis["is_strong"] and item.get("option_symbol"):
        contract = get_option_contract(
            item["option_symbol"],
            analysis["direction"],
            analysis["price"],
            step_size=item.get("step", 1.0),
            far_steps=FAR_STRIKE_STEPS
        )

    msg = build_short_card(item, analysis, contract=contract, age_minutes=age)
    send_telegram(msg)
    logging.info("تم إرسال %s | %s | %s/100", symbol, analysis["direction"], analysis["score"])


def run_scan():
    if ONLY_DURING_ACTIVE_WINDOWS and not is_us_market_window():
        logging.info("خارج وقت البري ماركت والافتتاح.")
        return

    for item in WATCHLIST:
        try:
            scan_one(item)
            time.sleep(1.5)
        except Exception as exc:
            logging.exception("خطأ في %s: %s", item["symbol"], exc)


def main():
    if RUN_CONTINUOUS:
        while True:
            run_scan()
            time.sleep(SCAN_EVERY_SECONDS)
    else:
        run_scan()


if __name__ == "__main__":
    main()
