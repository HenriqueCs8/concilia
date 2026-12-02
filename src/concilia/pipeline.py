"""O caminho completo: ler os dois arquivos, conciliar e preparar a saída.

A linha de comando e a API passam por aqui, para as duas darem sempre o mesmo resultado.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd

from .matching import Result, Settings, reconcile
from .readers import read_transactions
from .report import summary_rows

log = logging.getLogger(__name__)

SUPPORTED_STATEMENT = {".ofx", ".csv", ".txt", ".xlsx", ".xlsm", ".xls"}
SUPPORTED_LEDGER = {".csv", ".txt", ".xlsx", ".xlsm", ".xls"}


@dataclass
class Run:
    """Uma conciliação feita, com o que foi lido de cada lado."""

    result: Result
    bank_count: int
    ledger_count: int
    skipped: list[str]
    statement_name: str
    ledger_name: str


def reconcile_files(
    statement: str | Path,
    ledger: str | Path,
    settings: Settings | None = None,
    statement_name: str | None = None,
    ledger_name: str | None = None,
) -> Run:
    """Lê os dois arquivos e concilia. Erros de leitura sobem como ValueError.

    `statement_name` e `ledger_name` servem para mostrar o nome original
    quando o arquivo foi salvo com outro nome (caso da API).
    """
    statement, ledger = Path(statement), Path(ledger)
    statement_name = statement_name or statement.name
    ledger_name = ledger_name or ledger.name
    bank = _read(statement, "B", f"o extrato ({statement_name})")
    company = _read(ledger, "E", f"a planilha ({ledger_name})")

    skipped = [f"{statement_name}: {m}" for m in bank.skipped] + [f"{ledger_name}: {m}" for m in company.skipped]
    return Run(
        result=reconcile(bank.data, company.data, settings),
        bank_count=len(bank.data),
        ledger_count=len(company.data),
        skipped=skipped,
        statement_name=statement_name,
        ledger_name=ledger_name,
    )


def _read(path: Path, prefix: str, label: str):
    try:
        return read_transactions(path, prefix)
    except ValueError as exc:
        raise ValueError(f"{label}: {exc}") from exc
    except Exception as exc:  # Excel corrompido, zip inválido, codificação estranha...
        log.warning("falha lendo %s", path.name, exc_info=True)
        raise ValueError(f"{label}: o arquivo parece corrompido ou num formato que não reconheço") from exc


def to_dict(run: Run) -> dict[str, Any]:
    """Resultado em formato JSON: datas em ISO e valores em centavos."""
    r = run.result
    return {
        "statement": {"name": run.statement_name, "count": run.bank_count},
        "ledger": {"name": run.ledger_name, "count": run.ledger_count},
        "settings": {
            "day_tolerance": r.settings.day_tolerance,
            "min_similarity": r.settings.min_similarity,
            "max_divergence": r.settings.max_divergence,
            "reversal_window": r.settings.reversal_window,
        },
        "summary": [{"label": label, "count": count, "net_cents": cents}
                    for label, count, cents in summary_rows(r)],
        "pending": len(r.only_bank) + len(r.only_ledger) + len(r.divergent),
        "matched": _records(r.matched),
        "divergent": _records(r.divergent),
        "only_bank": _records(r.only_bank),
        "only_ledger": _records(r.only_ledger),
        "reversals": _records(r.reversals),
        "skipped": run.skipped,
    }


def _records(df: pd.DataFrame) -> list[dict[str, Any]]:
    out = []
    for record in df.to_dict("records"):
        clean = {}
        for key, value in record.items():
            if isinstance(value, date):
                value = value.isoformat()
            elif hasattr(value, "item"):  # tipos do numpy viram int/float comuns
                value = value.item()
            clean[key] = value
        out.append(clean)
    return out
