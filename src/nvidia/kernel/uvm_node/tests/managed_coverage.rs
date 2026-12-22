use super::super::*;
use super::*;

#[test]
fn pending_backing_with_closed_owner_is_flushed_only_by_its_held_tree() {
    let page_trees = PageTreesTestGuard::lock();
    let _real = RealFlushGuard;
    const GPU_A: u32 = 0x3101;
    const GPU_B: u32 = 0x3102;
    const CLOSED_A: u16 = 0x51;
    const CLOSED_B: u16 = 0x52;

    for (gpu, closed) in [(GPU_A, CLOSED_A), (GPU_B, CLOSED_B)] {
        let mut tree = SysmemPageTree::new();
        tree.active = true;
        tree.owner = KEPT_OWNER;
        tree.closed_owner = closed;
        tree.hold = TreeHold::Kept;
        tree.gpu_id = gpu;
        tree.tree_id = u64::from(gpu);
        assert_eq!(tree.alloc_page(0), Some(0));
        page_trees.push(tree);
    }

    let (slot, cpu_pages) = {
        let ranges = unsafe { &mut *ptr::addr_of_mut!(MANAGED_RANGES) };
        ranges.clear_and_free();
        push_managed_page(ranges, KEPT_OWNER, 0x2_0000_0000)
    };
    unsafe {
        let slot_ref = &mut (*ptr::addr_of_mut!(MANAGED_RANGES)).as_mut_slice()[slot];
        slot_ref.active = false;
        slot_ref.pending_free = true;
        slot_ref.closed_owner = CLOSED_A;
    }
    TLB_FLUSHES.with(|f| f.borrow_mut().clear());
    TLB_FLUSH_OK.with(|ok| ok.set(false));

    // A unconfirmed flush keeps the pending backing, and only the tree with the matching
    // closed-file identity is asked to flush; the other held tree is not involved.
    assert!(unsafe { nv_rs_uvm_drain_deferred_frees() });
    assert_eq!(TLB_FLUSHES.with(|f| f.borrow().clone()), [(GPU_A, true)]);
    let kept = unsafe { (*ptr::addr_of!(MANAGED_RANGES)).as_slice()[slot] };
    assert!(kept.pending_free && kept.cpu_pages == cpu_pages);
    assert!(TLB_FLUSH_PENDING.load(core::sync::atomic::Ordering::Acquire));

    TLB_FLUSH_OK.with(|ok| ok.set(true));
    assert!(!unsafe { nv_rs_uvm_drain_deferred_frees() });
    let freed = unsafe { (*ptr::addr_of!(MANAGED_RANGES)).as_slice()[slot] };
    assert!(!freed.pending_free && freed.cpu_pages.is_null());
    assert!(!TLB_FLUSH_PENDING.load(core::sync::atomic::Ordering::Acquire));
}

