from openpyxl import load_workbook
from typer.testing import CliRunner

from concilia.cli import app
from concilia.matching import reconcile
from concilia.readers import read_transactions
from concilia.report import write_report

runner = CliRunner()


def test_report_sheets_and_formats(sample_files, tmp_path):
    r = reconcile(read_transactions(sample_files["ofx"], "B").data,
                  read_transactions(sample_files["xlsx"], "E").data)
    path = write_report(r, tmp_path / "rel.xlsx", "extrato.ofx", "lancamentos.xlsx")
    wb = load_workbook(path)
    assert wb.sheetnames == ["Resumo", "Conciliado", "Divergente", "Só no banco", "Só na empresa", "Estornos"]
    ws = wb["Conciliado"]
    assert ws["A1"].value == "Data banco"
    assert ws.freeze_panes == "A2"
    assert ws["A2"].number_format == "dd/mm/yyyy"
    assert "R$" in ws["C2"].number_format
    assert ws.max_row == 25


def test_empty_sheet_shows_message(tmp_path):
    from .conftest import frame
    r = reconcile(frame([(1, "X", 100)], "B"), frame([(1, "X", 100)], "E"))
    wb = load_workbook(write_report(r, tmp_path / "rel.xlsx"))
    assert "Nenhuma divergência" in wb["Divergente"]["A2"].value


def test_cli_sample_and_run(tmp_path):
    out = tmp_path / "dados"
    res = runner.invoke(app, ["sample", "--out-dir", str(out)])
    assert res.exit_code == 0, res.output
    report = tmp_path / "rel.xlsx"
    res = runner.invoke(app, ["run", str(out / "extrato.csv"), str(out / "lancamentos.xlsx"), "-o", str(report)])
    assert res.exit_code == 0, res.output
    assert "Conciliados" in res.output and report.exists()


def test_cli_bad_file(tmp_path):
    bad = tmp_path / "x.csv"
    bad.write_text("a;b\n1;2\n", encoding="utf-8")
    res = runner.invoke(app, ["run", str(bad), str(bad)])
    assert res.exit_code == 1
    assert "Erro ao ler" in res.output


def test_cli_version():
    res = runner.invoke(app, ["--version"])
    assert res.exit_code == 0 and "1.0.0" in res.output
