"""
Compile locale/ta/LC_MESSAGES/django.po -> django.mo using polib.
Works on Windows/Linux/CI without requiring system gettext (msgfmt).
Also audits for missing or fuzzy Tamil translations when called with --check.
"""
import sys
from pathlib import Path

import polib

BASE_DIR = Path(__file__).resolve().parent.parent
PO_PATH = BASE_DIR / "locale" / "ta" / "LC_MESSAGES" / "django.po"
MO_PATH = BASE_DIR / "locale" / "ta" / "LC_MESSAGES" / "django.mo"


def main() -> int:
    check_only = "--check" in sys.argv
    if not PO_PATH.exists():
        print(f"ERROR: {PO_PATH} not found")
        return 1

    po = polib.pofile(str(PO_PATH), encoding="utf-8")
    missing = [e.msgid for e in po if not e.obsolete and not e.msgstr.strip()]
    fuzzy = [e.msgid for e in po if not e.obsolete and "fuzzy" in e.flags]

    if missing or fuzzy:
        print(f"Translation audit failed: {len(missing)} missing, {len(fuzzy)} fuzzy")
        for m in missing[:20]:
            print(f"  MISSING: {m}")
        for f in fuzzy[:20]:
            print(f"  FUZZY: {f}")
        return 1

    if not check_only:
        MO_PATH.parent.mkdir(parents=True, exist_ok=True)
        po.save_as_mofile(str(MO_PATH))
        print(f"Compiled {len(po)} Tamil entries -> {MO_PATH}")
    else:
        print(f"Audit OK: {len(po)} Tamil entries verified.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
