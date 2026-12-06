#include "exe_aspect_patches.h"
#include "../src/aspect_ratio_fix.h"
#include <windows.h>
#include <string.h>

// Builds a synthetic mapped image with one section (raw 0, virtual 0x1000),
// places the table's "before" bytes at the mapped offsets, then applies the
// real table. This exercises file_offset_to_rva + apply_exe_patches.
int main(void) {
    const unsigned int span = 0x5000000u;
    unsigned char* img = (unsigned char*)VirtualAlloc(0, span + 0x1000, 0x3000, PAGE_READWRITE);
    if (!img) return 2;

    *(unsigned short*)(img) = 0x5a4d;
    *(unsigned int*)(img + 0x3c) = 0x80;
    *(unsigned int*)(img + 0x80) = 0x00004550u;
    *(unsigned short*)(img + 0x86) = 1;
    *(unsigned short*)(img + 0x94) = 0xE0;
    unsigned char* sec = img + 0x80 + 24 + 0xE0;
    *(unsigned int*)(sec + 8) = span;
    *(unsigned int*)(sec + 12) = 0x1000;
    *(unsigned int*)(sec + 16) = span;
    *(unsigned int*)(sec + 20) = 0;

    for (unsigned int i = 0; i < EXE_ASPECT_PATCH_COUNT; i++) {
        const ExeAspectPatch* p = &g_exe_aspect_patches[i];
        memcpy(img + 0x1000 + p->file_offset, p->before, p->n);
    }

    if (!apply_exe_patches((char*)img)) return 3;
    for (unsigned int i = 0; i < EXE_ASPECT_PATCH_COUNT; i++) {
        const ExeAspectPatch* p = &g_exe_aspect_patches[i];
        if (memcmp(img + 0x1000 + p->file_offset, p->after, p->n)) return 4;
    }
    if (!apply_exe_patches((char*)img)) return 5;
    return 0;
}
