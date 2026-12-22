/* Host fixture exercising the BAR0/BAR2 freeze fence against IRQ-context and BAR2 MMIO. */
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
    unsigned int before;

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

    /* Once the freeze returns, IRQ-context and mapped BAR2 accesses are
     * refused without MMIO, and no new BAR2 mapping starts. */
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
    nv_rs_pci_bar2_unmap(lease);

    nv_rs_pci_put(lease);
    printf("irq-freeze checks=%u\n", checks);
    return 0;
}