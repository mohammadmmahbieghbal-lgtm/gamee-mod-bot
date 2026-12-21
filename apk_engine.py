"""Read-only APK/ZIP inventory for offline games the user owns or may modify."""
from pathlib import Path
from zipfile import ZipFile, BadZipFile
import re

MAX_APK_BYTES = 100 * 1024 * 1024
MAX_ZIP_TOTAL = 200 * 1024 * 1024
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

def _inspect_archive(apk):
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
            if not name.endswith((".xml", ".json", ".txt", ".ini", ".cfg", ".properties", ".yaml", ".yml")):
                continue
            try:
                data = zf.read(info)
            except Exception:
                continue
            if CURRENCY_TERMS.search(data):
                string_hits.append(info.filename)
                if len(string_hits) >= 20:
                    break
    return {
        "size": apk.stat().st_size,
        "entries": len(names),
        "candidates": candidates,
        "string_hits": string_hits,
    }

def inspect_apk(path):
    source = Path(path)
    if not source.is_file():
        raise ValueError("فایل ارسالی پیدا نشد.")
    if source.stat().st_size <= 0 or source.stat().st_size > MAX_ZIP_TOTAL:
        raise ValueError("حجم فایل باید کمتر از 200 مگابایت باشد.")

    apk = source
    extracted = None
    try:
        # If user sent a ZIP bundle, inspect the first APK inside it.
        if source.suffix.lower() == ".zip":
            with ZipFile(source) as bundle:
                apks = [
                    i for i in bundle.infolist()
                    if not i.is_dir() and i.filename.lower().endswith(".apk")
                ]
                if not apks:
                    raise ValueError("داخل ZIP هیچ فایل APK پیدا نشد.")
                if len(apks) > 1:
                    raise ValueError("داخل ZIP بیش از یک APK وجود دارد؛ لطفاً فقط یک APK را داخل ZIP قرار بده.")
                info = apks[0]
                if info.file_size <= 0 or info.file_size > MAX_APK_BYTES:
                    raise ValueError("حجم APK داخل ZIP باید کمتر از 100 مگابایت باشد.")
                if info.file_size > max(info.compress_size, 1) * 200:
                    raise ValueError("نسبت فشرده‌سازی ZIP غیرعادی است و برای امنیت باز نشد.")
                extracted = source.with_name(source.stem + "-extracted.apk")
                total = 0
                with bundle.open(info) as src, extracted.open("wb") as dst:
                    while True:
                        chunk = src.read(256 * 1024)
                        if not chunk:
                            break
                        total += len(chunk)
                        if total > MAX_APK_BYTES:
                            raise ValueError("حجم APK استخراج‌شده از حد مجاز بیشتر است.")
                        dst.write(chunk)
            apk = extracted
        elif source.suffix.lower() != ".apk":
            raise ValueError("فقط فایل APK یا ZIP حاوی یک APK پذیرفته می‌شود.")

        if apk.stat().st_size > MAX_APK_BYTES:
            raise ValueError("حجم APK باید کمتر از 100 مگابایت باشد.")
        try:
            report = _inspect_archive(apk)
        except BadZipFile as exc:
            raise ValueError("APK داخل فایل خراب است یا ساختار معتبر ندارد.") from exc
        report["source_format"] = "ZIP" if source.suffix.lower() == ".zip" else "APK"
        report["apk_name"] = apk.name
        return report
    finally:
        if extracted and extracted.exists():
            extracted.unlink()

def format_report(report):
    lines = [
        "🔎 بررسی اولیه فایل انجام شد.",
        f"نوع فایل ارسالی: {report['source_format']}",
        f"حجم APK: {report['size'] // (1024 * 1024)} مگابایت",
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
