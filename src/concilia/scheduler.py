"""Agendador simples: roda a conciliação nos horários e dias da configuração.

Funciona igual no Windows, no Linux e no Docker, sem depender do cron nem do
Agendador de Tarefas. Para quem preferir esses, `concilia job run` faz uma
rodada só e sai.
"""

from __future__ import annotations

import logging
import time as clock
from collections.abc import Callable
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from .config import JobConfig
from .job import JobOutcome, run_job

log = logging.getLogger("concilia.scheduler")

_DAY_NAMES = ["seg", "ter", "qua", "qui", "sex", "sáb", "dom"]


def next_run(now: datetime, times: tuple[time, ...], weekdays: frozenset[int], tz: ZoneInfo) -> datetime:
    """Próximo horário depois de `now` que cai num dia permitido."""
    local = now.astimezone(tz)
    for offset in range(8):
        day = local.date() + timedelta(days=offset)
        if day.weekday() not in weekdays:
            continue
        for at in times:
            candidate = datetime.combine(day, at, tzinfo=tz)
            if candidate > local:
                return candidate
    raise ValueError("nenhum dia da semana configurado")


def describe(moment: datetime) -> str:
    return f"{_DAY_NAMES[moment.weekday()]} {moment:%d/%m/%Y %H:%M}"


def run_forever(
    config: JobConfig,
    run_now: bool = False,
    max_runs: int | None = None,
    now: Callable[[], datetime] | None = None,
    sleep: Callable[[float], None] = clock.sleep,
    job: Callable[[JobConfig], JobOutcome] = run_job,
) -> int:
    """Laço do agendador. `max_runs`, `now`, `sleep` e `job` existem para os testes."""
    current = now or (lambda: datetime.now(config.timezone))
    runs = 0
    hours = ", ".join(t.strftime("%H:%M") for t in config.times)
    days = ", ".join(_DAY_NAMES[d] for d in sorted(config.weekdays))
    log.info("agendador iniciado: %s, em %s (%s)", hours, days, config.timezone.key)

    if run_now:
        _safe(job, config)
        runs += 1

    while max_runs is None or runs < max_runs:
        target = next_run(current(), config.times, config.weekdays, config.timezone)
        log.info("próxima execução: %s", describe(target))
        # dorme em pedaços de no máximo um minuto: se o PC hibernar ou o relógio mudar, recalcula
        while (remaining := (target - current()).total_seconds()) > 0:
            sleep(min(remaining, 60))
        _safe(job, config)
        runs += 1
    return runs


def _safe(job: Callable[[JobConfig], JobOutcome], config: JobConfig) -> None:
    try:
        outcome = job(config)
        log.debug("rodada terminou: %s", outcome.status)
    except Exception:  # run_job já trata os erros; isto é só uma rede de segurança
        log.exception("a rodada falhou; o agendador continua")
