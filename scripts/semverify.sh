#!/usr/bin/env bash
# 稳界独立语义验证套件的可重复运行入口。
# 用法：scripts/semverify.sh [任意透传给 python3 -m persistscope.semverify 的参数]
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
exec python3 -m persistscope.semverify "$@"
