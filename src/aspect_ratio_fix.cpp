#include "aspect_ratio_fix.h"
#include "main.h"
#include "utils.h"
#include "exe_aspect_patches.h"
#include <string.h>

static int g_exe_patched;
static int g_exe_patch_attempts;
static volatile long g_exe_patch_lock;

// The exe table in patches/exe_aspect.json uses file offsets. Map each one through
// the mapped PE section table so a changed section layout does not silently
// point at the wrong bytes. Returns 0 when the offset is not inside a section.
static unsigned int file_offset_to_rva(unsigned char* image, unsigned int file_offset) {
    if (!image || *(unsigned short*)image != 0x5a4d) return 0;
    unsigned int nt_offset = *(unsigned int*)(image + 0x3c);
    if (*(unsigned int*)(image + nt_offset) != 0x00004550u) return 0;
    unsigned short section_count = *(unsigned short*)(image + nt_offset + 6);
    unsigned short optional_header_size = *(unsigned short*)(image + nt_offset + 20);
    unsigned char* section = image + nt_offset + 24 + optional_header_size;
    for (unsigned int i = 0; i < section_count; i++, section += 40) {
        unsigned int raw_size = *(unsigned int*)(section + 16);
        unsigned int raw_offset = *(unsigned int*)(section + 20);
        unsigned int virtual_address = *(unsigned int*)(section + 12);
        if (file_offset >= raw_offset && file_offset < raw_offset + raw_size)
            return virtual_address + (file_offset - raw_offset);
    }
    return 0;
}

#if DEBUG_BUILD
// Debug-only: log each site's file offset, mapped RVA, and whether it already
// holds the original or patched bytes.
static void log_exe_patch_sites(unsigned char* image, unsigned int* rva_by_site) {
    for (unsigned int i = 0; i < EXE_ASPECT_PATCH_COUNT; i++) {
        const ExeAspectPatch* patch = &g_exe_aspect_patches[i];
        char line[160]; char* out = line;
        out = append_str(out, "exe site "); out = append_str(out, patch->name);
        out = append_str(out, " off="); out = append_hex(out, patch->file_offset);
        out = append_str(out, " rva="); out = append_hex(out, rva_by_site[i]);
        if (!rva_by_site[i]) out = append_str(out, " map-fail");
        else {
            unsigned char* site = image + rva_by_site[i];
            if (!memcmp(site, patch->after, patch->n)) out = append_str(out, " after");
            else if (!memcmp(site, patch->before, patch->n)) out = append_str(out, " before");
            else out = append_str(out, " unknown");
        }
        *out++ = '\r'; *out++ = '\n';
        write_log(line, (DWORD)(out - line));
    }
}
#endif

// Preflight every site before writing anything. States: before, after,
// unknown. Unknown means a different exe build or a partial patch; leave the
// image alone and let the original code run.
int apply_exe_patches(char* image_base) {
    unsigned char* image = (unsigned char*)image_base;
    unsigned char* site_addr[EXE_ASPECT_PATCH_COUNT];
    unsigned int rva_by_site[EXE_ASPECT_PATCH_COUNT];
    int any_original = 0;
    int unknown_build = 0;
    for (unsigned int i = 0; i < EXE_ASPECT_PATCH_COUNT; i++) {
        const ExeAspectPatch* patch = &g_exe_aspect_patches[i];
        rva_by_site[i] = file_offset_to_rva(image, patch->file_offset);
        site_addr[i] = rva_by_site[i] ? image + rva_by_site[i] : 0;
        if (!site_addr[i]) { unknown_build = 1; continue; }
        if (!memcmp(site_addr[i], patch->after, patch->n)) continue;
        if (!memcmp(site_addr[i], patch->before, patch->n)) { any_original = 1; continue; }
        unknown_build = 1;
    }
#if DEBUG_BUILD
    log_exe_patch_sites(image, rva_by_site);
#endif
    if (unknown_build) {
        log_line("exe: aspect skipped (unknown build)");
        return 0;
    }
    if (!any_original) {
        log_line("exe: aspect already patched");
        return 1;
    }
    DWORD old_protect[EXE_ASPECT_PATCH_COUNT];
    for (unsigned int i = 0; i < EXE_ASPECT_PATCH_COUNT; i++) old_protect[i] = 0;
    for (unsigned int i = 0; i < EXE_ASPECT_PATCH_COUNT; i++) {
        const ExeAspectPatch* patch = &g_exe_aspect_patches[i];
        if (memcmp(site_addr[i], patch->before, patch->n)) continue;
        if (!VirtualProtect(site_addr[i], patch->n, PAGE_EXECUTE_READWRITE, &old_protect[i])) {
            for (unsigned int j = 0; j < i; j++) {
                if (!old_protect[j]) continue;
                DWORD restored = 0;
                VirtualProtect(site_addr[j], g_exe_aspect_patches[j].n, old_protect[j], &restored);
            }
            log_line("exe: aspect skipped (protect)");
            return 0;
        }
    }
    for (unsigned int i = 0; i < EXE_ASPECT_PATCH_COUNT; i++) {
        const ExeAspectPatch* patch = &g_exe_aspect_patches[i];
        if (memcmp(site_addr[i], patch->before, patch->n)) continue;
        memcpy(site_addr[i], patch->after, patch->n);
        FlushInstructionCache(GetCurrentProcess(), site_addr[i], patch->n);
    }
    for (unsigned int i = 0; i < EXE_ASPECT_PATCH_COUNT; i++) {
        if (!old_protect[i]) continue;
        DWORD restored = 0;
        VirtualProtect(site_addr[i], g_exe_aspect_patches[i].n, old_protect[i], &restored);
    }
    log_line("exe: aspect ok");
    return 1;
}

// DllMain runs before the exe entry. Retry once on the first zstd call in
// case a packer decrypted or copied the code after DllMain.
void ensure_exe_patches(void) {
    if (g_exe_patched || g_exe_patch_attempts >= 2) return;
    while (__atomic_exchange_n(&g_exe_patch_lock, 1, __ATOMIC_ACQUIRE)) { }
    if (!g_exe_patched && g_exe_patch_attempts < 2) {
        g_exe_patch_attempts++;
        g_exe_patched = apply_exe_patches(game_image_base());
    }
    __atomic_store_n(&g_exe_patch_lock, 0, __ATOMIC_RELEASE);
}
