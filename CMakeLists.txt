cmake_minimum_required(VERSION 3.28)
project(RaymanLegendsRetoldUltrawideFix LANGUAGES C CXX)

set(CMAKE_CXX_STANDARD 23)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)
set(CMAKE_C_STANDARD 11)
set(CMAKE_C_STANDARD_REQUIRED ON)

find_package(Python3 COMPONENTS Interpreter REQUIRED)

set(APP_VERSION "" CACHE STRING "Version baked into the DLL banner")
if(NOT APP_VERSION)
  if(DEFINED ENV{APP_VERSION} AND NOT "$ENV{APP_VERSION}" STREQUAL "")
    set(APP_VERSION "$ENV{APP_VERSION}")
  else()
    set(APP_VERSION "1.0")
  endif()
endif()

set(SRC_DIR "${CMAKE_CURRENT_SOURCE_DIR}/src")
set(TOOLS_DIR "${CMAKE_CURRENT_SOURCE_DIR}/tools")
set(TESTS_DIR "${CMAKE_CURRENT_SOURCE_DIR}/tests")
set(HOOKING_PATTERNS_DIR "${CMAKE_CURRENT_SOURCE_DIR}/external/hooking.patterns")
set(COMPAT_INCLUDE_DIR "${CMAKE_CURRENT_SOURCE_DIR}/cmake/compat")
set(SAFETYHOOK_DIR "${CMAKE_CURRENT_SOURCE_DIR}/external/safetyhook")
set(SAFETYHOOK_SRC "${SAFETYHOOK_DIR}/safetyhook.cpp")
set(ZYDIS_SRC "${SAFETYHOOK_DIR}/Zydis.c")
# Hooking.Patterns defines NOMINMAX after libstdc++ has already defined it as
# 1; guard it in a generated copy so the upstream submodule stays pristine.
set(HOOKING_PATTERNS_UPSTREAM "${HOOKING_PATTERNS_DIR}/Hooking.Patterns.cpp")
set(HOOKING_PATTERNS_BUILD_DIR "${CMAKE_CURRENT_BINARY_DIR}/hooking.patterns")
set(HOOKING_PATTERNS_SRC "${HOOKING_PATTERNS_BUILD_DIR}/Hooking.Patterns.cpp")
file(MAKE_DIRECTORY "${HOOKING_PATTERNS_BUILD_DIR}")
file(READ "${HOOKING_PATTERNS_UPSTREAM}" HOOKING_PATTERNS_CONTENT)
string(REPLACE "#define NOMINMAX\n#include <Windows.h>"
  "#ifndef NOMINMAX\n#define NOMINMAX\n#endif\n#include <Windows.h>"
  HOOKING_PATTERNS_CONTENT "${HOOKING_PATTERNS_CONTENT}")
if(NOT HOOKING_PATTERNS_CONTENT MATCHES "#ifndef NOMINMAX")
  message(FATAL_ERROR "Hooking.Patterns.cpp changed; update the NOMINMAX guard patch")
endif()
# Rewrite only on a content change; rewriting every configure recompiles this
# file in every target.
if(EXISTS "${HOOKING_PATTERNS_SRC}")
  file(READ "${HOOKING_PATTERNS_SRC}" HOOKING_PATTERNS_EXISTING)
else()
  set(HOOKING_PATTERNS_EXISTING "")
endif()
if(NOT HOOKING_PATTERNS_EXISTING STREQUAL HOOKING_PATTERNS_CONTENT)
  file(WRITE "${HOOKING_PATTERNS_SRC}" "${HOOKING_PATTERNS_CONTENT}")
endif()
set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS
  "${HOOKING_PATTERNS_UPSTREAM}")
# The submodule includes <Windows.h> (case-insensitive on Windows) and uses
# MSVC __try/__except, so the Linux mingw cross build needs both workarounds.
set_source_files_properties("${HOOKING_PATTERNS_SRC}" PROPERTIES
  COMPILE_OPTIONS "-fms-extensions")
