import os, time, asyncio, httpx
import pandas as pd
import numpy as np
from threading import Thread
from http.server import HTTPServer, BaseHTTPRequestHandler
from datetime import datetime
from zoneinfo import ZoneInfo

class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers()
        self.wfile.write(b"Stealth Scout BINARY v3 running")
    def log_message(self, *args): pass

Thread(target=lambda: HTTPServer(("0.0.0.0", int(os.environ.get("PORT", 10000))), HealthHandler).serve_forever(), daemon=True).start()

BOT_TOKEN = os.getenv("BOT_TOKEN")
TWELVE_KEY = os.getenv("TWELVEDATA_API_KEY")
MSK = ZoneInfo("Europe/Moscow")

# 8 МАЖОРОВ ДЛЯ POCKETOPTION
MAJORS = ["EUR/USD", "GBP/USD", "USD/JPY", "AUD/USD", "USD/CAD", "NZD/USD", "EUR/JPY", "GBP/JPY"]

pair_memory = {
    p: {"threshold": 3.0, "wins": 0, "loss": 0}
    for p in MAJORS
}
last_signal = {}

def now_msk():
    return datetime.now(MSK)

def is_open():
    return now_msk().weekday() < 5

def news_filter():
    t = now_msk()
    for h, m in [(15,30),(17,0)]:
        diff = abs((t.hour*60+t.minute) - (h*60+m))
        if diff <= 15:
            return True
    return False

def get_candles(pair, interval="1min"):
    try:
        if not TWELVE_KEY: return None
        url = f"https://api.twelvedata.com/time_series?symbol={pair}&interval={interval}&outputsize=100&apikey={TWELVE_KEY}"
        r = httpx.get(url, timeout=15).json()
        if 'values' not in r: return None
        vals = list(reversed(r['values']))
        return [float(x['close']) for x in vals]
    except:
        return None

def check_old_signals():
    now = time.time()
    for pair, (ts, direction, price) in list(last_signal.items()):
        if now - ts >= 120:
            c = get_candles(pair)
            if c:
                new_price = c[-1]
                win = (direction == "ВВЕРХ" and new_price > price) or (direction == "ВНИЗ" and new_price < price)
                if win:
                    pair_memory[pair]["wins"] += 1
                    pair_memory[pair]["threshold"] = max(2.5, pair_memory[pair]["threshold"] - 0.1)
                else:
                    pair_memory[pair]["loss"] += 1
                    pair_memory[pair]["threshold"] = min(4.5, pair_memory[pair]["threshold"] + 0.2)
            del last_signal[pair]

def scouts(pair, closes):
    if len(closes) < 50: return None, 0, []
    prices = np.array(closes)
    
    threshold = pair_memory[pair]["threshold"]
    
    move_5 = prices[-1] - prices[-6]
    avg_move = np.mean(np.abs(np.diff(prices[-20:])))
    ema20 = pd.Series(prices).ewm(span=20).mean().iloc[-1]
    
    if abs(prices[-1] - prices[-2]) < avg_move * 0.25:
        return None, 0, ["Пила/доји"]
    
    if avg_move == 0:
        return None, 0, ["Нет движения"]
    
    strength = abs(move_5) / avg_move
    
    if strength < threshold:
        return None, 0, [f"Слабо {strength:.1f}/{threshold:.1f}"]
    
    if move_5 > 0 and prices[-1] > ema20:
        return "ВВЕРХ", int(strength), [f"Импульс ВВЕРХ x{strength:.1f}", f"Порог пары {threshold:.1f}"]
    
    if move_5 < 0 and prices[-1] < ema20:
        return "ВНИЗ", int(strength), [f"Импульс ВНИЗ x{strength:.1f}", f"Порог пары {threshold:.1f}"]
    
    return None, 0, ["Против EMA20"]

async def send(chat_id, text, buttons=None):
    payload = {"chat_id": chat_id, "text": text}
    if buttons:
        payload["reply_markup"] = {"keyboard": [buttons], "resize_keyboard": True}
    async with httpx.AsyncClient() as c:
        await c.post(f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage", json=payload)

MAIN_MENU = ["СИГНАЛ БИНАРКА", "СТАТА ПАРОВ"]

async def analyze_binary(chat_id):
    if not is_open():
        await send(chat_id, "Выходные. Рынок закрыт.")
        return
    if news_filter():
        await send(chat_id, "НОВОСТИ США! Пауза 15 мин. Не лезь.")
        return
    
    check_old_signals()
    await send(chat_id, "Бинарка 1-2 мин: 8 мажоров пошли... жди 20 сек")
    
    async def task(p):
        c = await asyncio.to_thread(get_candles, p)
        if not c: return (p, None, 0, [], 0)
        d, v, r = scouts(p, c)
        return (p, d, v, r, c[-1])
    
    res = await asyncio.gather(*(task(p) for p in MAJORS))
    
    text = "ОТЧЕТ БИНАРКА 2 МИН:\n\n"
    signals = []
    
    for p, d, v, r, price in res:
        mem = pair_memory[p]
        text += f"{p}: {d if d else 'ЖДИ'} | сила {v} | W{mem['wins']}/L{mem['loss']}\n"
        if d:
            signals.append((p, d, v, r, price))
            last_signal[p] = (time.time(), d, price)
    
    if signals:
        signals.sort(key=lambda x: x[2], reverse=True)
        b = signals[0]
        text += f"\nСТАВЬ: {b[1]}\nПара: {b[0]}\nЭкспирация: 2 минуты\n{', '.join(b[3])}\n\nНе ставь если уже горит свеча!"
    else:
        text += "\nВсе ЖДИ. Нет импульса = нет сделки. Пропускаем."
    
    await send(chat_id, text, MAIN_MENU)

async def show_stats(chat_id):
    text = "СТАТА ПАРОВ (бот учится):\n\n"
    for p, mem in pair_memory.items():
        total = mem['wins'] + mem['loss']
        winrate = (mem['wins']/total*100) if total else 0
        text += f"{p}\nВинрейт: {winrate:.0f}% ({mem['wins']}W/{mem['loss']}L)\nПорог: {mem['threshold']:.1f}\n\n"
    text += "Если пара врет - бот сам поднимает порог и режет её."
    await send(chat_id, text, MAIN_MENU)

async def listener():
    offset = 0
    async with httpx.AsyncClient(timeout=30) as client:
        while True:
            try:
                r = await client.get(f"https://api.telegram.org/bot{BOT_TOKEN}/getUpdates", params={"offset": offset, "timeout": 25})
                for upd in r.json().get("result", []):
                    offset = upd["update_id"] + 1
                    msg = upd.get("message", {})
                    chat_id = msg.get("chat", {}).get("id")
                    if not chat_id: continue
                    text = msg.get("text", "").strip().upper()
                    
                    if text == "/START":
                        await send(chat_id, "Stealth Scout BINARY v3\n\nТолько мажоры. Только импульс. 2 минуты.", MAIN_MENU)
                    elif text == "СИГНАЛ БИНАРКА":
                        asyncio.create_task(analyze_binary(chat_id))
                    elif text == "СТАТА ПАРОВ":
                        await show_stats(chat_id)
                    elif text == "/STOP":
                        await send(chat_id, "Сбросил", MAIN_MENU)
            except Exception as e:
                print(e); await asyncio.sleep(3)

asyncio.run(listener())
