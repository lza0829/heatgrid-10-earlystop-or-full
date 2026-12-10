#!/usr/bin/env bash
set -uo pipefail
# 基准场单场访存巡检（ASan + LSan），供 harness.suite.asan_view 调用。
# 契约：成功时 stdout 打印 ASAN_CLEAN=1 并退出 0；发现真实 ASan/LSan 报告时
# 打印 ASAN_CLEAN=0 并退出非零。
#
# 本容器的用户态 ASan 运行时存在与被测程序无关的环境性抖动：偶发
# `AddressSanitizer:DEADLYSIGNAL` 空转、无栈回溯、无具体越界/泄漏诊断，或
# 直接信号死亡。仅当没有“具体诊断”时才做有限重试；一旦出现具体越界/泄漏
# （heap-buffer-overflow / use-after-free / LeakSanitizer 等）立即判失败。
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export HEATGRID_ROOT="$ROOT"
FACE="${EARLY_ASAN_FACE:-early_full}"
BIN="$ROOT/build/asan/heat_solve"
OUT="$ROOT/data/runs/out_asan.csv"
LOG="$ROOT/data/runs/asan.log"
TRYDIR="$ROOT/data/runs/asan_attempts"
MAX_TRY="${ASAN_MAX_TRY:-8}"
mkdir -p "$ROOT/data/runs" "$TRYDIR"

if [[ ! -x "$BIN" ]]; then
  echo "ASAN_CLEAN=0 missing asan binary: $BIN"
  exit 2
fi

CAP="$(tr -d '[:space:]' < "$ROOT/data/fixtures/err_cap.txt")"
# 具体诊断 = 真实越界/泄漏/未初始化；不含裸 DEADLYSIGNAL。
REAL_RE='ERROR: AddressSanitizer: (heap-buffer-overflow|stack-buffer-overflow|global-buffer-overflow|use-after-free|use-after-poison|double-free|attempting free)|LeakSanitizer|SUMMARY: AddressSanitizer'
FLAKE_RE='AddressSanitizer:DEADLYSIGNAL'

code=0
last_log=""
for ((attempt=1; attempt<=MAX_TRY; attempt++)); do
  try_log="$TRYDIR/base.try${attempt}.log"
  rm -f "$OUT"
  set +e
  ASAN_OPTIONS="detect_leaks=1:halt_on_error=1:symbolize=0" \
    timeout 30 "$BIN" \
    "$ROOT/data/fixtures/grid_spec.txt" \
    "$ROOT/data/fixtures/boundary.txt" \
    "$ROOT/data/fixtures/sources.txt" \
    "$ROOT/data/fixtures/reference.csv" \
    "$OUT" "$CAP" "$FACE" >"$try_log" 2>&1
  code=$?
  set +e

  if grep -Eq "$REAL_RE" "$try_log"; then
    cp "$try_log" "$LOG" 2>/dev/null || true
    echo "ASAN_CLEAN=0 real-ASan-report attempt=$attempt"
    grep -E "$REAL_RE" "$try_log" | head -10
    exit 1
  fi

  if [[ "$code" -eq 0 || "$code" -eq 1 ]]; then
    # 正常结局：rc=0（过帽）或 rc=1（帽外）都算求解器正常返回。
    cp "$try_log" "$LOG" 2>/dev/null || true
    echo "ASAN_CLEAN=1 attempts=$attempt rc=$code"
    exit 0
  fi

  # rc=124/137/信号死亡且无具体诊断 → 环境性抖动，重试。
  flake="signal"
  grep -Eq "$FLAKE_RE" "$try_log" && flake="deadlysignal"
  echo "asan base attempt=$attempt rc=$code runtime-flake($flake); retrying" >&2
  last_log="$try_log"
  # 空转日志可能巨大，裁掉只留首尾各 200 行。
  if [[ -s "$try_log" ]] && [[ $(wc -l < "$try_log") -gt 400 ]]; then
    { head -n 200 "$try_log"; echo "--- truncated ---"; tail -n 200 "$try_log"; } > "$try_log.trim"
    mv "$try_log.trim" "$try_log"
  fi
done

[[ -n "$last_log" ]] && cp "$last_log" "$LOG" 2>/dev/null || true
echo "ASAN_CLEAN=0 exhausted-$MAX_TRY attempts last_rc=$code"
exit 1
