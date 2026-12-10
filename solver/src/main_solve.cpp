#include "heatgrid/boundary.hpp"
#include "heatgrid/early_stop.hpp"
#include "heatgrid/error_metric.hpp"
#include "heatgrid/grid.hpp"
#include "heatgrid/source_term.hpp"
#include "heatgrid/stepper.hpp"

#include <algorithm>
#include <cmath>
#include <cstdlib>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>

using namespace heatgrid;

static GridSpec load_spec(const std::string& path) {
  GridSpec s;
  std::ifstream in(path);
  if (!in) throw std::runtime_error("cannot open spec: " + path);
  std::string key;
  while (in >> key) {
    if (key == "nx") in >> s.nx;
    else if (key == "ny") in >> s.ny;
    else if (key == "dx") in >> s.dx;
    else if (key == "dy") in >> s.dy;
    else if (key == "alpha") in >> s.alpha;
    else if (key == "dt") in >> s.dt;
    else if (key == "steps") in >> s.steps;
  }
  return s;
}

static double step_residual(const Field& before, const Field& after) {
  double m = 0.0;
  for (std::size_t k = 0; k < after.data.size(); ++k) {
    m = std::max(m, std::abs(after.data[k] - before.data[k]));
  }
  return m;
}

int main(int argc, char** argv) {
  try {
    if (argc < 6) {
      std::cerr << "usage: heat_solve <spec> <boundary> <sources> <reference.csv> <out.csv> "
                   "[err_cap] [early_face]\n";
      return 2;
    }
    const std::string spec_path = argv[1];
    const std::string bc_path = argv[2];
    const std::string src_path = argv[3];
    const std::string ref_path = argv[4];
    const std::string out_path = argv[5];
    const double err_cap = argc >= 7 ? std::stod(argv[6]) : 1e-3;
    // 第 8 参为可选听边覆盖（early_short | early_full 及别名）；缺省走环境/状态文件。
    const std::string face_override = argc >= 8 ? std::string(argv[7]) : std::string();

    GridSpec spec = load_spec(spec_path);
    BoundarySpec bc = load_boundary(bc_path);
    auto sources = load_sources(src_path);

    const EarlyGate gate = evaluate_early_gate(spec_path, face_override);
    std::cout << "EARLY_FACE=" << gate.face_slug << "\n";
    std::cout << "EARLY_FACE_SOURCE=" << gate.source << "\n";
    std::cout << "EARLY_ENABLED=" << (gate.enabled ? 1 : 0) << "\n";
    std::cout << "RESID_CAP=" << gate.resid_cap << "\n";

    Field cur = make_uniform(spec, 0.0);
    apply_boundary(cur, bc);
    Field nxt = cur;
    Field prev = cur;  // 残差参照：上一拍场

    int qstep = 0;      // 首次残差达标步（1 起）；0 = 从未达标
    int steps_run = 0;
    const bool want_short = gate.enabled && gate.face == EarlyFace::Short;

    for (int t = 0; t < spec.steps; ++t) {
      prev = cur;
      step_explicit(cur, nxt, spec);
      apply_sources(nxt, sources, spec.dt);
      apply_boundary(nxt, bc);
      cur.data.swap(nxt.data);
      steps_run = t + 1;
      const double resid = step_residual(prev, cur);
      if (gate.enabled && qstep == 0 && resid <= gate.resid_cap) {
        qstep = steps_run;
        if (want_short) {
          // 短程可交：达标当步即交终场，后续不再推进。
          break;
        }
      }
    }

    const bool qualified = qstep > 0;
    const bool short_form = want_short && qualified;
    const std::string form = short_form ? "short" : "full";

    std::cout << "EARLY_QUALIFIED=" << (qualified ? 1 : 0) << "\n";
    std::cout << "EARLY_STEP=" << qstep << "\n";
    std::cout << "STEPS_RUN=" << steps_run << "\n";
    std::cout << "STEPS_TOTAL=" << spec.steps << "\n";
    std::cout << "FINAL_FORM=" << form << "\n";
    std::cout << "MIDROW_FINAL=" << midrow_sample_string(cur) << "\n";

    if (!gate.enabled) {
      std::cout << "LINE=本场无早停配置，按满步纪律跑满 " << spec.steps << " 步\n";
    } else if (!qualified) {
      std::cout << "LINE=残差从未跌进门槛 " << gate.resid_cap << "，只能跑满 "
                << steps_run << " 步（满步纪律照旧）\n";
    } else if (short_form) {
      std::cout << "LINE=残差第 " << qstep << " 步达标（≤" << gate.resid_cap
                << "），听边 early_short：达标当步即交短程终场\n";
    } else {
      std::cout << "LINE=残差第 " << qstep << " 步已达标（≤" << gate.resid_cap
                << "），听边 early_full：合法终场仍须跑满 " << spec.steps
                << " 步（满步形态）\n";
    }

    save_csv_field(cur, out_path);
    Field ref = load_csv_field(ref_path, spec.nx, spec.ny);
    SolveReport rep = compare_to_reference(cur, ref, err_cap);

    std::cout << "OK=" << (rep.ok ? 1 : 0) << "\n";
    std::cout << "MAX_ABS_ERR=" << rep.max_abs_err << "\n";
    std::cout << "ERR_CAP=" << rep.err_cap << "\n";
    std::cout << "SUMMARY=" << rep.summary << "\n";
    for (const auto& line : rep.lines) {
      std::cout << "LINE=" << line << "\n";
    }
    return rep.ok ? 0 : 1;
  } catch (const std::exception& e) {
    std::cerr << "error: " << e.what() << "\n";
    return 3;
  }
}
