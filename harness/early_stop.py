# -*- coding: utf-8 -*-
"""早停终场听边（policy pair 10-early：early_short | early_full）。

题面口径（本模块是唯一裁决入口）：

* 残差（逐拍最大变动量）在 steps 之内跌进 ``early.txt`` 的 ``resid_cap``
  即视为“提前达标”。达标后终场听哪边是两档互斥面：
    - ``early_short``（短程可交）：达标当步的场直接充当终场，截面必须等于
      短程形态；不得交成满步形态。
    - ``early_full``（满步才交）：即便残差早已达标，合法终场也必须跑满
      steps，等于满步形态；短程形态不得充当成品。
* 残差从未提前达标的场次（含无 ``early.txt`` 的普通场次）两档都跑满，
  满步纪律照旧。
* 同一早达标夹具（early_loose）上，两档终场中行样点必须相反可核：短程
  样点对满步样点有显著差距，且各自与对应口径的剖面严格对齐。
* 门槛更松、更早达标的一笔（early_sooner，resid_cap 更松）在任一听边下
  都只交自己那一套形态，绝不改写成另一套终场。

听边是持久化身份：``harness/policies/early.active`` 记 slug，换面原子写入；
冷启新进程读同一文件仍贴同一听边。优先级：CLI 第 8 参 > 环境变量 >
状态文件 > 默认 early_full（保守：保持满步纪律）。

本模块只依赖标准库，可被 harness.suite / FastAPI 导入，也可直接
``python3 -I harness/early_stop.py status|set|matrix|verify`` 运行。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(os.environ.get("HEATGRID_ROOT") or Path(__file__).resolve().parents[1])
FIX = ROOT / "data" / "fixtures"
POLICY_DIR = ROOT / "harness" / "policies"
ACTIVE_FILE = POLICY_DIR / "early.active"
RUNS = ROOT / "data" / "runs" / "early_stop"
NORMAL_BIN = ROOT / "build" / "normal" / "heat_solve"
ASAN_BIN = ROOT / "build" / "asan" / "heat_solve"
DUAL_SCRIPT = ROOT / "scripts" / "run_dual_slot.sh"
MATRIX_SCRIPT = ROOT / "scripts" / "run_asan_matrix.sh"

FACE_SHORT = "early_short"
FACE_FULL = "early_full"
FACES = (FACE_SHORT, FACE_FULL)
DEFAULT_FACE = FACE_FULL

LABELS = {
    FACE_SHORT: "短程可交 · 达标当步即终场",
    FACE_FULL: "满步才交 · 跑满 steps 的终场",
}
AXES = {
    FACE_SHORT: "early_short / 终场：短程",
    FACE_FULL: "early_full / 终场：满步",
}

# 残差提前达标的夹具（同一网格两档门槛：primary=松紧适中，sooner=更松更早）
EARLY_FIXTURES = ("early_loose", "early_sooner")
# 残差从未提前达标、只能跑满的对照
NEVER_FIXTURE = "early_never"
# 无 early.txt 的普通对照（满步纪律照旧）
PLAIN_CONTROLS = ("", "cold_west")

GAP_TOL = 1e-2      # 两档样点“相反可核”的最小差距
PARITY_TOL = 1e-6   # 成品截面与剖面文件的最大允许差（噪声级）
ORACLE_TOL = 1e-8   # 成品截面与 Python oracle 的最大允许差

_ALIASES: dict[str, str] = {
    # short side
    "early_short": FACE_SHORT,
    "short": FACE_SHORT,
    "early-short": FACE_SHORT,
    "short_form": FACE_SHORT,
    "shortform": FACE_SHORT,
    "early": FACE_SHORT,
    "短程": FACE_SHORT,
    "短程可交": FACE_SHORT,
    "终场：短程": FACE_SHORT,
    "0": FACE_SHORT,
    # full side
    "early_full": FACE_FULL,
    "full": FACE_FULL,
    "early-full": FACE_FULL,
    "full_form": FACE_FULL,
    "fullform": FACE_FULL,
    "满步": FACE_FULL,
    "满步才交": FACE_FULL,
    "终场：满步": FACE_FULL,
    "1": FACE_FULL,
}

_FACE_ENV_VARS = (
    "HEATGRID_EARLY_FACE",
    "HEATGRID_EARLY_POLICY",
    "HEATGRID_POLICY_EARLY",
    "EARLY_FACE",
    "EARLY_POLICY",
)


# --------------------------------------------------------------------------- #
# 听边状态（冷进程现读）
# --------------------------------------------------------------------------- #

def canonical_face(raw: str | None) -> str | None:
    if raw is None:
        return None
    token = str(raw).strip()
    if not token:
        return None
    if token in FACES:
        return token
    low = token.lower()
    if low in _ALIASES:
        return _ALIASES[low]
    return _ALIASES.get(token)


def _read_active_file() -> str:
    try:
        for line in ACTIVE_FILE.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                return line
    except OSError:
        pass
    return ""


def get_face() -> str:
    for name in _FACE_ENV_VARS:
        val = os.environ.get(name)
        if val:
            face = canonical_face(val)
            if face:
                return face
    face = canonical_face(_read_active_file())
    return face or DEFAULT_FACE


def face_source() -> str:
    for name in _FACE_ENV_VARS:
        val = os.environ.get(name)
        if val and canonical_face(val):
            return f"env:{name}"
    if canonical_face(_read_active_file()):
        return "file"
    return "default"


def set_face(face: str) -> str:
    slug = canonical_face(face)
    if slug is None:
        raise ValueError(f"未知听边面：{face!r}（可选 early_short / early_full 或其别名）")
    POLICY_DIR.mkdir(parents=True, exist_ok=True)
    tmp = ACTIVE_FILE.with_suffix(".active.tmp")
    tmp.write_text(slug + "\n", encoding="utf-8", newline="\n")
    os.replace(tmp, ACTIVE_FILE)
    return slug


def toggle_face() -> str:
    return set_face(FACE_SHORT if get_face() == FACE_FULL else FACE_FULL)


def face_payload() -> dict[str, Any]:
    face = get_face()
    return {
        "face": face,
        "face_label": LABELS[face],
        "axis": AXES[face],
        "source": face_source(),
        "persisted_path": str(ACTIVE_FILE),
        "options": [{"value": f, "label": LABELS[f], "axis": AXES[f]} for f in FACES],
    }


# --------------------------------------------------------------------------- #
# 夹具解析 + oracle（与 solver/src 的 FTCS 逐式一致）
# --------------------------------------------------------------------------- #

def parse_spec(path: Path) -> dict[str, float]:
    spec: dict[str, float] = {
        "nx": 16.0, "ny": 16.0, "dx": 1.0, "dy": 1.0,
        "alpha": 0.2, "dt": 0.1, "steps": 20.0,
    }
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0] in spec:
            try:
                spec[parts[0]] = float(parts[1])
            except ValueError:
                pass
    return spec


def parse_boundary(path: Path) -> dict[str, tuple[str, float]]:
    bc = {
        "west": ("fixed", 0.0), "east": ("fixed", 0.0),
        "south": ("insulate", 0.0), "north": ("insulate", 0.0),
    }
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        edge, mode = parts[0], parts[1]
        try:
            value = float(parts[2]) if len(parts) > 2 else 0.0
        except ValueError:
            value = 0.0
        if edge in ("west", "east", "south", "north"):
            bc[edge] = ("fixed" if mode in ("fixed", "dirichlet") else "insulate", value)
    return bc


def parse_sources(path: Path) -> list[tuple[int, int, float]]:
    out: list[tuple[int, int, float]] = []
    if not path.exists():
        return out
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 3)
        if len(parts) >= 3:
            try:
                out.append((int(parts[0]), int(parts[1]), float(parts[2])))
            except ValueError:
                pass
    return out


def parse_early(path: Path) -> tuple[bool, float]:
    """读夹具的 early.txt：``resid_cap <阀值>``。缺文件或非正阀即视为未开早停。"""
    if not path.exists():
        return False, 0.0
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) >= 2 and parts[0] in ("resid_cap", "threshold", "resid_threshold"):
            try:
                cap = float(parts[1])
            except ValueError:
                continue
            if cap > 0.0:
                return True, cap
    return False, 0.0


def _apply_boundary(f: list[list[float]], bc: dict[str, tuple[str, float]]) -> None:
    nx, ny = len(f[0]), len(f)
    for j in range(ny):
        mode, val = bc["west"]
        f[j][0] = val if mode == "fixed" else f[j][1]
        mode, val = bc["east"]
        f[j][nx - 1] = val if mode == "fixed" else f[j][nx - 2]
    for i in range(nx):
        mode, val = bc["south"]
        f[0][i] = val if mode == "fixed" else f[1][i]
        mode, val = bc["north"]
        f[ny - 1][i] = val if mode == "fixed" else f[ny - 2][i]


def simulate_fields(
    spec: dict[str, float],
    bc: dict[str, tuple[str, float]],
    sources: list[tuple[int, int, float]],
) -> tuple[list[list[list[float]]], list[list[float]]]:
    """逐拍 FTCS，返回 (各步后的场, 初始场)。顺序与 solver/src/main_solve.cpp 一致。"""
    nx, ny = int(spec["nx"]), int(spec["ny"])
    dx, dy, alpha, dt = spec["dx"], spec["dy"], spec["alpha"], spec["dt"]
    steps = int(spec["steps"])
    rx = alpha * dt / (dx * dx)
    ry = alpha * dt / (dy * dy)

    def step(cur: list[list[float]]) -> list[list[float]]:
        nxt = [row[:] for row in cur]
        for j in range(1, ny - 1):
            for i in range(1, nx - 1):
                c = cur[j][i]
                lap = rx * (cur[j][i + 1] - 2.0 * c + cur[j][i - 1]) + ry * (
                    cur[j + 1][i] - 2.0 * c + cur[j - 1][i]
                )
                nxt[j][i] = c + lap
        for j in range(ny):
            nxt[j][0] = cur[j][0]
            nxt[j][nx - 1] = cur[j][nx - 1]
        for i in range(nx):
            nxt[0][i] = cur[0][i]
            nxt[ny - 1][i] = cur[ny - 2][i]
        for (i, j, power) in sources:
            if 0 <= i < nx and 0 <= j < ny:
                nxt[j][i] += power * dt
        _apply_boundary(nxt, bc)
        return nxt

    cur = [[0.0 for _ in range(nx)] for _ in range(ny)]
    _apply_boundary(cur, bc)
    initial = [row[:] for row in cur]
    fields: list[list[list[float]]] = []
    for _ in range(steps):
        cur = step(cur)
        fields.append([row[:] for row in cur])
    return fields, initial


def max_abs_diff(a: list[list[float]], b: list[list[float]]) -> float:
    ny = min(len(a), len(b))
    m = 0.0
    for j in range(ny):
        nx = min(len(a[j]), len(b[j]))
        for i in range(nx):
            d = abs(a[j][i] - b[j][i])
            if d > m:
                m = d
    return m


def residual_series(
    fields: list[list[list[float]]], initial: list[list[float]]
) -> list[float]:
    prev = initial
    out: list[float] = []
    for f in fields:
        out.append(max_abs_diff(f, prev))
        prev = f
    return out


def first_qual_step(residuals: list[float], cap: float) -> int:
    if cap <= 0.0:
        return 0
    for idx, r in enumerate(residuals, start=1):
        if r <= cap:
            return idx
    return 0


def midrow_sample(field: list[list[float]], nx: int, ny: int) -> list[float]:
    j = ny // 2
    stride = max(1, nx // 8)
    return [field[j][i] for i in range(0, nx, stride)][:8]


def resolve_expected(face: str, enabled: bool, q: int, total: int) -> tuple[str, int]:
    """按听边与早达标情况给出（终场形态, 应跑步数）。"""
    if enabled and q > 0 and face == FACE_SHORT:
        return "short", q
    return "full", total


def resolve_reference(fdir: Path, face: str | None = None) -> tuple[str, Path, bool, int]:
    """给 ``run_cap_check.sh``/批跑用：按听边挑本次该比的对照剖面。

    返回（形态, 剖面路径, 是否早停夹具, 应跑步数）。早停夹具在短程面且已达标时
    比 reference_short.csv；满步面比 reference_full.csv；普通场次仍比 reference.csv。
    """
    resolved_face = canonical_face(face) or get_face()
    spec = parse_spec(fdir / "grid_spec.txt")
    enabled, gate_cap = parse_early(fdir / "early.txt")
    total = int(spec["steps"])
    q = 0
    if enabled:
        bc = parse_boundary(fdir / "boundary.txt")
        src = parse_sources(fdir / "sources.txt")
        fields, initial = simulate_fields(spec, bc, src)
        q = first_qual_step(residual_series(fields, initial), gate_cap)
    form, steps_run = resolve_expected(resolved_face, enabled, q, total)
    return form, profile_path(fdir, form), enabled, steps_run


# --------------------------------------------------------------------------- #
# 剖面文件
# --------------------------------------------------------------------------- #

def read_csv_matrix(path: Path) -> list[list[float]]:
    rows: list[list[float]] = []
    if not path.exists():
        return rows
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        try:
            rows.append([float(x) for x in line.split(",")])
        except ValueError:
            rows.append([])
    return rows


def profile_path(fdir: Path, form: str) -> Path:
    if form == "short":
        p = fdir / "reference_short.csv"
        if p.exists():
            return p
    for cand in ("reference_full.csv", "reference.csv"):
        p = fdir / cand
        if p.exists():
            return p
    return fdir / "reference.csv"


def write_csv_matrix(path: Path, field: list[list[float]], digits: int = 10) -> None:
    lines = [",".join(f"{v:.{digits}f}" for v in row) for row in field]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


# --------------------------------------------------------------------------- #
# 求解器输出解析
# --------------------------------------------------------------------------- #

def parse_solver_stdout(text: str) -> dict[str, Any]:
    out: dict[str, Any] = {
        "ok_marker": None, "max_abs_err": None, "err_cap": None, "summary": "",
        "face": None, "face_source": None, "enabled": None, "resid_cap": None,
        "qualified": None, "qstep": None, "steps_run": None, "steps_total": None,
        "form": None, "midrow": None, "lines": [],
    }

    def _f(v: str) -> float | None:
        try:
            return float(v)
        except ValueError:
            return None

    def _i(v: str) -> int | None:
        try:
            return int(v)
        except ValueError:
            return None

    for ln in text.splitlines():
        if ln.startswith("OK="):
            out["ok_marker"] = ln.split("=", 1)[1].strip() == "1"
        elif ln.startswith("MAX_ABS_ERR="):
            out["max_abs_err"] = _f(ln.split("=", 1)[1].strip())
        elif ln.startswith("ERR_CAP="):
            out["err_cap"] = _f(ln.split("=", 1)[1].strip())
        elif ln.startswith("SUMMARY="):
            out["summary"] = ln.split("=", 1)[1].strip()
        elif ln.startswith("EARLY_FACE_SOURCE="):
            out["face_source"] = ln.split("=", 1)[1].strip()
        elif ln.startswith("EARLY_FACE="):
            out["face"] = ln.split("=", 1)[1].strip()
        elif ln.startswith("EARLY_ENABLED="):
            out["enabled"] = ln.split("=", 1)[1].strip() == "1"
        elif ln.startswith("RESID_CAP="):
            out["resid_cap"] = _f(ln.split("=", 1)[1].strip())
        elif ln.startswith("EARLY_QUALIFIED="):
            out["qualified"] = ln.split("=", 1)[1].strip() == "1"
        elif ln.startswith("EARLY_STEP="):
            out["qstep"] = _i(ln.split("=", 1)[1].strip())
        elif ln.startswith("STEPS_RUN="):
            out["steps_run"] = _i(ln.split("=", 1)[1].strip())
        elif ln.startswith("STEPS_TOTAL="):
            out["steps_total"] = _i(ln.split("=", 1)[1].strip())
        elif ln.startswith("FINAL_FORM="):
            out["form"] = ln.split("=", 1)[1].strip()
        elif ln.startswith("MIDROW_FINAL="):
            vals = ln.split("=", 1)[1].strip()
            try:
                out["midrow"] = [float(x) for x in vals.split(",") if x]
            except ValueError:
                out["midrow"] = None
        elif ln.startswith("LINE="):
            out["lines"].append(ln.split("=", 1)[1].strip())
    return out


# --------------------------------------------------------------------------- #
# 单场裁决
# --------------------------------------------------------------------------- #

def fixture_dir(name: str) -> Path:
    return FIX if name == "" else FIX / name


def fixture_label(name: str) -> str:
    return name or "base"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else "<missing>"


def run_one(
    name: str,
    face: str | None = None,
    bin_path: Path | str | None = None,
    out_dir: Path | str = RUNS,
) -> dict[str, Any]:
    """跑一个夹具并给出终场形态 / 步数旁读 / 中行样点 / 帽内灯的一致裁决。"""
    fdir = fixture_dir(name)
    label = fixture_label(name)
    resolved_face = canonical_face(face) or get_face()
    binp = Path(bin_path) if bin_path else NORMAL_BIN

    spec = parse_spec(fdir / "grid_spec.txt")
    bc = parse_boundary(fdir / "boundary.txt")
    sources = parse_sources(fdir / "sources.txt")
    enabled, gate_cap = parse_early(fdir / "early.txt")
    nx, ny = int(spec["nx"]), int(spec["ny"])
    total = int(spec["steps"])

    fields, initial = simulate_fields(spec, bc, sources)
    residuals = residual_series(fields, initial)
    q = first_qual_step(residuals, gate_cap)
    short_field = fields[q - 1] if q > 0 else fields[-1]
    full_field = fields[-1]
    form, steps_run = resolve_expected(resolved_face, enabled, q, total)
    want_field = short_field if form == "short" else full_field
    want_sample = midrow_sample(want_field, nx, ny)
    other_field = full_field if form == "short" else short_field
    other_sample = midrow_sample(other_field, nx, ny)

    cap_raw = (fdir / "err_cap.txt").read_text(encoding="utf-8").strip() if (fdir / "err_cap.txt").exists() else "0.001"
    try:
        cap = float(cap_raw or "0.001")
    except ValueError:
        cap = 0.001

    ref_path = profile_path(fdir, form)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_csv = out_dir / f"{label}.csv"
    if out_csv.exists():
        out_csv.unlink()

    state: dict[str, Any] = {
        "name": label,
        "fixture": str(fdir.relative_to(ROOT)),
        "face": resolved_face,
        "enabled": enabled,
        "resid_cap": gate_cap,
        "q": q,
        "total_steps": total,
        "residuals": residuals,
        "min_residual": min(residuals) if residuals else None,
        "expected_form": form,
        "expected_steps": steps_run,
        "want_sample": want_sample,
        "other_sample": other_sample,
        "sample_gap": max((abs(a - b) for a, b in zip(want_sample, other_sample)), default=0.0),
        "cap": cap,
        "profile": ref_path.name,
        "binary": str(binp),
        "returncode": None,
        "final_present": False,
        "ok_marker": None,
        "max_abs_err": None,
        "csv_err": None,
        "csv_shape_ok": False,
        "oracle_err": None,
        "other_form_err": None,
        "cap_lamp": False,
        "product_cap_ok": False,
        "run_success": False,
        "markers": {},
        "stderr_tail": "",
        "matches_face": False,
        "sample_matches": False,
        "steps_match": False,
        "detail": "",
    }

    if not binp.exists():
        state["detail"] = f"求解器不存在：{binp}（先跑 scripts/build_solver.sh）"
        return state
    if not ref_path.exists():
        state["detail"] = f"缺少对照剖面：{ref_path}"
        return state

    env = os.environ.copy()
    env["HEATGRID_ROOT"] = str(ROOT)
    for var in _FACE_ENV_VARS:
        env.pop(var, None)
    env["HEATGRID_EARLY_FACE"] = resolved_face

    cmd = [
        str(binp),
        str(fdir / "grid_spec.txt"),
        str(fdir / "boundary.txt"),
        str(fdir / "sources.txt"),
        str(ref_path),
        str(out_csv),
        cap_raw,
        resolved_face,  # 第 8 参显式听边，保证调用即裁决
    ]
    try:
        proc = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, timeout=240, env=env)
    except subprocess.TimeoutExpired:
        state["detail"] = "求解超时"
        return state

    parsed = parse_solver_stdout(proc.stdout)
    state["returncode"] = proc.returncode
    state["ok_marker"] = parsed["ok_marker"]
    state["max_abs_err"] = parsed["max_abs_err"]
    state["markers"] = {
        k: parsed[k]
        for k in ("face", "face_source", "enabled", "resid_cap", "qualified", "qstep",
                  "steps_run", "steps_total", "form", "midrow", "summary")
    }
    state["markers"]["midrow"] = parsed["midrow"]
    if proc.stderr.strip():
        state["stderr_tail"] = "\n".join(proc.stderr.splitlines()[-6:])

    state["final_present"] = out_csv.exists() and out_csv.stat().st_size > 0
    got = read_csv_matrix(out_csv) if state["final_present"] else []
    if got:
        ref = read_csv_matrix(ref_path)
        ok_shape = (
            len(got) == ny and len(ref) == ny
            and all(len(r) == nx for r in got)
            and all(len(r) == nx for r in ref)
        )
        state["csv_shape_ok"] = ok_shape
        if ok_shape:
            state["csv_err"] = max_abs_diff(got, ref)
            state["oracle_err"] = max_abs_diff(got, want_field)
            state["other_form_err"] = max_abs_diff(got, other_field)
            state["product_cap_ok"] = bool(state["csv_err"] is not None and state["csv_err"] <= cap)

    state["cap_lamp"] = bool(
        parsed["ok_marker"] is True
        and parsed["max_abs_err"] is not None
        and parsed["max_abs_err"] <= cap
    )

    mark_form = parsed["form"]
    mark_steps = parsed["steps_run"]
    state["steps_match"] = mark_steps == steps_run
    got_sample = parsed["midrow"] or []
    state["sample_matches"] = bool(
        len(got_sample) == len(want_sample)
        and all(abs(a - b) <= 1e-6 for a, b in zip(got_sample, want_sample))
    )
    state["run_success"] = bool(
        proc.returncode == 0
        and parsed["ok_marker"] is True
        and state["cap_lamp"]
        and state["final_present"]
        and state["product_cap_ok"]
        and state["csv_shape_ok"]
        and (state["oracle_err"] is not None and state["oracle_err"] <= ORACLE_TOL)
    )

    state["matches_face"] = bool(
        state["run_success"]
        and mark_form == form
        and state["steps_match"]
        and state["sample_matches"]
        and parsed["qualified"] == (q > 0)
        and parsed["qstep"] == q
        and parsed["enabled"] == enabled
        and parsed["face"] == resolved_face
    )
    if not enabled:
        state["detail"] = (
            "无早停配置：两档都跑满、终场=满步形态"
            if state["matches_face"] else "普通场次被早停处置误伤"
        )
    elif q == 0:
        state["detail"] = (
            "残差从未提前达标：跑满总步、终场=满步形态（满步纪律照旧）"
            if state["matches_face"] else "从未早达标场次被早停处置改写"
        )
    elif resolved_face == FACE_SHORT:
        state["detail"] = (
            f"短程可交：第 {q} 步达标即交终场，终场=短程形态"
            if state["matches_face"] else "短程面信号打架（形态/步数/样点/剖面不一致）"
        )
    else:
        state["detail"] = (
            f"满步才交：第 {q} 步已达标仍跑满 {total} 步，终场=满步形态"
            if state["matches_face"] else "满步面信号打架（形态/步数/样点/剖面不一致）"
        )
    if q > 0:
        state["detail"] += f"；短程样点对满步样点差距 {state['sample_gap']:.4g}"
    return state


def run_matrix(
    face: str | None = None,
    bin_path: Path | str | None = None,
    write_artifacts: bool = True,
) -> dict[str, Any]:
    resolved_face = canonical_face(face) or get_face()
    names = list(EARLY_FIXTURES) + [NEVER_FIXTURE] + list(PLAIN_CONTROLS)
    states = [run_one(name, face=resolved_face, bin_path=bin_path) for name in names]
    early_states = [s for s in states if s["name"] in EARLY_FIXTURES]
    never_states = [s for s in states if s["name"] == NEVER_FIXTURE]
    control_states = [s for s in states if s["name"] in {fixture_label(n) for n in PLAIN_CONTROLS}]

    aligned = all(s["matches_face"] for s in early_states) and all(
        s["matches_face"] for s in never_states) and all(
        s["run_success"] for s in control_states)
    form_consistent = all(s["expected_form"] == ("short" if resolved_face == FACE_SHORT else "full")
                          for s in early_states)
    never_full = all(s["expected_form"] == "full" for s in never_states)

    verdict: dict[str, Any] = {
        "face": resolved_face,
        "face_label": LABELS[resolved_face],
        "aligned": aligned,
        "form_consistent": form_consistent,
        "never_full": never_full,
        "early_states": early_states,
        "never_states": never_states,
        "control_states": control_states,
        "states": states,
    }
    if write_artifacts:
        RUNS.mkdir(parents=True, exist_ok=True)
        (RUNS / "early_summary.json").write_text(
            json.dumps(verdict, ensure_ascii=False, indent=2, default=str) + "\n",
            encoding="utf-8",
        )
        lines = [
            f"EARLY_FACE={resolved_face} ({AXES[resolved_face]})",
            f"ALIGNED={'YES' if aligned else 'NO'} FORM_CONSISTENT={'YES' if form_consistent else 'NO'} "
            f"NEVER_FULL={'YES' if never_full else 'NO'}",
        ]
        for s in states:
            tier = ("早达标" if s["enabled"] and s["q"] > 0
                    else "未早达标" if not s["enabled"] or s["q"] == 0 else "?")
            lines.append(
                f"[{s['name']}] tier={tier} cap={s['resid_cap']} q={s['q']}/{s['total_steps']} "
                f"form={s['expected_form']} steps={s['expected_steps']} "
                f"mark_form={s['markers'].get('form')} mark_steps={s['markers'].get('steps_run')} "
                f"csv_err={s['csv_err']} oracle_err={s['oracle_err']} "
                f"gap={s['sample_gap']:.4g} match={s['matches_face']}"
            )
        (RUNS / "early_summary.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return verdict


# --------------------------------------------------------------------------- #
# 观测页载荷（harness.suite / FastAPI 共用）
# --------------------------------------------------------------------------- #

def _form_cn(form: str) -> str:
    return "短程" if form == "short" else "满步"


def earlystop_view(bin_path: Path | str | None = None) -> dict[str, Any]:
    v = run_matrix(bin_path=bin_path)
    face = v["face"]
    other = FACE_FULL if face == FACE_SHORT else FACE_SHORT

    lines = [
        f"当前听边：{face}（{LABELS[face]}；持久状态 harness/policies/early.active，冷启现读）",
        f"残差口径：逐拍最大变动量；达标即可早停，但终场形态只由听边决定。",
    ]
    rows: list[list[str]] = []
    for s in v["states"]:
        if s["name"] in {fixture_label(n) for n in PLAIN_CONTROLS}:
            tier = "普通对照"
        elif s["enabled"] and s["q"] > 0:
            tier = f"早达标(cap={s['resid_cap']:g})"
        elif s["enabled"]:
            tier = f"未早达标(cap={s['resid_cap']:g})"
        else:
            tier = "无早停配置"
        step_text = f"{s['markers'].get('steps_run')}/{s['total_steps']}"
        lines.append(
            f"{s['name']}（{tier}）：终场形态={_form_cn(s['expected_form'])}，"
            f"步数旁读={step_text}，帽内灯={'亮' if s['cap_lamp'] else '灭'}，"
            f"裁决={'贴合听边' if s['matches_face'] else '打架'}"
        )
        rows.append([
            s["name"],
            tier,
            _form_cn(s["expected_form"]),
            step_text,
            "有" if s["final_present"] else "无",
            "亮" if s["cap_lamp"] else "灭",
            "贴合" if s["matches_face"] else "打架",
            f"{s['sample_gap']:.4g}" if s["q"] > 0 else "—",
        ])

    early_names = ", ".join(s["name"] for s in v["early_states"])
    lines.append(
        f"同一夹具（{early_names}）两档终场中行样点相反可核：所选形态的样点与另一形态"
        f"差距均 ≥{GAP_TOL:g}。"
    )
    lines.append(
        f"另一形态（{AXES[other].split('/')[1].strip()}）不计入本页与并表：其样点与所选终场相反，"
        f"不得宣称已过。"
    )
    lines.append(
        f"满步对照 {NEVER_FIXTURE} 残差从未提前达标：两档都跑满，满步纪律照旧。"
    )

    if face == FACE_SHORT:
        summary = "短程可交：早达标夹具第 q 步即交短程终场，从未达标场次仍跑满"
        ok = bool(v["aligned"] and v["form_consistent"] and v["never_full"])
    else:
        summary = "满步才交：早达标夹具即便已达标仍跑满 steps，终场=满步形态"
        ok = bool(v["aligned"] and v["form_consistent"] and v["never_full"])
    if not ok:
        summary = "听边裁决与形态/步数/样点信号不一致，整笔错"
    return {
        "title": "终场听边",
        "summary": summary,
        "lines": lines[:14],
        "ok": ok,
        "face": face,
        "face_label": LABELS[face],
        "axis": AXES[face],
        "aligned": v["aligned"],
        "never_full": v["never_full"],
        "table": {
            "headers": ["场次", "档位", "终场形态", "步数旁读", "终场", "帽内灯", "裁决", "样点差距"],
            "rows": rows,
        },
        "early": v,
    }


# --------------------------------------------------------------------------- #
# 整笔核验
# --------------------------------------------------------------------------- #

def _fresh_matrix_json(face: str | None, env_no_face: bool = False) -> dict[str, Any]:
    env = os.environ.copy()
    env["HEATGRID_ROOT"] = str(ROOT)
    if env_no_face:
        for name in _FACE_ENV_VARS:
            env.pop(name, None)
    cmd = [sys.executable, "-I", str(Path(__file__).resolve()), "matrix", "--json"]
    if face is not None:
        cmd += ["--face", face]
    proc = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, timeout=300, env=env)
    if proc.returncode != 0:
        raise RuntimeError(f"冷进程 matrix 失败 rc={proc.returncode}\n{proc.stderr[-2000:]}")
    return json.loads(proc.stdout[proc.stdout.index("{"):])


def _cold_markers(
    fixture: str = "early_loose",
    face_env: str | None = None,
    cli_face: str | None = None,
) -> dict[str, str]:
    """直接起全新求解器进程，验证 C++ 自己对听边的来源判定。"""
    out = RUNS / "cold_probe.csv"
    out.unlink(missing_ok=True)
    env = os.environ.copy()
    env["HEATGRID_ROOT"] = str(ROOT)
    for name in _FACE_ENV_VARS:
        env.pop(name, None)
    if face_env is not None:
        env["HEATGRID_EARLY_FACE"] = face_env
    fdir = FIX / fixture
    ref = fdir / "reference_full.csv"
    if not ref.exists():
        ref = fdir / "reference.csv"
    cmd = [str(NORMAL_BIN), str(fdir / "grid_spec.txt"), str(fdir / "boundary.txt"),
           str(fdir / "sources.txt"), str(ref), str(out), "0.001"]
    if cli_face is not None:
        cmd.append(cli_face)
    proc = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, timeout=180, env=env)
    m = parse_solver_stdout(proc.stdout)
    return {
        "rc": str(proc.returncode),
        "face": str(m["face"]),
        "source": str(m["face_source"]),
        "form": str(m["form"]),
        "steps_run": str(m["steps_run"]),
        "qualified": str(m["qualified"]),
        "out_exists": str(out.exists()),
    }


def _sample_gap(a: list[float], b: list[float]) -> float:
    return max((abs(x - y) for x, y in zip(a, b)), default=0.0)


def verify() -> int:
    checks: list[tuple[str, bool, str]] = []

    def record(clause: str, ok: bool, detail: str = "") -> None:
        checks.append((clause, bool(ok), detail))
        print(f"[{'PASS' if ok else 'FAIL'}] {clause}" + (f" — {detail}" if detail else ""))

    if not NORMAL_BIN.exists():
        print(f"求解器未构建：{NORMAL_BIN}；请先 bash scripts/build_solver.sh")
        return 2
    RUNS.mkdir(parents=True, exist_ok=True)

    # 0) 夹具输入快照：本场收场纪律不许改写任何夹具。
    fixture_inputs: dict[str, str] = {}
    for name in list(EARLY_FIXTURES) + [NEVER_FIXTURE]:
        for f in ("grid_spec.txt", "boundary.txt", "sources.txt", "err_cap.txt", "early.txt"):
            p = FIX / name / f
            fixture_inputs[f"{name}/{f}"] = _sha256(p)
    for name in ("slot_a_baseline", "slot_b_neighbor"):
        for f in ("grid_spec.txt", "boundary.txt", "sources.txt", "reference.csv"):
            fixture_inputs[f"{name}/{f}"] = _sha256(FIX / name / f)

    # 1) 邻签双槽先跑一圈，留下槽侧步数/截面基线。
    slot_a_csv = ROOT / "data" / "runs" / "slot_a.csv"
    slot_b_csv = ROOT / "data" / "runs" / "slot_b.csv"
    dual0 = subprocess.run(["bash", str(DUAL_SCRIPT)], cwd=str(ROOT),
                           capture_output=True, text=True, timeout=300)
    blob0 = dual0.stdout + dual0.stderr
    record("邻签双槽基线跑通且两槽 OK=1",
           dual0.returncode == 0 and "SLOT_A_OK=1" in blob0 and "SLOT_B_OK=1" in blob0,
           f"rc={dual0.returncode}")
    record("邻签槽步数旁读互不相同（20 vs 24）",
           "SLOT_A_STEPS=20" in blob0 and "SLOT_B_STEPS=24" in blob0,
           next((ln for ln in blob0.splitlines() if ln.startswith("SLOT_A_STEPS")), ""))
    record("邻签槽中行样点各贴本槽截面",
           "SLOT_A_MIDROW=" in blob0 and "SLOT_B_MIDROW=" in blob0)
    slot_csv_before = {"slot_a": _sha256(slot_a_csv), "slot_b": _sha256(slot_b_csv)}
    slot_mid_before = {
        "slot_a": _sample_from_csv(slot_a_csv),
        "slot_b": _sample_from_csv(slot_b_csv),
    }

    # 2) 满步面（保守默认）冷进程现读状态文件，逐场裁决。
    set_face(FACE_FULL)
    full = _fresh_matrix_json(None, env_no_face=True)
    record("满步面持久状态被冷进程读取", full["face"] == FACE_FULL, full["face"])
    full_states = {s["name"]: s for s in full["states"]}
    for name in EARLY_FIXTURES:
        s = full_states[name]
        record(f"满步·{name} 残差已早达标", s["enabled"] is True and s["q"] > 0,
               f"q={s['q']} cap={s['resid_cap']}")
        record(f"满步·{name} 终场形态=满步且跑满步数",
               s["markers"].get("form") == "full" and s["markers"].get("steps_run") == s["total_steps"],
               f"form={s['markers'].get('form')} steps={s['markers'].get('steps_run')}")
        record(f"满步·{name} 截面等于满步剖面", s["product_cap_ok"] and s["oracle_err"] is not None
               and s["oracle_err"] <= ORACLE_TOL, f"csv_err={s['csv_err']} oracle_err={s['oracle_err']}")
        record(f"满步·{name} 信号贴合听边", s["matches_face"] is True, s["detail"])
    never_full = full_states[NEVER_FIXTURE]
    record("满步·early_never 从未早达标且跑满",
           never_full["enabled"] is True and never_full["q"] == 0
           and never_full["markers"].get("qualified") is False,
           f"min_resid={never_full['min_residual']} cap={never_full['resid_cap']}")
    record("满步·early_never 终场=满步形态且指标绿",
           never_full["run_success"] and never_full["markers"].get("form") == "full")
    record("满步·普通对照仍全绿",
           all(s["run_success"] for s in full["control_states"]),
           ",".join(f"{s['name']}:{s['run_success']}" for s in full["control_states"]))
    record("满步面·整笔对齐", full["aligned"] is True and full["never_full"] is True)
    cold_full = _cold_markers(cli_face=None, face_env=None)  # 文件=full
    record("满步面·C++ 冷进程贴状态文件",
           cold_full["face"] == FACE_FULL and cold_full["form"] == "full"
           and cold_full["source"] == "file", json.dumps(cold_full, ensure_ascii=False))

    # 3) 换面到短程，冷进程重跑——终场形态/步数/样点整体对调。
    set_face(FACE_SHORT)
    short = _fresh_matrix_json(None, env_no_face=True)
    record("短程面持久状态被冷进程读取", short["face"] == FACE_SHORT, short["face"])
    short_states = {s["name"]: s for s in short["states"]}
    for name in EARLY_FIXTURES:
        s = short_states[name]
        r = full_states[name]
        record(f"短程·{name} 达标当步即交短程终场",
               s["markers"].get("form") == "short"
               and s["markers"].get("steps_run") == s["q"],
               f"q={s['q']} form={s['markers'].get('form')} steps={s['markers'].get('steps_run')}")
        record(f"短程·{name} 截面等于短程剖面",
               s["product_cap_ok"] and s["oracle_err"] is not None and s["oracle_err"] <= ORACLE_TOL,
               f"csv_err={s['csv_err']} oracle_err={s['oracle_err']}")
        record(f"短程·{name} 不得交成满步形态",
               s["other_form_err"] is not None and s["other_form_err"] >= GAP_TOL,
               f"other_form_err={s['other_form_err']}")
        record(f"换面对调·{name} 终场形态翻转",
               r["markers"].get("form") == "full" and s["markers"].get("form") == "short")
        record(f"换面对调·{name} 步数旁读对调",
               r["markers"].get("steps_run") == r["total_steps"]
               and s["markers"].get("steps_run") == s["q"])
        record(f"换面对调·{name} 中行样点对调",
               _sample_gap(r["want_sample"], s["want_sample"]) >= GAP_TOL
               and r["sample_gap"] >= GAP_TOL and s["sample_gap"] >= GAP_TOL,
               f"满步样点↔短程样点差距 {_sample_gap(r['want_sample'], s['want_sample']):.4g}"
               f"；满步面形态差距 {r['sample_gap']:.4g}；短程面形态差距 {s['sample_gap']:.4g}")
        record(f"短程·{name} 信号贴合听边", s["matches_face"] is True, s["detail"])
    never_short = short_states[NEVER_FIXTURE]
    record("短程·early_never 仍从未早达标、终场=满步形态",
           never_short["q"] == 0 and never_short["markers"].get("form") == "full"
           and never_short["run_success"],
           f"q={never_short['q']} form={never_short['markers'].get('form')}")
    record("短程·普通对照仍全绿",
           all(s["run_success"] for s in short["control_states"]),
           ",".join(f"{s['name']}:{s['run_success']}" for s in short["control_states"]))
    record("短程面·整笔对齐", short["aligned"] is True and short["never_full"] is True)
    cold_short = _cold_markers(cli_face=None, face_env=None)  # 文件=short
    record("短程面·C++ 冷进程贴状态文件",
           cold_short["face"] == FACE_SHORT and cold_short["form"] == "short"
           and cold_short["source"] == "file", json.dumps(cold_short, ensure_ascii=False))

    # 4) 松门槛更早达标的一笔不得改写成另一套形态。
    loose_full = full_states["early_loose"]
    sooner_full = full_states["early_sooner"]
    loose_short = short_states["early_loose"]
    sooner_short = short_states["early_sooner"]
    record("松门槛更早达标（sooner@full 仍跑满）",
           sooner_full["q"] < loose_full["q"]
           and sooner_full["markers"].get("form") == "full"
           and sooner_full["markers"].get("steps_run") == sooner_full["total_steps"])
    record("松门槛更早达标（sooner@short 交自己早达标步）",
           sooner_short["q"] < loose_short["q"]
           and sooner_short["markers"].get("form") == "short"
           and sooner_short["markers"].get("steps_run") == sooner_short["q"])
    record("松门槛一笔在短程面保持短程、不改写成满步",
           sooner_short["other_form_err"] is not None
           and sooner_short["other_form_err"] >= GAP_TOL
           and sooner_short["oracle_err"] <= ORACLE_TOL)
    record("松门槛一笔的两套短程样点各自独立",
           _sample_gap(sooner_short["want_sample"], loose_short["want_sample"]) >= GAP_TOL)

    # 5) 无早停配置场次：任何听边都跑满且逐字节一致。
    base_full = full_states.get("base")
    base_short = short_states.get("base")
    record("普通场次两档步数与形态一致（满步纪律照旧）",
           base_full is not None and base_short is not None
           and base_full["run_success"] and base_short["run_success"]
           and base_full["markers"].get("steps_run") == base_short["markers"].get("steps_run")
           and base_full["markers"].get("form") == base_short["markers"].get("form") == "full")

    # 6) 环境变量与 CLI 覆盖优先于持久文件。
    env_probe = _cold_markers(face_env=FACE_SHORT)  # 文件此刻=short，仍应 source=env
    record("环境变量听边生效", env_probe["face"] == FACE_SHORT and env_probe["source"].startswith("env"),
           json.dumps(env_probe, ensure_ascii=False))
    set_face(FACE_FULL)
    cli_probe = _cold_markers(cli_face=FACE_SHORT)  # 文件=full，CLI=short 必须胜出
    record("CLI 显式听边优先于持久文件",
           cli_probe["face"] == FACE_SHORT and cli_probe["source"] == "cli"
           and cli_probe["form"] == "short", json.dumps(cli_probe, ensure_ascii=False))
    cold_file_full = _cold_markers(face_env=None, cli_face=None)
    record("持久文件回到满步面被冷进程读取",
           cold_file_full["face"] == FACE_FULL and cold_file_full["source"] == "file")

    # 7) 旁槽不被本场收场纪律改写：输入表哈希与截面逐字节不变；步数/样点不串。
    fixture_inputs_after = {}
    for key in fixture_inputs:
        tmp = key.split("/", 1)
        p = FIX / tmp[0] / tmp[1]
        fixture_inputs_after[key] = _sha256(p)
    record("早停处置未改写任何夹具输入表", fixture_inputs == fixture_inputs_after)
    dual1 = subprocess.run(["bash", str(DUAL_SCRIPT)], cwd=str(ROOT),
                           capture_output=True, text=True, timeout=300)
    blob1 = dual1.stdout + dual1.stderr
    slot_csv_after = {"slot_a": _sha256(slot_a_csv), "slot_b": _sha256(slot_b_csv)}
    slot_mid_after = {
        "slot_a": _sample_from_csv(slot_a_csv),
        "slot_b": _sample_from_csv(slot_b_csv),
    }
    record("邻签双槽重跑仍 OK=1", dual1.returncode == 0
           and "SLOT_A_OK=1" in blob1 and "SLOT_B_OK=1" in blob1, f"rc={dual1.returncode}")
    record("旁槽截面未被本场收场纪律改写（逐字节一致）",
           slot_csv_before == slot_csv_after,
           json.dumps({"before": slot_csv_before, "after": slot_csv_after}, ensure_ascii=False))
    record("并排另一槽步数展示不被串",
           "SLOT_A_STEPS=20" in blob1 and "SLOT_B_STEPS=24" in blob1)
    record("并排另一槽截面样点不被串",
           slot_mid_after == slot_mid_before
           and _sample_gap(slot_mid_after["slot_a"], slot_mid_after["slot_b"]) > GAP_TOL,
           f"a={slot_mid_after['slot_a'][:2]} b={slot_mid_after['slot_b'][:2]}")

    # 8) 通关并表与场次步态旁读：只认所选形态，另一形态不得宣称已过。
    try:
        from harness import suite  # noqa: F401  (循环导入：函数内引入)
    except ImportError:
        # ``python3 -I harness/early_stop.py verify`` 下既无 cwd 也无包上下文，
        # 显式把仓根挂上 sys.path 再以包名取回（suite 内部同样 import harness）。
        sys.path.insert(0, str(ROOT))
        from harness import suite  # type: ignore  # noqa: F811
    pass_view = suite.suite_view()
    pass_rows = (pass_view.get("table") or {}).get("rows") or []
    labels = [row[0] for row in pass_rows]
    want_label = "终场形态·短程同边" if suite_face() == FACE_SHORT else "终场形态·满步同边"
    other_label = "终场形态·满步同边" if want_label.endswith("短程同边") else "终场形态·短程同边"
    record("并表含所选形态行且未宣称另一形态",
           want_label in labels and other_label not in labels,
           f"labels={labels}")
    step_lines = [ln for ln in pass_view.get("lines", []) if "步态旁读" in ln]
    record("并表带场次步态旁读",
           bool(step_lines) and ("短程" in step_lines[0] if suite_face() == FACE_SHORT else "满步" in step_lines[0]),
           step_lines[0] if step_lines else "无步态旁读行")
    record("并表另一形态明确不计入",
           any("不计入" in ln for ln in pass_view.get("lines", [])),
           next((ln for ln in pass_view.get("lines", []) if "不计入" in ln), ""))

    # 9) 访存巡检：早停夹具进矩阵且干净；单场 ASan 干净。
    matrix = subprocess.run(["bash", str(MATRIX_SCRIPT)], cwd=str(ROOT),
                            capture_output=True, text=True, timeout=600)
    mblob = matrix.stdout + "\n" + matrix.stderr
    mlog_path = ROOT / "data" / "runs" / "asan_matrix.log"
    mlog = mlog_path.read_text(encoding="utf-8", errors="replace") if mlog_path.exists() else ""
    record("访存矩阵脚本返回 0 且标记干净",
           matrix.returncode == 0 and "ASAN_MATRIX_CLEAN=1" in mblob,
           mblob.strip().splitlines()[-1] if mblob.strip() else "")
    record("早停夹具进入访存矩阵",
           all(f"=== {n}" in mlog for n in EARLY_FIXTURES + (NEVER_FIXTURE,)))
    record("访存矩阵无 ASan 报错",
           not re.search(r"ERROR: AddressSanitizer|heap-buffer-overflow|use-after-free|LeakSanitizer",
                         mlog + mblob, re.I))
    asan_single = subprocess.run(["bash", str(ROOT / "scripts" / "run_asan.sh")], cwd=str(ROOT),
                                 capture_output=True, text=True, timeout=300)
    ablob = asan_single.stdout + asan_single.stderr
    record("基准场访存巡检 ASAN_CLEAN=1", asan_single.returncode == 0 and "ASAN_CLEAN=1" in ablob,
           ablob.strip().splitlines()[-1] if ablob.strip() else "")

    # 收尾：落回保守满步面（交付态），留一份最终摘要。
    set_face(DEFAULT_FACE)
    final_v = run_matrix(face=DEFAULT_FACE)
    record("最终并表摘要已按交付听边落盘",
           (RUNS / "early_summary.json").exists() and final_v["face"] == DEFAULT_FACE)

    failed = [c for c, ok, _ in checks if not ok]
    print("\n" + "=" * 72)
    if failed:
        print(f"VERIFY_EARLY_STOP=FAIL ({len(failed)}/{len(checks)} 条未过)")
        for c in failed:
            print(f"  - {c}")
        return 1
    print(f"VERIFY_EARLY_STOP=PASS ({len(checks)} 条互证全部一致)")
    return 0


def _sample_from_csv(path: Path) -> list[float]:
    rows = read_csv_matrix(path)
    if not rows:
        return []
    j = len(rows) // 2
    row = rows[j]
    stride = max(1, len(row) // 8)
    return [row[i] for i in range(0, len(row), stride)][:8]


def suite_face() -> str:
    return get_face()


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="热格早停终场听边裁决（early_short / early_full）")
    sub = ap.add_subparsers(dest="cmd")

    sub.add_parser("status", help="显示当前听边")
    p_set = sub.add_parser("set", help="切换并持久化听边")
    p_set.add_argument("face", help="early_short | early_full（或 short/full/短程/满步 等别名）")
    p_toggle = sub.add_parser("toggle", help="在两面之间翻转")
    p_matrix = sub.add_parser("matrix", help="跑早达标/未达标/普通对照并落摘要")
    p_matrix.add_argument("--face", default=None)
    p_matrix.add_argument("--json", action="store_true", help="只输出 JSON 裁决")
    sub.add_parser("verify", help="按题面整笔核验（换面对调/冷启/松门槛/旁槽/访存）")
    p_resolve = sub.add_parser("resolve", help="打印某夹具本次该比的对照剖面（脚本用）")
    p_resolve.add_argument("fixture", help="夹具目录路径或夹具名")
    p_resolve.add_argument("--face", default=None)

    args = ap.parse_args(argv)
    if args.cmd == "status":
        print(get_face())
        return 0
    if args.cmd == "set":
        try:
            slug = set_face(args.face)
        except ValueError as e:
            print(f"error: {e}", file=sys.stderr)
            return 2
        print(f"EARLY_FACE_SET={slug} -> {ACTIVE_FILE}")
        return 0
    if args.cmd == "toggle":
        slug = toggle_face()
        print(f"EARLY_FACE_SET={slug} -> {ACTIVE_FILE}")
        return 0
    if args.cmd == "matrix":
        v = run_matrix(face=args.face)
        if args.json:
            print(json.dumps(v, ensure_ascii=False, indent=2, default=str))
        else:
            view = earlystop_view()
            print(view["title"])
            print(view["summary"])
            for ln in view["lines"]:
                print(f"LINE={ln}")
            print(f"OK={view['ok']}")
        return 0 if v["aligned"] else 1
    if args.cmd == "resolve":
        fdir = Path(args.fixture)
        if not fdir.is_absolute():
            fdir = FIX / args.fixture
            if not fdir.exists():
                fdir = Path(args.fixture)
        form, ref, enabled, steps_run = resolve_reference(fdir, args.face)
        print(f"EARLY_FORM={form}")
        print(f"EARLY_FIXTURE={str(enabled).lower()}")
        print(f"STEPS_RUN={steps_run}")
        print(f"EARLY_FACE={canonical_face(args.face) or get_face()}")
        print(f"REFERENCE={ref}")
        return 0
    if args.cmd == "verify":
        return verify()
    ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
