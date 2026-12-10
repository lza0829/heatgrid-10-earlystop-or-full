#!/usr/bin/env bash
# 10-early 整笔核验：短程/满步两档换面对调、松门槛不翻脸、冷启贴边、
# 旁槽步数与截面不串、并表不宣称另一形态、ASan 访存矩阵干净。
# 退出码 0 即全条互证通过。
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PY="${PYTHON:-python3}"
export HEATGRID_ROOT="$ROOT"
exec "$PY" -I "$ROOT/harness/early_stop.py" verify
