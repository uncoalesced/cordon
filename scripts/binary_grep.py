# Engineered by uncoalesced

"""Print context around a string in a large binary (e.g. the bundled Claude Code executable).

usage: python scripts/binary_grep.py <binary> <term> [before] [after] [limit] [must_contain]
"""

from __future__ import annotations

import mmap
import sys


def main(argv: list[str]) -> int:
    path, term = argv[0], argv[1].encode()
    before = int(argv[2]) if len(argv) > 2 else 300
    after = int(argv[3]) if len(argv) > 3 else 300
    limit = int(argv[4]) if len(argv) > 4 else 5
    must = argv[5].encode() if len(argv) > 5 else b""
    with open(path, "rb") as handle, mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as data:
        pos = shown = 0
        seen: set[bytes] = set()
        while shown < limit:
            i = data.find(term, pos)
            if i < 0:
                break
            pos = i + 1
            chunk = data[max(0, i - before) : i + after]
            if (must and must not in chunk) or chunk in seen:
                continue
            seen.add(chunk)
            shown += 1
            text = chunk.decode("utf-8", "replace").replace("\x00", "").replace("\n", " ")
            print(f"@{i}: {text}\n-----")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