#[test]
fn pending_unmap_blocks_only_its_tree_and_address_reuse_succeeds_across_trees() {
    let page_trees = PageTreesTestGuard::lock();
    let _real = RealFlushGuard;
    const OWNER_A: usize = 0x901;
    const OWNER_B: usize = 0x902;
    const GPU_A: u32 = 0x3103;
    const GPU_B: u32 = 0x3104;
    const TOKEN_A: u64 = 0x201;
    const TOKEN_B: u64 = 0x202;
    const TREE_A: u64 = 0x3011;
    const TREE_B: u64 = 0x3012;
    let base = 0x2_0000_1000u64;

    for (token, owner, gpu, tree_id) in [
        (TOKEN_A, OWNER_A, GPU_A, TREE_A),
        (TOKEN_B, OWNER_B, GPU_B, TREE_B),
    ] {
        let mut tree = SysmemPageTree::new();
        tree.active = true;
        tree.token = token;
        tree.owner = owner;
        tree.gpu_id = gpu;
        tree.tree_id = tree_id;
        assert_eq!(tree.alloc_page(0), Some(0));
        page_trees.push(tree);
    }
    let _fb = EagerFaultBufferGuard::set(GPU_B, false);
    let slot = unsafe {
        let ranges = &mut *ptr::addr_of_mut!(MANAGED_RANGES);
        ranges.clear_and_free();
        let (slot, _pages) = push_managed_page(ranges, OWNER_A, base);
        let e = &mut ranges.as_mut_slice()[slot];
        e.active = false;
        e.pending_free = true;
        e.unmap_pending = true;
        (*ptr::addr_of_mut!(PENDING_MANAGED_UNMAPS))
            .push(PendingManagedUnmap {
                slot,
                tree_id: TREE_A,
            })
            .unwrap();
        slot
    };

    assert!(has_pending_unmap_overlap(OWNER_A, base, PAGE_4K));
    assert!(has_pending_unmap_overlap_for_tree(TREE_A, OWNER_A, base, PAGE_4K));
    assert!(!has_pending_unmap_overlap(OWNER_B, base, PAGE_4K));
    assert!(!has_pending_unmap_overlap_for_tree(TREE_B, OWNER_B, base, PAGE_4K));
    assert!(!has_pending_unmap_overlap_for_tree(
        TREE_B, OWNER_A, base, PAGE_4K
    ));
    let mut backend = KernelUvmBackend::default();
    assert_eq!(
        backend.managed_prefetch_gpu(TOKEN_A, base, PAGE_4K),
        Ok(status::BUSY_RETRY)
    );
    // Another tree of the same owner is not blocked by the per-tree record at this VA.
    assert_eq!(
        backend.managed_prefetch_gpu(TOKEN_B, base, PAGE_4K),
        Ok(status::INVALID_ADDRESS)
    );

    // Once drained, the first slot releases and owner A's tree stops being blocked too.
    TLB_FLUSH_OK.with(|ok| ok.set(true));
    assert!(!unsafe { nv_rs_uvm_drain_deferred_frees() });
    let cleared = unsafe { (*ptr::addr_of!(MANAGED_RANGES)).as_slice()[slot] };
    assert!(!cleared.pending_free && !cleared.unmap_pending);
    assert!(!has_pending_unmap_overlap(OWNER_A, base, PAGE_4K));
    assert!(!has_pending_unmap_overlap_for_tree(TREE_A, OWNER_A, base, PAGE_4K));
    assert_eq!(
        backend.managed_prefetch_gpu(TOKEN_A, base, PAGE_4K),
        Ok(status::INVALID_ADDRESS)
    );
}

#[test]
fn free_managed_range_unmaps_and_flushes_a_held_tree_before_releasing_backing() {
    let page_trees = PageTreesTestGuard::lock();
    let _real = RealFlushGuard;
    let _tlb = TlbInvalidateGuard::completes();
    const OWNER: usize = 0x911;
    const GPU: u32 = 0x3105;
    const TREE: u64 = 0x3013;
    let base = 0x2_0000_2000u64;
    let phys = 0x3_5000_0000u64;

    let mut tree = SysmemPageTree::new();
    tree.active = true;
    tree.owner = OWNER;
    tree.gpu_id = GPU;
    tree.tree_id = TREE;
    tree.hold = TreeHold::Kept;
    assert_eq!(tree.alloc_page(0), Some(0));
    assert!(tree.write_pte_4k(base, expected_sysmem_pte(phys, false)));
    page_trees.push(tree);

    let (slot, cpu_pages) = unsafe {
        let ranges = &mut *ptr::addr_of_mut!(MANAGED_RANGES);
        ranges.clear_and_free();
        push_managed_page(ranges, OWNER, base)
    };
    TLB_FLUSHES.with(|f| f.borrow_mut().clear());
    TLB_FLUSH_OK.with(|ok| ok.set(false));

    unsafe {
        let ranges = &mut *ptr::addr_of_mut!(MANAGED_RANGES);
        free_managed_range_slot(&mut ranges.as_mut_slice()[slot], slot, true);
    }
    let trees = unsafe { &*ptr::addr_of!(PAGE_TREES) };
    assert_eq!(
        read_pte(&trees.as_slice()[0], base),
        0,
        "held tree PTE was not cleared"
    );
    assert_eq!(TLB_FLUSHES.with(|f| f.borrow().clone()), [(GPU, true)]);
    let kept = unsafe { (*ptr::addr_of!(MANAGED_RANGES)).as_slice()[slot] };
    assert!(kept.pending_free && !kept.unmap_pending && kept.cpu_pages == cpu_pages);
    assert!(TLB_FLUSH_PENDING.load(core::sync::atomic::Ordering::Acquire));

    TLB_FLUSH_OK.with(|ok| ok.set(true));
    assert!(!unsafe { nv_rs_uvm_drain_deferred_frees() });
    let freed = unsafe { (*ptr::addr_of!(MANAGED_RANGES)).as_slice()[slot] };
    assert!(!freed.pending_free && freed.cpu_pages.is_null());
}
