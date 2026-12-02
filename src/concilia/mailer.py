"""Envio do relatório por e-mail (SMTP)."""

from __future__ import annotations

import os
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from pathlib import Path
from typing import TYPE_CHECKING

from .cleaning import format_brl
from .report import summary_rows

if TYPE_CHECKING:
    from .config import EmailConfig
    from .pipeline import Run

XLSX = ("application", "vnd.openxmlformats-officedocument.spreadsheetml.sheet")


class EmailError(RuntimeError):
    """Falha no envio, com mensagem que dá para colocar no log."""


def build_message(config: EmailConfig, run: Run, report: Path) -> EmailMessage:
    r = run.result
    pending = len(r.only_bank) + len(r.only_ledger) + len(r.divergent)
    day = report.stem.removeprefix("conciliacao-")[:8]
    when = f"{day[6:8]}/{day[4:6]}/{day[:4]}" if day.isdigit() else ""
    subject = f"Conciliação {when}: " + (f"{pending} item(ns) para revisar" if pending else "tudo conciliado")

    lines = [
        "Olá,",
        "",
        f"Segue a conciliação do extrato {run.statement_name} com a planilha {run.ledger_name}.",
        "",
    ]
    for label, count, cents in summary_rows(r):
        lines.append(f"  {label}: {count} ({format_brl(cents)})")
    lines.append("")
    if pending:
        lines.append("Os itens para revisar estão nas abas Divergente, Só no banco e Só na empresa do anexo.")
    else:
        lines.append("Nada ficou pendente.")
    if run.skipped:
        lines.append(f"{len(run.skipped)} linha(s) dos arquivos não puderam ser lidas; a lista está na aba Resumo.")
    lines += ["", "Mensagem automática do Concilia."]

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = config.sender
    msg["To"] = ", ".join(config.recipients)
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=config.sender.split("@")[-1])
    msg.set_content("\n".join(lines))
    msg.add_attachment(report.read_bytes(), maintype=XLSX[0], subtype=XLSX[1], filename=report.name)
    return msg


def send_report(config: EmailConfig, run: Run, report: Path) -> None:
    password = os.environ.get(config.password_env, "")
    if config.user and not password:
        raise EmailError(f"a variável de ambiente {config.password_env} está vazia (é nela que fica a senha)")
    message = build_message(config, run, report)
    context = ssl.create_default_context()
    try:
        if config.security == "ssl":
            server = smtplib.SMTP_SSL(config.host, config.port, timeout=30, context=context)
        else:
            server = smtplib.SMTP(config.host, config.port, timeout=30)
        with server:
            if config.security == "starttls":
                server.starttls(context=context)
            if config.user:
                server.login(config.user, password)
            server.send_message(message)
    except smtplib.SMTPAuthenticationError as exc:
        raise EmailError("usuário ou senha recusados pelo servidor de e-mail") from exc
    except (smtplib.SMTPException, OSError) as exc:
        raise EmailError(f"{type(exc).__name__}: {exc}") from exc
