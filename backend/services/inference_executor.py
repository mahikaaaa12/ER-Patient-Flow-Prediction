"""
Managed bounded concurrency and resource lifecycle manager for ERFlow ML inference.

Replaces ad-hoc per-request ThreadPoolExecutors and unbounded asyncio.to_thread calls
with application-level bounded pools, explicit admission/queue bounds, timeouts,
cooperative cancellation propagation, overload protection (HTTP 429/503/504),
and real-time concurrency telemetry.
"""

from __future__ import annotations

import asyncio
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from contextlib import contextmanager
from dataclasses import dataclass
import functools
import logging
import os
import threading
import time
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple, TypeVar

from fastapi import Request

logger = logging.getLogger("erflow.inference_executor")

T = TypeVar("T")


def _env_int(name: str, default: int, minimum: int = 0) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        parsed = int(raw.strip())
    except ValueError:
        logger.warning("Invalid integer for %s=%r; using default %s", name, raw, default)
        return default
    return max(minimum, parsed)


def _env_float(name: str, default: float, minimum: float = 0.05) -> float:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        parsed = float(raw.strip())
    except ValueError:
        logger.warning("Invalid float for %s=%r; using default %s", name, raw, default)
        return default
    return max(minimum, parsed)


@dataclass(frozen=True)
class InferenceConcurrencyConfig:
    """Explicit concurrency and timeout settings loaded from environment variables."""

    max_workers: int
    overview_engine_workers: int
    max_pending_tasks: int
    max_concurrent_overview: int
    request_timeout_seconds: float
    queue_timeout_seconds: float
    engine_timeout_seconds: float
    retry_after_seconds: int = 2

    @classmethod
    def from_env(cls) -> "InferenceConcurrencyConfig":
        cpu_count = os.cpu_count() or 2
        default_workers = max(2, min(4, cpu_count))
        default_engine_workers = max(4, min(8, cpu_count * 2))
        return cls(
            max_workers=_env_int("ERFLOW_INFERENCE_MAX_WORKERS", default_workers, minimum=1),
            overview_engine_workers=_env_int(
                "ERFLOW_OVERVIEW_ENGINE_WORKERS",
                default_engine_workers,
                minimum=1,
            ),
            max_pending_tasks=_env_int("ERFLOW_MAX_PENDING_TASKS", 16, minimum=0),
            max_concurrent_overview=_env_int(
                "ERFLOW_MAX_CONCURRENT_OVERVIEW",
                max(2, min(4, cpu_count)),
                minimum=1,
            ),
            request_timeout_seconds=_env_float(
                "ERFLOW_INFERENCE_REQUEST_TIMEOUT_SECONDS",
                15.0,
                minimum=0.05,
            ),
            queue_timeout_seconds=_env_float(
                "ERFLOW_INFERENCE_QUEUE_TIMEOUT_SECONDS",
                2.0,
                minimum=0.01,
            ),
            engine_timeout_seconds=_env_float(
                "ERFLOW_ENGINE_TIMEOUT_SECONDS",
                8.0,
                minimum=0.05,
            ),
            retry_after_seconds=_env_int("ERFLOW_RETRY_AFTER_SECONDS", 2, minimum=1),
        )


class InferenceOverloadError(RuntimeError):
    """Raised when inference queue capacity or concurrent overview capacity is exhausted."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int = 429,
        error_code: str = "INFERENCE_OVERLOADED",
        retry_after_seconds: int = 2,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.error_code = error_code
        self.retry_after_seconds = retry_after_seconds


class InferenceQueueTimeoutError(InferenceOverloadError):
    """Raised when a queued inference task times out waiting for a worker slot."""

    def __init__(self, message: str, *, retry_after_seconds: int = 2) -> None:
        super().__init__(
            message,
            status_code=429,
            error_code="INFERENCE_QUEUE_TIMEOUT",
            retry_after_seconds=retry_after_seconds,
        )


class InferenceTimeoutError(TimeoutError):
    """Raised when an executing inference task exceeds its execution deadline."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.status_code = 504
        self.error_code = "INFERENCE_EXECUTION_TIMEOUT"


