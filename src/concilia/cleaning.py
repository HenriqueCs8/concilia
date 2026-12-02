"""Limpeza de valores, datas e descrições vindos de bancos e planilhas."""

from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

import pandas as pd

_CURRENCY = re.compile(r"R\$|BRL|\s")
_DATE_FORMATS = ("%d/%m/%Y", "%d/%m/%y", "%Y-%m-%d", "%d-%m-%Y", "%d.%m.%Y", "%Y/%m/%d")


def parse_amount(value: object) -> int:
    """Converte um valor monetário em centavos (int).

    Aceita "1.234,56", "1,234.56", "R$ -50,00", "(1.234,56)", "120,00 D"
    e números vindos do Excel. Débito vira negativo.
    """
    if value is None or (isinstance(value, float) and pd.isna(value)):
        raise ValueError("valor vazio")
    if isinstance(value, bool):
        raise ValueError(f"valor inválido: {value!r}")
    if isinstance(value, int):
        return value * 100
    if isinstance(value, (float, Decimal)):
        return int((Decimal(str(value)) * 100).quantize(Decimal("1")))

    text = str(value).strip().upper().replace("−", "-")
    negative = False
    if text.endswith("D"):
        negative, text = True, text[:-1]
    elif text.endswith("C"):
        text = text[:-1]
    if text.startswith("(") and text.endswith(")"):
        negative, text = True, text[1:-1]
    text = _CURRENCY.sub("", text)
    if text.startswith("-"):
        negative, text = not negative, text[1:]
    elif text.endswith("-"):  # alguns bancos mandam "50,00-"
        negative, text = True, text[:-1]
    if not text:
        raise ValueError(f"valor inválido: {value!r}")

    text = _normalize_separators(text)
    try:
        cents = (Decimal(text) * 100).quantize(Decimal("1"))
    except InvalidOperation as exc:
        raise ValueError(f"valor inválido: {value!r}") from exc
    return -int(cents) if negative else int(cents)


def _normalize_separators(text: str) -> str:
    """Deixa só o ponto como separador decimal."""
    if "," in text and "." in text:
        if text.rfind(",") > text.rfind("."):  # 1.234,56
            return text.replace(".", "").replace(",", ".")
        return text.replace(",", "")  # 1,234.56
    if "," in text:
        return text.replace(",", ".") if text.count(",") == 1 else text.replace(",", "")
    if text.count(".") > 1:
        return text.replace(".", "")
    if "." in text and len(text.rsplit(".", 1)[1]) == 3:
        return text.replace(".", "")  # 1.234 é mil e duzentos
    return text


def parse_date(value: object) -> date:
    """Converte datas de planilha, CSV ou OFX (AAAAMMDD...) em date."""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        raise ValueError("data vazia")
    if isinstance(value, pd.Timestamp):
        return value.date()
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value

    text = str(value).strip()
    if re.fullmatch(r"\d{8}.*", text):  # OFX: 20261105120000[-3:BRT]
        return datetime.strptime(text[:8], "%Y%m%d").date()
    text = text.split(" ")[0]
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"data inválida: {value!r}")


def normalize_text(value: object) -> str:
    """Maiúsculas, sem acento, só letras, números e espaço simples."""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return ""
    text = unicodedata.normalize("NFKD", str(value))
    text = "".join(ch for ch in text if not unicodedata.combining(ch)).upper()
    text = re.sub(r"[^A-Z0-9]+", " ", text)
    return " ".join(text.split())


def format_brl(cents: int) -> str:
    """12345 -> 'R$ 123,45' (para mensagens no terminal)."""
    sign = "-" if cents < 0 else ""
    reais, cent = divmod(abs(cents), 100)
    return f"{sign}R$ {reais:,}".replace(",", ".") + f",{cent:02d}"
