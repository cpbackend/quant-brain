#!/usr/bin/env python
"""本地 / 任意服务器直接运行每日流程的入口。

用法：
    python scripts/run_daily.py [--refresh] [--no-4h] [--no-llm]
等价于：
    python -m qbrain run [--refresh] [--no-4h] [--no-llm]
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from qbrain.__main__ import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main(["run"] + sys.argv[1:]))