/* Host fixture exercising the BAR0/BAR2/BAR1-WC freeze fence against IRQ-context and BAR MMIO. */
#define NV_RS_PCI_HOST_FIXTURE
#include "../../kernel-open/nvidia/pci_adapter.c"
#include <stdio.h>

static struct pci_driver own = {"nvidia_rs"};
static unsigned int checks;
#define CHECK(v) do { assert(v); checks++; } while (0)

int main(void)
{
    struct pci_dev p = {0};
    struct nv_rs_pci *lease = NULL;
    u32 value = 0;
    u64 value64 = 0;
    unsigned int before;
    u32 words[2] = {0xa1a2a3a4, 0xb1b2b3b4};
    u64 vals[2] = {0x1111111111111111ULL, 0x2222222222222222ULL};
    u64 dmas[2] = {0x4000, 0x8000};

    p.driver = &own;
    p.vendor = 0x10de;
    p.class = 0x030000;
    p.references = 1;
    p.start = 0x100000;
    p.length = sizeof mmio;
    p.flags = IORESOURCE_MEM;
    CHECK(!nv_rs_pci_open(&p, &lease));
    mmio[0x24 / 4] = 0x12345678;

    /* IRQ-context MMIO is admitted while the BAR is not frozen. */
    CHECK(!nv_rs_pci_read32_irq(lease, 0x24, &value));
    CHECK(value == 0x12345678);
    CHECK(!nv_rs_pci_write32_irq(lease, 0x24, 0xdeadbeef));
    CHECK(mmio_writes == 1);
    CHECK(!nv_rs_pci_bar2_map(lease, sizeof mmio));
    CHECK(!nv_rs_pci_bar2_read32(lease, 0x24, &value));
    CHECK(value == 0xdeadbeef);

    /* A mapped BAR1 WC window is admitted while the BAR is not frozen. */
    lease->bar1_wc = (void __iomem *)mmio;
    lease->bar1_wc_length = sizeof mmio;
    mmio[0] = 0x11223344;
    mmio[1] = 0x55667788;
    CHECK(!nv_rs_pci_bar1_wc_read64(lease, 0, &value64));
    CHECK(value64 == 0x5566778811223344ULL);
    CHECK(!nv_rs_pci_bar1_wc_write_words(lease, 0, words, 2));
    CHECK(mmio[0] == 0xa1a2a3a4 && mmio[1] == 0xb1b2b3b4);
    CHECK(!nv_rs_pci_bar1_wc_fill32(lease, 0, 0x5a5a5a5a, 2));
    CHECK(mmio[0] == 0x5a5a5a5a && mmio[1] == 0x5a5a5a5a);
    CHECK(!nv_rs_pci_bar1_wc_write64(lease, 0, 0x0102030405060708ULL));
    CHECK(mmio[0] == 0x05060708 && mmio[1] == 0x01020304);
    CHECK(!nv_rs_pci_bar1_wc_write64_batch(lease, 0, vals, 2));
    CHECK(mmio[0] == 0x11111111 && mmio[1] == 0x11111111 &&
          mmio[2] == 0x22222222 && mmio[3] == 0x22222222);
    CHECK(!nv_rs_pci_bar1_wc_zero64_batch(lease, 0, 2));
    CHECK(mmio[0] == 0 && mmio[1] == 0 && mmio[2] == 0 && mmio[3] == 0);
    CHECK(!nv_rs_pci_bar1_wc_write_vram_ptes(lease, 0, 0x1000, 0x1000, 0x3, 2));
    CHECK(mmio[0] == 0x103 && mmio[1] == 0 && mmio[2] == 0x203 && mmio[3] == 0);
    CHECK(!nv_rs_pci_bar1_wc_write_sysmem_ptes(lease, 0, dmas, 0x5, 2));
    CHECK(mmio[0] == 0x405 && mmio[1] == 0 && mmio[2] == 0x805 && mmio[3] == 0);

    /* Once the freeze returns, IRQ-context, mapped BAR2 and mapped BAR1 WC
     * accesses are refused without MMIO, and no new BAR2 mapping starts. */
    nv_rs_pci_set_bar0_frozen(lease, true);
    before = mmio_reads;
    value = 0;
    CHECK(nv_rs_pci_read32_irq(lease, 0x24, &value) == -ENODEV);
    CHECK(value == ~0U && mmio_reads == before);
    before = mmio_writes;
    CHECK(nv_rs_pci_write32_irq(lease, 0x24, 1) == -ENODEV);
    CHECK(mmio_writes == before);
    before = mmio_reads;
    value = 0;
    CHECK(nv_rs_pci_bar2_read32(lease, 0x24, &value) == -ENODEV);
    CHECK(value == 0 && mmio_reads == before);
    before = mmio_writes;
    CHECK(nv_rs_pci_bar2_write32(lease, 0x24, 1) == -ENODEV);
    CHECK(mmio_writes == before);
    before = mmio_reads;
    value64 = 0;
    CHECK(nv_rs_pci_bar1_wc_read64(lease, 0, &value64) == -ENODEV);
    CHECK(value64 == 0 && mmio_reads == before);
    before = mmio_writes;
    CHECK(nv_rs_pci_bar1_wc_write64(lease, 0, 1) == -ENODEV);
    CHECK(nv_rs_pci_bar1_wc_write64_batch(lease, 0, vals, 2) == -ENODEV);
    CHECK(nv_rs_pci_bar1_wc_zero64_batch(lease, 0, 2) == -ENODEV);
    CHECK(nv_rs_pci_bar1_wc_write_words(lease, 0, words, 2) == -ENODEV);
    CHECK(nv_rs_pci_bar1_wc_fill32(lease, 0, 0, 2) == -ENODEV);
    CHECK(nv_rs_pci_bar1_wc_write_vram_ptes(lease, 0, 0, 0, 0, 2) == -ENODEV);
    CHECK(nv_rs_pci_bar1_wc_write_sysmem_ptes(lease, 0, dmas, 0, 2) == -ENODEV);
    CHECK(mmio_writes == before);

    /* The freeze fence also refuses a fresh BAR2 mapping. */
    nv_rs_pci_bar2_unmap(lease);
    CHECK(nv_rs_pci_bar2_map(lease, sizeof mmio) == -ENODEV);
    CHECK(lease->bar2 == NULL);

    /* Clearing the freeze re-admits BAR0 and BAR2 mapping/access. */
    nv_rs_pci_set_bar0_frozen(lease, false);
    CHECK(!lease->irq_access.held);
    CHECK(!nv_rs_pci_read32_irq(lease, 0x24, &value));
    CHECK(value == 0xdeadbeef);
    CHECK(!nv_rs_pci_bar2_map(lease, sizeof mmio));
    CHECK(!nv_rs_pci_bar2_read32(lease, 0x24, &value));
    CHECK(value == 0xdeadbeef);
    value64 = 0;
    CHECK(!nv_rs_pci_bar1_wc_read64(lease, 0, &value64));
    CHECK(value64 == 0x405);
    nv_rs_pci_bar2_unmap(lease);

    nv_rs_pci_put(lease);
    printf("irq-freeze checks=%u\n", checks);
    return 0;
}