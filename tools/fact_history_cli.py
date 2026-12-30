#!/usr/bin/env python3
"""Optional English CLI for the unchanged fact-history paper implementation."""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "code"))
import fact_history as fh  # noqa: E402


def _fmt(f: dict, lang: str = "ru") -> str:
    def msg(ru: str, en: str) -> str:
        return en if lang == "en" else ru

    end = f["invalid_at"][:10] if f["invalid_at"] else msg("сейчас", "now")
    if f["invalid_at"] and not f.get("closed_by") and f["expired_at"] is None:
        end += msg(" (кончился сам, замены нет)", " (ended without replacement)")
    s = f"[{f['id']}] {f['valid_at'][:10]} → {end}: {f['value']}"
    s += f"\n    {msg('почему', 'reason')}: {f.get('reason') or '-'}"
    if f.get("source"):
        s += f" · {msg('источник', 'source')}: {f['source']}"
    s += f"\n    {msg('записал', 'recorded by')}: {f.get('node')} {f.get('recorded_at', '')[:16]}"
    if f.get("close_reason") and f["invalid_at"]:
        s += f"\n    {msg('закрыт фактом', 'closed by fact')} {f.get('closed_by')}: {f['close_reason']}"
    if f["expired_at"]:
        s += f"\n    ⛔ {msg('ОТОЗВАН', 'RETRACTED')} {f['expired_at'][:16]}: {f.get('retract_reason')}"
    return s


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root", help="папка хранилища (по умолчанию волт/00-System/_fact-history)")
    ap.add_argument("--actor", default="session")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--lang", choices=("ru", "en"), default="ru",
                    help="Language of human-readable output (default: ru)")
    sp = ap.add_subparsers(dest="cmd", required=True)
    a = sp.add_parser("assert"); a.add_argument("subject"); a.add_argument("attribute"); a.add_argument("value")
    a.add_argument("--valid-at"); a.add_argument("--reason", required=True); a.add_argument("--source")
    a.add_argument("--multi", action="store_true")
    a.add_argument("--until", help="известная дата конца без замены (бронь до 30.10); как invalid_at у Graphiti")
    r = sp.add_parser("retract"); r.add_argument("id"); r.add_argument("--reason", required=True)
    n = sp.add_parser("now"); n.add_argument("subject"); n.add_argument("attribute", nargs="?")
    h = sp.add_parser("history"); h.add_argument("subject"); h.add_argument("attribute")
    o = sp.add_parser("asof"); o.add_argument("subject"); o.add_argument("attribute"); o.add_argument("date")
    o.add_argument("--known-at")
    sp.add_parser("subjects")
    args = ap.parse_args(argv)

    # JSON and its existing diagnostics are independent of the display language.
    lang = "ru" if args.json else args.lang

    def msg(ru: str, en: str) -> str:
        return en if lang == "en" else ru

    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass

    root = Path(args.root) if args.root else fh.default_root()
    if root is None:
        print(msg("fact_history: не нашёл волт (OBSIDIAN_VAULT / machine.env); дай --root",
                  "fact_history: vault not found (OBSIDIAN_VAULT / machine.env); provide --root"),
              file=sys.stderr)
        return 2
    for d in (getattr(args, "valid_at", None), getattr(args, "date", None), getattr(args, "known_at", None),
              getattr(args, "until", None)):
        try:
            fh._parse(d)
        except ValueError:
            print(msg(f"fact_history: дата {d!r} не ISO (нужно ГГГГ-ММ-ДД[THH:MM[+ZZ:ZZ]])",
                      f"fact_history: date {d!r} is not ISO (expected YYYY-MM-DD[THH:MM[+ZZ:ZZ]])"),
                  file=sys.stderr)
            return 2
    st = fh.Store(root)
    out: object = None
    rc = 0
    if args.cmd == "assert":
        fact, closes = st.assert_fact(args.subject, args.attribute, args.value, args.valid_at,
                                      args.reason, args.source, args.multi, args.actor, args.until)
        out = {"fact": fact, "closed": [c["id"] for c in closes]}
        if not args.json:
            print(msg(f"записал {fact['id']}: {args.subject}.{args.attribute} = {args.value} с {fact['valid_at'][:10]}",
                      f"recorded {fact['id']}: {args.subject}.{args.attribute} = {args.value} from {fact['valid_at'][:10]}"))
            for c in closes:
                print(msg(f"  закрыл старый {c['id']} ({c['value']}) датой {c['invalid_at'][:10]}",
                          f"  closed previous fact {c['id']} ({c['value']}) on {c['invalid_at'][:10]}"))
            if fact["invalid_at"] and fact.get("closed_by"):
                print(msg(f"  факт из прошлого: верен до {fact['invalid_at'][:10]} (дальше уже есть новее)",
                          f"  historical fact: valid until {fact['invalid_at'][:10]} (a newer fact already exists)"))
            elif fact["invalid_at"]:
                print(msg(f"  известный конец: верен до {fact['invalid_at'][:10]}",
                          f"  known end: valid until {fact['invalid_at'][:10]}"))
            out = None
    elif args.cmd == "retract":
        ok = st.retract(args.id, args.reason, args.actor)
        rc = 0 if ok else 1
        if not args.json:
            print(msg("отозван", "retracted") if ok else msg(f"нет факта {args.id}", f"fact {args.id} not found"))
        else:
            out = {"retracted": ok}
    elif args.cmd in ("now", "asof"):
        at = fh._parse(args.date) if args.cmd == "asof" else datetime.now(timezone.utc)
        known = fh._parse(getattr(args, "known_at", None))
        fs = [f for f in st.facts(known).values() if f["subject"] == args.subject
              and (args.attribute is None or f["attribute"] == args.attribute) and fh._live_at(f, at)]
        out = sorted(fs, key=lambda f: (f["attribute"], f["valid_at"]))
        if not args.json:
            print("\n".join(f"{f['attribute']}: {_fmt(f, lang)}" for f in out)
                  or msg("нет живого факта на эту дату", "no live fact on this date"))
            out = None
    elif args.cmd == "history":
        out = st.chain(args.subject, args.attribute)
        if not args.json:
            print(msg(f"история {args.subject}.{args.attribute}: {len(out)} версий",
                      f"history {args.subject}.{args.attribute}: {len(out)} versions"))
            for f in out:
                print(_fmt(f, lang))
            out = None
    elif args.cmd == "subjects":
        seen: dict[str, set] = {}
        for f in st.facts().values():
            seen.setdefault(f["subject"], set()).add(f["attribute"])
        out = {k: sorted(v) for k, v in sorted(seen.items())}
        if not args.json:
            for k, v in out.items():
                print(f"{k}: {', '.join(v)}")
            out = None
    if out is not None:
        print(json.dumps(out, ensure_ascii=False, indent=1))
    if st.bad:
        print(msg(f"⚠️ не могу судить {st.bad} из {st.lines} строк (битый JSON)",
                  f"⚠️ cannot read {st.bad} of {st.lines} lines (invalid JSON)"), file=sys.stderr)
    fh._count(args.cmd, "ok" if rc == 0 else "fail", args.actor)
    return rc


if __name__ == "__main__":
    sys.exit(main())
