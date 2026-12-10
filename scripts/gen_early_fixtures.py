# -*- coding: utf-8 -*-
"""生成早停终场夹具（early_loose / early_sooner / early_never）与邻签双槽对照。

全部按 solver/src 的 FTCS 顺序用纯 Python 复算（见 harness/early_stop.py 的 oracle），
保证 reference 剖面与 C++ 成品逐位对得上。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from harness import early_stop as es  # noqa: E402

FIX = ROOT / "data" / "fixtures"

GRID = {"nx": 16, "ny": 16, "dx": 1.0, "dy": 1.0, "alpha": 0.2, "dt": 0.1, "steps": 20}
SOURCES = [(4, 8, 0.25, "左热斑"), (11, 8, 0.18, "右热斑")]
SOURCE_TRIPLES = [(i, j, p) for i, j, p, _ in SOURCES]

# (夹具名, 残差门槛)：loose=第 5 步达标，sooner=第 2 步达标，never=窗口内从未达标。
EARLY_FIXTURES = {
    "early_loose": 0.018,
    "early_sooner": 0.0235,
    "early_never": 0.005,
}


def write_common(fdir: Path, spec: dict[str, float], sources) -> None:
    fdir.mkdir(parents=True, exist_ok=True)
    (fdir / "grid_spec.txt").write_text(
        "# 格规：二维 FTCS 显式推进\n"
        + "\n".join(f"{k} {v:g}" for k, v in spec.items())
        + "\n",
        encoding="utf-8",
    )
    (fdir / "boundary.txt").write_text(
        "# 西壁定温 1，东壁归零，南北绝热\n"
        "west fixed 1.0\neast fixed 0.0\nsouth insulate 0.0\nnorth insulate 0.0\n",
        encoding="utf-8",
    )
    (fdir / "sources.txt").write_text(
        "# i j power name\n"
        + "".join(f"{i} {j} {p:g} {n}\n" for i, j, p, n in sources)
        if sources else "# i j power name\n",
        encoding="utf-8",
    )
    (fdir / "err_cap.txt").write_text("0.001\n", encoding="utf-8")


def write_early_txt(fdir: Path, cap: float) -> None:
    (fdir / "early.txt").write_text(
        "# 提前达标门槛：逐拍最大变动量（残差）≤ resid_cap 即视为早达标\n"
        f"resid_cap {cap:g}\n",
        encoding="utf-8",
    )


def compute(fdir: Path) -> dict[str, object]:
    spec = es.parse_spec(fdir / "grid_spec.txt")
    bc = es.parse_boundary(fdir / "boundary.txt")
    src = es.parse_sources(fdir / "sources.txt")
    fields, initial = es.simulate_fields(spec, bc, src)
    residuals = es.residual_series(fields, initial)
    return {"spec": spec, "fields": fields, "residuals": residuals}


def gen_early() -> None:
    for name, cap in EARLY_FIXTURES.items():
        fdir = FIX / name
        write_common(fdir, GRID, SOURCES)
        write_early_txt(fdir, cap)
        data = compute(fdir)
        fields = data["fields"]  # type: ignore[assignment]
        residuals = data["residuals"]  # type: ignore[assignment]
        q = es.first_qual_step(residuals, cap)
        full = fields[-1]
        es.write_csv_matrix(fdir / "reference_full.csv", full)
        es.write_csv_matrix(fdir / "reference.csv", full)
        if q > 0:
            es.write_csv_matrix(fdir / "reference_short.csv", fields[q - 1])
        elif (fdir / "reference_short.csv").exists():
            (fdir / "reference_short.csv").unlink()
        (fdir / "README_SLOT.txt").write_text(
            f"fixture slot {name}: 早停终场夹具；resid_cap={cap:g}，首达步 q={q}，"
            f"steps={int(GRID['steps'])}；reference_full.csv 为满步剖面，"
            f"reference_short.csv 为达标当步剖面\n",
            encoding="utf-8",
        )
        print(f"[early] {name}: cap={cap:g} q={q} min_resid={min(residuals):.6g} "
              f"refs={'short+full' if q > 0 else 'full-only'}")


def gen_slots() -> None:
    """邻签双槽：两台格规步数不同（20 / 24），无热斑，供步数展示与截面不串互证。"""
    slot_specs = {
        "slot_a_baseline": dict(GRID, steps=20),
        "slot_b_neighbor": dict(GRID, steps=24),
    }
    for name, spec in slot_specs.items():
        fdir = FIX / name
        write_common(fdir, spec, [])
        data = compute(fdir)
        full = data["fields"][-1]  # type: ignore[index]
        es.write_csv_matrix(fdir / "reference.csv", full)
        (fdir / "README_SLOT.txt").write_text(
            f"fixture slot {name}: 邻签槽对照；steps={int(spec['steps'])}，无热斑，"
            f"reference.csv 按满步剖面生成\n",
            encoding="utf-8",
        )
        print(f"[slot] {name}: steps={int(spec['steps'])} reference.csv rows={len(full)}")


def main() -> None:
    gen_early()
    gen_slots()


if __name__ == "__main__":
    main()