# Without exceptions Clang does not emit a 13-byte _ZTSSt9exception COMDAT
# that conflicts with GCC's padded 16-byte one; SafetyHook uses std::expected.
set_source_files_properties("${SAFETYHOOK_SRC}" PROPERTIES
  COMPILE_OPTIONS "-fno-exceptions")

set(GENERATED_DIR "${CMAKE_CURRENT_BINARY_DIR}/generated")
file(MAKE_DIRECTORY "${GENERATED_DIR}")
set(RULES_HEADER "${GENERATED_DIR}/rules_baked.h")

file(GLOB RULE_FILES CONFIGURE_DEPENDS "${CMAKE_CURRENT_SOURCE_DIR}/patches/*.rule")
add_custom_command(
  OUTPUT "${RULES_HEADER}"
  COMMAND Python3::Interpreter "${TOOLS_DIR}/bake_rules.py" "${CMAKE_CURRENT_SOURCE_DIR}/patches" "${RULES_HEADER}"
  DEPENDS ${RULE_FILES} "${TOOLS_DIR}/bake_rules.py"
  COMMENT "Baking rules"
  VERBATIM)
# Proxy sources; Zydis.c is compiled as C, the rest as C++23.
set(PROXY_SOURCES
  "${SRC_DIR}/main.cpp"
  "${SRC_DIR}/utils.cpp"
  "${SRC_DIR}/zstd_hook.cpp"
  "${SRC_DIR}/aspect_ratio_fix.cpp"
  "${SAFETYHOOK_SRC}"
  "${ZYDIS_SRC}"
  "${HOOKING_PATTERNS_SRC}")

function(link_mingw_runtime target)
  target_link_options(${target} PRIVATE -static-libgcc -static-libstdc++)
  # libstdc++/libgcc_eh were built with the posix thread model and reference
  # pthread symbols from archives the driver adds after target libraries.
  # Linking winpthread as a whole archive defines them before those references
  # and imports no runtime DLL.
  target_link_libraries(${target} PRIVATE
    -Wl,--whole-archive -Wl,-Bstatic winpthread -Wl,-Bdynamic -Wl,--no-whole-archive)
endfunction()

function(add_proxy_dll target output_name debug_build hook_source)
  add_library(${target} SHARED
    ${PROXY_SOURCES} "${RULES_HEADER}")
  if(hook_source)
    target_sources(${target} PRIVATE "${hook_source}")
  endif()
  set_target_properties(${target} PROPERTIES
    OUTPUT_NAME "${output_name}"
    PREFIX ""
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}/bin"
    ARCHIVE_OUTPUT_DIRECTORY "${CMAKE_CURRENT_BINARY_DIR}/lib")
  target_include_directories(${target} PRIVATE "${GENERATED_DIR}"
    "${HOOKING_PATTERNS_DIR}" "${SAFETYHOOK_DIR}" "${COMPAT_INCLUDE_DIR}")
  target_compile_definitions(${target} PRIVATE
    DEBUG_BUILD=${debug_build} APP_VERSION="${APP_VERSION}")
  link_mingw_runtime(${target})
endfunction()

# The release build uses only zstd_hook.cpp. The debug DLL adds
# zstd_hook_debug.cpp; both builds use the same baked rules.
add_proxy_dll(dinput8 dinput8 0 "")
add_proxy_dll(dinput8_debug dinput8_debug 1 "${SRC_DIR}/zstd_hook_debug.cpp")

# Read-only diagnostic scanner. It shares only the signature catalog with the
# DLL; its PE reader, matcher and report live under tools/scan.
add_executable(rlr_scan
  "${TOOLS_DIR}/scan/main.cpp"
  "${TOOLS_DIR}/scan/scan.cpp"
  "${TOOLS_DIR}/scan/pe_file.cpp"
  "${TOOLS_DIR}/scan/patterns.cpp"
  "${TOOLS_DIR}/scan/report.cpp")
set_target_properties(rlr_scan PROPERTIES
  RUNTIME_OUTPUT_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}/bin")
target_include_directories(rlr_scan PRIVATE
  "${SRC_DIR}" "${TOOLS_DIR}/scan" "${COMPAT_INCLUDE_DIR}")
