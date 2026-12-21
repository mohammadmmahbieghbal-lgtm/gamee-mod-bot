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
    "globalgamemanagers", "resources.assets", "sharedassets",
    "global-metadata.dat", "libil2cpp.so", "assetbundles",
    "streamingassets", "persistent",
)
UNITY_MARKERS = (
    "globalgamemanagers", "resources.assets", "sharedassets",
    "global-metadata.dat", "libil2cpp.so", "assetbundles",
    "streamingassets", "data.unity3d",
)
BINARY_SCAN_LIMIT = 20 * 1024 * 1024
TOTAL_SCAN_LIMIT = 80 * 1024 * 1024
CURRENCY_CONTEXT_TERMS = re.compile(
    rb"(?i)(?:soft.?currency|hard.?currency|coin(?:s)?|gold|gem(?:s)?|"
    rb"cash|money|currency|wallet|balance|diamond(?:s)?|"
    rb"player.?data|user.?data|save.?data|"
    rb"\xd8\xb3\xda\xa9\xd9\x87|\xd9\xbe\xd9\x88\xd9\x84)"
)

PERSISTENCE_MARKERS = {
    "Unity persistentDataPath": re.compile(rb"(?i)persistentDataPath|Application\.persistentDataPath"),
    "Unity PlayerPrefs": re.compile(rb"(?i)PlayerPrefs|PlayerPrefsX"),
    "Save/load system": re.compile(rb"(?i)SaveGame|SavedGame|SaveData|LoadGame|EasySave|\bES3\b"),
    "Android preferences": re.compile(rb"(?i)SharedPreferences|shared_prefs"),
    "Database": re.compile(rb"(?i)SQLite|sqlite|\.db\b|\.sqlite\b"),
    "Serialization": re.compile(rb"(?i)BinaryFormatter|JSONUtility|JsonConvert|protobuf|MessagePack"),
    "Player profile": re.compile(rb"(?i)PlayerData|UserData|ProfileData|PlayerProfile"),
}
CURRENCY_MARKERS = re.compile(
    rb"(?i)coin|coins|gold|gem|gems|diamond|diamonds|wallet|balance|currency|"
    rb"soft.?currency|hard.?currency|cash|money"
)
SYMBOL_MARKERS = re.compile(rb"[A-Za-z_][A-Za-z0-9_]{3,}")
GENERIC_SYMBOLS = {
    "balance", "currency", "management", "message", "ageMax",
    "inventoryUnityEngine", "vectorImageManager",
}

def _symbol_category(symbol):
    name = symbol.lower().replace("_", "")
    if any(term in name for term in ("coin", "gem", "diamond", "gold", "wallet")):
        return "واحد پولی (سکه/الماس)"
    if any(term in name for term in ("inventory", "item", "consumable", "collectible")):
        return "موجودی و آیتم‌ها"
    if any(term in name for term in ("save", "load", "persist", "playerdata", "userdata", "profile")):
        return "ذخیره و پروفایل"
    if any(term in name for term in ("economy", "currency", "purchase", "reward", "shop")):
        return "اقتصاد، خرید و پاداش"
    return None

STORAGE_CONTEXT_TERMS = re.compile(
    rb"(?i)(?:PlayerPrefs|persistentDataPath|temporaryCachePath|"
    rb"SaveData|PlayerData|UserData|save.?game|load.?game|"
    rb"Application\.persistentDataPath|ES3|EasySave|"
    rb"SQLite|sqlite|SharedPreferences|BinaryFormatter)"
)

def _persistence_evidence(zf, infos):
    """Collect read-only persistence/currency clues by APK entry; not runtime save data."""
    results = []
    for info in infos:
        if info.is_dir() or info.file_size <= 0 or info.file_size > BINARY_SCAN_LIMIT:
            continue
        name = info.filename.lower()
        if not (
            any(term in name for term in UNITY_MARKERS)
            or name.endswith((".assets", ".asset", ".bytes", ".dat", ".json", ".xml", ".txt"))
        ):
            continue
        try:
            data = zf.read(info)
        except Exception:
            continue
        found = [label for label, pattern in PERSISTENCE_MARKERS.items() if pattern.search(data)]
        currency = bool(CURRENCY_MARKERS.search(data))
        if found or currency:
            score = len(found) * 2 + (3 if currency else 0)
            results.append({
                "file": info.filename,
                "score": score,
                "markers": found,
                "currency_terms": currency,
            })
    results.sort(key=lambda item: (-item["score"], item["file"]))
    return results[:20]


