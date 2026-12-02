"""Gera arquivos de exemplo com dados fictícios.

Os mesmos movimentos saem como extrato em OFX e em CSV, e a planilha da empresa
sai em Excel. Além dos casos comuns, entram de propósito os que dão trabalho
numa conciliação manual: atraso de compensação, centavos de diferença, juros,
tarifa que só aparece no banco, pagamento agendado que não saiu e estorno.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font

from .cleaning import format_brl


@dataclass(frozen=True)
class Entry:
    when: date
    description: str
    cents: int


def _d(day: int) -> date:
    return date(2026, 10, day)


# casos fixos: (banco, empresa); None quando só existe de um lado
_CASES: list[tuple[Entry | None, Entry | None]] = [
    # iguais
    (Entry(_d(1), "PIX RECEBIDO MERCADO BOA VISTA", 235000),
     Entry(_d(1), "Recebimento Mercado Boa Vista NF 1021", 235000)),
    (Entry(_d(5), "PAGTO BOLETO IMOBILIARIA CAMPOLIM", -320000), Entry(_d(5), "Aluguel escritório outubro", -320000)),
    # compensação um ou dois dias depois
    (Entry(_d(7), "TED RECEBIDA PADARIA SAO BENTO", 98000), Entry(_d(6), "Recebimento Padaria São Bento", 98000)),
    (Entry(_d(22), "PAGTO BOLETO GRAFICA RAPIDA", -64500), Entry(_d(20), "Gráfica Rápida, cartões de visita", -64500)),
    # centavos de diferença
    (Entry(_d(9), "PIX ENVIADO PAPELARIA CENTRAL", -149990), Entry(_d(9), "Papelaria Central", -150000)),
    # boleto pago com multa
    (Entry(_d(17), "PAGTO CPFL ENERGIA", -42840), Entry(_d(15), "Energia CPFL", -42000)),
    # mesmo valor em dias próximos
    (Entry(_d(11), "PIX ENVIADO MARIA LIMPEZA", -35000), Entry(_d(10), "Diarista Maria", -35000)),
    (Entry(_d(12), "PIX ENVIADO MARIA LIMPEZA", -35000), Entry(_d(12), "Diarista Maria", -35000)),
    # só no banco
    (Entry(_d(3), "TARIFA PACOTE SERVICOS", -5990), None),
    (Entry(_d(18), "IOF", -312), None),
    # só na empresa: agendado que não saiu
    (None, Entry(_d(30), "Contabilidade Silva, honorários", -85000)),
]

# pago e estornado pelo banco; na planilha a compra continua como paga
_REVERSAL_BANK = [
    Entry(_d(14), "PIX ENVIADO JOAO MATERIAIS", -78000),
    Entry(_d(15), "ESTORNO PIX JOAO MATERIAIS", 78000),
]
_REVERSAL_LEDGER = Entry(_d(14), "Compra João Materiais", -78000)

_CLIENTS = ["Oficina Ribeiro", "Clínica Vida", "Loja Estrela", "Pet Shop Amigo", "Escola Aprender",
            "Academia Forma", "Restaurante Sabor", "Ótica Visão", "Farmácia Bem Estar"]
_SUPPLIERS = ["Distribuidora Norte", "Atacado Sorocaba", "Info Peças", "Limpa Tudo", "Copiadora Express",
              "Transportes Lima", "Café Serrano", "Embalagens Sul"]


def generate(out_dir: str | Path, seed: int = 42) -> dict[str, Path]:
    """Cria extrato.ofx, extrato.csv e lancamentos.xlsx em `out_dir`."""
    rng = random.Random(seed)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    bank: list[Entry] = [b for b, _ in _CASES if b] + _REVERSAL_BANK
    ledger: list[Entry] = [e for _, e in _CASES if e] + [_REVERSAL_LEDGER]

    used = {abs(e.cents) for e in bank + ledger}
    for _ in range(18):
        incoming = rng.random() < 0.45
        name = rng.choice(_CLIENTS if incoming else _SUPPLIERS)
        cents = _unique_amount(rng, used, incoming)
        day = _business_day(rng)
        delay = rng.choice([0, 0, 0, 1])
        bank_day = min(day + timedelta(days=delay), _d(31))
        upper = name.upper().translate(str.maketrans("ÁÂÃÉÊÍÓÔÕÚÇ", "AAAEEIOOOUC"))
        bank_text = f"PIX RECEBIDO {upper}" if incoming else f"PIX ENVIADO {upper}"
        ledger_text = f"Recebimento {name}" if incoming else f"Pagamento {name}"
        signed = cents if incoming else -cents
        bank.append(Entry(bank_day, bank_text, signed))
        ledger.append(Entry(day, ledger_text, signed))

    bank.sort(key=lambda e: e.when)
    ledger.sort(key=lambda e: e.when)
    files = {
        "ofx": _write_ofx(out / "extrato.ofx", bank),
        "csv": _write_csv(out / "extrato.csv", bank, opening=1_250_000),
        "xlsx": _write_ledger(out / "lancamentos.xlsx", ledger),
    }
    return files


def _unique_amount(rng: random.Random, used: set[int], incoming: bool) -> int:
    while True:
        cents = rng.randint(8_000, 400_000) if incoming else rng.randint(3_000, 180_000)
        if cents not in used:
            used.add(cents)
            return cents


def _business_day(rng: random.Random) -> date:
    while True:
        day = _d(rng.randint(1, 29))
        if day.weekday() < 5:
            return day


def _write_ofx(path: Path, bank: list[Entry]) -> Path:
    lines = [
        "OFXHEADER:100", "DATA:OFXSGML", "VERSION:102", "SECURITY:NONE", "ENCODING:USASCII",
        "CHARSET:1252", "COMPRESSION:NONE", "OLDFILEUID:NONE", "NEWFILEUID:NONE", "",
        "<OFX>", "<BANKMSGSRSV1>", "<STMTTRNRS>", "<STMTRS>", "<CURDEF>BRL",
        "<BANKACCTFROM>", "<BANKID>0000", "<ACCTID>12345-6", "<ACCTTYPE>CHECKING", "</BANKACCTFROM>",
        "<BANKTRANLIST>", "<DTSTART>20261001", "<DTEND>20261031",
    ]
    for n, e in enumerate(bank, start=1):
        lines += [
            "<STMTTRN>",
            f"<TRNTYPE>{'CREDIT' if e.cents > 0 else 'DEBIT'}",
            f"<DTPOSTED>{e.when:%Y%m%d}120000[-3:BRT]",
            f"<TRNAMT>{e.cents / 100:.2f}",
            f"<FITID>202610{n:04d}",
            f"<MEMO>{e.description}",
            "</STMTTRN>",
        ]
    lines += ["</BANKTRANLIST>", "</STMTRS>", "</STMTTRNRS>", "</BANKMSGSRSV1>", "</OFX>", ""]
    path.write_text("\r\n".join(lines), encoding="cp1252", newline="")  # sem converter de novo no Windows
    return path


def _brl_plain(cents: int) -> str:
    """1234,56 no formato que os bancos exportam (sem R$)."""
    return format_brl(cents).replace("R$ ", "").replace("R$", "")


def _write_csv(path: Path, bank: list[Entry], opening: int) -> Path:
    rows = ["Data;Lançamento;Valor;Saldo", f"30/09/2026;SALDO ANTERIOR;;{_brl_plain(opening)}"]
    balance = opening
    for i, e in enumerate(bank):
        balance += e.cents
        rows.append(f"{e.when:%d/%m/%Y};{e.description};{_brl_plain(e.cents)};")
        last_of_day = i + 1 == len(bank) or bank[i + 1].when != e.when
        if last_of_day:
            rows.append(f"{e.when:%d/%m/%Y};SALDO DO DIA;;{_brl_plain(balance)}")
    path.write_text("\r\n".join(rows) + "\r\n", encoding="cp1252", newline="")
    return path


def _write_ledger(path: Path, ledger: list[Entry]) -> Path:
    wb = Workbook()
    ws = wb.active
    ws.title = "Outubro"
    ws["A1"] = "Empresa Exemplo Ltda"
    ws["A1"].font = Font(bold=True, size=13)
    ws["A2"] = "Controle financeiro de outubro/2026"
    ws.append([])
    ws.append(["Data", "Histórico", "Categoria", "Entrada", "Saída"])
    for cell in ws[4]:
        cell.font = Font(bold=True)
    for e in ledger:
        category = "Receita" if e.cents > 0 else "Despesa"
        entrada = e.cents / 100 if e.cents > 0 else None
        saida = -e.cents / 100 if e.cents < 0 else None
        ws.append([e.when, e.description, category, entrada, saida])
    for row in ws.iter_rows(min_row=5):
        row[0].number_format = "dd/mm/yyyy"
        row[3].number_format = row[4].number_format = "#,##0.00"
    for col, width in zip("ABCDE", (12, 40, 12, 12, 12), strict=True):
        ws.column_dimensions[col].width = width
    wb.save(path)
    return path
