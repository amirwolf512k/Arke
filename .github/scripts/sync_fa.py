"""Compare and re-apply Persian (fa) translations when syncing from Koimsurai/Arke.

Modes:
  snapshot <out.json>   Save all (relpath, key) -> {en, fa} pairs from current tree.
  reapply <snap.json> <report.json>
                        Re-insert `fa` from snapshot into current upstream locale YAML
                        files whenever the English text is unchanged; report new and
                        changed keys that need translation.
"""

from __future__ import annotations

import glob
import json
import os
import re
import sys

WORDS = {"y", "n", "yes", "no", "on", "off", "true", "false", "null", "~"}


def decode(val: str) -> str:
    if val.startswith("'") and val.endswith("'") and len(val) >= 2:
        return val[1:-1].replace("''", "'")
    if val.startswith('"') and val.endswith('"') and len(val) >= 2:
        inner = val[1:-1]
        out: list[str] = []
        i = 0
        while i < len(inner):
            if inner[i] == "\\":
                c = inner[i + 1]
                if c == "n":
                    out.append("\n")
                elif c == "t":
                    out.append("\t")
                elif c in ("\\", '"', "/"):
                    out.append(c)
                elif c == "u":
                    out.append(chr(int(inner[i + 2 : i + 6], 16)))
                    i += 4
                else:
                    raise ValueError(f"unsupported escape \\{c} in {val!r}")
                i += 2
            else:
                out.append(inner[i])
                i += 1
        return "".join(out)
    return val


def number_like(text: str) -> bool:
    if not text or not text[0].isascii() or not text[0].isdigit():
        return False
    allowed = set("0123456789abcdefABCDEFxXoOtT_.+-:")
    return all(ch in allowed for ch in text)


def encode(text: str) -> str:
    if not text:
        return '""'
    first = text[0]
    plain = (
        first.isalnum()
        and not text.endswith(" ")
        and not text.endswith(":")
        and ": " not in text
        and " #" not in text
        and not any(ch in text for ch in ('"', "'", "\\", "\n", "\t"))
        and text.lower() not in WORDS
        and not number_like(text)
    )
    if plain:
        try:
            float(text)
            plain = False
        except ValueError:
            pass
    if plain:
        return text
    out = ['"']
    for ch in text:
        if ch == '"':
            out.append('\\"')
        elif ch == "\\":
            out.append("\\\\")
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\t":
            out.append("\\t")
        else:
            out.append(ch)
    out.append('"')
    return "".join(out)


def parse_file(path: str):
    with open(path, "r", encoding="utf-8", newline="") as fh:
        raw = fh.read()
    eol = "\r\n" if "\r\n" in raw else "\n"
    lines = raw.splitlines()
    entries = []
    for i, line in enumerate(lines):
        if line.lstrip().startswith("#") or line.startswith("_version") or not line.strip():
            continue
        if line.startswith("  "):
            lang, val = line[2:].split(":", 1)
            entries[-1]["langs"].append((lang, decode(val.lstrip())))
            entries[-1]["at"].append(i)
            entries[-1]["end"] = i + 1
        elif line.endswith(":"):
            entries.append({"key": line[:-1], "langs": [], "at": [], "end": i + 1})
        else:
            raise ValueError(f"{path}:{i+1}: unexpected {line!r}")
    return lines, eol, entries


def locale_files() -> list[str]:
    return sorted(glob.glob(os.path.join("crates", "*", "locales", "*.yml")))


def cmd_snapshot(out_path: str) -> None:
    snap: dict[str, dict[str, dict[str, str]]] = {}
    for path in locale_files():
        rel = path.replace("\\", "/")
        _, _, entries = parse_file(path)
        file_map: dict[str, dict[str, str]] = {}
        for e in entries:
            d = dict(e["langs"])
            if "en" in d and "fa" in d:
                file_map[e["key"]] = {"en": d["en"], "fa": d["fa"]}
        snap[rel] = file_map
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(snap, fh, ensure_ascii=False, indent=2)
    total = sum(len(v) for v in snap.values())
    print(f"Snapshot saved: {total} keys across {len(snap)} files -> {out_path}")


def cmd_reapply(snap_path: str, report_path: str) -> None:
    with open(snap_path, "r", encoding="utf-8") as fh:
        snap: dict[str, dict[str, dict[str, str]]] = json.load(fh)

    new_keys: list[dict[str, str]] = []
    changed_keys: list[dict[str, str]] = []
    reapplied = 0
    kept_upstream_fa = 0

    for path in locale_files():
        rel = path.replace("\\", "/")
        lines, eol, entries = parse_file(path)
        prev = snap.get(rel, {})
        edits: list[tuple[str, int, str]] = []

        for e in entries:
            key = e["key"]
            d = dict(e["langs"])
            en = d.get("en", "")
            # Upstream itself now ships Persian for this key
            if "fa" in d:
                kept_upstream_fa += 1
                continue
            old = prev.get(key)
            if old is None:
                new_keys.append({"file": rel, "key": key, "en": en})
                continue
            if old["en"] != en:
                changed_keys.append(
                    {"file": rel, "key": key, "old_en": old["en"], "new_en": en, "old_fa": old["fa"]}
                )
                continue
            edits.append(("insert", e["end"], f"  fa: {encode(old['fa'])}"))
            reapplied += 1

        for _, idx, new_line in sorted(edits, key=lambda x: x[1], reverse=True):
            lines.insert(idx, new_line)

        with open(path, "w", encoding="utf-8", newline="") as fh:
            fh.write(eol.join(lines) + eol)

    report = {
        "reapplied": reapplied,
        "kept_upstream_fa": kept_upstream_fa,
        "new_keys": new_keys,
        "changed_keys": changed_keys,
        "needs_translation": len(new_keys) + len(changed_keys),
    }
    with open(report_path, "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)

    print(
        f"Reapplied: {reapplied}, upstream_fa: {kept_upstream_fa}, "
        f"new: {len(new_keys)}, changed: {len(changed_keys)}"
    )


def main() -> None:
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    cmd = sys.argv[1]
    if cmd == "snapshot" and len(sys.argv) == 3:
        cmd_snapshot(sys.argv[2])
    elif cmd == "reapply" and len(sys.argv) == 4:
        cmd_reapply(sys.argv[2], sys.argv[3])
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
