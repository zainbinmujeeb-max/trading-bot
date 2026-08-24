import ccxt
import time
import logging
import requests
import threading
import schedule
from datetime import datetime
import telebot

logging.getLogger('TeleBot').setLevel(logging.CRITICAL)

# ================= CONFIGURATION =================
TELEGRAM_BOT_TOKEN = "8926845858:AAFT6k_N-MOjRGsssXJfjOibqh4Z5pZ5u0"
SHEET_WEBHOOK_URL = "https://script.google.com/macros/s/AKfycbuH4yJiNXraWVxG_7w40xzZvUDGDbBBK1qG5E6GQxy49vvOzQ0foRbxSuXkp5q3FnoQ7Q/exec"
WATCHLIST = ['BTC/USDT', 'ETH/USDT', 'SOL/USDT', 'PAXG/USDT', 'BNB/USDT']

exchange_binance = ccxt.binance({'enableRateLimit': True, 'options': {'defaultType': 'spot'}, 'timeout': 15000})
exchange_bybit = ccxt.bybit({'enableRateLimit': True, 'options': {'defaultType': 'spot'}, 'timeout': 15000})

bot = telebot.TeleBot(TELEGRAM_BOT_TOKEN)

# ================= TECHNICAL INDICATORS =================
def calculate_rsi(closes, period=14):
    if len(closes) < period + 1:
        return 50.0
    gains, losses = [], []
    for i in range(1, len(closes)):
        diff = closes[i] - closes[i - 1]
        gains.append(max(diff, 0))
        losses.append(max(-diff, 0))
    avg_gain = sum(gains[-period:]) / period
    avg_loss = sum(losses[-period:]) / period
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return round(100 - (100 / (1 + rs)), 2)

def calculate_ema(closes, period):
    if len(closes) < period:
        return closes[-1]
    multiplier = 2 / (period + 1)
    ema = sum(closes[:period]) / period
    for price in closes[period:]:
        ema = (price - ema) * multiplier + ema
    return round(ema, 4)

# ================= GOOGLE SHEET LOGGER =================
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
        requests.post(SHEET_WEBHOOK_URL, json=payload, timeout=8)
    except Exception:
        pass

# ================= QUANT ANALYSIS ENGINE =================
def fetch_data(symbol):
    for ex in [exchange_binance, exchange_bybit]:
        try:
            ticker = ex.fetch_ticker(symbol)
            ohlcv_15m = ex.fetch_ohlcv(symbol, timeframe='15m', limit=30)
            
            closes = [c[4] for c in ohlcv_15m]
            price = ticker['last']
            change = ticker.get('percentage', 0.0) or 0.0
            
            support = round(min([c[3] for c in ohlcv_15m[-15:]]), 2)
            resistance = round(max([c[2] for c in ohlcv_15m[-15:]]), 2)
            
            rsi = calculate_rsi(closes, 14)
            ema9 = calculate_ema(closes, 9)
            ema21 = calculate_ema(closes, 21)
            
            # Trend Direction
            if price > ema21 and ema9 > ema21:
                trend = "Bullish (Uptrend)"
            elif price < ema21 and ema9 < ema21:
                trend = "Bearish (Downtrend)"
            else:
                trend = "Neutral / Sideways"
                
            # Candle Anatomy
            last_c = ohlcv_15m[-1]
            o, h, l, c = last_c[1], last_c[2], last_c[3], last_c[4]
            body = abs(c - o)
            lower_wick = min(c, o) - l
            upper_wick = h - max(c, o)
            
            # Institutional Verdict Logic
            if (price > ema21 and rsi < 55) or (rsi <= 35) or (lower_wick > body and price <= support * 1.01):
                verdict = "🟢 BUY / LONG"
                entry = round(price, 4)
                sl = round(min(support, price * 0.985), 4)
                risk = price - sl
                tp = round(price + (risk * 2.2), 4)
                reason = f"Bullish alignment: Price above EMA21, healthy RSI ({rsi}), and buyer defense near support."
            elif (price < ema21 and rsi > 45) or (rsi >= 65) or (upper_wick > body and price >= resistance * 0.99):
                verdict = "🔴 SELL / SHORT"
                entry = round(price, 4)
                sl = round(max(resistance, price * 1.015), 4)
                risk = sl - price
                tp = round(price - (risk * 2.2), 4)
                reason = f"Bearish alignment: Price below EMA21, overextended RSI ({rsi}), and rejection near supply zone."
            else:
                verdict = "🟡 MAT LO TRADE - RANGE BOUND"
                entry = price
                tp = price
                sl = price
                reason = f"Market in consolidation zone (RSI: {rsi}). Awaiting directional breakout."
                
            return {
                "symbol": symbol,
                "price": price,
                "change": change,
                "support": support,
                "resistance": resistance,
                "trend": trend,
                "rsi": rsi,
                "verdict": verdict,
                "entry": entry,
                "tp": tp,
                "sl": sl,
                "reason": reason
            }
        except Exception:
            continue
    return None

# ================= TELEGRAM HANDLER =================
@bot.message_handler(func=lambda msg: True)
def handle_msg(msg):
    raw = msg.text.strip().upper()
    chat_id = msg.chat.id
    
    symbol = f"{raw}/USDT" if not raw.endswith('/USDT') else raw
    if "GOLD" in raw:
        symbol = "PAXG/USDT"
        
    bot.send_message(chat_id, f"⚡ Calculating Quant Metrics for {symbol}...")
    
    data = fetch_data(symbol)
    if not data:
        bot.send_message(chat_id, f"❌ Error: Unable to fetch market feed for {symbol}.")
        return

    pkt_time = datetime.now().strftime('%I:%M %p PKT')
    
    res = (
        f"🏛️ **PRO QUANT AUDIT: {data['symbol']}**\n"
        f"⏰ Time: {pkt_time}\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"💵 **Live Price:** ${data['price']} ({data['change']:.2f}% 24h)\n"
        f"📊 **RSI (14):** {data['rsi']} | **Trend:** {data['trend']}\n"
        f"🛡️ **Support:** ${data['support']} | 🚧 **Resistance:** ${data['resistance']}\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"🎯 **Trade Signal (1:2.2 R:R Ratio):**\n"
        f"👉 **VERDICT:** {data['verdict']}\n"
        f"🔹 **Entry:** ${data['entry']}\n"
        f"🎯 **Target (TP):** ${data['tp']}\n"
        f"🛑 **Stop Loss (SL):** ${data['sl']}\n\n"
        f"💡 **Analysis:** {data['reason']}"
    )
    
    bot.send_message(chat_id, res, parse_mode='Markdown')
    log_to_google_sheet(data['symbol'], data['price'], data['verdict'], data['entry'], data['tp'], data['sl'], data['reason'])

# ================= BACKGROUND SCANNER =================
def run_background_scan():
    for sym in WATCHLIST:
        data = fetch_data(sym)
        if data and "MAT LO TRADE" not in data['verdict']:
            log_to_google_sheet(data['symbol'], data['price'], data['verdict'], data['entry'], data['tp'], data['sl'], data['reason'])
        time.sleep(2)

def scheduler_thread():
    schedule.every(5).minutes.do(run_background_scan)
    while True:
        schedule.run_pending()
        time.sleep(1)

# ================= BOT START =================
if __name__ == "__main__":
    print("🚀 Quant Engine Running...", flush=True)
    t = threading.Thread(target=scheduler_thread, daemon=True)
    t.start()
    
    while True:
        try:
            bot.polling(none_stop=True, interval=1, timeout=20)
        except Exception:
            time.sleep(3)
