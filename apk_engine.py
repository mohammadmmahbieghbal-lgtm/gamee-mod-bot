"""Safe first-pass APK inspection for offline games the user owns or may modify.
This module inventories an APK and reports likely local-data/configuration candidates.
It deliberately does not patch arbitrary executable code or bypass online/server-side currency.
"""
from pathlib import Path
from zipfile import ZipFile, BadZipFile
import re

MAX_APK_BYTES = 100 * 1024 * 1024
CURRENCY_TERMS = re.compile(
    rb"coin|coins|gold|gem|gems|cash|money|currency|wallet|"
    rb"\xd8\xb3\xda\xa9\xd9\x87|\xd9\xbe\xd9\x88\xd9\x84",
    re.IGNORECASE,
)
LIKELY_NAMES = (
    "shared_prefs", "preferences", "save", "saves", "profile",
    "wallet", "currency", "playerdata", "player_data", "config",
    "globalgamemanagers", "resources.assets", "metadata",
)

def inspect_apk(path):
    apk = Path(path)
    if not apk.is_file():
        raise ValueError("فایل APK پیدا نشد.")
    size = apk.stat().st_size
    if size <= 0 or size > MAX_APK_BYTES:
        raise ValueError("حجم APK باید کمتر از 100 مگابایت باشد.")
    if apk.suffix.lower() != ".apk":
        raise ValueError("فقط فایل با پسوند .apk پذیرفته می‌شود.")

    try:
        with ZipFile(apk) as zf:
            infos = zf.infolist()
            names = [i.filename for i in infos if not i.is_dir()]
            candidates = [
                n for n in names
                if any(term in n.lower() for term in LIKELY_NAMES)
            ][:20]
            string_hits = []
            for info in infos:
                if info.is_dir() or info.file_size > 2 * 1024 * 1024:
                    continue
                name = info.filename.lower()
                if not (name.endswith((".xml", ".json", ".txt", ".ini", ".cfg", ".properties", ".yaml", ".yml"))):
                    continue
                try:
                    data = zf.read(info)
                except Exception:
                    continue
                if CURRENCY_TERMS.search(data):
                    string_hits.append(info.filename)
                    if len(string_hits) >= 20:
                        break
    except BadZipFile as exc:
        raise ValueError("این فایل ساختار APK معتبر ندارد یا خراب است.") from exc

    return {
        "size": size,
        "entries": len(names),
        "candidates": candidates,
        "string_hits": string_hits,
    }

def format_report(report):
    lines = [
        "🔎 بررسی اولیه APK انجام شد.",
        f"حجم: {report['size'] // (1024 * 1024)} مگابایت",
        f"تعداد فایل‌های داخل APK: {report['entries']}",
    ]
    if report["candidates"]:
        lines.append("\nفایل‌ها/مسیرهای قابل بررسی:")
        lines.extend("• " + x[:120] for x in report["candidates"][:8])
    else:
        lines.append("\nفایل ذخیره یا تنظیمات واضحی با نام شناخته‌شده پیدا نشد.")
    if report["string_hits"]:
        lines.append("\nفایل‌های متنی دارای واژه‌های مرتبط:")
        lines.extend("• " + x[:120] for x in report["string_hits"][:8])
    else:
        lines.append("\nدر فایل‌های متنی ساده، واژه مشخصی برای پول/سکه پیدا نشد.")
    lines.append(
        "\nاین فقط اسکن ساختار است؛ هنوز مقدار پول تغییر نکرده. "
        "برای تشخیص روش تغییر، باید همین APK و نوع موتور بازی بررسی شود."
    )
    return "\n".join(lines)
