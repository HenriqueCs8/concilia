"""Monta o relatório em Excel a partir do resultado da conciliação."""

from __future__ import annotations

from datetime import date, datetime
from io import BytesIO
from pathlib import Path

import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .cleaning import format_brl
from .matching import Result

MONEY = '"R$" #,##0.00;[Red]-"R$" #,##0.00'
DATE = "dd/mm/yyyy"

_HEAD_FILL = PatternFill("solid", fgColor="3A1C24")
_HEAD_FONT = Font(bold=True, color="FFFFFF")
_TITLE_FONT = Font(bold=True, size=14)
_THIN = Side(style="thin", color="D0D0D0")

# (coluna no DataFrame, cabeçalho, tipo)
_PAIR_COLUMNS = [
    ("bank_date", "Data banco", "date"),
    ("bank_description", "Descrição banco", "text"),
    ("bank_amount", "Valor banco", "money"),
    ("ledger_date", "Data empresa", "date"),
    ("ledger_description", "Descrição empresa", "text"),
    ("ledger_amount", "Valor empresa", "money"),
    ("day_diff", "Dias de diferença", "int"),
    ("amount_diff", "Diferença de valor", "money"),
    ("rule", "Regra", "text"),
    ("bank_id", "Id banco", "text"),
    ("ledger_id", "Id empresa", "text"),
]
_SINGLE_COLUMNS = [
    ("date", "Data", "date"),
    ("description", "Descrição", "text"),
    ("amount", "Valor", "money"),
    ("note", "Observação", "text"),
    ("line", "Linha no arquivo", "int"),
    ("id", "Id", "text"),
]
_REVERSAL_COLUMNS = [
    ("debit_date", "Data do débito", "date"),
    ("debit_description", "Descrição do débito", "text"),
    ("amount", "Valor", "money"),
    ("reversal_date", "Data do estorno", "date"),
    ("reversal_description", "Descrição do estorno", "text"),
    ("debit_id", "Id débito", "text"),
    ("reversal_id", "Id estorno", "text"),
]


def summary_rows(result: Result) -> list[tuple[str, int, int]]:
    """Linhas do resumo: (situação, quantidade, soma em centavos)."""
    def total(df: pd.DataFrame, column: str) -> int:
        return int(df[column].sum()) if len(df) else 0

    return [
        ("Conciliados", len(result.matched), total(result.matched, "bank_amount")),
        ("Divergentes (soma das diferenças)", len(result.divergent), total(result.divergent, "amount_diff")),
        ("Só no banco", len(result.only_bank), total(result.only_bank, "amount")),
        ("Só na empresa", len(result.only_ledger), total(result.only_ledger, "amount")),
        ("Estornos no banco", len(result.reversals), total(result.reversals, "amount")),
    ]


