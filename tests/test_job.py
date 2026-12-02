import email
import os
import shutil
import time
from datetime import datetime, timedelta
from datetime import time as dtime
from zoneinfo import ZoneInfo

import pytest
from typer.testing import CliRunner

from concilia.cli import app
from concilia.config import EXAMPLE, ConfigError, load_config
from concilia.job import latest_file, run_job
from concilia.scheduler import next_run, run_forever

from .smtp_server import FakeSMTP

SP = ZoneInfo("America/Sao_Paulo")
runner = CliRunner()


def _setup(tmp_path, sample_files, email_block=""):
    (tmp_path / "entrada/extrato").mkdir(parents=True)
    (tmp_path / "entrada/planilha").mkdir(parents=True)
    shutil.copy(sample_files["ofx"], tmp_path / "entrada/extrato/extrato.ofx")
    shutil.copy(sample_files["xlsx"], tmp_path / "entrada/planilha/lancamentos.xlsx")
    text = EXAMPLE.split("[email]")[0] + (email_block or "[email]\nativo = false\n")
    path = tmp_path / "concilia.toml"
    path.write_text(text, encoding="utf-8")
    return path


def _email_block(port, only_pending=True, user=""):
    return f"""[email]
ativo = true
servidor = "127.0.0.1"
porta = {port}
seguranca = "nenhuma"
usuario = "{user}"
remetente = "financeiro@exemplo.com.br"
destinatarios = ["contabilidade@exemplo.com.br", "dono@exemplo.com.br"]
senha_env = "CONCILIA_TESTE_SENHA"
so_com_pendencias = {"true" if only_pending else "false"}
"""


# --- configuração -------------------------------------------------------------

def test_example_config_is_valid(tmp_path):
    path = tmp_path / "c.toml"
    path.write_text(EXAMPLE, encoding="utf-8")
    cfg = load_config(path)
    assert cfg.statement_dir == (tmp_path / "entrada/extrato").resolve()
    assert cfg.times == (dtime(8, 0), dtime(17, 30))
    assert cfg.weekdays == frozenset(range(5))
    assert cfg.email.enabled is False


@pytest.mark.parametrize("change, message", [
    (('horarios = ["08:00", "17:30"]', 'horarios = ["25:00"]'), "horário inválido"),
    (('dias = ["seg", "ter", "qua", "qui", "sex"]', 'dias = ["segunda", "feriado"]'), "dia inválido"),
    (('fuso = "America/Sao_Paulo"', 'fuso = "Marte/Olympus"'), "fuso desconhecido"),
    (("tolerancia_dias = 3", "tolerancia_dias = 40"), "tolerancia_dias"),
    (("ativo = false", 'ativo = true\nsenha = "123"'), "tire a senha"),
    (("ativo = false", "ativo = true"), None),  # e-mail ligado com o exemplo: válido
    (('destinatarios = ["contabilidade@exemplo.com.br"]', 'destinatarios = ["sem-arroba"]'), None),
])
def test_config_validation(tmp_path, change, message):
    text = EXAMPLE.replace(*change)
    path = tmp_path / "c.toml"
    path.write_text(text, encoding="utf-8")
    if message is None:
        load_config(path)  # e-mail desligado ignora endereço inválido
        return
    with pytest.raises(ConfigError, match=message):
        load_config(path)


def test_invalid_address_when_email_on(tmp_path):
    text = EXAMPLE.replace("ativo = false", "ativo = true").replace(
        'destinatarios = ["contabilidade@exemplo.com.br"]', 'destinatarios = ["sem-arroba"]')
    path = tmp_path / "c.toml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ConfigError, match="endereço inválido"):
        load_config(path)


