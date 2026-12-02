from datetime import date

import pytest
from openpyxl import Workbook

from concilia.readers import read_transactions


def test_ofx_and_csv_give_the_same_movements(sample_files):
    ofx = read_transactions(sample_files["ofx"], "B").data
    csv = read_transactions(sample_files["csv"], "B").data
    cols = ["date", "description", "amount"]
    assert len(ofx) == 30
    assert ofx[cols].equals(csv[cols])


def test_csv_skips_balance_lines(sample_files):
    data = read_transactions(sample_files["csv"], "B").data
    assert not data["description"].str.contains("SALDO").any()


def test_xlsx_with_title_rows_and_in_out_columns(sample_files):
    result = read_transactions(sample_files["xlsx"], "E")
    data = result.data
    assert len(data) == 28
    assert result.skipped == []
    first = data.iloc[0]
    assert first["id"] == "E1"
    assert first["date"] == date(2026, 10, 1)
    assert first["amount"] == 235000
    assert (data["amount"] < 0).sum() > 0


def test_csv_with_debit_credit_flag(tmp_path):
    path = tmp_path / "banco.csv"
    path.write_text("Data,Histórico,Valor,D/C\n01/10/2026,Tarifa,\"12,50\",D\n02/10/2026,Depósito,\"100,00\",C\n",
                    encoding="utf-8")
    data = read_transactions(path, "B").data
    assert data["amount"].tolist() == [-1250, 10000]


def test_bad_rows_are_reported_not_fatal(tmp_path):
    path = tmp_path / "empresa.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.append(["Data", "Descrição", "Valor"])
    ws.append(["01/10/2026", "Certo", 10])
    ws.append(["sem data", "Errado", 20])
    ws.append([None, None, None])
    wb.save(path)
    result = read_transactions(path, "E")
    assert len(result.data) == 1
    assert len(result.skipped) == 1
    assert "linha 3" in result.skipped[0]


def test_missing_header_is_an_error(tmp_path):
    path = tmp_path / "x.csv"
    path.write_text("a;b\n1;2\n", encoding="utf-8")
    with pytest.raises(ValueError, match="cabeçalho"):
        read_transactions(path, "B")


def test_unknown_extension(tmp_path):
    path = tmp_path / "x.pdf"
    path.write_bytes(b"%PDF")
    with pytest.raises(ValueError, match="formato"):
        read_transactions(path, "B")


def test_total_express_is_not_a_total_line(tmp_path):
    path = tmp_path / "banco.csv"
    path.write_text("Data;Histórico;Valor\n01/10/2026;TOTAL EXPRESS LOGISTICA;-50,00\n"
                    "01/10/2026;TOTAL;-50,00\n01/10/2026;Total do dia;-50,00\n01/10/2026;Saldo do dia;\n",
                    encoding="utf-8")
    data = read_transactions(path, "B").data
    assert data["description"].tolist() == ["TOTAL EXPRESS LOGISTICA"]


def test_zero_amount_is_skipped_with_warning(tmp_path):
    path = tmp_path / "banco.csv"
    path.write_text("Data;Histórico;Valor\n01/10/2026;Ajuste;0,00\n02/10/2026;Pix;10,00\n", encoding="utf-8")
    result = read_transactions(path, "B")
    assert len(result.data) == 1
    assert result.skipped == ["linha 2 ignorada (valor zerado)"]


def test_empty_description_in_excel(tmp_path):
    path = tmp_path / "e.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.append(["Data", "Descrição", "Valor"])
    ws.append(["01/10/2026", None, 10])
    wb.save(path)
    assert read_transactions(path, "E").data["description"].tolist() == [""]


def test_sample_files_have_single_crlf(sample_files):
    for kind in ("csv", "ofx"):
        raw = sample_files[kind].read_bytes()
        assert b"\r\r\n" not in raw and raw.count(b"\r\n") == raw.count(b"\n")
