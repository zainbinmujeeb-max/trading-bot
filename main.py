import ccxt
import time
import logging
import requests
import threading
import schedule
from datetime import datetime
import telebot

logging.getLogger('TeleBot').setLevel(logging.CRITICAL)

# ==================== CONFIGURATION ====================
TELEGRAM_BOT_TOKEN = "8926845858:AAFT6k_N-MOjRGssSsXJfjOibqh4Z5pZ5u0"
SHEET_WEBHOOK_URL = "https://script.google.com/macros/s/AKfycbwH4yJiNXraWVxG_7w40xzZvUDGDbBBKlqG5E6GQxy49vvOzQOfoRbxSuXkp5q3FnoQ7Q/exec"

MY_CHAT_ID = None
WATCHLIST = ['BTC/USDT', 'ETH/USDT', 'SOL/USDT', 'PAXG/USDT', 'BNB/USDT']

exchange_binance = ccxt.binance({'enableRateLimit': True, 'options': {'defaultType': 'spot'}, 'timeout': 15000})
exchange_bybit = ccxt.bybit({'enableRateLimit': True, 'options': {'defaultType': 'spot'}, 'timeout': 15000})

bot = telebot.TeleBot(TELEGRAM_BOT_TOKEN, threaded=False)

# ==================== GOOGLE SHEET LOGGER ====================
def log_to_google_sheet(symbol, price, verdict, entry, tp, sl, reason):
    payload = {
        "time": datetime.now().strftime('%Y-%m-%d %I:%M %p PKT'),
        "symbol": symbol,
        "price": str(price),
        "verdict": verdict,
        "entry": str(entry),
        "tp": str(tp),
        "sl": str(sl),
        "reason": str(reason)
    }
    try:
        res = requests.post(
            SHEET_WEBHOOK_URL,
            json=payload,
            headers={"Content-Type": "application/json"},
            allow_redirects=True,
            timeout=10
        )
        print(f"📊 Sheet Response [{res.status_code}]: {res.text[:100]}")
    except Exception as e:
        print(f"❌ Sheet Logging Error: {e}")

# ==================== TECHNICAL ENGINE ====================
def calculate_rsi(prices, period=14):
    if len(prices) < period + 1:
        return 50.0
    gains, losses = [], []
    for i in range(1, len(prices)):
        change = prices[i] - prices[i - 1]
        gains.append(max(0.0, change))
        losses.append(max(0.0, -change))
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    for i in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return round(100.0 - (100.0 / (1.0 + rs)), 2)

def calculate_atr(bars, period=14):
    tr_list = []
    for i in range(1, len(bars)):
        high, low, prev_close = bars[i][2], bars[i][3], bars[i-1][4]
        tr = max(high - low, abs(high - prev_close), abs(low - prev_close))
        tr_list.append(tr)
    if len(tr_list) < period:
        return round(bars[-1][2] - bars[-1][3], 4)
    return round(sum(tr_list[-period:]) / period, 4)

def detect_candlestick_patterns(bars):
    c_prev1 = bars[-2]
    c_curr = bars[-1]
    o, h, l, c = c_curr[1], c_curr[2], c_curr[3], c_curr[4]
    body = abs(c - o)
    candle_range = h - l if (h - l) > 0 else 0.0001
    upper_wick = h - max(o, c)
    lower_wick = min(o, c) - l

    patterns = []
    if lower_wick >= 2 * body and upper_wick <= (0.2 * candle_range):
        patterns.append("Bullish Pin Bar (Rejection)")
    elif upper_wick >= 2 * body and lower_wick <= (0.2 * candle_range):
        patterns.append("Bearish Pin Bar (Rejection)")

    if c_prev1[4] < c_prev1[1] and c > o and c > c_prev1[1] and o < c_prev1[4]:
        patterns.append("Bullish Engulfing")
    elif c_prev1[4] > c_prev1[1] and c < o and c < c_prev1[1] and o > c_prev1[4]:
        patterns.append("Bearish Engulfing")

    return ", ".join(patterns) if patterns else "Consolidation / Range"

