/* turing_bar1.c and the reset_done hook against an ordinary-RAM RTX 2080: 8 GiB VRAM, BAR1 assigned 8 GiB,
 * straps that read stock again after a reset. Built by tools/test_pci_bridge.sh. */
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

typedef uint64_t u64, resource_size_t, pci_bus_addr_t;
typedef uint32_t u32;
typedef uint16_t u16;
#define __iomem
#define U16_MAX UINT16_MAX
#define U32_MAX UINT32_MAX
#define BIT(n) (1u << (n))
#define BIT_ULL(n) (1ull << (n))
#define GENMASK(h, l) ((~0u >> (31 - (h))) & (~0u << (l)))
#define FIELD_GET(m, v) (((v) & (m)) >> __builtin_ctz(m))
#define FIELD_PREP(m, v) (((u32)(v) << __builtin_ctz(m)) & (m))
#define min_t(t, a, b) ((t)(a) < (t)(b) ? (t)(a) : (t)(b))
#define order_base_2(n) ((n) < 2 ? 0 : 32 - __builtin_clz((n) - 1))
#define upper_32_bits(v) ((u32)((v) >> 32))
#define module_param(...)
#define MODULE_PARM_DESC(...)
#define IORESOURCE_MEM 0x200
#define IORESOURCE_MEM_64 0x100000
#define PCI_COMMAND 4
#define PCI_COMMAND_MEMORY 2
#define PCI_COMMAND_MASTER 4
#define PCI_BASE_ADDRESS_0 0x10
#define PCI_BASE_ADDRESS_MEM_MASK (~0x0fUL)
#define PCI_EXT_CAP_ID_REBAR 0x15
#define PCI_REBAR_CTRL 8
#define PCI_REBAR_CTRL_BAR_IDX 7
#define PCI_REBAR_CTRL_NBAR_MASK 0xe0
#define PCI_REBAR_CTRL_BAR_SIZE 0x3f00

#define BAR1_REG 0x14
#define CAP 0x100
#define CTRL (CAP + PCI_REBAR_CTRL)
#define BAR1_START 0x1200000000ull
#define BAR1_SIZE 13 /* 8 GiB */

struct device { int unused; };
struct pci_dev { struct device dev; int enables; };
static u32 config[0x400], mmio[0x101010 / 4];
static int read_error_at, write_error_at, errors;
static bool gone, has_rebar;
static unsigned int checks;
#define CHECK(v) do { assert(v); checks++; } while (0)
#define dev_err(d, ...) ((void)(d), errors++, (void)snprintf(NULL, 0, __VA_ARGS__))
#define dev_warn dev_err
#define dev_info(d, ...) ((void)(d), (void)snprintf(NULL, 0, __VA_ARGS__))

static int pci_read_config_dword(struct pci_dev *p, int at, u32 *v)
{
    (void)p;
    *v = U32_MAX;
    if (at == read_error_at)
        return -EIO;
    if (!gone)
        *v = config[at / 4];
    return 0;
}
static int pci_read_config_word(struct pci_dev *p, int at, u16 *v)
{
    u32 word;
    int error = pci_read_config_dword(p, at, &word);

    *v = (u16)word;
    return error;
}
static int pci_write_config_dword(struct pci_dev *p, int at, u32 v)
{
    (void)p;
    if (at == write_error_at)
        return -EIO;
    config[at / 4] = v;
    if (at == CTRL) /* a size write leaves the BAR contents undefined */
        config[BAR1_REG / 4] = config[BAR1_REG / 4 + 1] = 0;
    return 0;
}
static int pci_write_config_word(struct pci_dev *p, int at, u16 v) { return pci_write_config_dword(p, at, v); }
static int pci_find_ext_capability(struct pci_dev *p, int id)
{
    (void)p;
    return id == PCI_EXT_CAP_ID_REBAR && has_rebar && !gone ? CAP : 0;
}
static int nv_rs_pci_bar_index(struct pci_dev *p, unsigned int bar) { (void)p; return (int)bar; }
static u64 pci_resource_start(struct pci_dev *p, int bar) { (void)p; return bar ? BAR1_START : 0xf0000000; }
static u64 pci_bus_address(struct pci_dev *p, int bar) { return pci_resource_start(p, bar); }
static u64 pci_resource_len(struct pci_dev *p, int bar) { (void)p; return bar ? 1ull << (20 + BAR1_SIZE) : 16u << 20; }
static unsigned long pci_resource_flags(struct pci_dev *p, int bar) { (void)p; return IORESOURCE_MEM | (bar ? IORESOURCE_MEM_64 | 0xc : 0); }
static int pci_rebar_bytes_to_size(u64 bytes) { return __builtin_ctzll(bytes) - 20; }
static u64 pci_rebar_get_possible_sizes(struct pci_dev *p, int bar)
{
    (void)p; (void)bar;
    return mmio[0x10100c / 4] & BIT(31) ? 0x3fc0 : 0x1c0;
}
static void *ioremap(u64 at, size_t bytes) { (void)at; assert(bytes <= sizeof mmio); return mmio; }
static void iounmap(void *at) { assert(at == mmio); }
static u32 readl(const void *at) { return *(const u32 *)at; }
static void writel(u32 v, void *at) { *(u32 *)at = v; }
static bool pci_is_enabled(struct pci_dev *p) { return p->enables > 0; }
static void pci_disable_device(struct pci_dev *p) { assert(p->enables > 0); p->enables--; }
static void pci_clear_master(struct pci_dev *p) { (void)p; config[PCI_COMMAND / 4] &= ~PCI_COMMAND_MASTER; }
u32 nv_rs_turing_vram_mib(u32 boot0, u32 range) { return boot0 == 0x164000a1 && range ? 8192 : 0; }