def test_missing_and_broken_files(tmp_path):
    with pytest.raises(ConfigError, match="não encontrado"):
        load_config(tmp_path / "nao-existe.toml")
    bad = tmp_path / "c.toml"
    bad.write_text("[entrada\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="sintaxe"):
        load_config(bad)


# --- escolha de arquivos ------------------------------------------------------

def test_latest_file_ignores_excel_lock_and_hidden(tmp_path):
    old = tmp_path / "jan.xlsx"
    new = tmp_path / "fev.xlsx"
    old.write_bytes(b"1")
    new.write_bytes(b"2")
    os.utime(old, (time.time() - 100, time.time() - 100))
    (tmp_path / "~$fev.xlsx").write_bytes(b"x")
    (tmp_path / ".oculto.xlsx").write_bytes(b"x")
    (tmp_path / "notas.pdf").write_bytes(b"x")
    assert latest_file(tmp_path, {".xlsx"}) == new
    assert latest_file(tmp_path / "nada", {".xlsx"}) is None


# --- rodada -------------------------------------------------------------------

def test_run_then_nothing_new_then_force(tmp_path, sample_files):
    cfg = load_config(_setup(tmp_path, sample_files))
    first = run_job(cfg, now=datetime(2026, 11, 27, 8, 0, tzinfo=SP))
    assert first.status == "ok" and first.report.name == "conciliacao-20261127-080000.xlsx"
    assert run_job(cfg).status == "sem novidade"
    forced = run_job(cfg, force=True, now=datetime(2026, 11, 27, 8, 1, tzinfo=SP))
    assert forced.status == "ok"
    assert len(list(cfg.output_dir.glob("*.xlsx"))) == 2


def test_new_file_triggers_new_run(tmp_path, sample_files):
    cfg = load_config(_setup(tmp_path, sample_files))
    run_job(cfg)
    novo = cfg.statement_dir / "extrato-novo.csv"
    shutil.copy(sample_files["csv"], novo)
    os.utime(novo, (time.time() + 5, time.time() + 5))
    outcome = run_job(cfg, now=datetime(2026, 11, 27, 9, 0, tzinfo=SP))
    assert outcome.status == "ok" and outcome.run.statement_name == "extrato-novo.csv"


def test_missing_input_is_an_error(tmp_path, sample_files):
    cfg = load_config(_setup(tmp_path, sample_files))
    (cfg.ledger_dir / "lancamentos.xlsx").unlink()
    outcome = run_job(cfg)
    assert outcome.status == "erro" and outcome.exit_code == 1
    assert "nenhum arquivo de planilha" in outcome.message


def test_unreadable_input_is_logged_not_raised(tmp_path, sample_files):
    cfg = load_config(_setup(tmp_path, sample_files))
    (cfg.ledger_dir / "lancamentos.xlsx").write_bytes(b"lixo")
    outcome = run_job(cfg)
    assert outcome.status == "erro" and "corrompido" in outcome.message


# --- e-mail -------------------------------------------------------------------

def test_email_is_sent_with_attachment(tmp_path, sample_files):
    smtp = FakeSMTP()
    try:
        cfg = load_config(_setup(tmp_path, sample_files, _email_block(smtp.port)))
        outcome = run_job(cfg, now=datetime(2026, 11, 27, 8, 0, tzinfo=SP))
    finally:
        smtp.close()
    assert outcome.status == "ok"
    assert len(smtp.messages) == 1
    msg = email.message_from_bytes(smtp.messages[0], policy=email.policy.default)
    assert msg["Subject"] == "Conciliação 27/11/2026: 6 item(ns) para revisar"
    assert msg["To"] == "contabilidade@exemplo.com.br, dono@exemplo.com.br"
    body = msg.get_body(("plain",)).get_content()
    assert "Só no banco: 2" in body
    files = [part.get_filename() for part in msg.iter_attachments()]
    assert files == ["conciliacao-20261127-080000.xlsx"]


def test_email_with_password_from_env(tmp_path, sample_files, monkeypatch):
    smtp = FakeSMTP(password="segredo")
    monkeypatch.setenv("CONCILIA_TESTE_SENHA", "segredo")
    try:
        cfg = load_config(_setup(tmp_path, sample_files, _email_block(smtp.port, user="financeiro@exemplo.com.br")))
        assert run_job(cfg).status == "ok"
    finally:
        smtp.close()
    assert len(smtp.messages) == 1


def test_missing_password_env(tmp_path, sample_files, monkeypatch):
    monkeypatch.delenv("CONCILIA_TESTE_SENHA", raising=False)
    cfg = load_config(_setup(tmp_path, sample_files, _email_block(1, user="financeiro@exemplo.com.br")))
    outcome = run_job(cfg)
    assert outcome.status == "erro no e-mail" and outcome.exit_code == 3
    assert "CONCILIA_TESTE_SENHA" in outcome.message
    assert outcome.report.exists()  # o relatório fica salvo mesmo assim


def test_failed_email_is_retried_next_run(tmp_path, sample_files):
    block = _email_block(1)  # porta 1: ninguém escutando
    path = _setup(tmp_path, sample_files, block)
    assert run_job(load_config(path)).status == "erro no e-mail"
    smtp = FakeSMTP()
    try:
        path.write_text(path.read_text(encoding="utf-8").replace("porta = 1", f"porta = {smtp.port}"),
                        encoding="utf-8")
        retry = run_job(load_config(path))
    finally:
        smtp.close()
    assert retry.status == "ok" and len(smtp.messages) == 1
    assert run_job(load_config(path)).status == "sem novidade"


def test_no_email_when_nothing_pending(tmp_path, sample_files):
    smtp = FakeSMTP()
    try:
        path = _setup(tmp_path, sample_files, _email_block(smtp.port))
        shutil.copy(sample_files["xlsx"], tmp_path / "entrada/extrato/extrato.ofx")  # planilha contra ela mesma
        (tmp_path / "entrada/extrato/extrato.ofx").rename(tmp_path / "entrada/extrato/igual.xlsx")
        outcome = run_job(load_config(path))
    finally:
        smtp.close()
    assert outcome.status == "ok" and smtp.messages == []


# --- agendador ----------------------------------------------------------------

def test_next_run_same_day_next_slot_and_weekend():
    times = (dtime(8, 0), dtime(17, 30))
    week = frozenset(range(5))
    friday_noon = datetime(2026, 11, 27, 12, 0, tzinfo=SP)
    assert next_run(friday_noon, times, week, SP) == datetime(2026, 11, 27, 17, 30, tzinfo=SP)
    friday_night = datetime(2026, 11, 27, 18, 0, tzinfo=SP)
    assert next_run(friday_night, times, week, SP) == datetime(2026, 11, 30, 8, 0, tzinfo=SP)
    exactly = datetime(2026, 11, 27, 8, 0, tzinfo=SP)
    assert next_run(exactly, times, week, SP).hour == 17


def test_next_run_converts_timezone():
    utc_now = datetime(2026, 11, 27, 10, 0, tzinfo=ZoneInfo("UTC"))  # 07:00 em São Paulo
    assert next_run(utc_now, (dtime(8, 0),), frozenset(range(7)), SP) == datetime(2026, 11, 27, 8, 0, tzinfo=SP)


def test_scheduler_loop_with_fake_clock(tmp_path, sample_files):
    cfg = load_config(_setup(tmp_path, sample_files))
    clock = [datetime(2026, 11, 27, 7, 59, tzinfo=SP)]
    slept, calls = [], []

    def fake_sleep(seconds):
        slept.append(seconds)
        clock[0] = clock[0] + timedelta(seconds=seconds)

    def fake_job(c):
        calls.append(clock[0])
        raise RuntimeError("falha de propósito")  # o agendador tem que seguir

    runs = run_forever(cfg, max_runs=2, now=lambda: clock[0], sleep=fake_sleep, job=fake_job)
    assert runs == 2
    assert [c.strftime("%d %H:%M") for c in calls] == ["27 08:00", "27 17:30"]
    assert max(slept) <= 60


# --- comandos -----------------------------------------------------------------

def test_cli_job_flow(tmp_path, sample_files):
    path = tmp_path / "rotina" / "concilia.toml"
    res = runner.invoke(app, ["job", "init", str(path)])
    assert res.exit_code == 0, res.output
    assert (path.parent / "entrada/extrato").is_dir()
    assert runner.invoke(app, ["job", "init", str(path)]).exit_code == 1  # não sobrescreve
    shutil.copy(sample_files["ofx"], path.parent / "entrada/extrato")
    shutil.copy(sample_files["xlsx"], path.parent / "entrada/planilha")
    res = runner.invoke(app, ["job", "check", "-c", str(path)])
    assert res.exit_code == 0 and "Próximas execuções" in res.output and "extrato.ofx" in res.output
    assert runner.invoke(app, ["job", "run", "-c", str(path)]).exit_code == 0
    assert list((path.parent / "saida").glob("conciliacao-*.xlsx"))
    assert (path.parent / "logs/concilia.log").read_text(encoding="utf-8").count("relatório salvo") == 1


def test_cli_bad_config(tmp_path):
    path = tmp_path / "c.toml"
    path.write_text("[entrada]\n", encoding="utf-8")
    res = runner.invoke(app, ["job", "run", "-c", str(path)])
    assert res.exit_code == 2
    assert "Configuração com problema" in res.output