def fetch_complete_market_data(symbol):
    bars_1h, bars_15m, ticker = None, None, None
    for ex in [exchange_binance, exchange_bybit]:
        try:
            bars_1h = ex.fetch_ohlcv(symbol, timeframe='1h', limit=10)
            bars_15m = ex.fetch_ohlcv(symbol, timeframe='15m', limit=35)
            ticker = ex.fetch_ticker(symbol)
            if bars_1h and bars_15m and ticker:
                break
        except Exception:
            continue

    if not bars_1h or not bars_15m or not ticker:
        raise Exception(f"Feed connection failed for {symbol}")

    current_price = bars_15m[-1][4]
    open_6h = bars_1h[-7][1] if len(bars_1h) >= 7 else bars_1h[0][1]
    high_6h = max([b[2] for b in bars_1h[-7:]])
    low_6h = min([b[3] for b in bars_1h[-7:]])
    trend_6h = "Bullish" if current_price > open_6h else "Bearish"

    close_15m = [b[4] for b in bars_15m]
    rsi_15m = calculate_rsi(close_15m, 14)
    atr_val = calculate_atr(bars_15m, 14)
    patterns = detect_candlestick_patterns(bars_15m)

    recent_highs = [b[2] for b in bars_15m[-20:]]
    recent_lows = [b[3] for b in bars_15m[-20:]]

    return {
        'price': current_price,
        'open_6h': open_6h,
        'high_6h': high_6h,
        'low_6h': low_6h,
        'trend_6h': trend_6h,
        'rsi_15m': rsi_15m,
        'atr': atr_val,
        'patterns': patterns,
        'support': min(recent_lows),
        'resistance': max(recent_highs),
        'change_24h': round(ticker.get('percentage', 0) or 0, 2)
    }

# ==================== PURE RULE-BASED QUANT ENGINE ====================
def execute_quant_strategy(symbol, data, pkt_time):
    price = data['price']
    rsi = data['rsi_15m']
    trend = data['trend_6h']
    pattern = data['patterns']
    atr = data['atr']
    sup = data['support']
    res = data['resistance']

    # RULE 1: HIGH CONFLUENCE BUY (Trend Bullish, RSI oversold/neutral bounce, Bullish candle near support)
    if (trend == "Bullish" and "Bullish" in pattern and rsi <= 55) or (rsi < 30 and "Bullish" in pattern):
        verdict = "BUY"
        sl_val = round(price - (1.5 * atr), 2)
        tp_val = round(price + (3.0 * atr), 2)  # Strict 1:2 Risk to Reward
        entry = f"${price}"
        tp = f"${tp_val}"
        sl = f"${sl_val}"
        reason = f"Bullish Trend + {pattern} support bounce (RSI: {rsi})"
        future = f"${res} resistance zone target"

    # RULE 2: HIGH CONFLUENCE SELL (Trend Bearish, RSI overbought/neutral rejection, Bearish candle near resistance)
    elif (trend == "Bearish" and "Bearish" in pattern and rsi >= 45) or (rsi > 70 and "Bearish" in pattern):
        verdict = "SELL"
        sl_val = round(price + (1.5 * atr), 2)
        tp_val = round(price - (3.0 * atr), 2)  # Strict 1:2 Risk to Reward
        entry = f"${price}"
        tp = f"${tp_val}"
        sl = f"${sl_val}"
        reason = f"Bearish Trend + {pattern} resistance rejection (RSI: {rsi})"
        future = f"${sup} support zone target"

    # RULE 3: CONFLICTING / CHOPPY MARKET -> WAIT
    else:
        verdict = "MAT LO TRADE - WAIT KARO"
        entry = "Wait karein"
        tp = "None"
        sl = "None"
        if rsi > 70:
            reason = "RSI Overbought hai magar reversal candle confirm nahi hui"
        elif rsi < 30:
            reason = "RSI Oversold hai magar bullish rejection confirm nahi hui"
        else:
            reason = "Market chop range mein hai, high confluence edge nahi mila"
        future = f"Range high: ${res} aur Range low: ${sup} ke breakout ka wait karein"

    # Structured Telegram Message
    report = (
        f"📊 6 Ghantay Ka Data:\n"
        f"6h Trend {trend} hai (6h High: ${data['high_6h']} | Low: ${data['low_6h']})\n\n"
        f"⚡ Last 15 Mins Ki Movement:\n"
        f"Pattern: {pattern} (15m RSI: {rsi} | ATR: ${atr})\n\n"
        f"🔮 Agay Kya Hoga:\n"
        f"{future}\n\n"
        f"🎯 Trade Decision (1% Strict Risk):\n"
        f"👉 VERDICT: {verdict}\n"
        f"• Entry Zone: {entry}\n"
        f"• Target (TP): {tp}\n"
        f"• Stop Loss (SL): {sl}\n"
        f"• Reason: {reason}"
    )

    # Save to Google Sheet
    log_to_google_sheet(symbol, price, verdict, entry, tp, sl, reason)

    return report, verdict

