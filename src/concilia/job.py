"""Uma rodada da rotina automática.

Pega o arquivo mais recente de cada pasta de entrada, concilia, salva o
relatório e, se configurado, manda por e-mail. Quando os arquivos são os
mesmos da rodada anterior, não faz nada, para não repetir relatório nem e-mail.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time as clock
from dataclasses import dataclass
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path

from .cleaning import format_brl
from .config import JobConfig
from .mailer import EmailError, send_report
from .matching import Settings
from .pipeline import SUPPORTED_LEDGER, SUPPORTED_STATEMENT, Run, reconcile_files
from .report import summary_rows, write_report

log = logging.getLogger("concilia.job")

STATE_FILE = ".concilia-estado.json"

@dataclass
class JobOutcome:
    status: str                 # "ok", "sem novidade", "erro", "erro no e-mail"
    report: Path | None = None
    run: Run | None = None
    message: str = ""

    @property
    def exit_code(self) -> int:
        """Código de saída do `concilia job run`: 0 deu certo, 1 erro, 3 só o e-mail falhou."""
        return {"ok": 0, "sem novidade": 0, "erro no e-mail": 3}.get(self.status, 1)


def setup_logging(log_file: Path | None, verbose: bool = False) -> None:
    """Log no terminal e, se houver arquivo, num log que gira a cada 1 MB (guarda 5)."""
    root = logging.getLogger("concilia")
    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    for handler in list(root.handlers):
        root.removeHandler(handler)
        handler.close()
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", "%Y-%m-%d %H:%M:%S")
    console = logging.StreamHandler()
    console.setFormatter(fmt)
    root.addHandler(console)
    if log_file:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(log_file, maxBytes=1_000_000, backupCount=5, encoding="utf-8")
        file_handler.setFormatter(fmt)
        root.addHandler(file_handler)
    root.propagate = False


def latest_file(folder: Path, allowed: set[str]) -> Path | None:
    """Arquivo modificado por último na pasta, ignorando os temporários do Excel e os ocultos."""
    if not folder.is_dir():
        return None
    candidates = [
        p for p in folder.iterdir()
        if p.is_file() and p.suffix.lower() in allowed and not p.name.startswith(("~$", "."))
    ]
    return max(candidates, key=lambda p: (p.stat().st_mtime, p.name), default=None)


def run_job(config: JobConfig, force: bool = False, now: datetime | None = None) -> JobOutcome:
    """Executa uma rodada. Nunca levanta exceção: o resultado diz o que aconteceu."""
    started = clock.perf_counter()
    try:
        statement = latest_file(config.statement_dir, SUPPORTED_STATEMENT)
        ledger = latest_file(config.ledger_dir, SUPPORTED_LEDGER)
        missing = [name for name, found, folder in (
            ("extrato", statement, config.statement_dir), ("planilha", ledger, config.ledger_dir)) if not found]
        if missing:
            folders = {"extrato": config.statement_dir, "planilha": config.ledger_dir}
            text = "; ".join(f"nenhum arquivo de {m} em {folders[m]}" for m in missing)
            log.error(text)
            return JobOutcome("erro", message=text)

        fingerprint = _fingerprint(statement, ledger, config.tolerance_days)
        state_path = config.output_dir / STATE_FILE
        state = _load_state(state_path)
        retry_email = state.get("email_pending") and config.email.enabled
        if not force and state.get("fingerprint") == fingerprint and not retry_email:
            text = f"sem novidade: {statement.name} e {ledger.name} já foram conciliados"
            log.info(text)
            return JobOutcome("sem novidade", message=text)

        log.info("conciliando %s com %s", statement.name, ledger.name)
        run = reconcile_files(statement, ledger, Settings(day_tolerance=config.tolerance_days))
        stamp = (now or datetime.now(config.timezone)).strftime("%Y%m%d-%H%M%S")
        report = write_report(run.result, config.output_dir / f"conciliacao-{stamp}.xlsx",
                              run.statement_name, run.ledger_name, run.skipped)
        for label, count, cents in summary_rows(run.result):
            log.info("  %-34s %4d  %s", label, count, format_brl(cents))
        for skipped in run.skipped:
            log.warning("  %s", skipped)
        log.info("relatório salvo em %s (%.1fs)", report, clock.perf_counter() - started)
    except ValueError as exc:
        log.error("não consegui ler %s", exc)
        return JobOutcome("erro", message=f"Não consegui ler {exc}")
    except Exception as exc:  # a rotina não pode morrer por causa de uma rodada
        log.exception("erro inesperado na conciliação")
        return JobOutcome("erro", message=f"erro inesperado: {exc}")

    outcome = JobOutcome("ok", report=report, run=run, message=f"relatório salvo em {report}")
    email = config.email
    pending = _pending(run)
    if email.enabled and (pending or not email.only_when_pending):
        try:
            send_report(email, run, report)
            log.info("e-mail enviado para %s", ", ".join(email.recipients))
        except EmailError as exc:
            log.error("relatório salvo, mas o e-mail falhou: %s", exc)
            outcome.status, outcome.message = "erro no e-mail", f"relatório salvo, mas o e-mail falhou: {exc}"
    elif email.enabled:
        log.info("nada pendente, e-mail não enviado (so_com_pendencias = true)")
    # se o e-mail falhou, a próxima rodada tenta de novo mesmo sem arquivo novo
    _save_state(state_path, fingerprint, statement, ledger, report, email_pending=outcome.status == "erro no e-mail")
    return outcome


def _pending(run: Run) -> int:
    r = run.result
    return len(r.only_bank) + len(r.only_ledger) + len(r.divergent)


def _fingerprint(statement: Path, ledger: Path, tolerance: int) -> str:
    digest = hashlib.sha256()
    for path in (statement, ledger):
        digest.update(path.name.encode())
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    digest.update(str(tolerance).encode())
    return digest.hexdigest()


def _load_state(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_state(path: Path, fingerprint: str, statement: Path, ledger: Path, report: Path,
                email_pending: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "fingerprint": fingerprint,
        "statement": statement.name,
        "ledger": ledger.name,
        "report": report.name,
        "email_pending": email_pending,
        "at": datetime.now().isoformat(timespec="seconds"),
    }, ensure_ascii=False, indent=2), encoding="utf-8")
