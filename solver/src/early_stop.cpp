#include "heatgrid/early_stop.hpp"

#include <algorithm>
#include <cctype>
#include <cmath>
#include <cstdlib>
#include <fstream>
#include <iomanip>
#include <sstream>
#include <unistd.h>  // readlink

namespace heatgrid {

namespace {

std::string trim_copy(const std::string& s) {
  size_t a = 0;
  while (a < s.size() && std::isspace(static_cast<unsigned char>(s[a]))) ++a;
  size_t b = s.size();
  while (b > a && std::isspace(static_cast<unsigned char>(s[b - 1]))) --b;
  return s.substr(a, b - a);
}

bool iequals(const std::string& a, const std::string& b) {
  if (a.size() != b.size()) return false;
  for (size_t i = 0; i < a.size(); ++i) {
    if (std::tolower(static_cast<unsigned char>(a[i])) !=
        std::tolower(static_cast<unsigned char>(b[i]))) {
      return false;
    }
  }
  return true;
}

std::string first_nonempty_line(const std::string& path) {
  std::ifstream in(path);
  if (!in) return "";
  std::string line;
  while (std::getline(in, line)) {
    std::string t = trim_copy(line);
    if (t.empty() || t[0] == '#') continue;
    return t;
  }
  return "";
}

std::string exe_dir() {
  char buf[4096];
  ssize_t n = ::readlink("/proc/self/exe", buf, sizeof(buf) - 1);
  if (n <= 0) return "";
  buf[n] = '\0';
  std::string exe(buf);
  size_t slash = exe.find_last_of('/');
  return slash == std::string::npos ? "" : exe.substr(0, slash);
}

std::string dirname_of(const std::string& path) {
  size_t slash = path.find_last_of('/');
  return slash == std::string::npos ? std::string(".") : path.substr(0, slash);
}

}  // namespace

std::string canonical_early_face_token(const std::string& raw_in) {
  const std::string raw = trim_copy(raw_in);
  if (raw.empty()) return "";
  if (raw == "early_short" || iequals(raw, "short") || iequals(raw, "early-short") ||
      iequals(raw, "short_form") || iequals(raw, "shortform") || iequals(raw, "early") ||
      raw == "短程" || raw == "短程可交" || raw == "0") {
    return "early_short";
  }
  if (raw == "early_full" || iequals(raw, "full") || iequals(raw, "early-full") ||
      iequals(raw, "full_form") || iequals(raw, "fullform") ||
      raw == "满步" || raw == "满步才交" || raw == "1") {
    return "early_full";
  }
  return "";
}

EarlyFace early_face_from_slug(const std::string& slug) {
  return slug == "early_short" ? EarlyFace::Short : EarlyFace::Full;
}

void load_early_config(const std::string& spec_path, bool& enabled, double& resid_cap) {
  enabled = false;
  resid_cap = 0.0;
  const std::string path = dirname_of(spec_path) + "/early.txt";
  std::ifstream in(path);
  if (!in) return;
  std::string line;
  while (std::getline(in, line)) {
    std::string t = trim_copy(line);
    if (t.empty() || t[0] == '#') continue;
    std::stringstream ss(t);
    std::string key;
    double val = 0.0;
    if (!(ss >> key)) continue;
    if (key != "resid_cap" && key != "threshold" && key != "resid_threshold") continue;
    if (!(ss >> val)) continue;
    if (val > 0.0) {
      enabled = true;
      resid_cap = val;
      return;
    }
  }
}

std::string read_active_early_face_file() {
  const std::string rel = "harness/policies/early.active";

  if (const char* root = std::getenv("HEATGRID_ROOT"); root != nullptr && *root != '\0') {
    std::string token = first_nonempty_line(std::string(root) + "/" + rel);
    if (!token.empty()) return token;
  }

  {
    std::string token = first_nonempty_line(rel);
    if (!token.empty()) return token;
  }

  const std::string dir = exe_dir();
  if (!dir.empty()) {
    // 典型布局：<ROOT>/build/normal/heat_solve → <ROOT>/harness/policies/early.active
    std::string token = first_nonempty_line(dir + "/../../" + rel);
    if (!token.empty()) return token;
    token = first_nonempty_line(dir + "/../" + rel);
    if (!token.empty()) return token;
  }

  std::string token = first_nonempty_line("/app/" + rel);
  if (!token.empty()) return token;
  return "";
}

EarlyGate evaluate_early_gate(const std::string& spec_path, const std::string& cli_override) {
  EarlyGate gate;
  load_early_config(spec_path, gate.enabled, gate.resid_cap);

  std::string raw;
  if (!trim_copy(cli_override).empty()) {
    raw = cli_override;
    gate.source = "cli";
  } else {
    const char* env_names[] = {
        "HEATGRID_EARLY_FACE", "HEATGRID_EARLY_POLICY", "HEATGRID_POLICY_EARLY",
        "EARLY_FACE", "EARLY_POLICY",
    };
    for (const char* name : env_names) {
      const char* v = std::getenv(name);
      if (v != nullptr && *v != '\0') {
        raw = v;
        gate.source = std::string("env:") + name;
        break;
      }
    }
    if (raw.empty()) {
      std::string file_token = read_active_early_face_file();
      if (!file_token.empty()) {
        raw = file_token;
        gate.source = "file";
      } else {
        raw = "early_full";
        gate.source = "default";
      }
    }
  }

  std::string slug = canonical_early_face_token(raw);
  if (slug.empty()) {
    // 未知令牌按保守满步面处理，绝不凭未知配置交出短程成品。
    slug = "early_full";
    gate.source += ":invalid-token";
  }
  gate.face_slug = slug;
  gate.face = early_face_from_slug(slug);
  return gate;
}

std::string midrow_sample_string(const Field& f) {
  if (f.nx <= 0 || f.ny <= 0) return "";
  const int j = f.ny / 2;
  const int stride = std::max(1, f.nx / 8);
  std::ostringstream out;
  out << std::setprecision(12);
  bool first = true;
  int count = 0;
  for (int i = 0; i < f.nx && count < 8; i += stride, ++count) {
    if (!first) out << ',';
    first = false;
    out << f.at(i, j);
  }
  return out.str();
}

}  // namespace heatgrid
