# -*- coding: utf-8 -*-
"""热格观测合取：编译求解、误差对照、内存体检，只产出可展示字段。"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import Any

from harness import early_stop

_ROOT_ENV = os.environ.get("HEATGRID_ROOT")
ROOT = Path(_ROOT_ENV) if _ROOT_ENV and Path(_ROOT_ENV).exists() else Path(__file__).resolve().parents[1]
FIX = ROOT / "data" / "fixtures"
RUNS = ROOT / "data" / "runs"
SCRIPTS = ROOT / "scripts"
BUILD = ROOT / "build"


def _read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8") if path.exists() else ""


def _err_cap() -> float:
    raw = _read_text(FIX / "err_cap.txt").strip() or "0.001"
    return float(raw)


def _early_ref() -> Path:
    """根基准场次在所选听边下该比的对照剖面（普通场次仍是 reference.csv）。"""
    form, ref, _enabled, _steps = early_stop.resolve_reference(FIX)
    return ref if ref.exists() else (FIX / "reference.csv")


def _ensure_built() -> dict[str, Any]:
    normal = BUILD / "normal" / "heat_solve"
    asan = BUILD / "asan" / "heat_solve"
    if normal.exists() and asan.exists():
        return {"ok": True, "summary": "求解器已就绪", "lines": [str(normal), str(asan)]}
    script = SCRIPTS / "build_solver.sh"
    proc = subprocess.run(
        ["bash", str(script)],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=600,
    )
    lines = [ln for ln in (proc.stdout + "\n" + proc.stderr).splitlines() if ln.strip()][-12:]
    ok = proc.returncode == 0 and normal.exists() and asan.exists()
    return {
        "ok": ok,
        "summary": "编译完成" if ok else "编译未通过",
        "lines": lines or ["无编译输出"],
    }


def _parse_solve_stdout(text: str) -> dict[str, Any]:
    ok = None
    max_err = None
    cap = None
    summary = ""
    lines: list[str] = []
    early: dict[str, Any] = {}
    for ln in text.splitlines():
        if ln.startswith("OK="):
            ok = ln.split("=", 1)[1].strip() == "1"
        elif ln.startswith("MAX_ABS_ERR="):
            try:
                max_err = float(ln.split("=", 1)[1].strip())
            except ValueError:
                pass
        elif ln.startswith("ERR_CAP="):
            try:
                cap = float(ln.split("=", 1)[1].strip())
            except ValueError:
                pass
        elif ln.startswith("SUMMARY="):
            summary = ln.split("=", 1)[1].strip()
        elif ln.startswith("EARLY_FACE="):
            early["face"] = ln.split("=", 1)[1].strip()
        elif ln.startswith("EARLY_QUALIFIED="):
            early["qualified"] = ln.split("=", 1)[1].strip() == "1"
        elif ln.startswith("EARLY_STEP="):
            early["qstep"] = int(ln.split("=", 1)[1].strip() or 0)
        elif ln.startswith("STEPS_RUN="):
            early["steps_run"] = int(ln.split("=", 1)[1].strip() or 0)
        elif ln.startswith("STEPS_TOTAL="):
            early["steps_total"] = int(ln.split("=", 1)[1].strip() or 0)
        elif ln.startswith("FINAL_FORM="):
            early["form"] = ln.split("=", 1)[1].strip()
        elif ln.startswith("LINE="):
            lines.append(ln.split("=", 1)[1].strip())
    return {
        "ok": ok,
        "max_abs_err": max_err,
        "err_cap": cap,
        "summary": summary,
        "lines": lines,
        "early": early,
    }


def run_solve(bin_path: Path | None = None) -> dict[str, Any]:
    RUNS.mkdir(parents=True, exist_ok=True)
    build = _ensure_built()
    if not build["ok"]:
        return {
            "title": "截面读数",
            "summary": "求解器未就绪，无法推进",
            "lines": build["lines"],
            "ok": False,
        }
    bin_path = bin_path or (BUILD / "normal" / "heat_solve")
    out_csv = RUNS / "out.csv"
    cap = _err_cap()
    face = early_stop.get_face()
    ref = _early_ref()
    if out_csv.exists():
        out_csv.unlink()
    proc = subprocess.run(
        [
            str(bin_path),
            str(FIX / "grid_spec.txt"),
            str(FIX / "boundary.txt"),
            str(FIX / "sources.txt"),
            str(ref),
            str(out_csv),
            str(cap),
            face,
        ],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=120,
    )
    parsed = _parse_solve_stdout(proc.stdout)
    lines = list(parsed["lines"])
    if proc.stderr.strip():
        lines.extend([ln for ln in proc.stderr.splitlines() if ln.strip()][-6:])
    if parsed["ok"] is None:
        ok = proc.returncode == 0
    else:
        ok = bool(parsed["ok"]) and proc.returncode in (0, 1)
    summary = parsed["summary"] or ("推进完成" if ok else "推进失败")
    return {
        "title": "截面读数",
        "summary": summary,
        "lines": lines
        or [
            f"退出码 {proc.returncode}",
            f"输出表 {out_csv.name}" if out_csv.exists() else "未见输出表",
        ],
        "ok": ok,
        "max_abs_err": parsed.get("max_abs_err"),
        "err_cap": parsed.get("err_cap") or cap,
        "face": face,
        "final_form": parsed["early"].get("form"),
        "steps_run": parsed["early"].get("steps_run"),
        "steps_total": parsed["early"].get("steps_total"),
        "reference": ref.name,
        "table": _profile_table(out_csv),
    }


def _profile_table(csv_path: Path) -> dict[str, Any] | None:
    if not csv_path.exists():
        return None
    rows_raw = [ln.strip() for ln in csv_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    if not rows_raw:
        return None
    # Mid-row sample for display (not a raw dump of whole field)
    mid = rows_raw[len(rows_raw) // 2].split(",")
    sample = mid[:: max(1, len(mid) // 8)][:8]
    headers = [f"列{i + 1}" for i in range(len(sample))]
    pretty = [f"{float(x):.4f}" for x in sample]
    return {"headers": headers, "rows": [pretty]}


def catalog_view() -> dict[str, Any]:
    names = [ln.strip() for ln in _read_text(FIX / "scenario_names.txt").splitlines() if ln.strip()]
    spec = _read_text(FIX / "grid_spec.txt").strip().splitlines()
    lines = names or ["基准场景"]
    lines.extend(spec[:6])
    return {
        "title": "场次装载",
        "summary": "当前装载基准热斑场次与格网尺寸",
        "lines": lines,
        "ok": True,
        "table": {
            "headers": ["项", "值"],
            "rows": [[k, v] for ln in spec if " " in ln for k, v in [ln.split(None, 1)]],
        },
    }


def error_view() -> dict[str, Any]:
    result = run_solve()
    max_err = result.get("max_abs_err")
    cap = result.get("err_cap") or _err_cap()
    ok = bool(result.get("ok")) and max_err is not None and max_err <= float(cap)
    lines = [
        f"最大绝对误差 {max_err if max_err is not None else '未知'}",
        f"误差帽 {cap}",
    ]
    lines.extend(result.get("lines") or [])
    return {
        "title": "帽内校核",
        "summary": "误差压在帽内" if ok else "误差超帽或求解未完成",
        "lines": lines[:10],
        "ok": ok,
    }


def boundary_view() -> dict[str, Any]:
    rows = []
    for ln in _read_text(FIX / "boundary.txt").splitlines():
        ln = ln.strip()
        if not ln or ln.startswith("#"):
            continue
        parts = ln.split()
        if len(parts) >= 2:
            edge, mode = parts[0], parts[1]
            val = parts[2] if len(parts) > 2 else "—"
            edge_cn = {"west": "西", "east": "东", "south": "南", "north": "北"}.get(edge, edge)
            mode_cn = {"fixed": "定值", "insulate": "绝热"}.get(mode, mode)
            rows.append([edge_cn, mode_cn, val])
    return {
        "title": "边壁设定",
        "summary": "四边壁条件已装载",
        "lines": [f"{a}边 · {b} · {c}" for a, b, c in rows],
        "ok": len(rows) >= 4,
        "table": {"headers": ["边", "方式", "值"], "rows": rows},
    }


def sources_view() -> dict[str, Any]:
    rows = []
    for ln in _read_text(FIX / "sources.txt").splitlines():
        ln = ln.strip()
        if not ln or ln.startswith("#"):
            continue
        parts = ln.split(None, 3)
        if len(parts) >= 3:
            name = parts[3] if len(parts) > 3 else "热源"
            rows.append([parts[0], parts[1], parts[2], name])
    return {
        "title": "热斑清单",
        "summary": f"已登记 {len(rows)} 处热斑" if rows else "无显式热斑",
        "lines": [f"({r[0]},{r[1]}) 功率 {r[2]} · {r[3]}" for r in rows] or ["本场次无点热斑"],
        "ok": True,
        "table": {"headers": ["列", "行", "功率", "名称"], "rows": rows} if rows else None,
    }


def asan_view() -> dict[str, Any]:
    build = _ensure_built()
    if not build["ok"]:
        return {
            "title": "访存巡检",
            "summary": "求解器未编译，无法巡检",
            "lines": build["lines"],
            "ok": False,
        }
    RUNS.mkdir(parents=True, exist_ok=True)
    log = RUNS / "asan.log"
    script = SCRIPTS / "run_asan.sh"
    proc = subprocess.run(
        ["bash", str(script)],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=180,
    )
    blob = (proc.stdout or "") + "\n" + (proc.stderr or "")
    if log.exists():
        blob += "\n" + log.read_text(encoding="utf-8", errors="replace")
    dirty = bool(
        re.search(
            r"ERROR: AddressSanitizer|heap-buffer-overflow|use-after-free|LeakSanitizer",
            blob,
            re.I,
        )
    )
    clean_mark = "ASAN_CLEAN=1" in (proc.stdout or "")
    ok = (not dirty) and (proc.returncode == 0 or clean_mark)
    lines = [ln for ln in blob.splitlines() if ln.strip()][-10:]
    if clean_mark:
        lines.append("内存体检标记：干净")
    return {
        "title": "访存巡检",
        "summary": "访存巡检通过" if ok else "访存巡检未通过",
        "lines": lines or ["无巡检输出"],
        "ok": ok,
    }


def dual_slot_view() -> dict[str, Any]:
    """邻签双槽：槽甲/槽乙各跑一圈，供对外不串互证。"""
    try:
        from harness import dual_slot as ds
    except ImportError:
        from . import dual_slot as ds  # type: ignore

    a = FIX / "slot_a_baseline"
    b = FIX / "slot_b_neighbor"
    if not a.exists() or not b.exists():
        return {
            "title": "邻签双槽",
            "summary": "双槽夹具未齐",
            "lines": [str(a), str(b)],
            "ok": False,
        }
    return ds.run_dual(a, b)


def batch_fields_view() -> dict[str, Any]:
    script = SCRIPTS / "run_batch_fields.sh"
    target = FIX / "batch_two_good_one_bad"
    proc = subprocess.run(
        ["bash", str(script), str(target)],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=600,
    )
    lines = [ln for ln in (proc.stdout + "\n" + proc.stderr).splitlines() if ln.strip()][-14:]
    return {
        "title": "多场次批跑",
        "summary": "批跑已落摘要" if proc.returncode == 0 else "批跑未完成",
        "lines": lines or ["无批跑输出"],
        "ok": proc.returncode == 0,
    }


def suite_view() -> dict[str, Any]:
    face = early_stop.get_face()
    grid = catalog_view()
    profile = run_solve()
    err = error_view()
    bc = boundary_view()
    src = sources_view()
    mem = asan_view()

    # 早停终场听边：同一早达标夹具按所选形态重跑（与截面读数同一条纪律）。
    form_label = "短程" if face == early_stop.FACE_SHORT else "满步"
    other_label = "满步" if form_label == "短程" else "短程"
    early_loose = early_stop.run_one("early_loose", face=face, out_dir=RUNS / "suite",
                                     bin_path=BUILD / "normal" / "heat_solve")
    never_full = early_stop.run_one("early_never", face=face, out_dir=RUNS / "suite",
                                    bin_path=BUILD / "normal" / "heat_solve")

    def lamp_text(v: bool | None) -> str:
        return "过关·灯亮" if v is True else ("未过·灯灭" if v is False else "未知")

    checks: list[tuple[str, bool]] = [
        ("场次装载", bool(grid.get("ok"))),
        ("截面读数", bool(profile.get("ok"))),
        ("帽内校核", bool(err.get("ok"))),
        ("边壁设定", bool(bc.get("ok"))),
        ("热斑清单", bool(src.get("ok"))),
        ("访存巡检", bool(mem.get("ok"))),
        (f"终场形态·{form_label}同边", bool(early_loose.get("matches_face"))),
        ("从未早达标·满步照旧", bool(never_full.get("matches_face"))),
    ]
    ok = all(v for _, v in checks)
    lines = [f"听边={face}（{early_stop.AXES[face]}）"]
    lines.extend(f"{name} · {'过关' if v else '未过'}" for name, v in checks)
    # 场次步态旁读：只报所选形态的实际步数，另一形态不计入、不得被宣称已过。
    lines.append(
        f"场次步态旁读：听边={form_label}，早达标夹具步数 {early_loose['markers'].get('steps_run')}"
        f"/{early_loose['total_steps']}，从未达标夹具步数 {never_full['markers'].get('steps_run')}"
        f"/{never_full['total_steps']}"
    )
    lines.append(
        f"另一套终场形态（{other_label}）不计入本并表，不得宣称已过：短程/满步两档互斥，"
        f"只认所听边这一套。"
    )
    if face == early_stop.FACE_SHORT:
        report = (
            "听边=短程可交：残差提前达标即交短程终场，截面必须等于短程形态；"
            "从未早达标的场次仍跑满步，满步纪律照旧。"
        )
        summary = "并表按短程终场裁定：各步均过关" if ok else "并表未齐，尚有未过项"
    else:
        report = (
            "听边=满步才交：即便残差早已达标，合法终场仍须跑满步；"
            "短程形态不得充当成品，从未早达标场次满步纪律照旧。"
        )
        summary = "并表按满步终场裁定：各步均过关" if ok else "并表未齐，尚有未过项"
    return {
        "title": "通关并表",
        "summary": summary,
        "lines": lines,
        "ok": ok,
        "face": face,
        "face_label": early_stop.LABELS[face],
        "final_form": form_label,
        "steps_run": early_loose.get("markers", {}).get("steps_run"),
        "table": {
            "headers": ["步骤", "结果"],
            "rows": [
                ["听边", early_stop.LABELS[face]],
                *[[n, lamp_text(v)] for n, v in checks],
            ],
        },
        "report": report,
    }


def earlystop_view() -> dict[str, Any]:
    """早停终场听边页：同一早达标夹具两档形态互斥、可换面对调。"""
    return early_stop.earlystop_view()


def earlystop_face_payload() -> dict[str, Any]:
    return early_stop.face_payload()


def set_earlystop_face(face: str | None = None, toggle: bool = False) -> dict[str, Any]:
    if toggle or face is None:
        canon = early_stop.toggle_face()
    else:
        canon = early_stop.set_face(face)
    view = earlystop_view()
    view["face"] = canon
    view["face_label"] = early_stop.LABELS[canon]
    view["axis"] = early_stop.AXES[canon]
    view["summary"] = f"听边已拨到：{early_stop.LABELS[canon]}"
    return view


def guide_view() -> dict[str, Any]:
    return {
        "title": "使用须知",
        "summary": "沿顶栏步骤从场次装载走到通关并表；页面只给结论、编号事实与表，不甩原始结构包。",
        "lines": [
            "场次装载确认尺寸与场次名",
            "截面读数看中行抽样",
            "帽内校核确认误差压在帽内",
            "边壁设定与热斑清单对照装载表",
            "访存巡检须干净",
            "终场听边确认短程/满步所选形态",
            "通关并表须全部过关",
        ],
        "ok": True,
    }
