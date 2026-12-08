"""Tickless cron and interval scheduler plugin for Tinderbox deployments.

Example ``tinderbox.yml`` / ``kindling.yml`` configuration::

    - id: scheduler
      name: scheduler
      config:
        timezone: UTC
        jobs:
          - name: nightly-evolve
            cron: "0 3 * * *"
            when_idle: true
            function: "kindling.evolve:dream"
          - name: periodic-plan
            cron: "*/30 * * * *"
            when_idle: true
            role: Plan/lead
            message: Ask
            out:
              planId: "auto-{{timestamp}}"
              projectId: demo
              goal: "Audit open issues"

Each job sleeps directly to its computed next deadline (tickless — zero polling
loops). When ``when_idle: true``, firing is skipped whenever
``Runtime.active_dispatches()`` is non-empty and a ``ScheduleSkipped`` event is
emitted instead.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Literal, Self
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from charter.engine import Engine
from firebox import Context, Events, Plugin, PluginConfig, Told, member
from pydantic import Field, model_validator

from tinderbox.runtime import Runtime
from tinderbox.schedule.cron import CronExpression, InvalidCronError

logger = logging.getLogger(__name__)


def _resolve_tz(name: str) -> timezone | ZoneInfo:
    if name.upper() == "UTC":
        return timezone.utc
    if name.lower() == "local":
        tz = datetime.now().astimezone().tzinfo
        return tz if isinstance(tz, (timezone, ZoneInfo)) else timezone.utc
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError as error:
        raise ValueError(f"unknown timezone {name!r}") from error


def _render_value(value: Any, vars_map: dict[str, str]) -> Any:
    if isinstance(value, str):
        out = value
        for key, replacement in vars_map.items():
            out = out.replace(f"{{{{{key}}}}}", replacement)
        return out
    if isinstance(value, list):
        return [_render_value(item, vars_map) for item in value]
    if isinstance(value, dict):
        return {k: _render_value(v, vars_map) for k, v in value.items()}
    return value


@dataclass(frozen=True)
class ScheduledFire(Told):
    """Firebox notification emitted whenever a scheduled job fires."""

    job: str
    fired_at: datetime
    trigger: Literal["schedule", "manual"]
    result: Any = None


@dataclass(frozen=True)
class ScheduleSkipped(Told):
    """Firebox notification emitted when a due job is skipped (e.g. runtime busy)."""

    job: str
    at: datetime
    reason: str


@dataclass(frozen=True)
class JobStatus:
    """Observable runtime state of one scheduled job."""

    name: str
    enabled: bool
    schedule: str
    timezone: str
    when_idle: bool
    next_fire: datetime | None
    last_fired: datetime | None
    last_skipped: datetime | None
    run_count: int
    skip_count: int
    last_error: str | None


class JobConfig(PluginConfig):
    """Configuration for a single scheduled job."""

    name: str = Field(min_length=1)
    """Unique job name within the scheduler."""
    cron: str | None = None
    """5-field cron expression or alias (``@hourly``, ``@daily``, etc.). Mutually exclusive with ``every``."""
    every: float | None = Field(default=None, gt=0)
    """Fixed interval in seconds. Mutually exclusive with ``cron``."""
    timezone: str | None = None
    """Optional IANA timezone override (e.g. ``Europe/Zurich``, ``UTC``, ``local``)."""
    when_idle: bool = False
    """If ``True``, skip firing when ``Runtime.active_dispatches()`` is non-empty."""
    enabled: bool = True
    """Whether this job is scheduled automatically (disabled jobs can still be triggered manually)."""
    role: str | None = None
    """Optional ``Protocol/role`` to open via ``Runtime.acting(role)``."""
    message: str | None = None
    """Optional opening message name when ``role`` has multiple opening templates."""
    out: dict[str, Any] = {}
    """Output parameter values passed to ``Engine.fill`` when opening ``role`` (supports ``{{timestamp}}``, ``{{iso}}``, ``{{date}}``, ``{{uuid}}``, ``{{job}}``)."""
    by: str = "scheduler"
    """Principal label stamped on submitted protocol openings."""
    function: str | None = None
    """Optional ``module:callable`` invoked when the job fires (sync or async; takes 0 args or ``(job_name, fired_at)``)."""

    @model_validator(mode="after")
    def _validate_schedule(self) -> Self:
        if (self.cron is None) == (self.every is None):
            raise ValueError(f"job {self.name!r} must set exactly one of 'cron' or 'every'")
        if self.cron is not None:
            try:
                CronExpression.parse(self.cron)
            except InvalidCronError as error:
                raise ValueError(f"job {self.name!r}: {error}") from error
        if self.timezone is not None:
            _resolve_tz(self.timezone)
        if self.message is not None and self.role is None:
            raise ValueError(f"job {self.name!r}: 'message' requires 'role'")
        return self


class SchedulerConfig(PluginConfig):
    """Configuration for ``SchedulerPlugin`` (``scheduler``)."""

    timezone: str = "UTC"
    """Default timezone for jobs that do not specify one."""
    jobs: list[JobConfig] = []
    """Scheduled jobs to run while the plugin is mounted."""

    @model_validator(mode="after")
    def _validate_jobs(self) -> Self:
        _resolve_tz(self.timezone)
        seen: set[str] = set()
        for job in self.jobs:
            if job.name in seen:
                raise ValueError(f"duplicate scheduled job name {job.name!r}")
            seen.add(job.name)
        return self


@dataclass
class _JobState:
    config: JobConfig
    tz: timezone | ZoneInfo
    cron: CronExpression | None
    next_fire: datetime | None = None
    last_fired: datetime | None = None
    last_skipped: datetime | None = None
    run_count: int = 0
    skip_count: int = 0
    last_error: str | None = None

    def schedule_label(self) -> str:
        return self.config.cron if self.config.cron is not None else f"every {self.config.every:g}s"

    def compute_next(self, after: datetime) -> datetime:
        local = after.astimezone(self.tz)
        if self.cron is not None:
            return self.cron.next_after(local)
        assert self.config.every is not None
        return local + timedelta(seconds=self.config.every)


class Scheduler:
    """Tickless async scheduler service provided by ``SchedulerPlugin``.

    Sleeps directly until the earliest enabled job's next deadline using
    ``asyncio.wait_for`` on a wake event (zero periodic polling ticks).
    """

    def __init__(
        self,
        runtime: Runtime,
        events: Events,
        config: SchedulerConfig,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._runtime = runtime
        self._events = events
        self._config = config
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._default_tz = _resolve_tz(config.timezone)
        self._jobs: dict[str, _JobState] = {}
        self._wake = asyncio.Event()
        self._stopped = False

        now = self._clock()
        for job in config.jobs:
            tz = _resolve_tz(job.timezone) if job.timezone is not None else self._default_tz
            cron = CronExpression.parse(job.cron) if job.cron is not None else None
            state = _JobState(config=job, tz=tz, cron=cron)
            if job.enabled:
                state.next_fire = state.compute_next(now)
            self._jobs[job.name] = state

    def jobs(self) -> list[JobStatus]:
        """Return a snapshot of every configured job's schedule and run counters."""
        return [
            JobStatus(
                name=st.config.name,
                enabled=st.config.enabled,
                schedule=st.schedule_label(),
                timezone=st.config.timezone or self._config.timezone,
                when_idle=st.config.when_idle,
                next_fire=st.next_fire,
                last_fired=st.last_fired,
                last_skipped=st.last_skipped,
                run_count=st.run_count,
                skip_count=st.skip_count,
                last_error=st.last_error,
            )
            for st in self._jobs.values()
        ]

    def stop(self) -> None:
        """Signal the tickless scheduler loop to wake up and exit cleanly."""
        self._stopped = True
        self._wake.set()

    async def trigger(self, name: str, *, respect_idle: bool = False) -> Any:
        """Manually fire job ``name`` right now and return its action result."""
        state = self._jobs.get(name)
        if state is None:
            raise KeyError(f"unknown scheduled job {name!r}")
        return await self._fire(state, self._clock(), trigger="manual", respect_idle=respect_idle)

    async def run(self) -> None:
        """Tickless main loop: sleep directly until the earliest due job, fire due jobs, repeat."""
        while not self._stopped:
            due_candidates = [st for st in self._jobs.values() if st.config.enabled and st.next_fire is not None]
            if not due_candidates:
                # No enabled jobs: sleep until stopped.
                await self._wake.wait()
                self._wake.clear()
                continue

            earliest = min(st.next_fire for st in due_candidates if st.next_fire is not None)
            now = self._clock()
            wait_s = (earliest.astimezone(timezone.utc) - now.astimezone(timezone.utc)).total_seconds()
            if wait_s > 0:
                try:
                    await asyncio.wait_for(self._wake.wait(), timeout=wait_s)
                    self._wake.clear()
                    continue
                except TimeoutError:
                    pass

            if self._stopped:
                break

            fired_at = self._clock()
            now_utc = fired_at.astimezone(timezone.utc)
            for state in due_candidates:
                if state.next_fire is None:
                    continue
                if state.next_fire.astimezone(timezone.utc) <= now_utc:
                    # Advance deadline strictly past `fired_at` before running so a slow job never double-fires.
                    state.next_fire = state.compute_next(fired_at)
                    await self._fire(state, fired_at, trigger="schedule", respect_idle=state.config.when_idle)

    async def _fire(
        self,
        state: _JobState,
        at: datetime,
        *,
        trigger: Literal["schedule", "manual"],
        respect_idle: bool,
    ) -> Any:
        cfg = state.config
        if respect_idle and len(self._runtime.active_dispatches()) > 0:
            state.skip_count += 1
            state.last_skipped = at
            self._events.emit(ScheduleSkipped(job=cfg.name, at=at, reason="busy"))
            return None

        result: Any = None
        try:
            if cfg.role is not None:
                result = self._open_protocol(cfg, at)
            if cfg.function is not None:
                fn_result = await self._call_function(cfg.function, cfg.name, at)
                result = fn_result if cfg.role is None else {"protocol": result, "function": fn_result}
            state.run_count += 1
            state.last_fired = at
            state.last_error = None
            self._events.emit(ScheduledFire(job=cfg.name, fired_at=at, trigger=trigger, result=result))
            return result
        except Exception as error:
            state.last_error = f"{type(error).__name__}: {error}"
            logger.exception("scheduled job %r failed", cfg.name)
            return None

    def _open_protocol(self, cfg: JobConfig, at: datetime) -> Any:
        assert cfg.role is not None
        client = self._runtime.acting(cfg.role)
        opening = client.opening()
        if opening is None:
            raise RuntimeError(f"role {cfg.role!r} has no opening template")
        templates = opening["templates"]
        if cfg.message is not None:
            chosen = next((t for t in templates if t["message"] == cfg.message), None)
            if chosen is None:
                raise RuntimeError(f"role {cfg.role!r} has no opening message {cfg.message!r}")
        else:
            chosen = templates[0]
        vars_map = {
            "job": cfg.name,
            "timestamp": str(int(at.timestamp())),
            "iso": at.astimezone(timezone.utc).isoformat(),
            "date": at.astimezone(timezone.utc).strftime("%Y-%m-%d"),
            "uuid": uuid.uuid4().hex[:12],
        }
        rendered = _render_value(dict(cfg.out), vars_map)
        tx = Engine.fill(chosen, rendered)
        return client.submit(tx, by=cfg.by)

    @staticmethod
    async def _call_function(path: str, job_name: str, at: datetime) -> Any:
        fn = member(path)
        if not callable(fn):
            raise TypeError(f"scheduled function {path!r} is not callable")
        sig = inspect.signature(fn)
        positional = [
            p for p in sig.parameters.values()
            if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
        ]
        value = fn() if len(positional) == 0 else fn(job_name, at)
        if inspect.isawaitable(value):
            return await value
        return value


class SchedulerPlugin(Plugin[SchedulerConfig]):
    """Firebox plugin mounting a tickless ``Scheduler`` over ``Runtime`` and ``Events``."""

    needs = (Runtime,)
    provides = (Scheduler,)

    async def mount(self, ctx: Context) -> None:
        runtime = ctx.get(Runtime)
        for job in self.config.jobs:
            if job.role is not None:
                runtime.role(job.role)  # Validate configured role exists at mount time.
        scheduler = Scheduler(runtime, ctx.events, self.config)
        ctx.provide(Scheduler, scheduler)
        ctx.defer(scheduler.stop)
        ctx.spawn(scheduler.run)