class InferenceCancelledError(RuntimeError):
    """Raised when the client disconnects or an inference request is cancelled."""

    def __init__(self, message: str = "Inference request was cancelled.") -> None:
        super().__init__(message)
        self.status_code = 499
        self.error_code = "INFERENCE_CANCELLED"


@dataclass
class InferenceExecutionContext:
    """Thread-local cooperative cancellation and deadline context for worker threads."""

    cancel_event: threading.Event
    deadline_monotonic: float
    operation_name: str = "inference"

    def is_cancelled(self) -> bool:
        return self.cancel_event.is_set()

    def remaining_seconds(self) -> float:
        return max(0.0, self.deadline_monotonic - time.monotonic())

    def is_expired(self) -> bool:
        return time.monotonic() >= self.deadline_monotonic


_thread_local = threading.local()


def get_current_inference_context() -> Optional[InferenceExecutionContext]:
    """Return the active InferenceExecutionContext on the current thread, if any."""
    return getattr(_thread_local, "context", None)


def is_current_inference_cancelled() -> bool:
    """Return True if the current worker thread's inference request was cancelled or timed out."""
    ctx = get_current_inference_context()
    if ctx is None:
        return False
    return ctx.is_cancelled() or ctx.is_expired()


@contextmanager
def bind_inference_context(context: Optional[InferenceExecutionContext]):
    """Bind an InferenceExecutionContext to the current worker thread temporarily."""
    previous = getattr(_thread_local, "context", None)
    _thread_local.context = context
    try:
        yield
    finally:
        _thread_local.context = previous


