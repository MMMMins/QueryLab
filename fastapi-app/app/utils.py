import time
from functools import wraps
from fastapi.responses import JSONResponse


def timed_response(fn):
    """반환값에 elapsed_ms를 추가하는 데코레이터."""
    @wraps(fn)
    async def wrapper(*args, **kwargs):
        start = time.perf_counter_ns()
        result = await fn(*args, **kwargs)
        elapsed_ms = (time.perf_counter_ns() - start) / 1_000_000
        if isinstance(result, dict):
            result["elapsed_ms"] = round(elapsed_ms, 3)
            return result
        return {"data": result, "elapsed_ms": round(elapsed_ms, 3)}
    return wrapper
