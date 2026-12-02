"""Configuração da rotina automática, lida de um arquivo TOML.

As chaves do arquivo ficam em português porque é a pessoa do financeiro que
edita esse arquivo. Caminhos relativos valem a partir da pasta do arquivo.
A senha do e-mail nunca fica no arquivo: vem de uma variável de ambiente.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from datetime import time
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

WEEKDAYS = {"seg": 0, "ter": 1, "qua": 2, "qui": 3, "sex": 4, "sab": 5, "dom": 6}
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

EXAMPLE = """\
# Configuração da rotina automática do Concilia.
# Caminhos relativos partem da pasta deste arquivo.

[entrada]
# pasta onde você salva o extrato exportado do banco (OFX, CSV ou Excel)
extrato = "entrada/extrato"
# pasta onde fica a planilha de lançamentos da empresa (Excel ou CSV)
planilha = "entrada/planilha"
# em cada pasta, a rotina usa o arquivo modificado por último

[saida]
pasta = "saida"

[conciliacao]
tolerancia_dias = 3

[agenda]
horarios = ["08:00", "17:30"]
dias = ["seg", "ter", "qua", "qui", "sex"]
fuso = "America/Sao_Paulo"

[log]
arquivo = "logs/concilia.log"

[email]
ativo = false
servidor = "smtp.exemplo.com.br"
porta = 587
seguranca = "starttls"            # starttls, ssl ou nenhuma
usuario = "financeiro@exemplo.com.br"
remetente = "financeiro@exemplo.com.br"
destinatarios = ["contabilidade@exemplo.com.br"]
# a senha vem desta variável de ambiente, nunca deste arquivo
senha_env = "CONCILIA_SMTP_SENHA"
# true: só manda quando há algo para revisar
so_com_pendencias = true
"""


class ConfigError(ValueError):
    """Problema no arquivo de configuração, com mensagem para quem vai corrigir."""


@dataclass(frozen=True)
class EmailConfig:
    enabled: bool = False
    host: str = ""
    port: int = 587
    security: str = "starttls"
    user: str = ""
    sender: str = ""
    recipients: tuple[str, ...] = ()
    password_env: str = "CONCILIA_SMTP_SENHA"
    only_when_pending: bool = True


@dataclass(frozen=True)
class JobConfig:
    path: Path
    statement_dir: Path
    ledger_dir: Path
    output_dir: Path
    log_file: Path
    tolerance_days: int = 3
    times: tuple[time, ...] = (time(8, 0),)
    weekdays: frozenset[int] = frozenset(range(5))
    timezone: ZoneInfo = field(default_factory=lambda: ZoneInfo("America/Sao_Paulo"))
    email: EmailConfig = field(default_factory=EmailConfig)


def load_config(path: str | Path) -> JobConfig:
    """Lê e valida o arquivo. Qualquer problema vira ConfigError em português."""
    path = Path(path).resolve()
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ConfigError(f"arquivo de configuração não encontrado: {path}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path.name} tem um erro de sintaxe: {exc}") from exc

    base = path.parent
    entrada = _table(data, "entrada")
    saida = _table(data, "saida")
    conciliacao = _table(data, "conciliacao", required=False)
    agenda = _table(data, "agenda", required=False)
    log = _table(data, "log", required=False)

    return JobConfig(
        path=path,
        statement_dir=base / _str(entrada, "extrato", "entrada"),
        ledger_dir=base / _str(entrada, "planilha", "entrada"),
        output_dir=base / _str(saida, "pasta", "saida"),
        log_file=base / _str(log, "arquivo", "log", default="logs/concilia.log"),
        tolerance_days=_int(conciliacao, "tolerancia_dias", "conciliacao", default=3, low=0, high=15),
        times=_times(agenda.get("horarios", ["08:00"])),
        weekdays=_weekdays(agenda.get("dias", ["seg", "ter", "qua", "qui", "sex"])),
        timezone=_zone(agenda.get("fuso", "America/Sao_Paulo")),
        email=_email(_table(data, "email", required=False)),
    )


def _table(data: dict, name: str, required: bool = True) -> dict[str, Any]:
    value = data.get(name)
    if value is None:
        if required:
            raise ConfigError(f"falta a seção [{name}]")
        return {}
    if not isinstance(value, dict):
        raise ConfigError(f"[{name}] precisa ser uma seção")
    return value


def _str(table: dict, key: str, section: str, default: str | None = None) -> str:
    value = table.get(key, default)
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"[{section}] {key} precisa ser um texto")
    return value.strip()


def _int(table: dict, key: str, section: str, default: int, low: int, high: int) -> int:
    value = table.get(key, default)
    if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
        raise ConfigError(f"[{section}] {key} precisa ser um número de {low} a {high}")
    return value


def _times(values: Any) -> tuple[time, ...]:
    if not isinstance(values, list) or not values:
        raise ConfigError('[agenda] horarios precisa ser uma lista, como ["08:00", "17:30"]')
    out = set()
    for raw in values:
        match = re.fullmatch(r"(\d{1,2}):(\d{2})", str(raw).strip())
        if not match or int(match[1]) > 23 or int(match[2]) > 59:
            raise ConfigError(f'[agenda] horário inválido: "{raw}" (use HH:MM, como "08:00")')
        out.add(time(int(match[1]), int(match[2])))
    return tuple(sorted(out))


def _weekdays(values: Any) -> frozenset[int]:
    if not isinstance(values, list) or not values:
        raise ConfigError('[agenda] dias precisa ser uma lista, como ["seg", "ter"]')
    out = set()
    for raw in values:
        key = str(raw).strip().lower()[:3].replace("á", "a")
        if key not in WEEKDAYS:
            raise ConfigError(f'[agenda] dia inválido: "{raw}" (use seg, ter, qua, qui, sex, sab, dom)')
        out.add(WEEKDAYS[key])
    return frozenset(out)


def _zone(name: Any) -> ZoneInfo:
    try:
        return ZoneInfo(str(name))
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ConfigError(f'[agenda] fuso desconhecido: "{name}" (exemplo: "America/Sao_Paulo")') from exc


def _email(table: dict) -> EmailConfig:
    if "senha" in table or "password" in table:
        raise ConfigError("tire a senha do arquivo: ela vem da variável de ambiente indicada em senha_env")
    enabled = table.get("ativo", False)
    if not isinstance(enabled, bool):
        raise ConfigError("[email] ativo precisa ser true ou false")
    if not enabled:
        return EmailConfig()

    security = _str(table, "seguranca", "email", default="starttls").lower()
    if security not in {"starttls", "ssl", "nenhuma"}:
        raise ConfigError("[email] seguranca precisa ser starttls, ssl ou nenhuma")
    recipients = table.get("destinatarios")
    if isinstance(recipients, str):
        recipients = [recipients]
    if not isinstance(recipients, list) or not recipients:
        raise ConfigError("[email] destinatarios precisa ter pelo menos um endereço")
    sender = _str(table, "remetente", "email")
    for address in [sender, *recipients]:
        if not isinstance(address, str) or not _EMAIL.match(address.strip()):
            raise ConfigError(f'[email] endereço inválido: "{address}"')
    only = table.get("so_com_pendencias", True)
    if not isinstance(only, bool):
        raise ConfigError("[email] so_com_pendencias precisa ser true ou false")

    return EmailConfig(
        enabled=True,
        host=_str(table, "servidor", "email"),
        port=_int(table, "porta", "email", default=587, low=1, high=65535),
        security=security,
        user=str(table.get("usuario", "")).strip(),
        sender=sender,
        recipients=tuple(r.strip() for r in recipients),
        password_env=_str(table, "senha_env", "email", default="CONCILIA_SMTP_SENHA"),
        only_when_pending=only,
    )
