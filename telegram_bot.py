"""Long-polling Telegram connector for the local Jo-E Craft ledger."""

import argparse
import json
import os
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from dotenv import load_dotenv

from app import proses_pesan

load_dotenv()
TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
ALLOWED_CHAT_ID = os.getenv("TELEGRAM_ALLOWED_CHAT_ID", "").strip()
API_ROOT = f"https://api.telegram.org/bot{TOKEN}"


class TelegramApiError(RuntimeError):
    pass


def call_api(method, payload=None):
    body = json.dumps(payload or {}).encode("utf-8")
    request = Request(
        f"{API_ROOT}/{method}",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=45) as response:
            result = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        raise TelegramApiError(f"Telegram API {method} returned HTTP {exc.code}.") from None
    except (URLError, TimeoutError, OSError):
        raise TelegramApiError(f"Connection to Telegram API failed during {method}.") from None
    if not result.get("ok"):
        code = result.get("error_code", "unknown")
        raise TelegramApiError(f"Telegram API {method} returned error {code}.")
    return result.get("result")


def send_message(chat_id, text):
    call_api("sendMessage", {"chat_id": chat_id, "text": text[:3900]})


def rupiah(value):
    return "Rp " + f"{int(value or 0):,}".replace(",", ".")


def summarize(rows):
    lines = []
    for row in rows:
        label = row.get("keterangan") or row.get("pesan_asli") or "Transaksi"
        status = row.get("status", "tercatat")
        lines.append(f"• {row.get('jenis', 'transaksi')} · {label} · {rupiah(row.get('nominal'))} · {status}")
    return "Tersimpan:\n" + "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="Hubungkan bot Telegram ke Catatan Transaksi Jo-E Craft.")
    parser.add_argument(
        "--discover",
        action="store_true",
        help="Cetak ID chat privat yang mengirim pesan, tanpa membaca atau menyimpan isi pesannya.",
    )
    args = parser.parse_args()

    if not TOKEN:
        raise SystemExit("Isi TELEGRAM_BOT_TOKEN di .env terlebih dahulu.")
    if not args.discover and not ALLOWED_CHAT_ID:
        raise SystemExit("Isi TELEGRAM_ALLOWED_CHAT_ID di .env, atau jalankan --discover untuk melihat ID chat privat.")

    print("Telegram bot aktif. Tekan Ctrl+C untuk berhenti.", flush=True)
    offset = None
    while True:
        try:
            query = {"timeout": 30, "allowed_updates": ["message"]}
            if offset is not None:
                query["offset"] = offset
            updates = call_api("getUpdates", query) or []
        except TelegramApiError as exc:
            print(str(exc), flush=True)
            time.sleep(3)
            continue

        for update in updates:
            update_id = int(update.get("update_id", 0))
            offset = update_id + 1
            message = update.get("message") or {}
            chat = message.get("chat") or {}
            chat_id = str(chat.get("id", ""))
            if chat.get("type") != "private":
                continue
            if args.discover:
                print(f"private_chat_id={chat_id}", flush=True)
                continue
            if chat_id != ALLOWED_CHAT_ID:
                continue

            text = (message.get("text") or "").strip()
            if not text:
                send_message(chat_id, "Kirim pesan transaksi dalam bentuk teks.")
                continue
            if text in {"/start", "/help"}:
                send_message(chat_id, "Kirim transaksi seperti: bayar upah pengrajin 430rb transfer. Pesan akan diproses dan disimpan ke catatan Jo-E Craft.")
                continue

            result, status = proses_pesan(text, telegram_update_id=update_id)
            if status == 200 and result.get("already_processed"):
                send_message(chat_id, "Pesan ini sudah diproses sebelumnya; saya tidak membuat transaksi duplikat.")
            elif status == 200:
                send_message(chat_id, summarize(result["rows"]))
            else:
                send_message(chat_id, "Belum tersimpan: " + result.get("error", "Terjadi kesalahan."))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("Telegram bot berhenti.", flush=True)
