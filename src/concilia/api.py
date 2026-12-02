"""API HTTP: envie o extrato e a planilha, receba o relatório.

Rotas:
    GET  /                 página para usar pelo navegador
    GET  /health           verificação de saúde (Docker, balanceador)
    POST /reconcile        devolve o relatório em Excel
    POST /reconcile/json   devolve o mesmo resultado em JSON
A documentação interativa fica em /docs.
"""

from __future__ import annotations

import logging
import os
import re
import tempfile
from datetime import datetime
from importlib.resources import files
from pathlib import Path, PurePath

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from . import __version__
from .matching import Settings
from .pipeline import SUPPORTED_LEDGER, SUPPORTED_STATEMENT, Run, reconcile_files, to_dict
from .report import report_bytes

log = logging.getLogger("concilia.api")

MAX_UPLOAD_MB = int(os.environ.get("CONCILIA_MAX_UPLOAD_MB", "10"))
MAX_UPLOAD_BYTES = MAX_UPLOAD_MB * 1024 * 1024
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

_WEB = files("concilia") / "web"
_ASSETS = {"app.css": "text/css; charset=utf-8", "app.js": "text/javascript; charset=utf-8"}
# a página não carrega nada de fora; o /docs do FastAPI usa CDN e fica sem essa regra
_PAGE_CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
             "img-src 'self' data:; form-action 'self'; base-uri 'none'; frame-ancestors 'none'")

app = FastAPI(
    title="Concilia",
    version=__version__,
    summary="Concilia o extrato do banco com a planilha de lançamentos da empresa.",
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    # recusa antes de receber o corpo: dois arquivos no limite mais uma folga para o formulário
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > 2 * MAX_UPLOAD_BYTES + 64 * 1024:
        return JSONResponse({"detail": f"Envio grande demais: cada arquivo pode ter até {MAX_UPLOAD_MB} MB."},
                            status_code=413)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    if not request.url.path.startswith(("/docs", "/redoc")):
        response.headers["X-Frame-Options"] = "DENY"
    return response


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
def page() -> HTMLResponse:
    html = (_WEB / "index.html").read_text(encoding="utf-8").replace("{{version}}", __version__)
    return HTMLResponse(html, headers={"Content-Security-Policy": _PAGE_CSP})


@app.get("/static/{name}", include_in_schema=False)
def asset(name: str) -> Response:
    if name not in _ASSETS:
        raise HTTPException(status_code=404)
    return Response((_WEB / name).read_bytes(), media_type=_ASSETS[name],
                    headers={"Cache-Control": "public, max-age=3600"})


@app.get("/health", tags=["status"])
def health() -> dict[str, str]:
    """Responde `ok` quando a API está de pé."""
    return {"status": "ok", "version": __version__}


@app.post(
    "/reconcile",
    tags=["conciliação"],
    response_class=Response,
    responses={200: {"content": {XLSX: {}}, "description": "Relatório em Excel"}},
)
async def reconcile_excel(
    statement: UploadFile = File(..., description="Extrato do banco (OFX, CSV ou Excel)."),
    ledger: UploadFile = File(..., description="Planilha de lançamentos da empresa (Excel ou CSV)."),
    tolerance_days: int = Form(3, ge=0, le=15, description="Dias de diferença aceitos entre banco e empresa."),
) -> Response:
    """Concilia os dois arquivos e devolve o relatório em Excel."""
    run = await _run(statement, ledger, tolerance_days)
    content = await run_in_threadpool(
        report_bytes, run.result, run.statement_name, run.ledger_name, run.skipped
    )
    name = f"conciliacao-{datetime.now():%Y%m%d-%H%M}.xlsx"
    return Response(content, media_type=XLSX, headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.post("/reconcile/json", tags=["conciliação"])
async def reconcile_json(
    statement: UploadFile = File(..., description="Extrato do banco (OFX, CSV ou Excel)."),
    ledger: UploadFile = File(..., description="Planilha de lançamentos da empresa (Excel ou CSV)."),
    tolerance_days: int = Form(3, ge=0, le=15, description="Dias de diferença aceitos entre banco e empresa."),
) -> dict:
    """Mesma conciliação, em JSON: datas em ISO (aaaa-mm-dd) e valores em centavos."""
    return to_dict(await _run(statement, ledger, tolerance_days))


async def _run(statement: UploadFile, ledger: UploadFile, tolerance_days: int) -> Run:
    with tempfile.TemporaryDirectory(prefix="concilia-", ignore_cleanup_errors=True) as tmp:
        bank_path = await _save(statement, Path(tmp) / "extrato", SUPPORTED_STATEMENT, "o extrato")
        ledger_path = await _save(ledger, Path(tmp) / "planilha", SUPPORTED_LEDGER, "a planilha")
        try:
            return await run_in_threadpool(
                reconcile_files, bank_path, ledger_path, Settings(day_tolerance=tolerance_days),
                _display_name(statement.filename), _display_name(ledger.filename),
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=f"Não consegui ler {exc}") from exc


async def _save(upload: UploadFile, stem: Path, allowed: set[str], label: str) -> Path:
    """Grava o envio numa pasta temporária com nome fixo; do nome original só vale a extensão."""
    suffix = PurePath(upload.filename or "").suffix.lower()
    if suffix not in allowed:
        kinds = ", ".join(sorted(s.lstrip(".").upper() for s in allowed))
        raise HTTPException(status_code=415, detail=f"Formato não aceito para {label}. Use: {kinds}.")
    data = await upload.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413,
                            detail=f"Arquivo grande demais para {label}: o limite é {MAX_UPLOAD_MB} MB.")
    if not data:
        raise HTTPException(status_code=400, detail=f"Chegou um arquivo vazio para {label}.")
    path = stem.with_suffix(suffix)
    path.write_bytes(data)
    return path


def _display_name(name: str | None) -> str:
    """Nome que aparece no relatório: sem pastas, sem caracteres de controle, curto."""
    base = re.split(r"[\\/]", name or "")[-1]  # o navegador pode mandar C:\fakepath\...
    clean = re.sub(r"[\x00-\x1f\x7f]", "", base)
    return clean[:120] or "arquivo"
