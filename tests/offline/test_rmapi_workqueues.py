import os
from pathlib import Path
import re
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[2]


def function(file, name):
    source = (ROOT / "kernel-open/nvidia" / file).read_text()
    return re.search(rf"(?m)^(?:static (?:inline )?)?(?:void|int|bool|unsigned long) {name}\([^;]*?\)\n\{{[\s\S]*?\n\}}", source).group()


FIXTURE = r"""
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>

struct device { bool tree_backing, cpu_dma, rmapi_dma; };
struct nv_rs_pci { struct device dev; };
struct work_struct { int unused; };
struct delayed_work { struct work_struct work; };
struct nv_rs_gpu_owner { void *pci; void *gpu; struct delayed_work retry; bool retiring_dma; };

#define container_of(ptr, type, member) ((type *)((char *)(ptr) - offsetof(type, member)))
#define to_delayed_work(ptr) container_of(ptr, struct delayed_work, work)
#define READ_ONCE(x) (x)
#define WRITE_ONCE(x, v) ((x) = (v))
#define DECLARE_DELAYED_WORK(name, fn) struct delayed_work name
#define DEFINE_SPINLOCK(name) bool name
#define spin_lock_irqsave(lock, flags) do { (flags) = 0; assert(!*(lock)); *(lock) = true; } while (0)
#define spin_unlock_irqrestore(lock, flags) do { (void)(flags); assert(*(lock)); *(lock) = false; } while (0)
#define msecs_to_jiffies(ms) (ms)
#define atomic_read(x) (*(x))
#define wait_event(q, condition) assert(condition)

static bool drained, timer_pending, nv_rs_uvm_lock;
static struct nv_rs_pci pci;
static unsigned retries, released, callback_delay, pending_owners;
static void *cleanup_queue = (void *)1;
static struct nv_rs_gpu_owner owner;

static void destroy_workqueue(void *queue) { assert(queue && !timer_pending); }
static unsigned nv_rs_pci_gpu_id(void *lease) { assert(lease == &pci); return 7; }
static void mutex_lock(bool *lock) { assert(!*lock); *lock = true; }
static void mutex_unlock(bool *lock) { assert(*lock); *lock = false; }
static struct device *nv_rs_pci_device(struct nv_rs_pci *lease) { return &lease->dev; }
static void nv_rs_rmapi_allocs_unmap_dev(struct device *dev)
{
    assert(drained && dev->rmapi_dma);
    dev->rmapi_dma = false;
}
static void nv_rs_uvm_retire_gpu_page_trees(struct device *dev)
{
    assert(nv_rs_uvm_lock && drained && dev->tree_backing && dev->cpu_dma);
    dev->tree_backing = false;
}
static void nv_rs_uvm_unmap_gpu_dev(struct device *dev)
{
    assert(nv_rs_uvm_lock && drained && !dev->tree_backing && dev->cpu_dma);
    dev->cpu_dma = false;
}
void nv_rs_uvm_retire_pci_dma(struct device *dev);
void nv_rs_rmapi_retire_pci_dma(struct nv_rs_pci *lease);

static bool nv_rs_gpu_pm_retry_dma_leases(unsigned gpu)
{
    assert(gpu == 7);
    if (!drained)
        return false;
    nv_rs_rmapi_retire_pci_dma(&pci);
    return true;
}

static void schedule_retry(void *item) { assert(item == &owner); retries++; timer_pending = true; }
static void nv_rs_gpu_release_driver(void *gpu) { assert(gpu && pending_owners == 1); pending_owners--; released++; }
static void nv_rs_gpu_retry_cleanup(void *gpu) { assert(gpu && !"unexpected cleanup"); }

static void schedule_delayed_work(struct delayed_work *work, unsigned delay)
{
    assert(work);
    timer_pending = true;
    callback_delay = delay;
}

static void cancel_delayed_work_sync(struct delayed_work *work) { assert(work); timer_pending = false; }
"""

CHECKS = r"""
static void run_timer(void)
{
    assert(timer_pending);
    timer_pending = false;
    retry_worker(&owner.retry.work);
}

int main(void)
{
    pci.dev = (struct device){ true, true, true };
    owner = (struct nv_rs_gpu_owner){ .pci = &pci, .gpu = &owner, .retiring_dma = true };
    pending_owners = 1;
    retry_worker(&owner.retry.work);
    assert(retries == 1 && released == 0 && timer_pending);
    run_timer();
    assert(retries == 2 && released == 0 && timer_pending && owner.retiring_dma);
    assert(pci.dev.tree_backing && pci.dev.cpu_dma && pci.dev.rmapi_dma);
    drained = true;
    run_timer();
    nv_rs_gpu_owner_queue_destroy();
    assert(!cleanup_queue && !timer_pending && pending_owners == 0 && released == 1);
    assert(!pci.dev.tree_backing && !pci.dev.cpu_dma && !pci.dev.rmapi_dma);

    nv_rs_uvm_queue_backing_reclaim(false);
    assert(timer_pending && callback_delay == 0);
    timer_pending = false;
    nv_rs_uvm_queue_backing_reclaim(true);
    assert(timer_pending && callback_delay > 0);
    nv_rs_rmapi_stop_backing_reclaim();
    assert(!timer_pending);
    nv_rs_uvm_queue_backing_reclaim(true);
    nv_rs_uvm_queue_backing_reclaim(false);
    assert(!timer_pending);
}
"""




