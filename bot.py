import html
import os
import re
import sys
from datetime import date, datetime, timedelta, timezone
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
# Opsiyonel: GitHub Secrets'a CITY_FILTER ekleyip "istanbul" veya "ankara" yazabilirsin. Boşsa tüm şehirleri tarar.
CITY_FILTER = os.environ.get("CITY_FILTER", "").strip()

# Şu andan itibaren 30 Nisan 2027 dahil tüm tarihleri yakalar.
# Nisan hariç olsun istersen date(2027, 3, 31) yap.
MAX_DATE = date(2027, 4, 30)
STATE_FILE = "state.txt"
TR_TZ = timezone(timedelta(hours=3))
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"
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

        # Mesajda hem İstanbul hem Ankara geçiyorsa sadece seçili şehrin satırlarına bak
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

        # GG.AA.YYYY formatındaki tarihleri yakala
        for d, m, y in re.findall(r"\b(\d{1,2})\.(\d{1,2})\.(20\d{2})\b", line):
            try:
                dt = date(int(y), int(m), int(d))
            except ValueError:
                continue
            if today < dt <= MAX_DATE:
                matched.add(dt)

    return sorted(matched)


def load_state() -> tuple[int, set[int]]:
    if not os.path.exists(STATE_FILE):
        return 0, set()
    min_id = 0
    notified = set()
    with open(STATE_FILE, "r", encoding="utf-8") as f:
        for raw in f:
            line = raw.strip()
            if line.startswith("MIN_ID:"):
                val = line.split(":", 1)[1]
                if val.isdigit():
                    min_id = int(val)
            elif line.isdigit():
                notified.add(int(line))
    return min_id, notified


def save_state(min_id: int, notified: set[int]) -> None:
    recent = sorted(notified)[-300:]
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        f.write(f"MIN_ID:{min_id}\n")
        for mid in recent:
            f.write(f"{mid}\n")


def fetch_messages(channel: str) -> list[tuple[int, str, str]]:
    url = f"https://t.me/s/{channel}"
    resp = requests.get(url, headers=HEADERS, timeout=20)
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
    resp = requests.post(url, json=payload, timeout=20)
    resp.raise_for_status()


def main() -> None:
    messages = fetch_messages(CHANNEL)
    if not messages:
        print(f"Hata: @{CHANNEL} kanalından mesaj okunamadı.")
        sys.exit(1)

    today = datetime.now(TR_TZ).date()
    min_id, notified = load_state()
    latest_id = messages[-1][0]

    # İlk çalışmada kurulum teyidi atar
    if min_id == 0:
        send_telegram(
            f"<b>Vize Takip Botu Aktif!</b>\n"
            f"Kanal: @{html.escape(CHANNEL)}\n"
            f"Aralık: <b>Şu andan → {MAX_DATE.strftime('%d.%m.%Y')}</b>\n"
            f"Şehir: <b>{html.escape(CITY_FILTER or 'Tümü')}</b>"
        )
        save_state(latest_id, notified)
        print(f"İlk kurulum tamamlandı. Başlangıç ID: {latest_id}")
        return

    found_alerts = []
    for msg_id, post_path, text in messages:
        if msg_id <= min_id or msg_id in notified:
            continue
        target_dates = extract_target_dates(text, today)
        if target_dates:
            found_alerts.append((msg_id, post_path, text, target_dates))

    if not found_alerts:
        print("Hedef aralıkta yeni slot yok.")
        return

    for msg_id, post_path, text, target_dates in found_alerts:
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

    save_state(max(min_id, latest_id), notified)
    print(f"{len(found_alerts)} adet erken slot bildirildi.")


if __name__ == "__main__":
    main()
