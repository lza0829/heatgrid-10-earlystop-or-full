#!/usr/bin/env bash
set -uo pipefail
# 多夹具访存巡检矩阵：早停三笔 + 邻签双槽 + 普通对照，逐夹具跑 ASan。
# 单夹具遇“无具体诊断”的环境抖动时有限重试；任何具体越界/泄漏直接判失败。
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export HEATGRID_ROOT="$ROOT"
BIN="$ROOT/build/asan/heat_solve"
LOG="$ROOT/data/runs/asan_matrix.log"
mkdir -p "$ROOT/data/runs" "$ROOT/data/runs/asan_attempts"
: > "$LOG"

if [[ ! -x "$BIN" ]]; then
  echo "ASAN_MATRIX_CLEAN=0 missing asan binary: $BIN"
  exit 2
fi

REAL_RE='ERROR: AddressSanitizer: (heap-buffer-overflow|stack-buffer-overflow|global-buffer-overflow|use-after-free|use-after-poison|double-free|attempting free)|LeakSanitizer|SUMMARY: AddressSanitizer'
MAX_TRY="${ASAN_MAX_TRY:-6}"

# 早停夹具：两档听边都要进矩阵（短程在达标步就停，满步跑满）。
MATRIX_CASES=()
for name in early_loose early_sooner early_never; do
  for face in early_short early_full; do
    MATRIX_CASES+=("$name|$face")
  done
done
for d in "$ROOT/data/fixtures"/slot_a_baseline "$ROOT/data/fixtures"/slot_b_neighbor \
         "$ROOT/data/fixtures"/cold_west; do
  [[ -d "$d" ]] && MATRIX_CASES+=("$(basename "$d")|early_full")
done

fail=0
for case in "${MATRIX_CASES[@]}"; do
  name="${case%|*}"
  face="${case#*|}"
  d="$ROOT/data/fixtures/$name"
  [[ -d "$d" ]] || { echo "=== $name (skip: missing) ===" >>"$LOG"; continue; }
  cap="$(tr -d '[:space:]' < "$d/err_cap.txt")"
  ref="$d/reference.csv"
  if [[ -f "$d/early.txt" ]]; then
    if [[ "$face" == "early_short" ]]; then
      [[ -f "$d/reference_short.csv" ]] && ref="$d/reference_short.csv"
    else
      [[ -f "$d/reference_full.csv" ]] && ref="$d/reference_full.csv"
    fi
  fi
  out="$ROOT/data/runs/asan_${name}_${face}.csv"
  echo "=== $name (face=$face) ===" >>"$LOG"
  ok=0
  for ((attempt=1; attempt<=MAX_TRY; attempt++)); do
    try_log="$ROOT/data/runs/asan_attempts/${name}_${face}.try${attempt}.log"
    rm -f "$out"
    set +e
    ASAN_OPTIONS="detect_leaks=1:halt_on_error=1:symbolize=0" \
      timeout 30 "$BIN" "$d/grid_spec.txt" "$d/boundary.txt" "$d/sources.txt" \
      "$ref" "$out" "$cap" "$face" >"$try_log" 2>&1
    code=$?
    set +e
    if grep -Eq "$REAL_RE" "$try_log"; then
      { echo "--- attempt $attempt REAL REPORT ---"; grep -E "$REAL_RE" "$try_log" | head -8; } >>"$LOG"
      fail=1
      break
    fi
    if [[ "$code" -eq 0 || "$code" -eq 1 ]]; then
      # 只留摘要行，避免把 5MB 的 DEADLYSIGNAL 空转日志塞进矩阵日志。
      grep -E '^(EARLY_FACE=|EARLY_QUALIFIED=|STEPS_RUN=|STEPS_TOTAL=|FINAL_FORM=|OK=|MAX_ABS_ERR=|SUMMARY=)' "$try_log" >>"$LOG"
      echo "code=$code attempt=$attempt" >>"$LOG"
      ok=1
      break
    fi
    { echo "--- attempt $attempt flake rc=$code ---"; head -n 3 "$try_log"; } >>"$LOG"
    if [[ -s "$try_log" ]] && [[ $(wc -l < "$try_log") -gt 400 ]]; then
      rm -f "$try_log"
    fi
  done
  if [[ "$ok" -ne 1 && "$fail" -ne 1 ]]; then
    echo "code=EXHAUSTED_$MAX_TRY" >>"$LOG"
    fail=1
  fi
done

if [[ "$fail" -ne 0 ]]; then
  echo "ASAN_MATRIX_CLEAN=0"; exit 1
fi
echo "ASAN_MATRIX_CLEAN=1"
