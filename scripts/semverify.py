#!/usr/bin/env python3
"""无 shell 依赖的语义验证入口：``python3 scripts/semverify.py [args]``。"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from persistscope.semverify.__main__ import main  # noqa: E402

if __name__ == '__main__':
    sys.exit(main())