GPU_NICE_FIXTURE = r"""
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

typedef uint32_t u32;
typedef uint64_t u64;
typedef int atomic_t;
#define NSEC_PER_MSEC 1000000ULL

struct work_struct { int unused; };
struct delayed_work { struct work_struct work; };
struct workqueue_struct { const char *name; };

#define ATOMIC_INIT(v) (v)
#define DEFINE_SPINLOCK(name) bool name
#define DECLARE_DELAYED_WORK(name, fn) struct delayed_work name
#define atomic_read(x) (*(x))
#define atomic_set(x, v) (*(x) = (v))
#define likely(x) (x)
#define unlikely(x) (x)
static inline void atomic_inc(atomic_t *a) { (*a)++; }
static inline void atomic_dec(atomic_t *a) { (*a)--; }
#define smp_mb() do { } while (0)
static inline int atomic_xchg(atomic_t *v, int n) { int old = *v; *v = n; return old; }
static unsigned long sim_hz = 1000;
static u64 sim_subtick_ns;
static inline unsigned long msecs_to_jiffies(unsigned int ms)
{
    if (ms == 0)
        return 0;
    return ((unsigned long)ms * sim_hz + 999UL) / 1000UL;
}
#define time_after(a, b) ((long)((b) - (a)) < 0)
#define time_before(a, b) time_after((b), (a))
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))

static struct workqueue_struct system_dfl_wq_inst = { "system_dfl" };
static struct workqueue_struct gpu_nice_wq_inst = { "nv_rs_gpu_nice" };
#define NV_RS_SYSTEM_DFL_WQ (&system_dfl_wq_inst)

static unsigned long jiffies = 1000;
static bool nv_rs_rmapi_lock;
static void *nv_rs_rmapi_state = (void *)1;
static DEFINE_SPINLOCK(nv_rs_gpu_nice_sched_lock);
static atomic_t nv_rs_rmapi_lock_waiters = ATOMIC_INIT(0);
static atomic_t nv_rs_gpu_nice_stopping = ATOMIC_INIT(0);
static atomic_t nv_rs_gpu_nice_yield_req = ATOMIC_INIT(0);
static int nv_rs_gpu_nice_yield_wq;
static unsigned yield_wait_calls;
static unsigned yield_wake_calls;
static unsigned sim_handoff_waiters;
static bool sim_interruptible_eintr;
static bool sim_yield_wait_eintr;
static void (*sim_yield_wait_step)(void);
static void (*sim_mutex_wait_step)(void);
#define NV_TEST_EINTR 4
#define NV_TEST_ERESTARTSYS 512
static void wake_up_all(int *wq) { (void)wq; yield_wake_calls++; }
#define wait_event(wq, cond) do {                                              \
    (void)&(wq);                                                               \
    while (!(cond)) {                                                          \
        yield_wait_calls++;                                                    \
        assert(sim_yield_wait_step != NULL);                                   \
        sim_yield_wait_step();                                                 \
    }                                                                          \
} while (0)
#define wait_event_interruptible(wq, cond) ({                                  \
    int __rc = 0;                                                              \
    (void)&(wq);                                                               \
    while (!(cond)) {                                                          \
        yield_wait_calls++;                                                    \
        if (sim_yield_wait_eintr) {                                            \
            sim_yield_wait_eintr = false;                                      \
            __rc = -NV_TEST_ERESTARTSYS;                                       \
            break;                                                             \
        }                                                                      \
        assert(sim_yield_wait_step != NULL);                                   \
        sim_yield_wait_step();                                                 \
    }                                                                          \
    __rc;                                                                      \
})
static struct workqueue_struct *nv_rs_gpu_nice_wq = &gpu_nice_wq_inst;
static bool nv_rs_gpu_nice_armed;
static unsigned long nv_rs_gpu_nice_due_min;
static unsigned long nv_rs_gpu_nice_due_max;
static bool nv_rs_gpu_nice_poll_due_valid;
static unsigned long nv_rs_gpu_nice_next_poll_jiffies;
static bool nv_rs_gpu_nice_batch_due_valid;
static u64 nv_rs_gpu_nice_next_batch_ns;
static unsigned long ktime_post_advance_jiffies;
static unsigned ktime_post_advance_skip;
static u64 ktime_get_ns(void)
{
    u64 ts = (u64)jiffies * (1000000000ULL / (u64)sim_hz) + sim_subtick_ns;
    if (ktime_post_advance_jiffies) {
        if (ktime_post_advance_skip) {
            ktime_post_advance_skip--;
        } else {
            jiffies += ktime_post_advance_jiffies;
            ktime_post_advance_jiffies = 0;
        }
    }
    return ts;
}
static atomic_t nv_rs_gpu_nice_waiting = ATOMIC_INIT(0);
static unsigned int nv_rs_gpu_nice_contend_misses;
static bool unlock_before_confirm_trylock;
static unsigned trylock_calls;
static void nv_rs_gpu_nice_work_fn(struct work_struct *work);
static DECLARE_DELAYED_WORK(nv_rs_gpu_nice_work, nv_rs_gpu_nice_work_fn);

/* Simulated kernel workqueue state */
static bool dwork_pending;
static struct workqueue_struct *dwork_last_wq;
static unsigned long dwork_due;
static unsigned long dwork_last_delay;
static unsigned queue_calls;
static unsigned mod_calls;
static unsigned cancel_calls;
static unsigned destroy_calls;
static unsigned sched_lock_calls;
static bool stopping_set_under_sched_lock;
static unsigned long queue_advance_jiffies;
static unsigned long queue_post_advance_jiffies;
static unsigned long mod_advance_jiffies;
static unsigned long mod_post_advance_jiffies;
static unsigned long unlock_pre_advance_jiffies;
static unsigned long sched_lock_pre_advance_jiffies;
static unsigned long arm_post_unlock_pause_jiffies;
static bool inject_concurrent_poll_on_lock;
static bool inject_in_progress_enqueue_on_shutdown_lock;
static bool stub_continuing;

/* Simulated RMAPI / Rust callback state */
static bool rmapi_lock_contended;
static bool stub_has_tracked = true;
static bool stub_more_pending;
static unsigned sync_all_calls;
static bool sync_all_last_tick_backoff;
static u32 sync_all_last_budget;
static unsigned drain_calls;
static bool drain_last_tick_backoff;
static u32 drain_last_budget;
static unsigned long sync_advance_jiffies;
static unsigned long drain_advance_jiffies;

static void nv_rs_gpu_nice_schedule_if_active(bool has_tracked);

static void spin_lock_irqsave_impl(bool *lock, unsigned long *flags)
{
    sched_lock_calls++;
    if (sched_lock_pre_advance_jiffies) {
        jiffies += sched_lock_pre_advance_jiffies;
        sched_lock_pre_advance_jiffies = 0;
    }
    if (inject_concurrent_poll_on_lock) {
        /* Simulate another CPU queuing a 250 ms poll after the workqueue
         * dequeued the current invocation and before work_fn takes sched_lock. */
        inject_concurrent_poll_on_lock = false;
        nv_rs_gpu_nice_schedule_if_active(true);
    }
    if (inject_in_progress_enqueue_on_shutdown_lock) {
        /* Simulate an in-progress scheduler holding sched_lock when shutdown
         * begins: it finishes queuing before shutdown acquires sched_lock to
         * set stopping=1, so cancel_delayed_work_sync() must then cancel it. */
        inject_in_progress_enqueue_on_shutdown_lock = false;
        nv_rs_gpu_nice_schedule_if_active(true);
    }
    *flags = 0;
    assert(!*lock);
    *lock = true;
}

#define spin_lock_irqsave(lock, flags) spin_lock_irqsave_impl((lock), &(flags))
#define spin_unlock_irqrestore(lock, flags) do { \
    (void)(flags); \
    assert(*(lock)); \
    if ((lock) == &nv_rs_gpu_nice_sched_lock && atomic_read(&nv_rs_gpu_nice_stopping)) \
        stopping_set_under_sched_lock = true; \
    *(lock) = false; \
} while (0)

static bool delayed_work_pending(struct delayed_work *dwork)
{
    assert(dwork == &nv_rs_gpu_nice_work);
    return dwork_pending;
}

static bool queue_delayed_work(struct workqueue_struct *wq, struct delayed_work *dwork, unsigned long delay)
{
    assert(wq && dwork == &nv_rs_gpu_nice_work);
    queue_calls++;
    if (queue_advance_jiffies) {
        jiffies += queue_advance_jiffies;
        queue_advance_jiffies = 0;
    }
    if (dwork_pending) {
        if (queue_post_advance_jiffies) {
            jiffies += queue_post_advance_jiffies;
            queue_post_advance_jiffies = 0;
        }
        return false;
    }
    dwork_pending = true;
    dwork_last_wq = wq;
    dwork_last_delay = delay;
    dwork_due = jiffies + delay;
    if (queue_post_advance_jiffies) {
        jiffies += queue_post_advance_jiffies;
        queue_post_advance_jiffies = 0;
    }
    return true;
}

static bool mod_delayed_work(struct workqueue_struct *wq, struct delayed_work *dwork, unsigned long delay)
{
    bool was_pending = dwork_pending;
    assert(wq && dwork == &nv_rs_gpu_nice_work);
    mod_calls++;
    if (mod_advance_jiffies) {
        jiffies += mod_advance_jiffies;
        mod_advance_jiffies = 0;
    }
    dwork_pending = true;
    dwork_last_wq = wq;
    dwork_last_delay = delay;
    dwork_due = jiffies + delay;
    if (mod_post_advance_jiffies) {
        jiffies += mod_post_advance_jiffies;
        mod_post_advance_jiffies = 0;
    }
    return was_pending;
}

static bool cancel_delayed_work(struct delayed_work *dwork)
{
    bool was_pending = dwork_pending;
    assert(dwork == &nv_rs_gpu_nice_work);
    dwork_pending = false;
    return was_pending;
}

static void cancel_delayed_work_sync(struct delayed_work *dwork)
{
    assert(dwork == &nv_rs_gpu_nice_work);
    /* Stopping must be serialized under sched_lock BEFORE cancellation begins. */
    assert(!nv_rs_gpu_nice_sched_lock);
    assert(atomic_read(&nv_rs_gpu_nice_stopping) == 1 && stopping_set_under_sched_lock);
    cancel_calls++;
    dwork_pending = false;
}

static void destroy_workqueue(struct workqueue_struct *wq)
{
    /* Cancellation must complete before workqueue destruction. */
    assert(wq == &gpu_nice_wq_inst);
    assert(cancel_calls > 0 && !dwork_pending && !nv_rs_gpu_nice_armed);
    destroy_calls++;
}

static void nv_rs_gpu_nice_kick_if_waiting(void);
static inline void nv_rs_rmapi_lock_release(void);

static bool mutex_trylock(bool *lock)
{
    assert(lock == &nv_rs_rmapi_lock);
    trylock_calls++;
    if (unlock_before_confirm_trylock && atomic_read(&nv_rs_gpu_nice_waiting)) {
        /* Simulate holder calling production nv_rs_rmapi_lock_release() between
         * atomic_set(&waiting, 1) and confirmation mutex_trylock(), queuing a
         * 0-delay wakeup via production nv_rs_gpu_nice_kick_if_waiting(). */
        unlock_before_confirm_trylock = false;
        nv_rs_rmapi_lock_release();
    }
    if (rmapi_lock_contended || *lock)
        return false;
    *lock = true;
    return true;
}

static void mutex_lock(bool *lock)
{
    assert(lock == &nv_rs_rmapi_lock);
    *lock = true;
}

static int mutex_lock_interruptible(bool *lock)
{
    assert(lock == &nv_rs_rmapi_lock);
    if (sim_mutex_wait_step) {
        void (*fn)(void) = sim_mutex_wait_step;
        sim_mutex_wait_step = NULL;
        fn();
    }
    if (sim_interruptible_eintr) {
        sim_interruptible_eintr = false;
    sim_yield_wait_eintr = false;
    sim_yield_wait_step = NULL;
    sim_mutex_wait_step = NULL;
        return -NV_TEST_EINTR; /* -EINTR */
    }
    *lock = true;
    return 0;
}

static void mutex_unlock(bool *lock)
{
    assert(lock == &nv_rs_rmapi_lock && *lock);
    if (unlock_pre_advance_jiffies) {
        /* Pause BEFORE releasing nv_rs_rmapi_lock (mutex still held). */
        jiffies += unlock_pre_advance_jiffies;
        unlock_pre_advance_jiffies = 0;
    }
    if (sim_handoff_waiters > 0) {
        /* Model direct Linux mutex handoff to a pre-existing queued waiter:
         * lock stays held while the queued waiter takes ownership. */
        sim_handoff_waiters--;
        atomic_dec(&nv_rs_rmapi_lock_waiters);
        *lock = true;
    } else {
        *lock = false;
    }
    if (arm_post_unlock_pause_jiffies) {
        sched_lock_pre_advance_jiffies = arm_post_unlock_pause_jiffies;
        arm_post_unlock_pause_jiffies = 0;
    }
}

static bool nv_rs_gpu_nice_is_continuing(void *node)
{
    assert(node == nv_rs_rmapi_state && nv_rs_rmapi_lock);
    return stub_continuing;
}

static bool nv_rs_gpu_nice_sync_all_locked(bool tick_backoff, u32 max_actions)
{
    assert(nv_rs_rmapi_lock);
    sync_all_calls++;
    sync_all_last_tick_backoff = tick_backoff;
    sync_all_last_budget = max_actions;
    if (sync_advance_jiffies) {
        jiffies += sync_advance_jiffies;
        sync_advance_jiffies = 0;
    }
    stub_continuing = stub_more_pending;
    return stub_more_pending;
}

static bool nv_rs_gpu_nice_drain(void *node, bool tick_backoff, u32 max_actions)
{
    assert(node == nv_rs_rmapi_state && nv_rs_rmapi_lock);
    drain_calls++;
    drain_last_tick_backoff = tick_backoff;
    drain_last_budget = max_actions;
    if (drain_advance_jiffies) {
        jiffies += drain_advance_jiffies;
        drain_advance_jiffies = 0;
    }
    stub_continuing = stub_more_pending;
    return stub_more_pending;
}

static bool nv_rs_gpu_nice_has_tracked(void *node)
{
    assert(node == nv_rs_rmapi_state && nv_rs_rmapi_lock);
    return stub_has_tracked;
}
"""