#include "turing_bar1_production.inc"

/* What pci_dev_restore() leaves behind: BAR1's address is back, its ReBAR control is clamped to 256 MiB. */
static void after_reset(void)
{
    memset(config, 0, sizeof config);
    memset(mmio, 0, sizeof mmio);
    config[PCI_COMMAND / 4] = PCI_COMMAND_MEMORY | PCI_COMMAND_MASTER;
    config[BAR1_REG / 4] = (u32)BAR1_START | 0xc;
    config[BAR1_REG / 4 + 1] = BAR1_START >> 32;
    config[CTRL / 4] = 1 << 5 | 8 << 8 | 1;
    mmio[0] = 0x164000a1;
    mmio[0x100ce0 / 4] = 1;
    read_error_at = write_error_at = -1;
    gone = false;
    has_rebar = true;
    errors = 0;
}
static bool decodes(void) { return config[PCI_COMMAND / 4] & PCI_COMMAND_MEMORY; }

int main(void)
{
    struct pci_dev gpu = {.enables = 1};
    int fail_write[] = {CTRL, BAR1_REG, BAR1_REG + 4};

    after_reset();
    CHECK(nv_rs_turing_bar1_straps(&gpu) == 0 && decodes()); /* off by default: nothing is touched */
    CHECK(FIELD_GET(PCI_REBAR_CTRL_BAR_SIZE, config[CTRL / 4]) == 8);
    turing_bar1_straps = true;

    CHECK(nv_rs_turing_bar1_straps(&gpu) == 0 && decodes() && !errors);
    CHECK(FIELD_GET(PCI_REBAR_CTRL_BAR_SIZE, config[CTRL / 4]) == BAR1_SIZE);
    CHECK(config[BAR1_REG / 4 + 1] == BAR1_START >> 32);

    /* No ReBAR capability: nothing to compare. An unreadable one is a failure, not "no capability". */
    after_reset();
    has_rebar = false;
    CHECK(nv_rs_turing_bar1_straps(&gpu) == 0 && decodes());
    after_reset();
    read_error_at = CTRL;
    CHECK(nv_rs_turing_bar1_straps(&gpu) == -EIO && !decodes());
    after_reset();
    gone = true;
    CHECK(nv_rs_turing_bar1_straps(&gpu) == -EIO);

    /* Any failed write of the size or the address leaves decode off. */
    for (unsigned int i = 0; i < 3; i++) {
        after_reset();
        write_error_at = fail_write[i];
        CHECK(nv_rs_turing_bar1_straps(&gpu) == -EIO && !decodes() && errors);
    }

    /* reset_done: a good restore keeps the device enabled; repeated failures disable it exactly once. */
    after_reset();
    nv_rs_reset_done(&gpu);
    CHECK(gpu.enables == 1 && (config[PCI_COMMAND / 4] & PCI_COMMAND_MASTER));
    for (int i = 0; i < 2; i++) {
        after_reset();
        write_error_at = CTRL;
        nv_rs_reset_done(&gpu);
        CHECK(gpu.enables == 0 && !decodes() && !(config[PCI_COMMAND / 4] & PCI_COMMAND_MASTER));
    }
    printf("{\"turing_bar1_checks\":%u,\"physical_device_access\":false}\n", checks);
    return 0;
}
