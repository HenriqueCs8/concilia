"""Leitura de extratos e lançamentos em CSV, Excel e OFX.

Tudo vira o mesmo formato: uma linha por movimento, com data, descrição,
valor em centavos (positivo entra, negativo sai) e a linha de origem.
"""

from __future__ import annotations

import csv
import io
import logging
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from .cleaning import normalize_text, parse_amount, parse_date

log = logging.getLogger(__name__)

COLUMNS = ["id", "date", "description", "amount", "line"]

# nomes de coluna que os bancos e planilhas costumam usar, já normalizados
_ALIASES = {
    "date": {"DATA", "DATE", "DT", "DATA LANCAMENTO", "DATA MOVIMENTO", "DATA DO LANCAMENTO",
             "DATA MOV", "DATA PAGAMENTO", "VENCIMENTO PAGO"},
    "description": {"DESCRICAO", "HISTORICO", "DESCRIPTION", "LANCAMENTO", "MEMO", "DETALHE",
                    "DETALHES", "HISTORICO DESCRICAO", "IDENTIFICACAO"},
    "amount": {"VALOR", "VALUE", "AMOUNT", "VALOR R", "QUANTIA", "VALOR RS"},
    "credit": {"CREDITO", "ENTRADA", "ENTRADAS", "RECEITA", "CREDITOS"},
    "debit": {"DEBITO", "SAIDA", "SAIDAS", "DESPESA", "DEBITOS"},
    "kind": {"TIPO", "NATUREZA", "D C", "C D", "DEBITO CREDITO"},
}
# linhas de saldo e de total que os bancos misturam com os movimentos;
# "TOTAL" só sozinho ou seguido destas palavras, para não pular "TOTAL EXPRESS"
_SKIP_DESCRIPTIONS = re.compile(
    r"^(SALDO|S A L D O)\b|^TOTAL( (GERAL|DO DIA|DO MES|DO PERIODO|DE LANCAMENTOS|DE CREDITOS|DE DEBITOS)\b.*)?$"
)


@dataclass
class ReadResult:
    """Movimentos lidos e o que precisou ser ignorado."""

    data: pd.DataFrame
    skipped: list[str] = field(default_factory=list)