def _inspect_archive(apk):
    with ZipFile(apk) as zf:
        infos = zf.infolist()
        names = [i.filename for i in infos if not i.is_dir()]
        candidates = [
            n for n in names
            if any(term in n.lower() for term in LIKELY_NAMES)
        ][:30]
        unity_files = [
            n for n in names
            if any(term in n.lower() for term in UNITY_MARKERS)
        ][:30]
        config_files = [
            n for n in names
            if (
                n.lower().endswith((".json", ".xml", ".yaml", ".yml", ".manifest", ".bytes"))
                and any(term in n.lower() for term in (
                    "config", "gameplay", "streamingassets", "player",
                    "save", "data", "manifest"
                ))
            )
        ][:25]
        string_hits = []
        binary_hits = []
        currency_contexts = []
        storage_contexts = []
        symbol_evidence = []
        scanned_total = 0
        for info in infos:
            if info.is_dir() or info.file_size <= 0:
                continue
            name = info.filename.lower()
            text_file = name.endswith((
                ".xml", ".json", ".txt", ".ini", ".cfg",
                ".properties", ".yaml", ".yml"
            ))
            likely_binary = (
                any(term in name for term in UNITY_MARKERS)
                or name.endswith((".assets", ".asset", ".bytes", ".dat"))
            )
            if not text_file and not likely_binary:
                continue
            per_file_limit = 2 * 1024 * 1024 if text_file else BINARY_SCAN_LIMIT
            if info.file_size > per_file_limit:
                continue
            if scanned_total + info.file_size > TOTAL_SCAN_LIMIT:
                break
            try:
                data = zf.read(info)
            except Exception:
                continue
            scanned_total += len(data)
            if CURRENCY_TERMS.search(data):
                (string_hits if text_file else binary_hits).append(info.filename)

            if likely_binary or text_file:
                for match in SYMBOL_MARKERS.finditer(data):
                    symbol = match.group(0).decode("ascii", errors="ignore")
                    category = _symbol_category(symbol)
                    if (category and symbol not in GENERIC_SYMBOLS
                            and len(symbol_evidence) < 80):
                        symbol_evidence.append({
                            "file": info.filename,
                            "symbol": symbol[:100],
                            "category": category,
                        })
                    if len(symbol_evidence) >= 80:
                        break
                for match in STORAGE_CONTEXT_TERMS.finditer(data):
                    left = max(0, match.start() - 90)
                    right = min(len(data), match.end() + 110)
                    raw = data[left:right]
                    snippet = "".join(chr(b) if 32 <= b < 127 else " " for b in raw)
                    snippet = " ".join(snippet.split())
                    if snippet and len(storage_contexts) < 30:
                        storage_contexts.append({"file": info.filename, "text": snippet[:200]})
                    if len(storage_contexts) >= 30:
                        break
                for match in CURRENCY_CONTEXT_TERMS.finditer(data):
                    left = max(0, match.start() - 70)
                    right = min(len(data), match.end() + 90)
                    raw = data[left:right]
                    snippet = "".join(chr(b) if 32 <= b < 127 else " " for b in raw)
                    snippet = " ".join(snippet.split())
                    if snippet and len(currency_contexts) < 35:
                        currency_contexts.append({"file": info.filename, "text": snippet[:180]})
                    if len(currency_contexts) >= 35:
                        break
            if len(string_hits) + len(binary_hits) >= 30 and len(currency_contexts) >= 35 and len(storage_contexts) >= 30 and len(symbol_evidence) >= 80:
                break
        persistence_evidence = _persistence_evidence(zf, infos)
    return {
        "size": apk.stat().st_size,
        "entries": len(names),
        "candidates": candidates,
        "unity_files": unity_files,
        "config_files": config_files,
        "string_hits": string_hits[:15],
        "binary_hits": binary_hits[:15],
        "currency_contexts": currency_contexts,
        "storage_contexts": storage_contexts,
        "persistence_evidence": persistence_evidence,
        "symbol_evidence": symbol_evidence,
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
        "🔎 بررسی عمیق‌تر و فقط‌خواندنی انجام شد.",
        f"نوع فایل ارسالی: {report['source_format']}",
        f"حجم APK: {report['size'] // (1024 * 1024)} مگابایت",
        f"تعداد فایل‌های داخل APK: {report['entries']}",
    ]
    if report["unity_files"]:
        lines.append("\nفایل‌ها و بخش‌های مرتبط با Unity:")
        lines.extend("• " + x[:120] for x in report["unity_files"][:10])
    if report["candidates"]:
        lines.append("\nمسیرهای احتمالی ذخیره/تنظیمات:")
        lines.extend("• " + x[:120] for x in report["candidates"][:10])
    if report.get("config_files"):
        lines.append("\nفایل‌های پیکربندی و manifest برای بررسی:")
        lines.extend("• " + x[:120] for x in report["config_files"][:15])
    if report["string_hits"]:
        lines.append("\nواژه‌های مرتبط در فایل‌های متنی:")
        lines.extend("• " + x[:120] for x in report["string_hits"][:10])
    if report["binary_hits"]:
        lines.append("\nفایل‌های باینری که واژه‌های مرتبط در آن‌ها دیده شد:")
        lines.extend("• " + x[:120] for x in report["binary_hits"][:10])
    if report.get("currency_contexts"):
        lines.append("\nنمونه رشته‌های قابل‌خواندن اطراف واژه‌های مرتبط:")
        for item in report["currency_contexts"][:12]:
            lines.append("• " + item["file"][:75] + " — " + item["text"][:140])
    if report.get("persistence_evidence"):
        lines.append("\\nسرنخ‌های اولویت‌بندی‌شده ذخیره‌سازی (فقط رشته‌ها و نام فایل‌ها):")
        for item in report["persistence_evidence"][:12]:
            markers = ", ".join(item["markers"]) if item["markers"] else "بدون نشانگر ذخیره‌سازی"
            currency = "؛ واژه پولی هم دیده شد" if item["currency_terms"] else ""
            lines.append(f"• امتیاز {item['score']} — {item['file'][:90]} — {markers}{currency}")
    if report.get("storage_contexts"):
        lines.append("\\nسرنخ‌های ذخیره‌سازی محلی (نیازمند بررسی بیشتر):")
        for item in report["storage_contexts"][:15]:
            lines.append("• " + item["file"][:75] + " — " + item["text"][:150])
    if report.get("symbol_evidence"):
        lines.append("\\nنام‌های مرتبط، دسته‌بندی‌شده (صرفاً سرنخ):")
        groups = {}
        for item in report["symbol_evidence"]:
            groups.setdefault(item["category"], [])
            if item["symbol"] not in [entry["symbol"] for entry in groups[item["category"]]]:
                groups[item["category"]].append(item)
        for category, items in groups.items():
            lines.append("  " + category + ":")
            for item in items[:8]:
                lines.append("• " + item["symbol"][:90] + " — " + item["file"][:65])
    if not report["string_hits"] and not report["binary_hits"]:
        lines.append("\nدر محدوده اسکن‌شده واژه‌ای مرتبط با پول/سکه پیدا نشد.")
    lines.append(
        "\nاین بررسی فقط نام فایل‌ها و رشته‌های قابل‌خواندن را پیدا می‌کند؛ "
        "محل واقعی موجودی ممکن است در داده‌های خصوصی برنامه یا سرور باشد "
        "و از داخل APK به‌تنهایی قابل تعیین نباشد. هیچ مقداری تغییر داده نشده."
    )
    return "\n".join(lines)