class ManagedInferenceExecutor:
    """
    Application-level manager for bounded inference thread pools and overload control.

    Uses two distinct pools to prevent pool-starvation deadlocks:
    1. `request_pool`: executes endpoint inference/overview calls.
    2. `overview_engine_pool`: executes parallel sub-engines inside overview calls.
    """

    def __init__(self, config: Optional[InferenceConcurrencyConfig] = None) -> None:
        self._config = config or InferenceConcurrencyConfig.from_env()
        self._lifecycle_lock = threading.Lock()
        self._state_lock = threading.Lock()

        self._request_pool: Optional[ThreadPoolExecutor] = None
        self._overview_engine_pool: Optional[ThreadPoolExecutor] = None
        self._shutting_down: bool = False
        self._started: bool = False

        # Admission & live telemetry counters
        self._active_tasks: int = 0
        self._pending_tasks: int = 0
        self._active_overview_tasks: int = 0
        self._active_engine_tasks: int = 0

        self._completed_requests: int = 0
        self._rejected_requests: int = 0
        self._queue_timeout_count: int = 0
        self._timeout_count: int = 0
        self._cancelled_requests: int = 0
        self._failed_requests: int = 0
        self._engine_timeout_count: int = 0

        self._total_queue_wait_ms: float = 0.0
        self._total_execution_ms: float = 0.0
        self._waiters: List[Tuple[asyncio.AbstractEventLoop, asyncio.Event]] = []

    @property
    def config(self) -> InferenceConcurrencyConfig:
        return self._config

    @property
    def is_shutting_down(self) -> bool:
        with self._state_lock:
            return self._shutting_down

    def startup(self, *, reload_config: bool = False) -> InferenceConcurrencyConfig:
        """Initialize bounded executors and reset shutdown state."""
        with self._lifecycle_lock:
            if reload_config:
                self._config = InferenceConcurrencyConfig.from_env()
            with self._state_lock:
                self._shutting_down = False
            self._ensure_pools_locked()
            self._started = True
            logger.info(
                "ManagedInferenceExecutor started: max_workers=%d overview_engine_workers=%d "
                "max_pending=%d max_concurrent_overview=%d req_timeout=%.2fs queue_timeout=%.2fs engine_timeout=%.2fs",
                self._config.max_workers,
                self._config.overview_engine_workers,
                self._config.max_pending_tasks,
                self._config.max_concurrent_overview,
                self._config.request_timeout_seconds,
                self._config.queue_timeout_seconds,
                self._config.engine_timeout_seconds,
            )
            return self._config

    def reset_metrics(self) -> None:
        """Reset cumulative telemetry counters (primarily for testing)."""
        with self._state_lock:
            self._completed_requests = 0
            self._rejected_requests = 0
            self._queue_timeout_count = 0
            self._timeout_count = 0
            self._cancelled_requests = 0
            self._failed_requests = 0
            self._engine_timeout_count = 0
            self._total_queue_wait_ms = 0.0
            self._total_execution_ms = 0.0

    def shutdown(self, *, wait: bool = True, cancel_futures: bool = True) -> None:
        """Stop accepting new work, notify waiters, and drain/close executors cleanly."""
        with self._lifecycle_lock:
            with self._state_lock:
                self._shutting_down = True
                self._started = False
            self._notify_waiters()

            req_pool = self._request_pool
            eng_pool = self._overview_engine_pool
            self._request_pool = None
            self._overview_engine_pool = None

        if req_pool is not None:
            req_pool.shutdown(wait=wait, cancel_futures=cancel_futures)
        if eng_pool is not None:
            eng_pool.shutdown(wait=wait, cancel_futures=cancel_futures)
        logger.info("ManagedInferenceExecutor shut down cleanly.")

    def _ensure_pools_locked(self) -> Tuple[ThreadPoolExecutor, ThreadPoolExecutor]:
        if self._request_pool is None:
            self._request_pool = ThreadPoolExecutor(
                max_workers=self._config.max_workers,
                thread_name_prefix="erflow_req",
            )
        if self._overview_engine_pool is None:
            self._overview_engine_pool = ThreadPoolExecutor(
                max_workers=self._config.overview_engine_workers,
                thread_name_prefix="erflow_eng",
            )
        return self._request_pool, self._overview_engine_pool

    def _get_pools(self) -> Tuple[ThreadPoolExecutor, ThreadPoolExecutor]:
        with self._lifecycle_lock:
            if self._shutting_down:
                raise InferenceOverloadError(
                    "Inference service is shutting down and not accepting new requests.",
                    status_code=503,
                    error_code="SERVICE_SHUTTING_DOWN",
                    retry_after_seconds=self._config.retry_after_seconds,
                )
            return self._ensure_pools_locked()

    def _notify_waiters(self) -> None:
        with self._state_lock:
            waiters = list(self._waiters)
        for loop, event in waiters:
            if not loop.is_closed():
                try:
                    loop.call_soon_threadsafe(event.set)
                except RuntimeError:
                    pass

    def _can_acquire_slot_locked(self, is_overview: bool) -> bool:
        if self._active_tasks >= self._config.max_workers:
            return False
        if is_overview and self._active_overview_tasks >= self._config.max_concurrent_overview:
            return False
        return True

    async def run_async(
        self,
        fn: Callable[..., T],
        *args: Any,
        operation_name: str = "inference",
        is_overview: bool = False,
        request: Optional[Request] = None,
        timeout_seconds: Optional[float] = None,
        queue_timeout_seconds: Optional[float] = None,
        **kwargs: Any,
    ) -> T:
        """
        Execute blocking ML or service work inside the bounded request pool.

        Enforces:
        - bounded pending queue (`max_pending_tasks`)
        - overview admission cap (`max_concurrent_overview`)
        - bounded queue wait (`queue_timeout_seconds`)
        - bounded execution deadline (`timeout_seconds`)
        - cooperative client disconnect / cancellation
        """
        cfg = self._config
        effective_req_timeout = (
            float(timeout_seconds) if timeout_seconds is not None else cfg.request_timeout_seconds
        )
        effective_queue_timeout = (
            float(queue_timeout_seconds)
            if queue_timeout_seconds is not None
            else cfg.queue_timeout_seconds
        )
        loop = asyncio.get_running_loop()
        enqueue_ts = time.monotonic()

        # Check shutdown and acquire worker slot (or enter bounded pending queue)
        req_pool, _ = self._get_pools()
        acquired_immediately = False
        wake_event = asyncio.Event()

        with self._state_lock:
            if self._shutting_down:
                self._rejected_requests += 1
                raise InferenceOverloadError(
                    "Inference service is shutting down.",
                    status_code=503,
                    error_code="SERVICE_SHUTTING_DOWN",
                    retry_after_seconds=cfg.retry_after_seconds,
                )
            if self._can_acquire_slot_locked(is_overview):
                self._active_tasks += 1
                if is_overview:
                    self._active_overview_tasks += 1
                acquired_immediately = True
            else:
                if self._pending_tasks >= cfg.max_pending_tasks:
                    self._rejected_requests += 1
                    reason = (
                        "Overview concurrency capacity reached."
                        if is_overview and self._active_overview_tasks >= cfg.max_concurrent_overview
                        else "Inference pending queue is full."
                    )
                    raise InferenceOverloadError(
                        f"{reason} Please retry shortly.",
                        status_code=429,
                        error_code=(
                            "OVERVIEW_CAPACITY_EXHAUSTED"
                            if is_overview and self._active_overview_tasks >= cfg.max_concurrent_overview
                            else "INFERENCE_QUEUE_FULL"
                        ),
                        retry_after_seconds=cfg.retry_after_seconds,
                    )
                self._pending_tasks += 1
                self._waiters.append((loop, wake_event))

        if not acquired_immediately:
            queue_deadline = enqueue_ts + effective_queue_timeout
            wait_entry = (loop, wake_event)
            try:
                while True:
                    if request is not None and await request.is_disconnected():
                        with self._state_lock:
                            self._pending_tasks = max(0, self._pending_tasks - 1)
                            self._cancelled_requests += 1
                        raise InferenceCancelledError("Client disconnected while queued.")

                    with self._state_lock:
                        if self._shutting_down:
                            self._pending_tasks = max(0, self._pending_tasks - 1)
                            self._rejected_requests += 1
                            raise InferenceOverloadError(
                                "Inference service is shutting down.",
                                status_code=503,
                                error_code="SERVICE_SHUTTING_DOWN",
                                retry_after_seconds=cfg.retry_after_seconds,
                            )
                        if self._can_acquire_slot_locked(is_overview):
                            self._pending_tasks = max(0, self._pending_tasks - 1)
                            self._active_tasks += 1
                            if is_overview:
                                self._active_overview_tasks += 1
                            break

                    remaining_q = queue_deadline - time.monotonic()
                    if remaining_q <= 0:
                        with self._state_lock:
                            self._pending_tasks = max(0, self._pending_tasks - 1)
                            self._rejected_requests += 1
                            self._queue_timeout_count += 1
                        raise InferenceQueueTimeoutError(
                            f"Timed out waiting in inference queue for '{operation_name}' "
                            f"after {effective_queue_timeout:.2f}s.",
                            retry_after_seconds=cfg.retry_after_seconds,
                        )

                    wake_event.clear()
                    # Re-check under lock before sleeping so a concurrent release isn't missed
                    with self._state_lock:
                        if self._shutting_down or self._can_acquire_slot_locked(is_overview):
                            continue
                    try:
                        await asyncio.wait_for(
                            wake_event.wait(),
                            timeout=min(remaining_q, 0.05),
                        )
                    except asyncio.TimeoutError:
                        pass
            except asyncio.CancelledError:
                with self._state_lock:
                    self._pending_tasks = max(0, self._pending_tasks - 1)
                    self._cancelled_requests += 1
                raise
            finally:
                with self._state_lock:
                    try:
                        self._waiters.remove(wait_entry)
                    except ValueError:
                        pass

        # Slot is now held in `_active_tasks` (and `_active_overview_tasks` if overview)
        start_exec_ts = time.monotonic()
        queue_wait_ms = (start_exec_ts - enqueue_ts) * 1000.0
        cancel_event = threading.Event()
        exec_ctx = InferenceExecutionContext(
            cancel_event=cancel_event,
            deadline_monotonic=start_exec_ts + effective_req_timeout,
            operation_name=operation_name,
        )

        # Ensure slot is released if loop.run_in_executor raises before worker starts
        submitted = False
        slot_released = False

        def _release_slot() -> None:
            nonlocal slot_released
            with self._state_lock:
                if slot_released:
                    return
                slot_released = True
                self._active_tasks = max(0, self._active_tasks - 1)
                if is_overview:
                    self._active_overview_tasks = max(0, self._active_overview_tasks - 1)
            self._notify_waiters()

        def _worker_call() -> T:
            t0 = time.monotonic()
            failed = False
            try:
                if cancel_event.is_set():
                    raise InferenceCancelledError(
                        f"Task '{operation_name}' cancelled before worker execution."
                    )
                with bind_inference_context(exec_ctx):
                    bound = functools.partial(fn, *args, **kwargs)
                    return bound()
            except InferenceCancelledError:
                raise
            except Exception:
                failed = True
                raise
            finally:
                elapsed_ms = (time.monotonic() - t0) * 1000.0
                with self._state_lock:
                    self._total_queue_wait_ms += queue_wait_ms
                    self._total_execution_ms += elapsed_ms
                    if not cancel_event.is_set():
                        if failed:
                            self._failed_requests += 1
                        else:
                            self._completed_requests += 1
                _release_slot()

        try:
            # Refresh pool handle safely in case startup was called concurrently
            req_pool, _ = self._get_pools()
            future = loop.run_in_executor(req_pool, _worker_call)
            future.add_done_callback(
                lambda fut: fut.exception() if not fut.cancelled() else None
            )
            submitted = True
        except Exception:
            if not submitted:
                _release_slot()
            raise

        # Wait on the submitted future while enforcing deadline and client disconnect
        shielded = asyncio.shield(future)
        try:
            while not future.done():
                if request is not None and await request.is_disconnected():
                    cancel_event.set()
                    with self._state_lock:
                        self._cancelled_requests += 1
                    raise InferenceCancelledError(
                        f"Client disconnected during '{operation_name}'."
                    )

                remaining_exec = exec_ctx.remaining_seconds()
                if remaining_exec <= 0:
                    cancel_event.set()
                    with self._state_lock:
                        self._timeout_count += 1
                    raise InferenceTimeoutError(
                        f"Inference operation '{operation_name}' timed out after {effective_req_timeout:.2f}s."
                    )

                try:
                    return await asyncio.wait_for(
                        shielded,
                        timeout=min(remaining_exec, 0.1 if request is not None else remaining_exec),
                    )
                except asyncio.TimeoutError:
                    # Either disconnect check interval elapsed or overall deadline hit
                    if exec_ctx.is_expired():
                        cancel_event.set()
                        with self._state_lock:
                            self._timeout_count += 1
                        raise InferenceTimeoutError(
                            f"Inference operation '{operation_name}' timed out after {effective_req_timeout:.2f}s."
                        )
                    shielded = asyncio.shield(future)
            return await future
        except asyncio.CancelledError:
            cancel_event.set()
            with self._state_lock:
                self._cancelled_requests += 1
            raise

    def run_overview_engines(
        self,
        tasks: Dict[str, Callable[[], Any]],
        *,
        engine_timeout_seconds: Optional[float] = None,
    ) -> Dict[str, Tuple[bool, Any, float, Optional[str], str]]:
        """
        Execute named overview sub-engines concurrently on the dedicated overview_engine_pool.

        Respects both per-engine timeout and any active parent inference deadline / cancel_event.
        Returns mapping:
            name -> (ok, result_or_None, latency_ms, error_msg_or_None, status_label)
        where `status_label` is one of: "ok", "failed", "timeout", "cancelled".
        """
        cfg = self._config
        parent_ctx = get_current_inference_context()
        base_timeout = (
            float(engine_timeout_seconds)
            if engine_timeout_seconds is not None
            else cfg.engine_timeout_seconds
        )
        if parent_ctx is not None:
            effective_timeout = max(0.05, min(base_timeout, parent_ctx.remaining_seconds()))
        else:
            effective_timeout = base_timeout

        if parent_ctx is not None and parent_ctx.is_cancelled():
            return {
                name: (False, None, 0.0, "Overview execution cancelled before engine start.", "cancelled")
                for name in tasks
            }

        _, engine_pool = self._get_pools()
        child_cancel = parent_ctx.cancel_event if parent_ctx is not None else threading.Event()
        child_ctx = InferenceExecutionContext(
            cancel_event=child_cancel,
            deadline_monotonic=time.monotonic() + effective_timeout,
            operation_name="overview_engine",
        )

        futures: Dict[Future, str] = {}
        submit_times: Dict[str, float] = {}

        def _run_one(name: str, fn: Callable[[], Any]) -> Tuple[Any, float]:
            t0 = time.monotonic()
            with self._state_lock:
                self._active_engine_tasks += 1
            try:
                if child_cancel.is_set():
                    raise InferenceCancelledError(f"Engine '{name}' cancelled.")
                with bind_inference_context(child_ctx):
                    res = fn()
                return res, round((time.monotonic() - t0) * 1000.0, 2)
            finally:
                with self._state_lock:
                    self._active_engine_tasks = max(0, self._active_engine_tasks - 1)

        for name, fn in tasks.items():
            submit_times[name] = time.monotonic()
            fut = engine_pool.submit(_run_one, name, fn)
            futures[fut] = name

        done, not_done = wait(
            futures.keys(),
            timeout=effective_timeout,
        )

        results: Dict[str, Tuple[bool, Any, float, Optional[str], str]] = {}
        for fut in done:
            name = futures[fut]
            try:
                res, elapsed_ms = fut.result()
                results[name] = (True, res, elapsed_ms, None, "ok")
            except InferenceCancelledError as exc:
                elapsed_ms = round((time.monotonic() - submit_times[name]) * 1000.0, 2)
                results[name] = (False, None, elapsed_ms, str(exc), "cancelled")
            except Exception as exc:
                elapsed_ms = round((time.monotonic() - submit_times[name]) * 1000.0, 2)
                results[name] = (False, None, elapsed_ms, str(exc), "failed")

        if not_done:
            timed_out_names = [futures[f] for f in not_done]
            logger.warning(
                "Overview sub-engines exceeded %.2fs deadline and degraded: %s",
                effective_timeout,
                timed_out_names,
            )
            with self._state_lock:
                self._engine_timeout_count += len(not_done)
            for fut in not_done:
                name = futures[fut]
                fut.cancel()
                elapsed_ms = round((time.monotonic() - submit_times[name]) * 1000.0, 2)
                results[name] = (
                    False,
                    None,
                    elapsed_ms,
                    f"Engine '{name}' timed out after {effective_timeout:.2f}s.",
                    "timeout",
                )

        return results

    def get_concurrency_metrics(self) -> Dict[str, Any]:
        """Return live concurrency, queue depth, overload, and latency telemetry."""
        with self._state_lock:
            finished_total = self._completed_requests + self._failed_requests
            avg_queue_wait_ms = (
                round(self._total_queue_wait_ms / finished_total, 2) if finished_total > 0 else 0.0
            )
            avg_exec_ms = (
                round(self._total_execution_ms / finished_total, 2) if finished_total > 0 else 0.0
            )
            return {
                "active_tasks": self._active_tasks,
                "pending_tasks": self._pending_tasks,
                "active_overview_tasks": self._active_overview_tasks,
                "active_engine_tasks": self._active_engine_tasks,
                "completed_requests": self._completed_requests,
                "rejected_requests": self._rejected_requests,
                "queue_timeout_count": self._queue_timeout_count,
                "timeout_count": self._timeout_count,
                "engine_timeout_count": self._engine_timeout_count,
                "cancelled_requests": self._cancelled_requests,
                "failed_requests": self._failed_requests,
                "avg_queue_wait_ms": avg_queue_wait_ms,
                "avg_execution_ms": avg_exec_ms,
                "limits": {
                    "max_workers": self._config.max_workers,
                    "overview_engine_workers": self._config.overview_engine_workers,
                    "max_pending_tasks": self._config.max_pending_tasks,
                    "max_concurrent_overview": self._config.max_concurrent_overview,
                    "request_timeout_seconds": self._config.request_timeout_seconds,
                    "queue_timeout_seconds": self._config.queue_timeout_seconds,
                    "engine_timeout_seconds": self._config.engine_timeout_seconds,
                },
                "is_shutting_down": self._shutting_down,
                "pool_initialized": self._request_pool is not None and self._overview_engine_pool is not None,
            }


inference_executor = ManagedInferenceExecutor()
