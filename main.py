import os, time, json, logging, threading
from pathlib import Path
import requests
from dotenv import load_dotenv

load_dotenv()
TOKEN = os.getenv("RUBIKA_TOKEN", "").strip()
ADMIN_ID = os.getenv("ADMIN_ID", "").strip()
API = f"https://botapi.rubika.ir/v3/{TOKEN}"
DATA = Path("data")
DATA.mkdir(exist_ok=True)
STATE_FILE = DATA / "state.json"
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

def load_state():
    if STATE_FILE.exists():
        try: return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except Exception: pass
    return {"offset_id": None, "users": [], "orders": {}, "next_order": 1, "waiting": {}}

state = load_state()
lock = threading.Lock()

def save():
    with lock: STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")

def api(method, payload=None):
    if not TOKEN: raise RuntimeError("RUBIKA_TOKEN در فایل .env تنظیم نشده است.")
    r = requests.post(f"{API}/{method}", json=payload or {}, timeout=40)
    r.raise_for_status(); data = r.json()
    if data.get("status") != "OK": raise RuntimeError(f"Rubika API {method}: {data}")
    return data.get("data", {})

def send(chat_id, text, keypad=None):
    # Rubika limits each message to 5000 characters and 128 lines.
    # Keep a safety margin and attach the keypad only to the final part.
    max_chars, max_lines = 4500, 110
    parts = []
    current = ""
    for line in str(text).splitlines() or [""]:
        pieces = [line[i:i + max_chars] for i in range(0, len(line), max_chars)] or [""]
        for piece in pieces:
            candidate = piece if not current else current + "\\n" + piece
            if current and (len(candidate) > max_chars or current.count("\\n") + 1 >= max_lines):
                parts.append(current)
                current = piece
            else:
                current = candidate
    if current or not parts:
        parts.append(current)
    for index, part in enumerate(parts):
        body = {"chat_id": str(chat_id), "text": part}
        if keypad and index == len(parts) - 1:
            body["chat_keypad"] = keypad
            body["chat_keypad_type"] = "New"
        api("sendMessage", body)

def keyboard(rows):
    return {"rows": [{"buttons": [{"id": key, "type": "Simple", "button_text": label} for label, key in row]} for row in rows]}

def main_menu():
    return keyboard([[("🎮 ثبت سفارش مود", "order"), ("📦 سفارش‌های من", "myorders")], [("ℹ️ راهنما", "help"), ("🧑‍💻 پشتیبانی", "support")]])

def admin_menu(): return keyboard([[("📋 سفارش‌های جدید", "admin_orders")], [("🏠 منوی اصلی", "home")]])

def new_order(chat_id):
    oid = str(state["next_order"]); state["next_order"] += 1
    state["orders"][oid] = {"user": str(chat_id), "status": "waiting_game", "game": None, "mod": None}
    state["waiting"][str(chat_id)] = {"step": "game", "order": oid}; save()
    send(chat_id, f"سفارش #{oid} ثبت شد.\nنام بازی را بفرست؛ سپس نوع تغییر را توضیح بده.", main_menu())

def handle_text(chat_id, text):
    cid = str(chat_id)
    if text.strip() == "/id":
        send(chat_id, f"آیدی عددی شما:\n{cid}")
        return
    if text in ("/start", "🏠 منوی اصلی"):
        if cid not in state["users"]: state["users"].append(cid); save()
        send(chat_id, "سلام! 🎮\nبه Gamee Mod خوش آمدی.\nبرای ثبت سفارش، گزینه زیر را بزن.", main_menu()); return
    # Chat-keypad buttons arrive as ordinary NewMessage text in Rubika.
    button_texts = {
        "🎮 ثبت سفارش مود": "order",
        "📦 سفارش‌های من": "myorders",
        "ℹ️ راهنما": "help",
        "🧑‍💻 پشتیبانی": "support",
        "🏠 منوی اصلی": "home",
        "📋 سفارش‌های جدید": "admin_orders",
    }
    if text in button_texts:
        handle_callback(chat_id, button_texts[text])
        return
    if cid == ADMIN_ID and text == "/admin": send(chat_id, "پنل مدیریت", admin_menu()); return
    if cid == ADMIN_ID and text.startswith("/rescan "):
        oid = text.split(maxsplit=1)[1].strip()
        order = state["orders"].get(oid)
        if not order or not order.get("apk_path") or not Path(order["apk_path"]).is_file():
            send(chat_id, f"فایل ذخیره‌شده برای سفارش #{oid} پیدا نشد.")
            return
        try:
            from apk_engine import inspect_apk, format_report
            report = inspect_apk(order["apk_path"])
            order["apk_report"] = report
            save()
            send(chat_id, f"گزارش دوباره سفارش #{oid}:\\n" + format_report(report), admin_menu())
        except Exception as exc:
            logging.exception("Rescan failed for order %s", oid)
            send(chat_id, f"اسکن دوباره انجام نشد: {str(exc)[:200]}")
        return
    waiting = state["waiting"].get(cid)
    if waiting:
        order = state["orders"].get(waiting.get("order"))
        if waiting["step"] == "game" and order:
            order["game"] = text; waiting["step"] = "mod"; order["status"] = "waiting_mod"; save()
            send(chat_id, "نوع تغییر موردنظرت را توضیح بده."); return
        if waiting["step"] == "mod" and order:
            order["mod"] = text; waiting["step"] = "file"; order["status"] = "waiting_file"; save()
            send(chat_id, "حالا فایل APK بازی را به‌صورت Document بفرست."); return
        if waiting["step"] == "support":
            if ADMIN_ID: send(ADMIN_ID, f"پیام پشتیبانی از {cid}:\n{text}")
            send(chat_id, "پیامت برای پشتیبانی ارسال شد. ✅", main_menu()); state["waiting"].pop(cid, None); save(); return
    send(chat_id, "از منوی زیر استفاده کن.", main_menu())

