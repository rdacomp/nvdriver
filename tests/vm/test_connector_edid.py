"""Exercise the DRM connector's EDID reprobe callback with both kernel helper APIs."""

from pathlib import Path
import subprocess
import tempfile
import unittest


DRM_SOURCE = Path(__file__).resolve().parents[2] / "kernel-open/nvidia-drm/nvidia_rs_drm.c"
MOCK = r"""
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

typedef uint8_t u8;
typedef uint32_t u32;
typedef uint64_t u64;
#define NV_RS_KMS_EDID_MAX_BYTES 256
#define GFP_KERNEL 0
struct nv_rs_drm_device { void *kms_dev; };
struct drm_property_blob { const void *data; size_t length; };
struct drm_connector {
    struct nv_rs_drm_device *dev;
    int blob;
    struct drm_property_blob *edid_blob_ptr;
};
struct nv_rs_drm_connector {
    struct drm_connector base;
    struct { u32 dpy_id; } info;
    bool edid_has_audio;
};
#define to_nv_conn(c) ((struct nv_rs_drm_connector *)(c))
#define to_nv_drm_dev(d) (d)

static int marker = 42, mode_count = 3, read_error, alloc_fails, preferred_fallback;
enum {
    EDID_BLOCK_BYTES = 128,
    EDID_EXTENSION_COUNT = 0x7e,
    CTA_TAG = 0x02,
    CTA_FLAGS = EDID_BLOCK_BYTES + 3,
    CTA_BASIC_AUDIO = 1 << 6,
};
static bool audio_edid = true;
static u32 length = 2 * EDID_BLOCK_BYTES;
#define kzalloc(n, flags) (alloc_fails ? NULL : calloc(1, (n)))
#define kfree free
static u64 sample;
static int replacements;
static int get_edid(void *dev, u32 id, u8 *buf, u32 capacity, u32 *len, u64 *generation)
{
    *generation = ++sample;
    if (!buf)
        return -ENOMEM;
    *len = length;
    buf[0] = marker;
    buf[EDID_EXTENSION_COUNT] = 1;
    buf[EDID_BLOCK_BYTES] = CTA_TAG;
    buf[CTA_FLAGS] = audio_edid ? CTA_BASIC_AUDIO : 0;
    return read_error;
}
static int published, update_fails;
static bool set_hdmi_edid(void *dev, u32 id, const u8 *bytes, u32 len, u64 generation)
{
    assert(dev && id == 4 && generation == sample);
    if (replacements) {
        --replacements;
        ++marker;
        return false;
    }
    published = bytes && len >= 128 ? bytes[0] : 0;
    return true;
}
static struct {
    int (*get_edid)(void *, u32, u8 *, u32, u32 *, u64 *);
    bool (*set_hdmi_edid)(void *, u32, const u8 *, u32, u64);
} nv_kms = { get_edid, set_hdmi_edid };

static int set_blob(struct drm_connector *c, const void *data, size_t size)
{
    static struct drm_property_blob blob;
    if (update_fails && data)
        return -ENOMEM;
    blob.data = data;
    blob.length = size;
    c->edid_blob_ptr = data ? &blob : NULL;
    c->blob = data ? *(const u8 *)data : 0;
    return 0;
}

struct edid { u8 bytes[EDID_BLOCK_BYTES]; };
static bool drm_detect_monitor_audio(const struct edid *edid)
{
    const u8 *bytes = (const u8 *)edid;
    return bytes[EDID_EXTENSION_COUNT] > 0 && bytes[EDID_BLOCK_BYTES] == CTA_TAG &&
           (bytes[CTA_FLAGS] & CTA_BASIC_AUDIO) != 0;
}

#ifdef NV_RS_HAVE_DRM_EDID_READ_CUSTOM
static int override, bad_checksum;
struct drm_edid { u8 bytes[NV_RS_KMS_EDID_MAX_BYTES]; };
static const struct drm_edid *drm_edid_read_custom(struct drm_connector *c,
        int (*read_block)(void *, u8 *, unsigned int, size_t), void *ctx)
{
    static struct drm_edid edid;
    if (override) {
        memset(edid.bytes, 0, sizeof(edid.bytes));
        edid.bytes[0] = override;
        return &edid;
    }
    if (bad_checksum || read_block(ctx, edid.bytes, 0, EDID_BLOCK_BYTES))
        return NULL;
    read_block(ctx, edid.bytes + EDID_BLOCK_BYTES, 1, EDID_BLOCK_BYTES);
    return &edid;
}
#define drm_edid_connector_update(c, e) set_blob(c, e, override ? EDID_BLOCK_BYTES : length)
#define drm_edid_connector_add_modes(c) mode_count
#define drm_edid_free(e) ((void)(e))
#else
#define drm_connector_update_edid_property(c, e) set_blob(c, e, length)
#define drm_add_edid_modes(c, e) mode_count
#endif
#define drm_add_modes_noedid(c, w, h) ((w) == 1920 && (h) == 1080 ? 2 : 0)
#define drm_set_preferred_mode(c, w, h) (preferred_fallback = (w) == 1920 && (h) == 1080)
struct nv_rs_kms_device;
static struct nv_rs_kms_device *nv_rs_kms_enter(struct nv_rs_drm_device *d, int *idx) { *idx = 0; return d->kms_dev; }
static void nv_rs_kms_exit(int idx) { (void)idx; }
"""