def read_transactions(path: str | Path, prefix: str) -> ReadResult:
    """Lê CSV, XLSX/XLS ou OFX. `prefix` vira o começo do id (B1, E1...)."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == ".ofx":
        rows, skipped = _read_ofx(path)
    elif suffix in {".csv", ".txt"}:
        rows, skipped = _from_table(_read_csv_raw(path))
    elif suffix in {".xlsx", ".xlsm", ".xls"}:
        rows, skipped = _from_table(_read_excel_raw(path))
    else:
        raise ValueError(f"formato não suportado: {path.name} (use CSV, Excel ou OFX)")

    df = pd.DataFrame(rows, columns=["date", "description", "amount", "line"])
    df.insert(0, "id", [f"{prefix}{i + 1}" for i in range(len(df))])
    df["amount"] = df["amount"].astype("int64")
    for msg in skipped:
        log.warning("%s: %s", path.name, msg)
    return ReadResult(df[COLUMNS], skipped)


# --- CSV e Excel -----------------------------------------------------------

def _read_csv_raw(path: Path) -> pd.DataFrame:
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    try:
        sep = csv.Sniffer().sniff(text[:4096], delimiters=";,\t|").delimiter
    except csv.Error:
        sep = ";"
    return pd.read_csv(io.StringIO(text), sep=sep, header=None, dtype=str,
                       keep_default_na=False, skip_blank_lines=False, engine="python")


def _read_excel_raw(path: Path) -> pd.DataFrame:
    try:
        return pd.read_excel(path, header=None, dtype=object)
    except (ValueError, OSError, zipfile.BadZipFile, KeyError) as exc:
        raise ValueError("o arquivo parece corrompido ou não é um Excel de verdade") from exc


def _find_header(table: pd.DataFrame) -> tuple[int, dict[str, int]]:
    """Procura, nas primeiras linhas, a que tem data e valor (ou entrada/saída)."""
    for row in range(min(len(table), 15)):
        mapping: dict[str, int] = {}
        for col, cell in enumerate(table.iloc[row].tolist()):
            name = normalize_text(cell)
            for key, aliases in _ALIASES.items():
                if name in aliases and key not in mapping:
                    mapping[key] = col
        has_value = "amount" in mapping or ("credit" in mapping or "debit" in mapping)
        if "date" in mapping and has_value:
            return row, mapping
    raise ValueError("não achei o cabeçalho: preciso de uma coluna de data e uma de valor")


def _from_table(table: pd.DataFrame) -> tuple[list[tuple], list[str]]:
    header, cols = _find_header(table)
    rows: list[tuple] = []
    skipped: list[str] = []
    for idx in range(header + 1, len(table)):
        record = table.iloc[idx].tolist()
        line = idx + 1  # como aparece no Excel
        if all(normalize_text(v) == "" for v in record):
            continue
        description = str(record[cols["description"]]).strip() if "description" in cols else ""
        if description.lower() == "nan":
            description = ""
        if _SKIP_DESCRIPTIONS.match(normalize_text(description)):
            continue
        try:
            when = parse_date(record[cols["date"]])
            amount = _amount_from_record(record, cols)
        except ValueError as exc:
            skipped.append(f"linha {line} ignorada ({exc})")
            continue
        if amount == 0:
            skipped.append(f"linha {line} ignorada (valor zerado)")
            continue
        rows.append((when, " ".join(description.split()), amount, line))
    return rows, skipped


def _amount_from_record(record: list, cols: dict[str, int]) -> int:
    if "amount" in cols:
        amount = parse_amount(record[cols["amount"]])
        if "kind" in cols:
            kind = normalize_text(record[cols["kind"]])
            if kind in {"D", "DEBITO", "SAIDA"} and amount > 0:
                amount = -amount
        return amount
    credit = _optional_amount(record, cols.get("credit"))
    debit = _optional_amount(record, cols.get("debit"))
    if credit == 0 and debit == 0:
        raise ValueError("sem valor de entrada nem de saída")
    return credit - abs(debit)


def _optional_amount(record: list, col: int | None) -> int:
    if col is None:
        return 0
    cell = record[col]
    if cell is None or normalize_text(cell) in {"", "NAN"}:
        return 0
    return parse_amount(cell)


# --- OFX -------------------------------------------------------------------

_TRN = re.compile(r"<STMTTRN>(.*?)(?:</STMTTRN>|(?=<STMTTRN>)|(?=</BANKTRANLIST>))", re.S | re.I)


def _ofx_field(block: str, tag: str) -> str | None:
    match = re.search(rf"<{tag}>([^<\r\n]*)", block, re.I)
    return match.group(1).strip() if match else None


def _read_ofx(path: Path) -> tuple[list[tuple], list[str]]:
    """Lê OFX 1.x (SGML, sem tags de fechamento) e 2.x (XML)."""
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("cp1252")
    rows: list[tuple] = []
    skipped: list[str] = []
    for n, match in enumerate(_TRN.finditer(text), start=1):
        block = match.group(1)
        description = _ofx_field(block, "MEMO") or _ofx_field(block, "NAME") or ""
        try:
            when = parse_date(_ofx_field(block, "DTPOSTED"))
            # no OFX o ponto é sempre o separador decimal
            amount = parse_amount((_ofx_field(block, "TRNAMT") or "").replace(",", "."))
        except ValueError as exc:
            skipped.append(f"movimento {n} ignorado ({exc})")
            continue
        if amount == 0:
            skipped.append(f"movimento {n} ignorado (valor zerado)")
            continue
        rows.append((when, " ".join(description.split()), amount, n))
    if not rows and not skipped:
        raise ValueError(f"nenhum movimento encontrado em {path.name}")
    return rows, skipped