def find_nested_value(obj, wanted_keys):
    if isinstance(obj, dict):
        for key, value in obj.items():
            if key in wanted_keys and isinstance(value, str) and value:
                return value
        for value in obj.values():
            found = find_nested_value(value, wanted_keys)
            if found:
                return found
    elif isinstance(obj, list):
        for value in obj:
            found = find_nested_value(value, wanted_keys)
            if found:
                return found
    return None

def handle_file(chat_id, message):
    from apk_engine import inspect_apk, format_report, MAX_APK_BYTES, MAX_ZIP_TOTAL

    cid = str(chat_id)
    waiting = state["waiting"].get(cid)
    if not waiting or waiting.get("step") != "file":
        send(chat_id, "برای ارسال فایل، ابتدا یک سفارش جدید ثبت کن.", main_menu())
        return

    oid = waiting["order"]
    order = state["orders"][oid]
    file_id = find_nested_value(message, {"file_id"})
    file_name = find_nested_value(message, {"file_name", "name"}) or "game.apk"

    if not file_id:
        send(chat_id, "شناسه فایل از پیام دریافت نشد. لطفاً APK را دوباره به‌صورت Document بفرست.")
        logging.warning("File message did not contain file_id; keys=%s", list(message.keys()))
        return

    try:
        file_info = api("getFile", {"file_id": file_id})
        download_url = find_nested_value(file_info, {"download_url"})
        if not download_url or not download_url.startswith("https://"):
            logging.error("getFile returned unexpected data; keys=%s", list(file_info.keys()) if isinstance(file_info, dict) else type(file_info).__name__)
            raise RuntimeError("روبیکا لینک دانلود معتبر نداد. جزئیات در Console ثبت شد.")

        logging.info(
            "getFile succeeded for order=%s; response_keys=%s; file_id_suffix=%s",
            oid,
            list(file_info.keys()) if isinstance(file_info, dict) else type(file_info).__name__,
            file_id[-6:],
        )
        response = None
        json_error = None
        for attempt in range(1, 4):
            candidate = requests.get(download_url, stream=True, timeout=60)
            content_type = candidate.headers.get("content-type", "").lower()
            if "application/json" in content_type:
                body_preview = candidate.raw.read(1200, decode_content=True).decode("utf-8", errors="replace")
                candidate.close()
                json_error = body_preview[:1000]
                logging.warning(
                    "Rubika file download returned JSON (attempt %s/3): http=%s body=%s",
                    attempt, candidate.status_code, json_error
                )
                if attempt < 3:
                    time.sleep(attempt * 2)
                    continue
                raise RuntimeError(
                    "سرور دانلود روبیکا سه بار پاسخ SERVER_ERROR داد. "
                    "این خطا از سرور دانلود روبیکاست، نه از ZIP شما. "
                    "کمی بعد دوباره فایل را ارسال کن؛ اگر تکرار شد باید از مسیر جایگزین دریافت فایل استفاده کنیم."
                )
            candidate.raise_for_status()
            response = candidate
            break

        if response is None:
            raise RuntimeError("دانلود فایل از روبیکا انجام نشد.")
        declared_size = int(response.headers.get("content-length") or 0)
        is_zip_name = str(file_name).lower().endswith(".zip")
        max_download = MAX_ZIP_TOTAL if is_zip_name else MAX_APK_BYTES
        if declared_size and declared_size > max_download:
            raise ValueError(f"حجم فایل بیشتر از {max_download // (1024 * 1024)} مگابایت است.")

        upload_dir = DATA / "uploads"
        upload_dir.mkdir(parents=True, exist_ok=True)
        apk_path = upload_dir / f"order-{oid}{'.zip' if is_zip_name else '.apk'}"
        total = 0
        first_bytes = b""
        with apk_path.open("wb") as out:
            for chunk in response.iter_content(chunk_size=1024 * 256):
                if not chunk:
                    continue
                if len(first_bytes) < 16:
                    first_bytes += chunk[:16 - len(first_bytes)]
                total += len(chunk)
                if total > max_download:
                    out.close()
                    apk_path.unlink(missing_ok=True)
                    raise ValueError(f"حجم فایل بیشتر از {max_download // (1024 * 1024)} مگابایت است.")
                out.write(chunk)

        # APK and ZIP files are ZIP containers and begin with the PK signature.
        if not first_bytes.startswith(b"PK\x03\x04"):
            content_type = response.headers.get("content-type", "نامشخص")
            preview = repr(first_bytes[:12])
            apk_path.unlink(missing_ok=True)
            logging.error(
                "Rubika download is not a ZIP container: filename=%r content_type=%r bytes=%r",
                file_name, content_type, preview
            )
            raise ValueError(
                f"روبیکا فایل ZIP واقعی برنگرداند (نوع پاسخ: {content_type}). "
                "لطفاً فایل را به‌صورت Document و با پسوند .zip ارسال کن."
            )

        report = inspect_apk(apk_path)
        order["status"] = "apk_inspected"
        order["apk_name"] = Path(file_name).name
        order["apk_path"] = str(apk_path)
        order["apk_report"] = report
        state["waiting"].pop(cid, None)
        save()
        send(chat_id, format_report(report), main_menu())
        if ADMIN_ID:
            send(ADMIN_ID, f"سفارش #{oid} از کاربر {cid} اسکن شد.\nنام فایل: {Path(file_name).name}\nوضعیت: بررسی اولیه انجام شد.")
    except Exception as exc:
        logging.exception("APK download/inspection failed for order %s", oid)
        send(chat_id, f"بررسی فایل انجام نشد: {str(exc)[:250]}\nلطفاً فایل APK معتبر را دوباره بفرست.")

