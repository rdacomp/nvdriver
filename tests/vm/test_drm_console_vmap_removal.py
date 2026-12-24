#!/usr/bin/env python3
"""The GPU's removal waits for a console draw that is running before it frees the console's video memory."""

import pathlib
import subprocess
import tempfile
import unittest

from test_drm_wayland_syncobj import extract_function

SOURCE = pathlib.Path(__file__).resolve().parents[2] / "kernel-open/nvidia-drm/nvidia_rs_drm.c"

HARNESS = r"""
#include <errno.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#define __iomem
#define __force
#define HZ 1
#define VM_MAP 0
#define PAGE_KERNEL 0
#define container_of(p, t, m) ((t *)((char *)(p) - offsetof(t, m)))
#define list_for_each_entry_safe(p, n, h, m) for ((p) = the_object, (n) = NULL; (p); (p) = (n))
#define WRITE_ONCE(x, v) ((x) = (v))
#define pr_err(...) (errors++)
#define mutex_lock(m) (void)(m)
#define mutex_unlock(m) (void)(m)
#define synchronize_srcu(s) (void)(s)
#define wait_event(wq, cond) (void)(cond)
#define complete_all(c) (void)(c)
#define list_del_init(l) (void)(l)
/* the draw that is running ends only during the second wait */
#define wait_var_event_timeout(var, cond, t) \
    ({ if (!(cond) && ++waits == 2 && drawing) { drawing = false; nv_rs_gem_vunmap(&the_object->base, &draw_map); } (cond); })
typedef struct { int counter; } atomic_t;
static void atomic_inc(atomic_t *a) { a->counter++; }
static int atomic_read(atomic_t *a) { return a->counter; }
static bool atomic_dec_and_test(atomic_t *a) { return --a->counter == 0; }
struct iosys_map { void *vaddr; bool is_iomem; };
static void iosys_map_set_vaddr(struct iosys_map *m, void *v) { m->vaddr = v; m->is_iomem = false; }
static void iosys_map_set_vaddr_iomem(struct iosys_map *m, void *v) { m->vaddr = v; m->is_iomem = true; }
static void iosys_map_clear(struct iosys_map *m) { m->vaddr = NULL; m->is_iomem = false; }
struct drm_gem_object { int unused; };
enum { NV_RS_GEM_NVKMS };
struct nv_rs_kms_memory { bool is_vidmem, kernel_map; void *kmap_addr; void **pages; int page_count; };
struct nv_rs_kms_device { int unused; };
struct nv_rs_drm_device { struct nv_rs_kms_device *kms_dev; int gem_lock, gem_list, semsurf_cancels_wq, kms_detached; };
struct nv_rs_gem_object {
    struct drm_gem_object base; struct nv_rs_drm_device *nv_dev; int kind, dev_link; bool tracked, kms_disowned;
    struct nv_rs_kms_memory *kms_mem; atomic_t console_vmaps;
};
#define to_nv_gem(o) container_of(o, struct nv_rs_gem_object, base)
static struct nv_rs_gem_object *the_object;
static struct iosys_map draw_map;
static bool drawing;
static int nv_rs_kms_srcu, errors, waits, wakes, freed_while_mapped;
static char window[16];
static void wake_up_var(void *v) { (void)v; wakes++; }
#define nv_rs_kms_pages_prot(mem, prot) (prot)
static void *vmap(void **p, int n, int f, int prot) { (void)n; (void)f; (void)prot; return p; }
static int nv_rs_kms_mem_kernel_map(struct nv_rs_drm_device *d, struct nv_rs_kms_memory *m) { (void)d; m->kmap_addr = window; return 0; }
static void nv_rs_cancel_device_semsurf_fences(struct nv_rs_drm_device *d) { (void)d; }
static bool nv_rs_semsurf_cancels_idle(struct nv_rs_drm_device *d) { (void)d; return true; }
static void nv_rs_gem_zap_mappings(struct drm_gem_object *o) { (void)o; }
static void nv_rs_gem_release_kms(struct nv_rs_gem_object *g, struct nv_rs_kms_device *k) {
    (void)k; freed_while_mapped = g->console_vmaps.counter; g->kms_mem = NULL;
}
static void disown(struct nv_rs_kms_device *k, struct nv_rs_kms_memory *m) { (void)k; (void)m; }
static void close_device(struct nv_rs_kms_device *k) { (void)k; }
static struct { void (*disown_memory)(struct nv_rs_kms_device *, struct nv_rs_kms_memory *); void (*close_device)(struct nv_rs_kms_device *); }
    nv_kms = { disown, close_device };
static void nv_rs_gem_vunmap(struct drm_gem_object *obj, struct iosys_map *map);
%s
#define CHECK(c) do { if (!(c)) { fprintf(stderr, "line %%d: %%s\n", __LINE__, #c); return 1; } } while (0)
int main(void) {
    struct nv_rs_kms_device kms; struct nv_rs_drm_device dev = { .kms_dev = &kms };
    struct nv_rs_kms_memory mem = { .is_vidmem = true };
    struct nv_rs_gem_object gem = { .nv_dev = &dev, .kms_mem = &mem };
    struct iosys_map second;
    the_object = &gem;
    CHECK(nv_rs_gem_vmap_locked(&gem, &draw_map) == -EOPNOTSUPP && gem.console_vmaps.counter == 0);
    mem.kernel_map = true;
    CHECK(nv_rs_gem_vmap_locked(&gem, &draw_map) == 0 && nv_rs_gem_vmap_locked(&gem, &second) == 0);
    nv_rs_gem_vunmap(&gem.base, &second);
    CHECK(gem.console_vmaps.counter == 1 && wakes == 0);
    drawing = true;
    nv_rs_drm_detach_kms(&dev);
    CHECK(!drawing && waits == 2 && wakes == 1 && errors == 1);
    CHECK(freed_while_mapped == 0 && !gem.kms_mem && !dev.kms_dev);
    /* system memory is not counted */
    void *pages[1]; struct nv_rs_kms_memory sys = { .pages = pages, .page_count = 1 };
    gem.kms_mem = &sys;
    CHECK(nv_rs_gem_vmap_locked(&gem, &draw_map) == 0);
    nv_rs_gem_vunmap(&gem.base, &draw_map);
    CHECK(gem.console_vmaps.counter == 0);
    return 0;
}
"""


class ConsoleVmapRemoval(unittest.TestCase):
    def test_removal_waits_for_a_running_draw(self) -> None:
        source = SOURCE.read_text(encoding="utf-8")
        functions = "\n".join(extract_function(source, name) for name in (
            "static int nv_rs_gem_vmap_locked(", "static void nv_rs_gem_vunmap(", "static void nv_rs_drm_detach_kms("))
        with tempfile.TemporaryDirectory() as td:
            c, exe = pathlib.Path(td) / "t.c", pathlib.Path(td) / "t"
            c.write_text("#include <stddef.h>\n" + HARNESS % functions, encoding="utf-8")
            subprocess.run(["gcc", "-Wall", "-Werror", "-o", str(exe), str(c)], check=True)
            run = subprocess.run([str(exe)], capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stderr)


if __name__ == "__main__":
    unittest.main()