GPU_NICE_CHECKS = r"""
static void reset_state(void)
{
    sim_hz = 1000;
    sim_subtick_ns = 0;
    jiffies = 1000;
    nv_rs_rmapi_lock = false;
    nv_rs_rmapi_state = (void *)1;
    nv_rs_gpu_nice_sched_lock = false;
    atomic_set(&nv_rs_rmapi_lock_waiters, 0);
    atomic_set(&nv_rs_gpu_nice_stopping, 0);
    atomic_set(&nv_rs_gpu_nice_yield_req, 0);
    yield_wait_calls = 0;
    yield_wake_calls = 0;
    sim_handoff_waiters = 0;
    sim_interruptible_eintr = false;
    nv_rs_gpu_nice_wq = &gpu_nice_wq_inst;
    nv_rs_gpu_nice_armed = false;
    nv_rs_gpu_nice_due_min = 0;
    nv_rs_gpu_nice_due_max = 0;
    nv_rs_gpu_nice_poll_due_valid = false;
    nv_rs_gpu_nice_next_poll_jiffies = 0;
    nv_rs_gpu_nice_batch_due_valid = false;
    nv_rs_gpu_nice_next_batch_ns = 0;
    atomic_set(&nv_rs_gpu_nice_waiting, 0);
    nv_rs_gpu_nice_contend_misses = 0;
    unlock_before_confirm_trylock = false;
    trylock_calls = 0;
    dwork_pending = false;
    dwork_last_wq = NULL;
    dwork_due = 0;
    dwork_last_delay = 0;
    queue_calls = 0;
    mod_calls = 0;
    cancel_calls = 0;
    destroy_calls = 0;
    sched_lock_calls = 0;
    stopping_set_under_sched_lock = false;
    queue_advance_jiffies = 0;
    queue_post_advance_jiffies = 0;
    mod_advance_jiffies = 0;
    mod_post_advance_jiffies = 0;
    unlock_pre_advance_jiffies = 0;
    sched_lock_pre_advance_jiffies = 0;
    arm_post_unlock_pause_jiffies = 0;
    ktime_post_advance_jiffies = 0;
    ktime_post_advance_skip = 0;
    inject_concurrent_poll_on_lock = false;
    inject_in_progress_enqueue_on_shutdown_lock = false;
    stub_continuing = false;
    rmapi_lock_contended = false;
    stub_has_tracked = true;
    stub_more_pending = false;
    sync_all_calls = 0;
    drain_calls = 0;
    sync_advance_jiffies = 0;
    drain_advance_jiffies = 0;
}

static void assert_enclosure(void)
{
    assert(nv_rs_gpu_nice_armed && dwork_pending);
    assert(!time_after(nv_rs_gpu_nice_due_min, dwork_due));
    assert(!time_before(nv_rs_gpu_nice_due_max, dwork_due));
}

static void dispatch_worker_late(unsigned long slack)
{
    /* Linux workqueue clears WORK_STRUCT_PENDING_BIT before invoking callback.
     * Never move simulated time backward when a queued successor became overdue;
     * optional `slack` models timer-wheel coalescing / delayed dispatch. */
    assert(dwork_pending);
    if (time_before(jiffies, dwork_due)) {
        jiffies = dwork_due;
        sim_subtick_ns = 0;
    }
    if (slack) {
        jiffies += slack;
        sim_subtick_ns = 0;
    }
    dwork_pending = false;
    nv_rs_gpu_nice_work_fn(&nv_rs_gpu_nice_work.work);
}

static void dispatch_worker(void)
{
    dispatch_worker_late(0);
}

static void step_engage_yield_while_queued(void)
{
    /* Simulates the worker hitting starvation (misses >= 7) AFTER the caller has
     * already passed nv_rs_rmapi_wait_gpu_nice_yield() and joined mutex_lock_interruptible(). */
    assert(atomic_read(&nv_rs_rmapi_lock_waiters) == 1);
    atomic_set(&nv_rs_gpu_nice_yield_req, 1);
    atomic_set(&nv_rs_gpu_nice_waiting, 1);
}

static void step_finish_holder_and_dispatch_worker(void)
{
    /* Simulates competing holder finishing while a new caller sleeps on yield_wq:
     * non-blocking trylock callers are refused while yield_req == 1, the worker runs
     * its bounded batch via mutex_trylock(), clears yield_req, and wakes yield_wq. */
    assert(!nv_rs_rmapi_lock_trylock());
    nv_rs_rmapi_lock_release();
    assert(!nv_rs_rmapi_lock);
    assert(!nv_rs_rmapi_lock_trylock()); /* still refused until worker runs */
    dispatch_worker();
    assert(sync_all_calls == 1 && atomic_read(&nv_rs_gpu_nice_yield_req) == 0);
}

int main(void)
{
    /* 1. Dedicated workqueue routing and fallback when wq is NULL. */
    reset_state();
    nv_rs_gpu_nice_schedule_if_active(true);
    assert(dwork_pending && dwork_last_wq == &gpu_nice_wq_inst);
    assert(dwork_last_delay == NV_RS_GPU_NICE_POLL_MS && dwork_due == 1250);
    assert_enclosure();

    reset_state();
    nv_rs_gpu_nice_wq = NULL;
    nv_rs_gpu_nice_schedule_if_active(true);
    assert(dwork_pending && dwork_last_wq == NV_RS_SYSTEM_DFL_WQ);

    /* 2. Sustained non-spinning contention (>10 misses across full co-prime cycle) never
     * blocks or spins; when the holder releases nv_rs_rmapi_lock, nv_rs_rmapi_lock_release()
     * immediately wakes the worker (delay 0) for guaranteed progress. */
    reset_state();
    nv_rs_gpu_nice_schedule_if_active(true);
    nv_rs_rmapi_lock = true; /* held by another CPU */
    {
        unsigned expected[] = { 50U, 37U, 29U, 19U, 13U, 11U, 7U };
        for (size_t i = 0; i < 10; i++) {
            unsigned long prev = dwork_due;
            unsigned want = expected[i % ARRAY_SIZE(expected)];
            dispatch_worker();
            assert(sync_all_calls == 0 && drain_calls == 0);
            assert(atomic_read(&nv_rs_gpu_nice_waiting) == 1);
            assert(dwork_pending && dwork_last_wq == &gpu_nice_wq_inst);
            assert(dwork_last_delay == want && dwork_due == prev + want);
            assert_enclosure();
        }
        /* Holder calls production nv_rs_rmapi_lock_release() -> immediate 0-delay wakeup. */
        unsigned long release_jiffies = jiffies;
        nv_rs_rmapi_lock_release();
        assert(!nv_rs_rmapi_lock && atomic_read(&nv_rs_gpu_nice_waiting) == 0);
        assert(dwork_pending && dwork_last_delay == 0 && dwork_due == release_jiffies);
        dispatch_worker();
        assert(sync_all_calls == 1 && sync_all_last_tick_backoff);
        assert(nv_rs_gpu_nice_contend_misses == 0 && atomic_read(&nv_rs_gpu_nice_waiting) == 0);
    }

    /* 2a. Confirmation-trylock race with production unlock + kick and more_pending = true:
     * holder calls production nv_rs_rmapi_lock_release() after waiting=1 and before confirm
     * trylock, queueing a 0-delay wakeup. Worker's confirmation trylock succeeds, cancels
     * the consumed 0-delay successor, runs batch 1, and paces batch 2 at 20 ms (1270). */
    reset_state();
    nv_rs_gpu_nice_schedule_if_active(true); /* armed for 1250 */
    nv_rs_rmapi_lock = true;
    stub_more_pending = true;
    unlock_before_confirm_trylock = true;
    dispatch_worker();
    assert(trylock_calls == 2 && sync_all_calls == 1 && stub_continuing);
    assert(atomic_read(&nv_rs_gpu_nice_waiting) == 0);
    assert(dwork_pending && dwork_last_delay == NV_RS_GPU_NICE_BATCH_MS + 1 && dwork_due == 1271);
    assert_enclosure();

    /* 2d. Sustained lock handoff: repeated production unlocks where another caller
     * immediately reacquires the mutex before worker dispatch must NOT create an
     * unbounded 0-delay wakeup loop. Only 1 immediate kick per full co-prime cycle
     * is armed; intermediate misses enforce the delayed retry cadence, and once
     * the lock stays free the worker promptly recovers. */
    reset_state();
    nv_rs_gpu_nice_schedule_if_active(true); /* armed for 1250 */
    nv_rs_rmapi_lock = true;
    {
        unsigned expected[] = { 50U, 37U, 29U, 19U, 13U, 11U, 7U };
        unsigned immediate_kicks = 0;

        /* Miss 0 at 1250 arms waiting=1; unlock kicks immediately, thief steals lock. */
        dispatch_worker();
        assert(atomic_read(&nv_rs_gpu_nice_waiting) == 1 && dwork_last_delay == 50);
        nv_rs_rmapi_lock_release();
        assert(dwork_last_delay == 0 && atomic_read(&nv_rs_gpu_nice_waiting) == 0);
        immediate_kicks++;
        nv_rs_rmapi_lock = true; /* another caller immediately reacquires */

        /* Misses 1..6 must NOT arm waiting=1: unlocks during these steps produce 0 kicks,
         * enforcing the co-prime delayed retry spacing (37, 29, 19, 13, 11, 7 ms). */
        for (size_t i = 1; i < ARRAY_SIZE(expected); i++) {
            unsigned long fire_j = dwork_due;
            dispatch_worker();
            assert(sync_all_calls == 0 && atomic_read(&nv_rs_gpu_nice_waiting) == 0);
            assert(dwork_last_delay == expected[i] && dwork_due == fire_j + expected[i]);
            /* Simulated handoff unlock + immediate reacquire must NOT pull in to 0 delay. */
            nv_rs_rmapi_lock_release();
            assert(dwork_last_delay == expected[i] && dwork_due == fire_j + expected[i]);
            nv_rs_rmapi_lock = true;
        }
        assert(immediate_kicks == 1);

        /* Miss 7 (start of next cycle, idx==0) arms one fresh waiting=1; when the lock
         * finally stays free after unlock, worker wakes immediately and makes progress. */
        dispatch_worker();
        assert(atomic_read(&nv_rs_gpu_nice_waiting) == 1 && dwork_last_delay == 50);
        nv_rs_rmapi_lock_release();
        assert(dwork_last_delay == 0 && !nv_rs_rmapi_lock);
        dispatch_worker();
        assert(sync_all_calls == 1 && sync_all_last_tick_backoff);
        assert(nv_rs_gpu_nice_contend_misses == 0 && atomic_read(&nv_rs_gpu_nice_waiting) == 0);
    }

    /* 2c. Backup-retry first-trylock unlock race: prior miss left waiting=1 and armed
     * a 50 ms backup retry for 1300. After callback entry at 1300 (before first trylock),
     * holder calls production nv_rs_rmapi_lock_release(), consuming waiting=1 and queuing
     * a 0-delay successor. First trylock succeeds, cancels that consumed successor, runs
     * batch 1, and schedules batch 2 after 20 ms (1320) rather than immediately. */
    reset_state();
    nv_rs_gpu_nice_schedule_if_active(true); /* armed for 1250 */
    nv_rs_rmapi_lock = true;
    dispatch_worker(); /* miss 0 at 1250 -> waiting=1, backup at 1300 */
    assert(atomic_read(&nv_rs_gpu_nice_waiting) == 1 && dwork_due == 1300);
    stub_more_pending = true;
    unlock_before_confirm_trylock = true; /* fires on first trylock since waiting is already 1 */
    trylock_calls = 0;
    dispatch_worker(); /* runs at 1300 */
    assert(trylock_calls == 1 && sync_all_calls == 1 && stub_continuing);
    assert(atomic_read(&nv_rs_gpu_nice_waiting) == 0 && nv_rs_gpu_nice_contend_misses == 0);
    assert(dwork_pending && dwork_last_delay == NV_RS_GPU_NICE_BATCH_MS + 1 && dwork_due == 1321);
    assert_enclosure();

    /* 2b. Repeated contention followed by recovery mid-continuation preserves continuation
     * state and advances backoffs exactly once (only on batch 1, not on recovery). */
    reset_state();
    nv_rs_gpu_nice_schedule_if_active(true); /* 1250 */
    stub_more_pending = true;
    dispatch_worker(); /* batch 1 at 1250: sync_all(tick_backoff=true), next_poll=1500 */
    assert(sync_all_calls == 1 && sync_all_last_tick_backoff && stub_continuing);
    rmapi_lock_contended = true;
    dispatch_worker(); /* 1271 miss 0 -> 50 ms (1321) */
    dispatch_worker(); /* 1321 miss 1 -> 37 ms (1358) */
    assert(sync_all_calls == 1 && drain_calls == 0 && stub_continuing && dwork_due == 1358);
    rmapi_lock_contended = false;
    stub_more_pending = false;
    dispatch_worker(); /* recovers at 1358 -> runs continuation drain(tick_backoff=false) */
    assert(sync_all_calls == 1 && drain_calls == 1 && !drain_last_tick_backoff);
    assert(!stub_continuing && nv_rs_gpu_nice_contend_misses == 0);
    /* Original periodic cadence (1500) preserved: 1500 - 1358 = 142 ms. */
    assert(dwork_pending && dwork_last_delay == 142 && dwork_due == 1500);

    /* 3. Callback-entry race (contention): concurrent 250 ms poll pulled in to 50 ms. */
    reset_state();
    nv_rs_gpu_nice_schedule_if_active(true);
    rmapi_lock_contended = true;
    inject_concurrent_poll_on_lock = true;
    dispatch_worker();
    assert(mod_calls == 1);
    assert(dwork_last_delay == NV_RS_GPU_NICE_CONTEND_MS);
    assert(dwork_due == 1250 + NV_RS_GPU_NICE_CONTEND_MS);
    assert_enclosure();

    /* 4. Callback-entry race (continuation): concurrent 250 ms poll pulled in to 20 ms batch. */
    reset_state();
    nv_rs_gpu_nice_schedule_if_active(true);
    stub_more_pending = true;
    inject_concurrent_poll_on_lock = true;
    dispatch_worker();
    assert(sync_all_calls == 1 && sync_all_last_tick_backoff && sync_all_last_budget == NV_RS_GPU_NICE_WORK_BUDGET);
    assert(stub_continuing && mod_calls == 1);
    assert(dwork_last_delay == NV_RS_GPU_NICE_BATCH_MS + 1 && dwork_due == 1271);
    assert_enclosure();

    /* Continuation batch at 1270 drains with tick_backoff=false and preserves the
     * original 250 ms periodic cadence (next periodic sync at 1500, delay 230 ms). */
    stub_more_pending = false;
    dispatch_worker();
    assert(sync_all_calls == 1 && drain_calls == 1);
    assert(!drain_last_tick_backoff && drain_last_budget == NV_RS_GPU_NICE_WORK_BUDGET);
    assert(!stub_continuing && dwork_last_delay == 229 && dwork_due == 1500);
    /* Multi-batch cadence check: 3 batches (1250, 1270, 1290) still hit next sync at 1500. */
    reset_state();
    nv_rs_gpu_nice_schedule_if_active(true); /* 1250 */
    stub_more_pending = true;
    dispatch_worker(); /* batch 1 at 1250 -> next_poll = 1500, continuation at 1270 */
    dispatch_worker(); /* batch 2 at 1270 -> continuation at 1290 */
    stub_more_pending = false;
    dispatch_worker(); /* batch 3 at 1290 -> remaining 210 ms to 1500 */
    assert(sync_all_calls == 1 && drain_calls == 2 && dwork_due == 1500 && dwork_last_delay == 208);
    dispatch_worker(); /* next periodic sync at 1500: exact 250 ms interval! */
    assert(sync_all_calls == 2 && sync_all_last_tick_backoff && jiffies == 1500);

    /* 4b. Intervening unlimited drain clears Rust continuation before 20 ms callback fires:
     * callback at 1270 must NOT advance preempt backoffs prematurely; waits until 1500.
     * Even if a concurrent 250 ms poll raced at 1270 (due 1520), pull-in shortens it to 1500. */
    reset_state();
    nv_rs_gpu_nice_schedule_if_active(true); /* armed for 1250 */
    stub_more_pending = true;
    dispatch_worker(); /* runs at 1250 -> next_poll = 1500, schedules 1270 */
    assert(stub_continuing && sync_all_calls == 1 && drain_calls == 0 && dwork_due == 1271);
    stub_continuing = false;
    stub_more_pending = false;
    inject_concurrent_poll_on_lock = true; /* concurrent poll arms 1270 + 250 = 1520 */
    dispatch_worker(); /* runs at 1270 (< 1500): no premature backoff tick, pulls 1520 -> 1500 */
    assert(sync_all_calls == 1 && drain_calls == 0 && mod_calls == 1);
    assert(dwork_due == 1500 && dwork_last_delay == 229);
    assert_enclosure();
    dispatch_worker(); /* runs at 1500: periodic tick fires on 250 ms post-drain cadence */
    assert(sync_all_calls == 2 && sync_all_last_tick_backoff && dwork_due == 1750);

    /* 4c. Slow drain consuming just under one polling interval (249 ms, e.g. ambiguous
     * preempt timeout at end of drain): newly established backoffs must still get a full
     * 250 ms post-drain interval (1499 -> 1749), never ticked 1 ms later at 1500. */
    reset_state();
    nv_rs_gpu_nice_schedule_if_active(true); /* armed for 1250 */
    sync_advance_jiffies = 249; /* finishes at 1499 */
    dispatch_worker();
    assert(sync_all_calls == 1 && jiffies == 1499);
    assert(dwork_pending && dwork_last_delay == NV_RS_GPU_NICE_POLL_MS && dwork_due == 1749);
    assert_enclosure();

    /* 4d. Consecutive slow drains exceeding one polling interval (300 ms each) and slow
     * final continuations must ALWAYS wait a full 250 ms after completion and never enter
     * a zero-delay immediate requeue loop. */
    reset_state();
    nv_rs_gpu_nice_schedule_if_active(true); /* armed for 1250 */
    sync_advance_jiffies = 300; /* finishes at 1550 (> 1500) */
    dispatch_worker();
    assert(sync_all_calls == 1 && jiffies == 1550);
    assert(dwork_pending && dwork_last_delay == NV_RS_GPU_NICE_POLL_MS && dwork_due == 1800);
    sync_advance_jiffies = 300; /* second consecutive slow pass finishes at 2100 */
    dispatch_worker();
    assert(sync_all_calls == 2 && jiffies == 2100);
    assert(dwork_pending && dwork_last_delay == NV_RS_GPU_NICE_POLL_MS && dwork_due == 2350);

    /* Final continuation finishing past next_poll (2670 >= 2600) yields one 20 ms batch
     * interval (no 0-delay loop, no extra 250 ms drift) before next periodic sync. */
    stub_more_pending = true;
    dispatch_worker(); /* 2350 -> next_poll = 2600, continuation at 2370 */
    assert(stub_continuing && dwork_due == 2371);
    stub_more_pending = false;
    drain_advance_jiffies = 300; /* final continuation finishes at 2671 > 2600 */
    dispatch_worker();
    assert(drain_calls == 1 && !drain_last_tick_backoff && !stub_continuing && jiffies == 2671);
    assert(dwork_pending && dwork_last_delay == NV_RS_GPU_NICE_BATCH_MS + 1 && dwork_due == 2692);
    assert_enclosure();

    /* 4e. Slow batch 1 with concurrent poll already overdue at batch completion:
     * concurrent poll queued at 1250 for 1500, slow batch 1 runs 1250..1550 with
     * more_pending=true. When the overdue 1500 poll dispatches immediately at 1550,
     * work_fn must enforce the 20 ms minimum continuation yield (to 1570) WITHOUT
     * touching nv_rs_rmapi_lock, then run batch 2 at 1570. */
    reset_state();
    nv_rs_gpu_nice_schedule_if_active(true); /* 1250 */
    inject_concurrent_poll_on_lock = true;   /* queues concurrent poll for 1250 + 250 = 1500 */
    sync_advance_jiffies = 300;              /* batch 1 finishes at 1550 > 1500 */
    stub_more_pending = true;
    dispatch_worker();
    assert(sync_all_calls == 1 && jiffies == 1550 && stub_continuing);
    assert(dwork_pending && dwork_due == 1500);
    /* Overdue poll dispatches immediately at 1550: must NOT touch mutex or drain! */
    trylock_calls = 0;
    stub_more_pending = false;
    dispatch_worker();
    assert(jiffies == 1550 && trylock_calls == 0 && drain_calls == 0);
    assert(dwork_pending && dwork_last_delay == NV_RS_GPU_NICE_BATCH_MS + 1 && dwork_due == 1571);
    /* Now at 1571 (>= 20 ms monotonic yield elapsed): batch 2 acquires lock and drains cleanly. */
    dispatch_worker();
    assert(jiffies == 1571 && trylock_calls == 1 && drain_calls == 1 && !stub_continuing);

    /* 4f. Slow final continuation (more_pending == false) with overdue concurrent poll:
     * batch 1 runs at 1250 -> next_poll = 1500, continuation at 1270. At 1270 a concurrent
     * poll is queued for 1520 while the final continuation runs 1270..1570 (> 1500 and > 1520).
     * When the overdue 1520 poll dispatches immediately at 1570, work_fn must enforce the
     * 20 ms yield (to 1590) with ZERO mutex acquisitions or periodic syncs, then sync at 1590. */
    reset_state();
    nv_rs_gpu_nice_schedule_if_active(true); /* 1250 */
    stub_more_pending = true;
    dispatch_worker(); /* batch 1 at 1250 -> next_poll = 1500, continuation at 1270 */
    assert(sync_all_calls == 1 && stub_continuing && dwork_due == 1271);
    inject_concurrent_poll_on_lock = true;   /* queues concurrent poll for 1271 + 250 = 1521 */
    drain_advance_jiffies = 300;             /* final continuation finishes at 1571 > 1521 */
    stub_more_pending = false;
    dispatch_worker();
    assert(drain_calls == 1 && !stub_continuing && jiffies == 1571);
    assert(dwork_pending && dwork_due == 1521);
    /* Overdue 1521 poll dispatches at 1571: must yield >= 20 ms to 1592 without locking! */
    trylock_calls = 0;
    dispatch_worker();
    assert(jiffies == 1571 && trylock_calls == 0 && sync_all_calls == 1);
    assert(dwork_pending && dwork_last_delay == NV_RS_GPU_NICE_BATCH_MS + 1 && dwork_due == 1592);
    /* After the >= 20 ms yield at 1592: periodic sync runs cleanly. */
    dispatch_worker();
    assert(jiffies == 1592 && trylock_calls == 1 && sync_all_calls == 2 && sync_all_last_tick_backoff);

    /* 4g. Final continuation completing 1 jiffy before the periodic deadline (1499 vs 1500):
     * must still enforce the full 20 ms inter-batch yield (to 1519) instead of reacquiring
     * the mutex 1 ms later at 1500. */
    reset_state();
    nv_rs_gpu_nice_schedule_if_active(true); /* 1250 */
    stub_more_pending = true;
    dispatch_worker(); /* batch 1 at 1250 -> next_poll = 1500, continuation at 1270 */
    assert(sync_all_calls == 1 && stub_continuing && dwork_due == 1271);
    drain_advance_jiffies = 228; /* final continuation runs 1271..1499 (1 jiffy before 1500) */
    stub_more_pending = false;
    dispatch_worker();
    assert(drain_calls == 1 && !stub_continuing && jiffies == 1499);
    assert(dwork_pending && dwork_last_delay == NV_RS_GPU_NICE_BATCH_MS + 1 && dwork_due == 1520);
    assert_enclosure();
    /* Even if a premature dispatch arrives at 1500, monotonic yield guard blocks locking. */
    dwork_due = 1500;
    trylock_calls = 0;
    dispatch_worker();
    assert(jiffies == 1500 && trylock_calls == 0 && sync_all_calls == 1);
    assert(dwork_pending && dwork_last_delay == 20 && dwork_due == 1520);
    dispatch_worker();
    assert(jiffies == 1520 && trylock_calls == 1 && sync_all_calls == 2 && sync_all_last_tick_backoff);

    /* 5. Pull-in never pushes an earlier deadline out. */
    reset_state();
    nv_rs_gpu_nice_schedule_delay(true, NV_RS_GPU_NICE_BATCH_MS, true);
    assert(dwork_pending && dwork_due == 1020);
    nv_rs_gpu_nice_schedule_delay(true, NV_RS_GPU_NICE_CONTEND_MS, true);
    assert(mod_calls == 0 && dwork_due == 1020);

    /* 6a. Initial PRE-ARM pause on queue_delayed_work: starts at 1000, paused 220 jiffies
     * before arming -> actual dwork_due = 1470, enclosure [1250, 1470]. Contention retry at
     * 1220 (target 1270) sees due_max (1470) > 1270 and pulls in without waiting until 1470. */
    reset_state();
    queue_advance_jiffies = 220;
    nv_rs_gpu_nice_schedule_if_active(true); /* arms at 1220 -> dwork_due = 1470 */
    assert(jiffies == 1220 && dwork_due == 1470);
    assert(nv_rs_gpu_nice_due_min == 1250 && nv_rs_gpu_nice_due_max == 1470);
    assert_enclosure();
    nv_rs_gpu_nice_schedule_delay(true, NV_RS_GPU_NICE_CONTEND_MS, true); /* target 1270 */
    assert(mod_calls == 2 && dwork_last_delay == 0 && dwork_due == 1220);
    assert_enclosure();

    /* 6b. Initial POST-ARM pause on queue_delayed_work: arms at 1000 for 1250, pauses to
     * 1100 -> enclosure [1250, 1350]. Contention retry at 1220 (target 1270) must NEVER
     * postpone the real 1250 expiry (re-arms immediately at 1220 <= 1250). */
    reset_state();
    queue_post_advance_jiffies = 100;
    nv_rs_gpu_nice_schedule_if_active(true); /* dwork_due = 1250, jiffies = 1100 */
    assert(dwork_due == 1250 && nv_rs_gpu_nice_due_min == 1250 && nv_rs_gpu_nice_due_max == 1350);
    assert_enclosure();
    jiffies = 1220;
    nv_rs_gpu_nice_schedule_delay(true, NV_RS_GPU_NICE_CONTEND_MS, true);
    assert(!time_after(dwork_due, 1250) && !time_after(dwork_due, 1270));
    assert_enclosure();

    /* 6c. Combined pre-arm + post-arm pause on mod_delayed_work within margin keeps sound
     * enclosure [due_min, due_max] around dwork_due without postponing old_due_min. */
    reset_state();
    nv_rs_gpu_nice_schedule_if_active(true); /* old_due_min = old_due_max = 1250 */
    jiffies = 1220;
    mod_advance_jiffies = 4;      /* arms at 1224 -> dwork_due = 1244 */
    mod_post_advance_jiffies = 4; /* returns at 1228 -> upper_due = 1248 <= 1250 */
    nv_rs_gpu_nice_schedule_delay(true, NV_RS_GPU_NICE_BATCH_MS, true);
    assert(mod_calls == 1 && dwork_due == 1244);
    assert(nv_rs_gpu_nice_due_min == 1240 && nv_rs_gpu_nice_due_max == 1248);
    assert_enclosure();

    /* 6d. Combined pre-arm + post-arm pause consuming pull-in margin (upper_due > old_due_min)
     * immediately re-arms with 0 delay so old_due_min (1250) is never postponed. */
    reset_state();
    nv_rs_gpu_nice_schedule_if_active(true); /* old_due = 1250 */
    jiffies = 1220;
    mod_advance_jiffies = 6;       /* arms at 1226 -> dwork_due = 1246 */
    mod_post_advance_jiffies = 10; /* returns at 1236 -> upper_due = 1256 > 1250 */
    nv_rs_gpu_nice_schedule_delay(true, NV_RS_GPU_NICE_BATCH_MS, true);
    assert(mod_calls == 2 && dwork_last_delay == 0 && dwork_due == 1236);
    assert_enclosure();

    /* 6e. Pre-arm pause crossing old_due_min re-arms immediately with 0 delay. */
    reset_state();
    nv_rs_gpu_nice_schedule_if_active(true); /* old_due = 1250 */
    jiffies = 1220;
    mod_advance_jiffies = 40; /* jiffies jumps to 1260 >= old_due_min */
    nv_rs_gpu_nice_schedule_delay(true, NV_RS_GPU_NICE_BATCH_MS, true);
    assert(mod_calls == 2 && dwork_last_delay == 0 && dwork_due == 1260);
    assert_enclosure();

    /* 7. Production shutdown serializes stopping under sched_lock before cancellation,
     * cancels an in-progress enqueue that raced shutdown start, clears armed, destroys wq,
     * and suppresses subsequent scheduling and worker execution. */
    reset_state();
    inject_in_progress_enqueue_on_shutdown_lock = true;
    nv_rs_gpu_nice_shutdown_workqueue();
    assert(queue_calls == 1 && cancel_calls == 1 && destroy_calls == 1);
    assert(stopping_set_under_sched_lock && atomic_read(&nv_rs_gpu_nice_stopping) == 1);
    assert(!dwork_pending && !nv_rs_gpu_nice_armed && nv_rs_gpu_nice_wq == NULL);
    nv_rs_gpu_nice_schedule_if_active(true);
    nv_rs_gpu_nice_schedule_delay(true, NV_RS_GPU_NICE_CONTEND_MS, true);
    assert(!dwork_pending && !nv_rs_gpu_nice_armed);
    nv_rs_gpu_nice_work_fn(&nv_rs_gpu_nice_work.work);
    assert(sync_all_calls == 0 && drain_calls == 0 && !dwork_pending && !nv_rs_rmapi_lock);

    /* 8. Long 32-batch pass (256 dirty TSGs, 20 ms apart = 640 ms): overdue periodic
     * deadlines (~250 ms and ~500 ms) must fire sync_all_locked(tick_backoff=true) on time
     * while preserving continuation across all 32 batches. */
    reset_state();
    nv_rs_gpu_nice_schedule_if_active(true); /* armed for 1250 */
    {
        unsigned periodic_ticks = 0;
        unsigned long last_periodic = 0;
        for (int batch = 0; batch < 32; batch++) {
            unsigned prev_sync = sync_all_calls;
            stub_more_pending = (batch < 31);
            dispatch_worker();
            if (sync_all_calls > prev_sync) {
                assert(sync_all_last_tick_backoff);
                if (periodic_ticks > 0) {
                    /* Must fire near the 250 ms boundary (within one 20 ms batch step). */
                    assert(jiffies - last_periodic >= NV_RS_GPU_NICE_POLL_MS);
                    assert(jiffies - last_periodic <= NV_RS_GPU_NICE_POLL_MS + NV_RS_GPU_NICE_BATCH_MS + 1);
                }
                last_periodic = jiffies;
                periodic_ticks++;
            }
            if (batch < 31)
                assert(stub_continuing && dwork_last_delay == NV_RS_GPU_NICE_BATCH_MS + 1);
        }
        /* Across 620 ms (1250..1870), periodic sync must have fired 3 times (~1250, ~1510, ~1770). */
        assert(periodic_ticks == 3 && !stub_continuing);
    }

    /* 9. Representative HZ values (100, 250, 1000) and timer-wheel slack: deadline
     * enclosure, contention wakeup, and continuation spacing hold across tick rates. */
    {
        unsigned long hz_cases[] = { 100UL, 250UL, 1000UL };
        for (size_t i = 0; i < ARRAY_SIZE(hz_cases); i++) {
            unsigned long hz = hz_cases[i];
            unsigned long poll_j, batch_j, contend_j;
            reset_state();
            sim_hz = hz;
            jiffies = 100;
            poll_j = msecs_to_jiffies(NV_RS_GPU_NICE_POLL_MS);
            batch_j = msecs_to_jiffies(NV_RS_GPU_NICE_BATCH_MS);
            contend_j = msecs_to_jiffies(NV_RS_GPU_NICE_CONTEND_MS);
            assert(poll_j > 0 && batch_j > 0 && contend_j > 0);

            nv_rs_gpu_nice_schedule_if_active(true);
            assert(dwork_due == 100 + poll_j);
            assert_enclosure();

            /* Contention with 2-jiffy timer-wheel dispatch slack, followed by unlock
             * AFTER nominal dwork_due while timer is still pending (timer-wheel rounding):
             * 0-delay unlock kick must immediately mod_delayed_work(..., 0). */
            nv_rs_rmapi_lock = true;
            dispatch_worker_late(2);
            assert(sync_all_calls == 0 && dwork_last_delay == contend_j);
            assert_enclosure();
            {
                unsigned mods_before = mod_calls;
                jiffies = dwork_due + 5; /* past nominal due_max, timer still pending */
                nv_rs_rmapi_lock_release();
                assert(mod_calls == mods_before + 1);
                assert(dwork_pending && dwork_last_delay == 0 && dwork_due == jiffies);
                assert_enclosure();
            }

            /* Acquire after wakeup with 1-jiffy slack and pace continuation by batch_j. */
            stub_more_pending = true;
            dispatch_worker_late(1);
            assert(sync_all_calls == 1 && stub_continuing && dwork_last_delay == batch_j + 1);
            assert_enclosure();
            stub_more_pending = false;
            dispatch_worker_late(1);
            assert(drain_calls == 1 && !stub_continuing);
            assert_enclosure();
        }
    }

    /* 9b. HZ=100 fractional-tick completion with an already-pending concurrent callback:
     * batch 1 finishes at jiffies=125 + 9.9 ms (t = 1259.9 ms, 0.1 ms before tick 126).
     * An already-pending concurrent callback dispatches at jiffies=127 + 0 ms (t = 1270.0 ms,
     * only 10.1 ms elapsed < 20.0 ms!). The monotonic ns yield guard must block mutex
     * acquisition and reschedule until >= 20.0 ms of real monotonic time has elapsed. */
    reset_state();
    sim_hz = 100UL;
    jiffies = 100;
    nv_rs_gpu_nice_schedule_if_active(true); /* armed for jiffies = 125 (1250.0 ms) */
    stub_more_pending = true;
    /* Finish batch 1 at 1259.9 ms (fractional starting tick at HZ=100). */
    sim_subtick_ns = 9900000ULL;
    jiffies = 125;
    dwork_pending = false;
    nv_rs_gpu_nice_work_fn(&nv_rs_gpu_nice_work.work);
    {
        u64 completed_ns = ktime_get_ns();
        assert(completed_ns == 1259900000ULL && stub_continuing);
        /* Simulate already-pending concurrent callback firing at jiffies=127 (1270.0 ms,
         * only 10.1 ms elapsed). */
        dwork_due = 127;
        trylock_calls = 0;
        stub_more_pending = false;
        dispatch_worker();
        assert(ktime_get_ns() == 1270000000ULL);
        assert(ktime_get_ns() - completed_ns < 20000000ULL);
        assert(trylock_calls == 0 && drain_calls == 0);
        assert(dwork_pending && dwork_due >= 128);
        /* Next dispatch occurs only once >= 20.0 ms real monotonic time has elapsed. */
        dispatch_worker();
        assert(ktime_get_ns() - completed_ns >= 20000000ULL);
        assert(trylock_calls == 1 && drain_calls == 1 && !stub_continuing);
    }

    /* 9c. Pause between unlocking nv_rs_rmapi_lock and rearming after a final continuation:
     * (1) Overdue past periodic deadline (1271 -> 1600 with deadline 1500, no pending
     *     successor): must arm immediately (delay 0, due 1600), NOT add the old 229-jiffy
     *     remaining interval a second time (1829).
     * (2) Mid-window pause (1271 -> 1321 with deadline 1500): must land on exact 1500
     *     (delay 179), NOT 1550.
     * (3) Short pause crossing deadline while still within the 20 ms minimum batch yield
     *     (1490 -> 1502 with deadline 1500, 12 ms elapsed < 20 ms): must respect the
     *     remaining 8 ms (+1 tick) batch yield (delay 9, due 1511). */
    reset_state();
    sim_hz = 1000UL;
    jiffies = 1250;
    nv_rs_gpu_nice_schedule_if_active(true);
    stub_more_pending = true;
    dwork_pending = false;
    nv_rs_gpu_nice_work_fn(&nv_rs_gpu_nice_work.work); /* sets periodic deadline 1500, schedules 1271 */
    assert(nv_rs_gpu_nice_next_poll_jiffies == 1500 && dwork_due == 1271 && stub_continuing);

    stub_more_pending = false;
    arm_post_unlock_pause_jiffies = 329; /* 1271 -> 1600 after unlock, no pending successor */
    dispatch_worker();
    assert(!stub_continuing && jiffies == 1600);
    assert(dwork_pending && dwork_last_delay == 0 && dwork_due == 1600);
    assert_enclosure();

    /* Subcase (2): mid-window pause 1271 -> 1321 with deadline 1500 -> exact 1500. */
    reset_state();
    sim_hz = 1000UL;
    jiffies = 1250;
    nv_rs_gpu_nice_schedule_if_active(true);
    stub_more_pending = true;
    dwork_pending = false;
    nv_rs_gpu_nice_work_fn(&nv_rs_gpu_nice_work.work);
    assert(nv_rs_gpu_nice_next_poll_jiffies == 1500 && dwork_due == 1271);

    stub_more_pending = false;
    arm_post_unlock_pause_jiffies = 50; /* 1271 -> 1321 after unlock */
    dispatch_worker();
    assert(!stub_continuing && jiffies == 1321);
    assert(dwork_pending && dwork_last_delay == 179 && dwork_due == 1500);
    assert_enclosure();

    /* Subcase (3): short pause 1490 -> 1502 with deadline 1500 still enforces 20 ms yield. */
    reset_state();
    sim_hz = 1000UL;
    jiffies = 1250;
    nv_rs_gpu_nice_schedule_if_active(true);
    stub_more_pending = true;
    dwork_pending = false;
    nv_rs_gpu_nice_work_fn(&nv_rs_gpu_nice_work.work);
    assert(nv_rs_gpu_nice_next_poll_jiffies == 1500);

    jiffies = 1490;
    dwork_pending = false;
    stub_more_pending = false;
    arm_post_unlock_pause_jiffies = 12; /* 1490 -> 1502: past 1500, only 12 ms of 20 ms yield elapsed */
    nv_rs_gpu_nice_work_fn(&nv_rs_gpu_nice_work.work);
    assert(!stub_continuing && jiffies == 1502);
    assert(dwork_pending && dwork_last_delay == 9 && dwork_due == 1511);
    assert_enclosure();

    /* 9d. Pre-arm vCPU pause INSIDE queue_delayed_work() when rearming an established
     * periodic deadline on a final continuation with no pending successor:
     * (1) Final continuation at 1271 (deadline 1500, delay 229) pauses 300 jiffies inside
     *     queue_delayed_work() -> arrives at 1571 (already overdue past 1500, >= 20 ms yield
     *     elapsed). Must immediately pull back to delay 0 (due 1571), NOT expire at 1800.
     * (2) Partial pause of 100 jiffies inside queue_delayed_work() (1271 -> 1371, deadline
     *     1500) must pull back to exact deadline 1500 (delay 129), NOT expire at 1600. */
    reset_state();
    sim_hz = 1000UL;
    jiffies = 1250;
    nv_rs_gpu_nice_schedule_if_active(true);
    stub_more_pending = true;
    dwork_pending = false;
    nv_rs_gpu_nice_work_fn(&nv_rs_gpu_nice_work.work); /* deadline 1500, schedules 1271 */
    assert(nv_rs_gpu_nice_next_poll_jiffies == 1500 && dwork_due == 1271);

    stub_more_pending = false;
    queue_advance_jiffies = 300; /* 1271 -> 1571 inside queue_delayed_work() */
    dispatch_worker();
    assert(!stub_continuing && jiffies == 1571);
    assert(dwork_pending && dwork_last_delay == 0 && dwork_due == 1571);
    assert_enclosure();

    reset_state();
    sim_hz = 1000UL;
    jiffies = 1250;
    nv_rs_gpu_nice_schedule_if_active(true);
    stub_more_pending = true;
    dwork_pending = false;
    nv_rs_gpu_nice_work_fn(&nv_rs_gpu_nice_work.work);
    assert(nv_rs_gpu_nice_next_poll_jiffies == 1500 && dwork_due == 1271);

    stub_more_pending = false;
    queue_advance_jiffies = 100; /* 1271 -> 1371 inside queue_delayed_work() */
    dispatch_worker();
    assert(!stub_continuing && jiffies == 1371);
    assert(dwork_pending && dwork_last_delay == 129 && dwork_due == 1500);
    assert_enclosure();

    /* Subcase (3): ongoing continuation (stub_more_pending = true) pausing 300 jiffies
     * inside queue_delayed_work() (crossing both 20 ms yield and 250 ms periodic deadline):
     * must immediately pull back to delay 0 (due 1571), NOT expire at 1592. */
    reset_state();
    sim_hz = 1000UL;
    jiffies = 1250;
    nv_rs_gpu_nice_schedule_if_active(true);
    stub_more_pending = true;
    dwork_pending = false;
    nv_rs_gpu_nice_work_fn(&nv_rs_gpu_nice_work.work); /* deadline 1500, schedules 1271 */
    assert(nv_rs_gpu_nice_next_poll_jiffies == 1500 && dwork_due == 1271);

    stub_more_pending = true;
    queue_advance_jiffies = 300; /* 1271 -> 1571 inside queue_delayed_work() */
    dispatch_worker();
    assert(stub_continuing && jiffies == 1571);
    assert(dwork_pending && dwork_last_delay == 0 && dwork_due == 1571);
    assert_enclosure();

    /* Subcase (4): ongoing continuation pausing 12 jiffies inside queue_delayed_work()
     * (1271 -> 1283, 8 ms remaining of 20 ms yield): pulls back from 1304 to 1292 (delay 9). */
    reset_state();
    sim_hz = 1000UL;
    jiffies = 1250;
    nv_rs_gpu_nice_schedule_if_active(true);
    stub_more_pending = true;
    dwork_pending = false;
    nv_rs_gpu_nice_work_fn(&nv_rs_gpu_nice_work.work);
    assert(dwork_due == 1271);

    stub_more_pending = true;
    queue_advance_jiffies = 12; /* 1271 -> 1283 inside queue_delayed_work() */
    dispatch_worker();
    assert(stub_continuing && jiffies == 1283);
    assert(dwork_pending && dwork_last_delay == 9 && dwork_due == 1292);
    assert_enclosure();

    /* 9e. Pre-unlock pause (worker descheduled for 25 ms while STILL HOLDING nv_rs_rmapi_lock):
     * the 20 ms inter-batch yield must be measured AFTER unlocking so an immediate continuation
     * cannot reacquire the mutex back-to-back with delay 0. */
    reset_state();
    sim_hz = 1000UL;
    jiffies = 1250;
    nv_rs_gpu_nice_schedule_if_active(true);
    stub_more_pending = true;
    unlock_pre_advance_jiffies = 25; /* held mutex 1250 -> 1275 before releasing */
    dwork_pending = false;
    nv_rs_gpu_nice_work_fn(&nv_rs_gpu_nice_work.work);
    assert(stub_continuing && jiffies == 1275);
    assert(dwork_pending && dwork_last_delay == 21 && dwork_due == 1296);
    assert_enclosure();

    /* 9f. Combined pauses: 100-jiffy pause during initial queue_delayed_work() (1271 -> 1371,
     * arming for 1600 > deadline 1500) PLUS 50-jiffy pause inside the corrective mod_delayed_work()
     * (1371 -> 1421, arming for 1550 > deadline 1500). Because 1550 still overshoots the absolute
     * deadline 1500 (even though 1550 < old_due_min 1600), nv_rs_gpu_nice_schedule_deadline()
     * immediately falls back to delay 0 (due 1421 <= 1500) so the periodic poll is never postponed.
     * Also verify independent pause flags are not discarded by mod_delayed_work() and are reset
     * cleanly by reset_state(). */
    reset_state();
    sim_hz = 1000UL;
    jiffies = 1250;
    nv_rs_gpu_nice_schedule_if_active(true);
    stub_more_pending = true;
    dwork_pending = false;
    nv_rs_gpu_nice_work_fn(&nv_rs_gpu_nice_work.work); /* deadline 1500, schedules 1271 */
    assert(nv_rs_gpu_nice_next_poll_jiffies == 1500 && dwork_due == 1271);

    stub_more_pending = false;
    queue_advance_jiffies = 100; /* initial arm pauses 1271 -> 1371 (arms for 1600) */
    mod_advance_jiffies = 50;    /* corrective mod pauses 1371 -> 1421 (arms for 1550 > 1500) */
    dispatch_worker();
    assert(!stub_continuing && jiffies == 1421);
    assert(dwork_pending && dwork_last_delay == 0 && dwork_due == 1421);
    assert(!time_after(nv_rs_gpu_nice_due_max, 1500));
    assert_enclosure();

    /* Verify reset_state() clears any unconsumed pause fields cleanly. */
    unlock_pre_advance_jiffies = 7;
    sched_lock_pre_advance_jiffies = 9;
    arm_post_unlock_pause_jiffies = 11;
    ktime_post_advance_jiffies = 13;
    ktime_post_advance_skip = 2;
    reset_state();
    assert(unlock_pre_advance_jiffies == 0 && sched_lock_pre_advance_jiffies == 0 &&
           arm_post_unlock_pause_jiffies == 0 && ktime_post_advance_jiffies == 0 &&
           ktime_post_advance_skip == 0);

    /* 9g. Early-yield callback encountering a 300 ms queueing pause inside queue_delayed_work():
     * must route through nv_rs_gpu_nice_schedule_deadline() and pull back immediately to delay 0
     * instead of adding another 11 ms wait after both yield and periodic deadline elapsed. */
    reset_state();
    sim_hz = 1000UL;
    jiffies = 1250;
    nv_rs_gpu_nice_schedule_if_active(true);
    stub_more_pending = true;
    dwork_pending = false;
    nv_rs_gpu_nice_work_fn(&nv_rs_gpu_nice_work.work); /* next_batch_ns = 1270 ms */
    assert(nv_rs_gpu_nice_batch_due_valid && nv_rs_gpu_nice_next_batch_ns == 1270000000ULL);

    /* Fire an early concurrent callback at 1260 ms (10 ms yield remaining) and pause 300 ms
     * inside queue_delayed_work() -> arrives at 1560 ms with yield and deadline elapsed. */
    jiffies = 1260;
    dwork_pending = false;
    trylock_calls = 0;
    queue_advance_jiffies = 300;
    nv_rs_gpu_nice_work_fn(&nv_rs_gpu_nice_work.work);
    assert(trylock_calls == 0 && jiffies == 1560);
    assert(dwork_pending && dwork_last_delay == 0 && dwork_due == 1560);
    assert_enclosure();

    /* 9h. Inter-sample pause during corrective check: initial arm pauses 1271 -> 1371
     * (leaving timer armed for 1600 > deadline 1500), then a 110-jiffy pause occurs
     * inside the corrective compute_rearm_delay_locked() right after sampling `now = 1371`
     * (jumping jiffies to 1481 before the comparison). Because `target` stays pinned to the
     * absolute deadline 1500 (not 1481 + 129 = 1610), the overshoot is detected and pulled back
     * so `due_max <= 1500`. */
    reset_state();
    sim_hz = 1000UL;
    jiffies = 1250;
    nv_rs_gpu_nice_schedule_if_active(true);
    stub_more_pending = true;
    dwork_pending = false;
    nv_rs_gpu_nice_work_fn(&nv_rs_gpu_nice_work.work); /* deadline 1500, schedules 1271 */
    assert(nv_rs_gpu_nice_next_poll_jiffies == 1500 && dwork_due == 1271);

    stub_more_pending = false;
    queue_advance_jiffies = 100; /* initial arm: 1271 -> 1371, due_max = 1600 */
    /* ktime_get_ns() calls during dispatch_worker():
     * 0: entry remaining_batch_delay (clears batch_due_valid at 1271 >= 1270)
     * 1: post-unlock next_batch_ns = 1291 ms
     * 2: first compute_rearm_delay_locked -> remaining_batch_delay (1271 < 1291)
     * 3: corrective compute_rearm_delay_locked -> remaining_batch_delay (at 1371, clears batch)
     *    -> advances jiffies by +110 to 1481 right before the target comparison! */
    ktime_post_advance_skip = 3;
    ktime_post_advance_jiffies = 110;
    dispatch_worker();
    assert(!stub_continuing && jiffies == 1481);
    assert(dwork_pending && dwork_last_delay == 0 && dwork_due == 1481);
    assert(!time_after(nv_rs_gpu_nice_due_max, 1500));
    assert_enclosure();

    /* 10. Starvation-resistant acquisition under sustained competing direct mutex handoff
     * AND repeated non-blocking trylock traffic (nv_rs_rmapi_lock_trylock):
     * traffic never ceases, yet after one full 7-step co-prime retry cycle the worker sets
     * nv_rs_gpu_nice_yield_req so both blocking callers (yield_wq) and non-blocking callers
     * (nv_rs_rmapi_lock_trylock -> false) yield. Pre-existing queued waiters drain via direct
     * handoff without prematurely burning nv_rs_gpu_nice_waiting; once waiters reaches 0 the
     * final release wakes the worker, which acquires mutex_trylock() with zero spinning, runs
     * its batch, clears yield_req, wakes waiting callers, and restores trylock admission. */
    reset_state();
    nv_rs_rmapi_lock = true;
    sim_handoff_waiters = 2;
    atomic_set(&nv_rs_rmapi_lock_waiters, 2);
    for (unsigned m = 0; m < 7; m++) {
        dwork_pending = false;
        nv_rs_gpu_nice_work_fn(&nv_rs_gpu_nice_work.work);
        assert(atomic_read(&nv_rs_gpu_nice_yield_req) == 0);
        jiffies = dwork_due;
    }
    /* Retry 8 (misses == 7): starvation gate engages (yield_req = 1, waiting = 1). */
    dwork_pending = false;
    nv_rs_gpu_nice_work_fn(&nv_rs_gpu_nice_work.work);
    assert(atomic_read(&nv_rs_gpu_nice_yield_req) == 1);
    assert(atomic_read(&nv_rs_gpu_nice_waiting) == 1);

    /* Pre-existing holder releases -> direct handoff to waiter 1 (waiters: 2 -> 1):
     * kick skips burning waiting while waiters > 0. */
    unsigned mods_before = mod_calls;
    nv_rs_rmapi_lock_release();
    assert(nv_rs_rmapi_lock && atomic_read(&nv_rs_rmapi_lock_waiters) == 1);
    assert(atomic_read(&nv_rs_gpu_nice_waiting) == 1 && mod_calls == mods_before);

    /* Waiter 1 releases -> direct handoff to waiter 2 (waiters: 1 -> 0).
     * Worker wakes, sees waiter 2 holding lock, re-arms waiting (starved). */
    nv_rs_rmapi_lock_release();
    assert(nv_rs_rmapi_lock && atomic_read(&nv_rs_rmapi_lock_waiters) == 0);
    assert(atomic_read(&nv_rs_gpu_nice_waiting) == 0 && mod_calls == mods_before + 1);
    dispatch_worker();
    assert(sync_all_calls == 0 && atomic_read(&nv_rs_gpu_nice_yield_req) == 1);
    assert(atomic_read(&nv_rs_gpu_nice_waiting) == 1);

    /* A newly arriving blocking caller enters nv_rs_rmapi_lock_acquire(), sleeps on yield_wq
     * because yield_req == 1, while repeated non-blocking trylock calls return false even
     * after waiter 2 unlocks; the worker runs its batch, clears yield_req, wakes yield_wq,
     * and the blocking caller then acquires the lock cleanly! */
    unsigned wakes_before = yield_wake_calls;
    sim_yield_wait_step = step_finish_holder_and_dispatch_worker;
    nv_rs_rmapi_lock_acquire();
    assert(yield_wait_calls == 1 && yield_wake_calls == wakes_before + 1);
    assert(nv_rs_rmapi_lock && sync_all_calls == 1);
    assert(atomic_read(&nv_rs_gpu_nice_yield_req) == 0);
    nv_rs_rmapi_lock_release();
    /* Once yield_req is cleared, non-blocking nv_rs_rmapi_lock_trylock() succeeds again. */
    assert(nv_rs_rmapi_lock_trylock());
    nv_rs_rmapi_lock_release();

    /* 10b. Interruption paths:
     * (1) Caller ALREADY joined mutex_lock_interruptible() BEFORE yield_req engaged, then
     *     is interrupted (-EINTR) -> waiters drops 1 -> 0 and wakes the starved worker.
     * (2) New caller arriving AFTER yield_req engaged is interrupted directly at yield_wq
     *     (-EINTR) without incrementing nv_rs_rmapi_lock_waiters or entering mutex_lock. */
    reset_state();
    nv_rs_rmapi_lock = true;
    sim_mutex_wait_step = step_engage_yield_while_queued;
    sim_interruptible_eintr = true;
    assert(nv_rs_rmapi_lock_acquire_interruptible() == -NV_TEST_EINTR);
    assert(yield_wait_calls == 0); /* passed yield gate BEFORE yield_req became 1 */
    assert(atomic_read(&nv_rs_rmapi_lock_waiters) == 0);
    assert(dwork_pending && dwork_last_delay == 0);

    dwork_pending = false;
    sim_yield_wait_eintr = true;
    assert(nv_rs_rmapi_lock_acquire_interruptible() == -NV_TEST_ERESTARTSYS);
    assert(yield_wait_calls == 1); /* interrupted directly at yield_wq with -ERESTARTSYS */
    assert(atomic_read(&nv_rs_rmapi_lock_waiters) == 0);
    assert(!dwork_pending);

    /* 10c. Shutdown clears yield_req and wakes any blocked RMAPI callers. */
    reset_state();
    atomic_set(&nv_rs_gpu_nice_yield_req, 1);
    wakes_before = yield_wake_calls;
    nv_rs_gpu_nice_shutdown_workqueue();
    assert(atomic_read(&nv_rs_gpu_nice_yield_req) == 0);
    assert(yield_wake_calls > wakes_before);
}
"""

