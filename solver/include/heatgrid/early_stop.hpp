#pragma once

#include "heatgrid/types.hpp"

#include <string>

namespace heatgrid {

// 早停终场听边（policy pair 10-early 的两个互斥面）。
//   Short = early_short  残差提前达标时，达标当步的场直接充当终场（短程形态）
//   Full  = early_full   即便残差早已达标，合法终场仍须跑满 steps（满步形态）
enum class EarlyFace { Short, Full };

struct EarlyGate {
  EarlyFace face{EarlyFace::Full};
  std::string face_slug{"early_full"};  // canonical slug used in markers
  std::string source{"default"};         // cli | env | file | default
  bool enabled{false};                   // 夹具是否带 early.txt（有正阀值）
  double resid_cap{0.0};                 // 残差门槛；<=0 视为未开早停
};

// 把任意面令牌规范化为两个标准 slug 之一；无法识别返回空串。
std::string canonical_early_face_token(const std::string& raw);

EarlyFace early_face_from_slug(const std::string& slug);

// 读取持久化听边文件 harness/policies/early.active 的首个有效行；不存在返回空串。
std::string read_active_early_face_file();

// 从格规文件所在目录读取 early.txt 的 resid_cap（``resid_cap <值>``）。
// 返回是否开启早停与门槛值。
void load_early_config(const std::string& spec_path, bool& enabled, double& resid_cap);

// 解析本次推进使用的听边：CLI 第 8 参 > 环境变量 > harness/policies/early.active
// > 默认 early_full（保守：保持满步纪律）。
EarlyGate evaluate_early_gate(const std::string& spec_path, const std::string& cli_override);

// 中行样点（与 harness/early_stop.py::midrow_sample 同口径）。
std::string midrow_sample_string(const Field& f);

}  // namespace heatgrid
