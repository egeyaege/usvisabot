import html
import os
import re
import threading
import time
from datetime import date, datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import requests
from bs4 import BeautifulSoup

BOT_TOKEN = os.environ["BOT_TOKEN"].strip()
CHAT_ID = os.environ["CHAT_ID"].strip()
CHANNEL = (
    os.environ["CHANNEL_USERNAME"]
    .strip()
    .replace("https://t.me/s/", "")
    .replace("https://t.me/", "")
    .lstrip("@")
    .strip("/")
)
CITY_FILTER = os.environ.get("CITY_FILTER", "").strip()

MAX_DATE = date(2027, 3, 30)  # 30 Haziran 2027 dahil
POLL_INTERVAL = 20            # 20 saniyede bir kontrol
PORT = int(os.environ.get("PORT", "10000"))

TR_TZ = timezone(timedelta(hours=3))
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36",
    "Cache-Control": "no-cache",
}

STATUS = {
    "started_at": datetime.now(TR_TZ).strftime("%d.%m.%Y %H:%M:%S"),
    "last_check": "Henuz yok",
    "checks": 0,
    "alerts_sent": 0,
    "last_msg_id": 0,
    "last_error": "Yok",
}


def tr_lower(text: str) -> str:
    return (
        text.replace("İ", "i")
        .replace("I", "i")
        .replace("ı", "i")
        .lower()
        .replace("\u0307", "")
    )


def extract_target_dates(text: str, today: date) -> list[date]:
    matched = set()
    city_key = tr_lower(CITY_FILTER) if CITY_FILTER else ""
    full_lower = tr_lower(text)

    if city_key and city_key not in full_lower:
        return []

    has_ist = "istanbul" in full_lower
    has_ank = "ankara" in full_lower
    active_section = None

    for line in text.splitlines():
        line_low = tr_lower(line)

        if city_key and has_ist and has_ank:
            line_has_ist = "istanbul" in line_low
            line_has_ank = "ankara" in line_low
            if line_has_ist and not line_has_ank:
                active_section = "istanbul"
            elif line_has_ank and not line_has_ist:
                active_section = "ankara"
            elif line_has_ist and line_has_ank:
                active_section = "both"

            if active_section and active_section != "both" and active_section != city_key:
                continue

        for d, m, y in re.findall(r"\b(\d{1,2})\.(\d{1,2})\.(20\d{2})\b", line):
            try:
                dt = date(int(y), int(m), int(d))
            except ValueError:
                continue
            if today < dt <= MAX_DATE:
                matched.add(dt)

    return sorted(matched)


def fetch_messages(channel: str) -> list[tuple[int, str, str]]:
    url = f"https://t.me/s/{channel}"
    resp = requests.get(url, headers=HEADERS, timeout=15)
    resp.raise_for_status()

    soup = BeautifulSoup(resp.text, "html.parser")
    messages = []
    for msg_div in soup.select("div.tgme_widget_message[data-post]"):
        post_path = msg_div.get("data-post", "")
        if "/" not in post_path:
            continue
        raw_id = post_path.split("/")[-1]
        if not raw_id.isdigit():
            continue
        text_el = msg_div.select_one("div.tgme_widget_message_text")
        if not text_el:
            continue
        text = text_el.get_text(separator="\n", strip=True)
        messages.append((int(raw_id), post_path, text))

    messages.sort(key=lambda x: x[0])
    return messages


def send_telegram(text: str) -> None:
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": CHAT_ID,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    resp = requests.post(url, json=payload, timeout=15)
    resp.raise_for_status()


def run_bot_loop() -> None:
    min_id = 0
    notified: set[int] = set()

    while True:
        try:
            messages = fetch_messages(CHANNEL)
            STATUS["checks"] += 1
            STATUS["last_check"] = datetime.now(TR_TZ).strftime("%d.%m.%Y %H:%M:%S")
            STATUS["last_error"] = "Yok"

            if messages:
                today = datetime.now(TR_TZ).date()
                latest_id = messages[-1][0]
                STATUS["last_msg_id"] = latest_id

                if min_id == 0:
                    min_id = latest_id
                    send_telegram(
                        f"<b>Vize Botu 7/24 Aktif (Render)!</b>\n"
                        f"Kanal: @{html.escape(CHANNEL)}\n"
                        f"Aralık: <b>Şu andan → {MAX_DATE.strftime('%d.%m.%Y')}</b>\n"
                        f"Şehir: <b>{html.escape(CITY_FILTER or 'Tümü')}</b>\n"
                        f"Tarama: <b>Her {POLL_INTERVAL} saniyede bir</b>"
                    )
                    print(f"Bot baslatildi. Baslangic ID: {min_id}", flush=True)
                else:
                    for msg_id, post_path, text in messages:
                        if msg_id <= min_id or msg_id in notified:
                            continue
                        target_dates = extract_target_dates(text, today)
                        if not target_dates:
                            continue

                        dates_str = ", ".join(d.strftime("%d.%m.%Y") for d in target_dates)
                        safe_text = html.escape(text[:1200])
                        alert = (
                            f"🚨 <b>ERKEN RANDEVU YAKALANDI!</b>\n"
                            f"📅 <b>Tarih:</b> {dates_str}\n\n"
                            f"{safe_text}\n\n"
                            f"<a href=\"https://t.me/{post_path}\">Mesaja git</a>"
                        )
                        send_telegram(alert)
                        notified.add(msg_id)
                        STATUS["alerts_sent"] += 1
                        print(f"Bildirim gonderildi! ID: {msg_id} ({dates_str})", flush=True)

                    if latest_id > min_id:
                        min_id = latest_id
                    if len(notified) > 500:
                        notified = set(sorted(notified)[-300:])

        except Exception as exc:
            STATUS["last_error"] = str(exc)
            print(f"Hata (tekrar denenecek): {exc}", flush=True)

        time.sleep(POLL_INTERVAL)


class StatusHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        body = (
            f"Vize Takip Botu: AKTIF\n"
            f"Kanal: @{CHANNEL}\n"
            f"Sehir: {CITY_FILTER or 'Tumu'}\n"
            f"Hedef: <= {MAX_DATE.strftime('%d.%m.%Y')}\n"
            f"Baslangic: {STATUS['started_at']}\n"
            f"Son Kontrol: {STATUS['last_check']}\n"
            f"Toplam Kontrol: {STATUS['checks']}\n"
            f"Gonderilen Alarm: {STATUS['alerts_sent']}\n"
            f"Son Mesaj ID: {STATUS['last_msg_id']}\n"
            f"Son Hata: {STATUS['last_error']}\n"
        ).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_HEAD(self) -> None:
        self.send_response(200)
        self.end_headers()

    def log_message(self, format: str, *args) -> None:
        return


if __name__ == "__main__":
    worker = threading.Thread(target=run_bot_loop, daemon=True)
    worker.start()
    server = ThreadingHTTPServer(("0.0.0.0", PORT), StatusHandler)
    print(f"HTTP durum sunucusu port {PORT} uzerinde acildi.", flush=True)
    server.serve_forever()