def resolve_symbol(text):
    clean = text.strip().upper().replace('/', '')
    if clean in ['GOLD', 'XAU', 'XAUUSDT', 'PAXG']:
        return 'PAXG/USDT'
    if not clean.endswith('USDT'):
        return f"{clean}/USDT"
    return f"{clean[:-4]}/USDT"

# ==================== BACKGROUND SCANNER (24/7 AUTO LOG) ====================
def run_market_scanner():
    global MY_CHAT_ID
    pkt_time = datetime.now().strftime('%I:%M %p PKT')
    for symbol in WATCHLIST:
        try:
            data = fetch_complete_market_data(symbol)
            report, verdict = execute_quant_strategy(symbol, data, pkt_time)
            
            # Send alert only on high-probability BUY / SELL setups
            if verdict in ["BUY", "SELL"] and MY_CHAT_ID:
                bot.send_message(MY_CHAT_ID, f"🚨 **QUANT TRADE ALERT (Logged to Sheet)** 🚨\n{symbol} | ${data['price']}\n\n{report}")
            time.sleep(0.5)
        except Exception as e:
            print(f"Scanner error on {symbol}: {e}")
            continue

def scheduler_thread():
    schedule.every(5).minutes.do(run_market_scanner)
    while True:
        schedule.run_pending()
        time.sleep(1)

# ==================== BOT HANDLERS ====================
@bot.message_handler(commands=['start', 'help'])
def send_welcome(message):
    global MY_CHAT_ID
    MY_CHAT_ID = message.chat.id
    bot.reply_to(message, f"🤖 **Quant Trading Agent & Google Sheet Active!**\nNo AI Quota Limits (100% Free & Fast)\nChat ID: {MY_CHAT_ID}")

@bot.message_handler(func=lambda message: True)
def handle_query(message):
    global MY_CHAT_ID
    MY_CHAT_ID = message.chat.id
    symbol = resolve_symbol(message.text)
    bot.reply_to(message, f"⚡ Calculating Quant Metrics for {symbol}...")
    try:
        data = fetch_complete_market_data(symbol)
        pkt_time = datetime.now().strftime('%I:%M %p PKT')
        report, verdict = execute_quant_strategy(symbol, data, pkt_time)
        bot.send_message(message.chat.id, f"🏛️ **Institutional Audit: {symbol}** (${data['price']})\n\n{report}")
    except Exception as e:
        bot.send_message(message.chat.id, f"Error: {e}")

if __name__ == "__main__":
    print("🚀 Quant Trading Engine Running (Zero AI, 100% Free)...")
    t = threading.Thread(target=scheduler_thread, daemon=True)
    t.start()
    while True:
        try:
            bot.polling(none_stop=True, interval=1, timeout=30)
        except Exception:
            time.sleep(3)
