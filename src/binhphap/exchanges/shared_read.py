"""Coalesce identical public reads. Cancelling one waiter leaves others intact."""
import asyncio


async def shared_read(owner, key, factory, timeout):
    active = vars(owner).setdefault("_active_reads", {})
    task = active.get(key)
    if task is None:
        async def bounded():
            return await asyncio.wait_for(factory(), timeout)
        task = active[key] = asyncio.create_task(bounded())

        def finished(done):
            active.pop(key, None)
            if not done.cancelled():
                done.exception()
        task.add_done_callback(finished)
    done, _ = await asyncio.wait({task}, timeout=timeout)
    if not done:
        raise asyncio.TimeoutError()
    if task.cancelled():
        raise ConnectionError("Upstream read cancelled")
    return task.result()
