"""Wait for what the app does in the background, instead of for a fixed time: on a
busy computer 0.1 seconds may be too short."""

import asyncio


async def until(is_true, seconds: float = 10):
    """Return as soon as `is_true()` holds."""
    for _ in range(int(seconds / 0.01)):
        await asyncio.sleep(0.01)
        if is_true():
            return
    raise AssertionError(f"Not so after {seconds} seconds")


async def finished(is_awaited):
    """Return when no task is left whose coroutine `is_awaited` picks."""
    await until(lambda: not any(is_awaited(task.get_coro()) for task in asyncio.all_tasks()))
