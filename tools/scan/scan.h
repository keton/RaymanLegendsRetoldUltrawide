// Windows-facing scan orchestration: file mapping, metadata, pattern sites,
// ranking, folder enumeration. Keep this separate from the mod's hook code.
#pragma once

#include "report.h"

#include <string>
#include <vector>

namespace scan {

// Scan one .exe or a folder (recursive with a small depth cap). Paths in the
// report are relative to the folder that was scanned.
std::vector<ExeReport> scan_target(const std::wstring& target, const std::wstring& self_path);

std::wstring module_dir();
std::wstring file_name(const std::wstring& path);
std::wstring parent_dir(const std::wstring& path);
std::wstring join_path(const std::wstring& dir, const std::wstring& name);
std::string to_utf8(const std::wstring& text);

bool write_text_file(const std::wstring& path, const std::string& text, std::string& error);

} // namespace scan
