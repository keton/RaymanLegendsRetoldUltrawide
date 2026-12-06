cmake_minimum_required(VERSION 3.21)
project(RaymanLegendsRetoldUltrawideFix LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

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
set(HOOKING_PATTERNS_SRC "${HOOKING_PATTERNS_DIR}/Hooking.Patterns.cpp")
# The submodule includes <Windows.h> (case-insensitive on Windows) and uses
# MSVC __try/__except, so the Linux mingw cross build needs both workarounds.
set_source_files_properties("${HOOKING_PATTERNS_SRC}" PROPERTIES
  COMPILE_OPTIONS "-fms-extensions")
set(GENERATED_DIR "${CMAKE_CURRENT_BINARY_DIR}/generated")
file(MAKE_DIRECTORY "${GENERATED_DIR}")
set(RULES_HEADER "${GENERATED_DIR}/rules_baked.h")
set(EXE_PATCHES_HEADER "${GENERATED_DIR}/exe_aspect_patches.h")

file(GLOB RULE_FILES CONFIGURE_DEPENDS "${CMAKE_CURRENT_SOURCE_DIR}/patches/*.rule")
add_custom_command(
  OUTPUT "${RULES_HEADER}"
  COMMAND Python3::Interpreter "${TOOLS_DIR}/bake_rules.py" "${CMAKE_CURRENT_SOURCE_DIR}/patches" "${RULES_HEADER}"
  DEPENDS ${RULE_FILES} "${TOOLS_DIR}/bake_rules.py"
  COMMENT "Baking rules"
  VERBATIM)
add_custom_command(
  OUTPUT "${EXE_PATCHES_HEADER}"
  COMMAND Python3::Interpreter "${TOOLS_DIR}/bake_exe_patches.py" "${CMAKE_CURRENT_SOURCE_DIR}/patches/exe_aspect.json" "${EXE_PATCHES_HEADER}"
  DEPENDS "${CMAKE_CURRENT_SOURCE_DIR}/patches/exe_aspect.json" "${TOOLS_DIR}/bake_exe_patches.py"
  COMMENT "Baking exe patches"
  VERBATIM)

# C-shaped code, compiled as C++.
set(PROXY_SOURCES
  "${SRC_DIR}/main.cpp"
  "${SRC_DIR}/utils.cpp"
  "${SRC_DIR}/zstd_hook.cpp"
  "${SRC_DIR}/aspect_ratio_fix.cpp"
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

function(add_proxy_dll target output_name debug_build)
  add_library(${target} SHARED
    ${PROXY_SOURCES} "${RULES_HEADER}" "${EXE_PATCHES_HEADER}")
  set_target_properties(${target} PROPERTIES
    OUTPUT_NAME "${output_name}"
    PREFIX ""
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}/bin"
    ARCHIVE_OUTPUT_DIRECTORY "${CMAKE_CURRENT_BINARY_DIR}/lib")
  target_include_directories(${target} PRIVATE "${GENERATED_DIR}"
    "${HOOKING_PATTERNS_DIR}" "${COMPAT_INCLUDE_DIR}")
  target_compile_definitions(${target} PRIVATE
    DEBUG_BUILD=${debug_build} APP_VERSION="${APP_VERSION}")
  link_mingw_runtime(${target})
endfunction()

add_proxy_dll(dinput8 dinput8 0)
add_proxy_dll(dinput8_debug dinput8_debug 1)

enable_testing()

set(TEST_FIXTURE_DIR "${CMAKE_CURRENT_BINARY_DIR}/tests")
file(MAKE_DIRECTORY "${TEST_FIXTURE_DIR}/patches")
file(WRITE "${TEST_FIXTURE_DIR}/page.json" "TOKEN\r\nTOKEN\r\n")
file(WRITE "${TEST_FIXTURE_DIR}/patches/test.rule" "# test rule: TOKEN -> PATCH\nfind=VE9LRU4=\nreplace=UEFUQ0g=\n")

add_executable(test_c_rule
  "${TESTS_DIR}/test_c_rule.cpp" ${PROXY_SOURCES} "${RULES_HEADER}" "${EXE_PATCHES_HEADER}")
set_target_properties(test_c_rule PROPERTIES
  RUNTIME_OUTPUT_DIRECTORY "${TEST_FIXTURE_DIR}"
  CROSSCOMPILING_EMULATOR wine)
target_include_directories(test_c_rule PRIVATE "${GENERATED_DIR}"
  "${HOOKING_PATTERNS_DIR}" "${COMPAT_INCLUDE_DIR}")
target_compile_definitions(test_c_rule PRIVATE DEBUG_BUILD=1 APP_VERSION="${APP_VERSION}")
link_mingw_runtime(test_c_rule)

add_executable(test_exe_patch
  "${TESTS_DIR}/test_exe_patch.cpp" ${PROXY_SOURCES} "${RULES_HEADER}" "${EXE_PATCHES_HEADER}")
set_target_properties(test_exe_patch PROPERTIES
  RUNTIME_OUTPUT_DIRECTORY "${TEST_FIXTURE_DIR}"
  CROSSCOMPILING_EMULATOR wine)
target_include_directories(test_exe_patch PRIVATE "${GENERATED_DIR}"
  "${HOOKING_PATTERNS_DIR}" "${COMPAT_INCLUDE_DIR}")
target_compile_definitions(test_exe_patch PRIVATE DEBUG_BUILD=0 APP_VERSION="${APP_VERSION}")
link_mingw_runtime(test_exe_patch)

add_test(NAME c_rule COMMAND test_c_rule WORKING_DIRECTORY "${TEST_FIXTURE_DIR}")
add_test(NAME exe_patch COMMAND test_exe_patch WORKING_DIRECTORY "${TEST_FIXTURE_DIR}")
add_test(NAME rule_synthetic
  COMMAND Python3::Interpreter "${TESTS_DIR}/test_rule_synthetic.py"
  WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}")
add_test(NAME phoenix_synthetic
  COMMAND Python3::Interpreter "${TESTS_DIR}/test_phoenix_synthetic.py"
  WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}")
add_test(NAME zstd_signature
  COMMAND Python3::Interpreter "${TESTS_DIR}/test_zstd_signature.py"
  WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}")
