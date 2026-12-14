import os
import requests
import yfinance as yf
import numpy as np
from datetime import datetime, timezone, timedelta

BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()

SYMBOLS = [
    ("ES=F", "سباكس ES"),
    ("NQ=F", "ناسداك NQ"),
    ("AAPL", "أبل AAPL"),
    ("MSFT", "مايكروسوفت MSFT"),
    ("NVDA", "إنفيديا NVDA"),
    ("AMZN", "أمازون AMZN"),
]

KSA_TZ = timezone(timedelta(hours=3))


def send_telegram(text: str) -> bool:
    if not BOT_TOKEN or not CHAT_ID:
        print("Missing TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID")
        return False
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": CHAT_ID,
        "text": text,
        "disable_web_page_preview": True,
    }
    try:
        resp = requests.post(url, json=payload, timeout=15)
        if resp.status_code != 200:
            print(f"Telegram error {resp.status_code}: {resp.text}")
            return False
        return True
    except Exception as e:
        print(f"Telegram request exception: {e}")
        return False


def get_session_note_ksa() -> str:
    now = datetime.now(KSA_TZ)
    minutes = now.hour * 60 + now.minute

    if minutes < 17 * 60 + 30:
        return "قبل الرسمية: حذر ولا تطارد السعر، أو انتظر تراجع ≥40% إن كان مرتفعاً."
    elif minutes <= 21 * 60:
        return "الرسمية (5:30–9:00 م): إن لم يناسب السعر المحفظة يمكن اختيار سترايك أرخص."
    else:
        return "بعد 9:00 م: التزم بالسترايك المطروح إلا إذا كان سعر العقد > 4.00$."


def build_card(ticker: str, label: str) -> str | None:
    try:
        df = yf.download(ticker, period="5d", interval="15m", progress=False, auto_adjust=True)
        if df is None or df.empty or len(df) < 10:
            print(f"No/short data for {ticker}")
            return None

        if hasattr(df.columns, "nlevels") and df.columns.nlevels > 1:
            df.columns = df.columns.get_level_values(0)

        close = df["Close"].dropna()
        high = df["High"].dropna()
        low = df["Low"].dropna()
        if len(close) < 10:
            print(f"Short close series for {ticker}")
            return None

        spot = float(close.iloc[-1])
        prev_close = float(close.iloc[-2]) if len(close) >= 2 else spot

        delta = close.diff().dropna()
        gain = delta.clip(lower=0).rolling(14).mean()
        loss = (-delta.clip(upper=0)).rolling(14).mean()
        rs = gain / loss.replace(0, np.nan)
        rsi_series = 100 - (100 / (1 + rs))
        rsi_val = float(rsi_series.dropna().iloc[-1]) if not rsi_series.dropna().empty else 50.0

        recent_high = float(high.tail(20).max())
        recent_low = float(low.tail(20).min())
        rng = max(recent_high - recent_low, spot * 0.003)

        is_call = (spot >= prev_close and rsi_val >= 48) or (rsi_val < 35)
        side = "CALL" if is_call else "PUT"

        if is_call:
            entry_ref = spot
            max_entry = spot + rng * 0.12
            early_alert = max_entry - (max_entry - entry_ref) * 0.40
            chart_sl = max(recent_low, spot - rng * 0.45)
            tp1 = spot + rng * 0.25
            tp2 = spot + rng * 0.50
            tp3 = spot + rng * 0.75
            tp4 = spot + rng * 1.00
            tp5 = spot + rng * 1.35
            trail_note = "متابعة مستمرة ورفع الوقف بعد TP1/TP2"
        else:
            entry_ref = spot
            max_entry = spot - rng * 0.12
            early_alert = max_entry + (entry_ref - max_entry) * 0.40
            chart_sl = min(recent_high, spot + rng * 0.45)
            tp1 = spot - rng * 0.25
            tp2 = spot - rng * 0.50
            tp3 = spot - rng * 0.75
            tp4 = spot - rng * 1.00
            tp5 = spot - rng * 1.35
            trail_note = "متابعة مستمرة وخفض الوقف بعد TP1/TP2"

        now_str = datetime.now(KSA_TZ).strftime("%H:%M")
        session_note = get_session_note_ksa()

        return (
            f"📌 {label} ({ticker}) | 15m | {now_str} KSA\n"
            f"⚡ الاتجاه: {side} | RSI: {rsi_val:.1f}\n"
            f"🎯 السعر: {spot:.2f} | حد الدخول الأعلى: {max_entry:.2f}\n"
            f"🟡 تنبيه تراجع مبكر (40%): {early_alert:.2f}\n"
            f"🛑 وقف الشارت: {chart_sl:.2f}\n"
            f"🏁 الأهداف (1→5): {tp1:.2f} | {tp2:.2f} | {tp3:.2f} | {tp4:.2f} | {tp5:.2f}\n"
            f"🔄 المتابعة: {trail_note}\n"
            f"🕒 {session_note}"
        )
    except Exception as e:
        print(f"Error building card for {ticker}: {e}")
        return None


def main():
    sent_count = 0
    for ticker, label in SYMBOLS:
        card = build_card(ticker, label)
        if card and send_telegram(card):
            sent_count += 1
    print(f"Done. Sent {sent_count} cards.")


if __name__ == "__main__":
    main()
