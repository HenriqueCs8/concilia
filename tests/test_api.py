import io

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from concilia import __version__
from concilia import api as api_module
from concilia.api import XLSX, app

client = TestClient(app)


def _files(sample_files, statement="ofx", ledger="xlsx"):
    return {
        "statement": (f"extrato.{statement}", sample_files[statement].read_bytes()),
        "ledger": (f"lancamentos.{ledger}", sample_files[ledger].read_bytes()),
    }


def test_health():
    res = client.get("/health")
    assert res.status_code == 200
    assert res.json() == {"status": "ok", "version": __version__}


def test_page_and_assets_have_security_headers():
    res = client.get("/")
    assert res.status_code == 200
    assert "Concilia" in res.text and __version__ in res.text
    assert "script-src 'self'" in res.headers["content-security-policy"]
    assert res.headers["x-content-type-options"] == "nosniff"
    assert res.headers["x-frame-options"] == "DENY"
    assert client.get("/static/app.js").headers["content-type"].startswith("text/javascript")
    assert client.get("/static/app.css").status_code == 200
    assert client.get("/static/../api.py").status_code == 404
    assert client.get("/static/index.html").status_code == 404


def test_reconcile_returns_excel(sample_files):
    res = client.post("/reconcile", files=_files(sample_files))
    assert res.status_code == 200
    assert res.headers["content-type"] == XLSX
    assert res.headers["content-disposition"].startswith('attachment; filename="conciliacao-')
    wb = load_workbook(io.BytesIO(res.content))
    assert wb.sheetnames[0] == "Resumo"
    assert wb["Resumo"]["A3"].value == "Extrato: extrato.ofx"
    assert wb["Conciliado"].max_row == 25


def test_reconcile_json_matches_cli_result(sample_files):
    res = client.post("/reconcile/json", files=_files(sample_files, "csv"), data={"tolerance_days": "3"})
    assert res.status_code == 200
    body = res.json()
    counts = {s["label"]: s["count"] for s in body["summary"]}
    assert counts["Conciliados"] == 24 and counts["Só no banco"] == 2
    assert body["pending"] == 6
    assert body["statement"] == {"name": "extrato.csv", "count": 30}
    first = body["matched"][0]
    assert first["bank_date"] == "2026-10-01" and isinstance(first["bank_amount"], int)
    notes = [row["note"] for row in body["only_ledger"]]
    assert any(n.startswith("Pago e estornado") for n in notes)


def test_tolerance_changes_result(sample_files):
    loose = client.post("/reconcile/json", files=_files(sample_files), data={"tolerance_days": "3"}).json()
    strict = client.post("/reconcile/json", files=_files(sample_files), data={"tolerance_days": "0"}).json()
    assert strict["pending"] > loose["pending"]


@pytest.mark.parametrize("value", ["-1", "16", "abc"])
def test_tolerance_out_of_range(sample_files, value):
    res = client.post("/reconcile/json", files=_files(sample_files), data={"tolerance_days": value})
    assert res.status_code == 422


def test_wrong_extension(sample_files):
    files = _files(sample_files)
    files["ledger"] = ("lancamentos.ofx", b"<OFX>")
    res = client.post("/reconcile/json", files=files)
    assert res.status_code == 415
    assert res.json()["detail"].startswith("Formato não aceito para a planilha")


def test_missing_file(sample_files):
    files = _files(sample_files)
    del files["ledger"]
    assert client.post("/reconcile/json", files=files).status_code == 422


def test_empty_file(sample_files):
    files = _files(sample_files)
    files["statement"] = ("extrato.csv", b"")
    res = client.post("/reconcile/json", files=files)
    assert res.status_code == 400 and "vazio" in res.json()["detail"]


def test_unreadable_file(sample_files):
    files = _files(sample_files)
    files["statement"] = ("extrato.csv", b"a;b\n1;2\n")
    res = client.post("/reconcile/json", files=files)
    assert res.status_code == 422
    assert res.json()["detail"].startswith("Não consegui ler o extrato (extrato.csv)")


def test_corrupted_excel(sample_files):
    files = _files(sample_files)
    files["ledger"] = ("lancamentos.xlsx", b"isto nao e um excel")
    res = client.post("/reconcile/json", files=files)
    assert res.status_code == 422
    assert res.json()["detail"].startswith("Não consegui ler a planilha (lancamentos.xlsx)")
    assert "corrompido" in res.json()["detail"]


def test_upload_limit(sample_files, monkeypatch):
    monkeypatch.setattr(api_module, "MAX_UPLOAD_BYTES", 100)
    res = client.post("/reconcile/json", files=_files(sample_files))
    assert res.status_code == 413


def test_windows_path_in_filename(sample_files):
    files = _files(sample_files)
    files["statement"] = ("C:\\fakepath\\meu extrato.ofx", files["statement"][1])
    body = client.post("/reconcile/json", files=files).json()
    assert body["statement"]["name"] == "meu extrato.ofx"


def test_openapi_lists_routes():
    paths = client.get("/openapi.json").json()["paths"]
    assert {"/health", "/reconcile", "/reconcile/json"} <= set(paths)


def test_huge_request_is_refused_before_reading(monkeypatch):
    monkeypatch.setattr(api_module, "MAX_UPLOAD_BYTES", 10)
    res = client.post("/reconcile/json", content=b"x" * 200_000,
                      headers={"content-type": "multipart/form-data; boundary=x"})
    assert res.status_code == 413
    assert "grande demais" in res.json()["detail"]