CASES = r"""
static void check(struct drm_connector *c, int modes, int blob, int fallback, bool has_audio)
{
    published = -1;
    preferred_fallback = 0;
    assert(nv_rs_conn_get_modes(c) == modes);
    assert(c->blob == blob);
    assert(published == (c->dev->kms_dev ? blob : -1));
    assert(preferred_fallback == fallback);
    assert(to_nv_conn(c)->edid_has_audio == has_audio);
}

int main(void)
{
    struct nv_rs_drm_device dev = { .kms_dev = (void *)1 };
    struct nv_rs_drm_connector out = { .base.dev = &dev, .info.dpy_id = 4 };
    struct drm_connector *c = &out.base;

    check(c, 3, 42, 0, true);
    audio_edid = false;
    marker = 43;
    check(c, 3, 43, 0, false);
    audio_edid = true;
    check(c, 3, 43, 0, true);
    read_error = -EIO;
    check(c, 2, 0, 1, false);
    read_error = 0;
    length = EDID_BLOCK_BYTES; /* The advertised CTA extension is outside the reported length. */
    check(c, 3, 43, 0, false);
    length = 64;
    check(c, 2, 0, 1, false);
    length = 2 * EDID_BLOCK_BYTES;
    mode_count = 0; /* A real EDID may have no usable modes. */
    check(c, 2, 43, 1, true);
    alloc_fails = 1;
    check(c, 2, 0, 1, false);
    alloc_fails = 0;
    mode_count = 3;
    check(c, 3, 43, 0, true);
    update_fails = 1;
    check(c, 2, 0, 1, false);
    update_fails = 0;
#ifdef NV_RS_HAVE_DRM_EDID_READ_CUSTOM
    override = 61; /* A different sink description without audio. */
    check(c, 3, 61, 0, false);
    read_error = -ENODATA;
    check(c, 3, 61, 0, false);
    read_error = 0;
    override = 0;
    bad_checksum = 1;
    check(c, 2, 0, 1, false);
    bad_checksum = 0;
#endif
    /* Discard the first sample after a monitor swap. If the second
     * sample also races, leave no stale EDID modes, property or audio. */
    replacements = 1;
    check(c, 3, 44, 0, true);
    replacements = 2;
    u64 before = sample;
    published = -1;
    preferred_fallback = 0;
    assert(nv_rs_conn_get_modes(c) == 2);
    assert(sample == before + 2 && !c->blob && published == -1);
    assert(preferred_fallback && !out.edid_has_audio);
    dev.kms_dev = NULL;
    check(c, 2, 0, 1, false);
    return 0;
}
"""


class ConnectorEdidTest(unittest.TestCase):
    def test_reprobe(self):
        source = DRM_SOURCE.read_text()
        start = source.index("#ifdef NV_RS_HAVE_DRM_EDID_READ_CUSTOM\nstruct nv_rs_edid_ctx")
        end = source.index("\n}\n", source.index("static int nv_rs_conn_get_modes(", start)) + 3
        with tempfile.TemporaryDirectory() as tmp:
            probe = Path(tmp) / "probe"
            for flags in ([], ["-DNV_RS_HAVE_DRM_EDID_READ_CUSTOM"]):
                with self.subTest(flags=flags):
                    subprocess.run(["cc", "-std=c11", "-Wall", "-Werror", *flags,
                                    "-x", "c", "-", "-o", str(probe)],
                                   input=MOCK + source[start:end] + CASES, text=True, check=True)
                    subprocess.run([probe], cwd=tmp, check=True)


if __name__ == "__main__":
    unittest.main()
