# Linux -> Windows x86_64 cross build with clang and mingw-w64.
set(CMAKE_SYSTEM_NAME Windows)
set(CMAKE_SYSTEM_PROCESSOR x86_64)

set(CMAKE_C_COMPILER clang)
set(CMAKE_CXX_COMPILER clang++)
set(CMAKE_C_COMPILER_TARGET x86_64-w64-windows-gnu)
set(CMAKE_CXX_COMPILER_TARGET x86_64-w64-windows-gnu)

# Fedora keeps the mingw sysroot under sys-root/mingw; Debian/Ubuntu do not.
set(MINGW_PREFIX /usr/x86_64-w64-mingw32)
if(IS_DIRECTORY "${MINGW_PREFIX}/sys-root/mingw/include")
  set(MINGW_PREFIX "${MINGW_PREFIX}/sys-root/mingw")
endif()
set(CMAKE_C_FLAGS_INIT "-I${MINGW_PREFIX}/include")
set(CMAKE_CXX_FLAGS_INIT "-I${MINGW_PREFIX}/include")
set(CMAKE_EXE_LINKER_FLAGS_INIT "-L${MINGW_PREFIX}/lib")
set(CMAKE_SHARED_LINKER_FLAGS_INIT "-L${MINGW_PREFIX}/lib")