def write_report(
    result: Result,
    path: str | Path,
    bank_name: str = "",
    ledger_name: str = "",
    skipped: list[str] | None = None,
) -> Path:
    """Grava o .xlsx e devolve o caminho."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    _build(result, bank_name, ledger_name, skipped).save(path)
    return path


def report_bytes(
    result: Result,
    bank_name: str = "",
    ledger_name: str = "",
    skipped: list[str] | None = None,
) -> bytes:
    """O mesmo relatório, em memória (para a API devolver sem gravar em disco)."""
    buffer = BytesIO()
    _build(result, bank_name, ledger_name, skipped).save(buffer)
    return buffer.getvalue()


def _build(result: Result, bank_name: str, ledger_name: str, skipped: list[str] | None) -> Workbook:
    wb = Workbook()
    _summary_sheet(wb.active, result, bank_name, ledger_name, skipped or [])
    _table_sheet(wb.create_sheet("Conciliado"), result.matched, _PAIR_COLUMNS,
                 "Nenhum movimento conciliado.")
    _table_sheet(wb.create_sheet("Divergente"), result.divergent, _PAIR_COLUMNS,
                 "Nenhuma divergência de valor.")
    _table_sheet(wb.create_sheet("Só no banco"), result.only_bank, _SINGLE_COLUMNS,
                 "Tudo que está no extrato foi encontrado na planilha.")
    _table_sheet(wb.create_sheet("Só na empresa"), result.only_ledger, _SINGLE_COLUMNS,
                 "Tudo que está na planilha foi encontrado no extrato.")
    _table_sheet(wb.create_sheet("Estornos"), result.reversals, _REVERSAL_COLUMNS,
                 "Nenhum estorno no extrato.")
    return wb


def _summary_sheet(ws, result: Result, bank_name: str, ledger_name: str, skipped: list[str]) -> None:
    ws.title = "Resumo"
    ws["A1"] = "Conciliação bancária"
    ws["A1"].font = _TITLE_FONT
    ws["A2"] = f"Gerado em {datetime.now():%d/%m/%Y %H:%M}"
    ws["A3"] = f"Extrato: {bank_name}" if bank_name else ""
    ws["A4"] = f"Planilha: {ledger_name}" if ledger_name else ""
    s = result.settings
    ws["A5"] = f"Tolerância de {s.day_tolerance} dia(s) entre banco e empresa"

    row = 7
    for col, title in enumerate(("Situação", "Quantidade", "Valor líquido"), start=1):
        _head(ws.cell(row=row, column=col, value=title))
    for label, count, cents in summary_rows(result):
        row += 1
        ws.cell(row=row, column=1, value=label)
        ws.cell(row=row, column=2, value=count)
        money = ws.cell(row=row, column=3, value=cents / 100)
        money.number_format = MONEY

    pending = len(result.only_bank) + len(result.only_ledger) + len(result.divergent)
    row += 2
    ws.cell(row=row, column=1,
            value="Nada pendente." if pending == 0 else f"{pending} item(ns) para revisar.").font = Font(bold=True)

    if skipped:
        row += 2
        ws.cell(row=row, column=1, value="Linhas ignoradas na leitura").font = Font(bold=True)
        for text in skipped:
            row += 1
            ws.cell(row=row, column=1, value=text)

    ws.column_dimensions["A"].width = 46
    ws.column_dimensions["B"].width = 14
    ws.column_dimensions["C"].width = 18


def _table_sheet(ws, df: pd.DataFrame, columns, empty_text: str) -> None:
    for col, (_, title, _) in enumerate(columns, start=1):
        _head(ws.cell(row=1, column=col, value=title))
    widths = [len(title) for _, title, _ in columns]

    for r, record in enumerate(df.to_dict("records"), start=2):
        for c, (key, _, kind) in enumerate(columns, start=1):
            value = record.get(key)
            cell = ws.cell(row=r, column=c)
            if kind == "money":
                cell.value = int(value) / 100
                cell.number_format = MONEY
                shown = format_brl(int(value))
            elif kind == "date":
                cell.value = value if isinstance(value, date) else None
                cell.number_format = DATE
                shown = "00/00/0000"
            elif kind == "int":
                cell.value = int(value) if value is not None and not pd.isna(value) else None
                shown = str(cell.value or "")
            else:
                cell.value = "" if value is None else str(value)
                shown = cell.value
            cell.border = Border(bottom=_THIN)
            widths[c - 1] = max(widths[c - 1], len(shown))

    if df.empty:
        ws.cell(row=2, column=1, value=empty_text).font = Font(italic=True, color="666666")
    else:
        ws.auto_filter.ref = f"A1:{get_column_letter(len(columns))}{len(df) + 1}"
    ws.freeze_panes = "A2"
    for i, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(i)].width = min(max(width + 2, 10), 60)


def _head(cell) -> None:
    cell.font = _HEAD_FONT
    cell.fill = _HEAD_FILL
    cell.alignment = Alignment(vertical="center")