def handle_callback(chat_id, callback_id):
    cid, key = str(chat_id), str(callback_id)
    if key == "home": send(chat_id, "منوی اصلی", main_menu())
    elif key == "order": new_order(chat_id)
    elif key == "myorders":
        items = [(k,v) for k,v in state["orders"].items() if v["user"] == cid]
        if not items: send(chat_id, "هنوز سفارشی ثبت نکردی.", main_menu())
        else: send(chat_id, "سفارش‌های تو:\n" + "\n".join([f"#{k} | {v.get('game') or 'نامشخص'} | {v['status']}" for k,v in items]), main_menu())
    elif key == "help": send(chat_id, "۱) ثبت سفارش را بزن.\n۲) نام بازی و نوع تغییر را بنویس.\n۳) فایل APK را ارسال کن.\n۴) پس از بررسی مدیر، نتیجه اعلام می‌شود.", main_menu())
    elif key == "support":
        state["waiting"][cid] = {"step": "support"}; save(); send(chat_id, "پیامت را برای پشتیبانی بنویس.")
    elif key == "admin_orders" and cid == ADMIN_ID:
        items = [(k,v) for k,v in state["orders"].items() if v["status"] in ("file_received", "apk_inspected")]
        lines = [f"#{k} | {v.get('game')} | کاربر: {v['user']} | نوع: {v.get('mod')}" for k,v in items]
        send(chat_id, "سفارش‌های دریافتی و اسکن‌شده:\n" + ("\n".join(lines) if lines else "سفارش آماده بررسی وجود ندارد."), admin_menu())

def parse_update(update):
    """Parse Rubika Bot API updates (chat_id is on the Update object)."""
    typ = update.get("type") or update.get("update_type")

    if typ == "NewMessage":
        msg = update.get("new_message") or {}
        chat_id = update.get("chat_id")
        if not chat_id:
            logging.warning("NewMessage update has no chat_id")
            return

        txt = msg.get("text", "")
        if txt:
            handle_text(chat_id, txt)
        elif msg.get("file") or msg.get("document") or msg.get("file_id"):
            handle_file(chat_id, msg)
        else:
            logging.info("Received a non-text message")
        return

    # Rubika sends keypad/inline button interactions as ReceiveQuery.
    if typ == "ReceiveQuery":
        im = update.get("inline_message") or {}
        chat_id = update.get("chat_id") or im.get("chat_id")
        aux_data = im.get("aux_data") or {}
        button_id = aux_data.get("button_id") or im.get("button_id") or im.get("data")
        if chat_id and button_id:
            handle_callback(chat_id, button_id)
        else:
            logging.warning("ReceiveQuery update is missing chat_id or button_id")
        return

    logging.debug("Ignoring unsupported update type: %s", typ)

def run():
    logging.info("Gamee Mod starting...")
    while True:
        try:
            payload = {"limit": 100}
            if state.get("offset_id"): payload["offset_id"] = state["offset_id"]
            result = api("getUpdates", payload)
            for u in result.get("updates", []):
                try: parse_update(u)
                except Exception: logging.exception("Update handling failed")
            if result.get("next_offset_id"): state["offset_id"] = result["next_offset_id"]; save()
            if not result.get("updates"): time.sleep(1.5)
        except KeyboardInterrupt: break
        except Exception: logging.exception("Polling error"); time.sleep(5)

if __name__ == "__main__":
    if not TOKEN: raise SystemExit("ابتدا فایل .env را از روی .env.example بساز و RUBIKA_TOKEN را وارد کن.")
    run()