if __name__ == "__main__":
    rmapi = (ROOT / "kernel-open/nvidia/rmapi_node.c").read_text()
    reclaim = re.search(r"static DECLARE_DELAYED_WORK\(nv_rs_uvm_backing_reclaim_work,.*?\n#endif", rmapi, re.S)
    out = ROOT / "target/pci-bridge"
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory(dir=out) as work:
        src = Path(tmp) / "rmapi-workqueues.c"
        binary = Path(work) / "rmapi-workqueues"
        src.write_text("\n".join((
            FIXTURE,
            function("uvm_node.c", "nv_rs_uvm_retire_pci_dma"),
            function("rmapi_node.c", "nv_rs_rmapi_retire_pci_dma"),
            function("gpu_owner.c", "retry_worker"),
            function("gpu_owner.c", "nv_rs_gpu_owner_queue_destroy"),
            reclaim.group().removesuffix("\n#endif"),
            function("rmapi_node.c", "nv_rs_rmapi_stop_backing_reclaim"),
            CHECKS,
        )))
        subprocess.run(
            [os.environ.get("CC", "cc"), "-std=c11", "-Wall", "-Wextra", "-Werror", src, "-o", binary],
            check=True,
        )
        subprocess.run([binary], check=True, timeout=5)
        print("DMA recovery, unconfirmed final drain, and reclaim shutdown passed")

        defines = "\n".join(re.findall(r"(?m)^#define NV_RS_GPU_NICE_.*$", rmapi))
        contend_tbl = re.search(r"static const unsigned int nv_rs_gpu_nice_contend_delays_ms\[\] = \{[\s\S]*?\};", rmapi).group()
        defines = defines + "\n" + contend_tbl
        assert defines, "NV_RS_GPU_NICE_* constants missing from rmapi_node.c"
        gn_src = Path(tmp) / "gpu-nice-workqueue.c"
        gn_bin = Path(work) / "gpu-nice-workqueue"
        gn_src.write_text("\n".join((
            GPU_NICE_FIXTURE,
            defines,
            function("rmapi_node.c", "nv_rs_gpu_nice_schedule_delay_locked"),
            function("rmapi_node.c", "nv_rs_gpu_nice_schedule_delay"),
            function("rmapi_node.c", "nv_rs_gpu_nice_remaining_batch_delay"),
            function("rmapi_node.c", "nv_rs_gpu_nice_compute_rearm_delay_locked"),
            function("rmapi_node.c", "nv_rs_gpu_nice_schedule_deadline"),
            function("rmapi_node.c", "nv_rs_gpu_nice_schedule_if_active"),
            function("rmapi_node.c", "nv_rs_gpu_nice_kick_if_waiting"),
            function("rmapi_node.c", "nv_rs_gpu_nice_clear_yield_req"),
            function("rmapi_node.c", "nv_rs_rmapi_wait_gpu_nice_yield"),
            function("rmapi_node.c", "nv_rs_rmapi_lock_trylock"),
            function("rmapi_node.c", "nv_rs_rmapi_lock_acquire"),
            function("rmapi_node.c", "nv_rs_rmapi_lock_acquire_interruptible"),
            function("rmapi_node.c", "nv_rs_rmapi_lock_release"),
            function("rmapi_node.c", "nv_rs_gpu_nice_destroy_workqueue"),
            function("rmapi_node.c", "nv_rs_gpu_nice_shutdown_workqueue"),
            function("rmapi_node.c", "nv_rs_gpu_nice_work_fn"),
            GPU_NICE_CHECKS,
        )))
        subprocess.run(
            [os.environ.get("CC", "cc"), "-std=c11", "-Wall", "-Wextra", "-Werror", gn_src, "-o", gn_bin],
            check=True,
        )
        subprocess.run([gn_bin], check=True, timeout=5)
        print("GPU-nice dedicated workqueue, callback-entry race, pull-in, and shutdown passed")