target_compile_definitions(rlr_scan PRIVATE APP_VERSION="${APP_VERSION}")
target_link_libraries(rlr_scan PRIVATE bcrypt version shell32)
link_mingw_runtime(rlr_scan)

enable_testing()

set(TEST_FIXTURE_DIR "${CMAKE_CURRENT_BINARY_DIR}/tests")
file(WRITE "${TEST_FIXTURE_DIR}/page.json" "TOKEN\r\nTOKEN\r\n")

add_executable(test_c_rule
  "${TESTS_DIR}/test_c_rule.cpp" "${SRC_DIR}/zstd_hook.cpp" "${SRC_DIR}/utils.cpp"
  "${SRC_DIR}/zstd_hook_debug.cpp" "${RULES_HEADER}" "${HOOKING_PATTERNS_SRC}")
set_target_properties(test_c_rule PROPERTIES
  RUNTIME_OUTPUT_DIRECTORY "${TEST_FIXTURE_DIR}"
  CROSSCOMPILING_EMULATOR wine)
target_include_directories(test_c_rule PRIVATE
  "${GENERATED_DIR}" "${HOOKING_PATTERNS_DIR}" "${COMPAT_INCLUDE_DIR}")
target_compile_definitions(test_c_rule PRIVATE
  DEBUG_BUILD=1 APP_VERSION="${APP_VERSION}")
link_mingw_runtime(test_c_rule)

add_executable(test_safetyhook
  "${TESTS_DIR}/test_safetyhook.cpp" "${SAFETYHOOK_SRC}" "${ZYDIS_SRC}")
set_target_properties(test_safetyhook PROPERTIES
  RUNTIME_OUTPUT_DIRECTORY "${TEST_FIXTURE_DIR}"
  CROSSCOMPILING_EMULATOR wine)
target_include_directories(test_safetyhook PRIVATE "${SAFETYHOOK_DIR}")
link_mingw_runtime(test_safetyhook)

add_executable(test_scan
  "${TESTS_DIR}/test_scan.cpp"
  "${TOOLS_DIR}/scan/pe_file.cpp"
  "${TOOLS_DIR}/scan/patterns.cpp"
  "${TOOLS_DIR}/scan/report.cpp")
set_target_properties(test_scan PROPERTIES
  RUNTIME_OUTPUT_DIRECTORY "${TEST_FIXTURE_DIR}"
  CROSSCOMPILING_EMULATOR wine)
target_include_directories(test_scan PRIVATE "${TOOLS_DIR}/scan")
target_compile_definitions(test_scan PRIVATE APP_VERSION="${APP_VERSION}")
link_mingw_runtime(test_scan)

add_test(NAME c_rule COMMAND test_c_rule WORKING_DIRECTORY "${TEST_FIXTURE_DIR}")
add_test(NAME safetyhook COMMAND test_safetyhook WORKING_DIRECTORY "${TEST_FIXTURE_DIR}")
add_test(NAME scan COMMAND test_scan WORKING_DIRECTORY "${TEST_FIXTURE_DIR}")
add_test(NAME rule_synthetic
  COMMAND Python3::Interpreter "${TESTS_DIR}/test_rule_synthetic.py"
  WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}")
add_test(NAME phoenix_synthetic
  COMMAND Python3::Interpreter "${TESTS_DIR}/test_phoenix_synthetic.py"
  WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}")
add_test(NAME group_widgets
  COMMAND Python3::Interpreter "${TESTS_DIR}/test_group_widgets.py"
  WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}")
add_test(NAME rule_golden
  COMMAND Python3::Interpreter "${TESTS_DIR}/test_rules_golden.py"
  WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}")
add_test(NAME rules_semantic
  COMMAND Python3::Interpreter "${TESTS_DIR}/test_rules_semantic.py"
  WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}")
add_test(NAME zstd_signature
  COMMAND Python3::Interpreter "${TESTS_DIR}/test_signature.py" zstd
  WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}")
add_test(NAME aspect_signature
  COMMAND Python3::Interpreter "${TESTS_DIR}/test_signature.py" aspect
  WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}")
