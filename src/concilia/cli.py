"""Linha de comando: `concilia run` e `concilia sample`."""

from __future__ import annotations

from pathlib import Path

import typer

from . import __version__
from .cleaning import format_brl
from .matching import Settings
from .pipeline import reconcile_files
from .report import summary_rows, write_report
from .sample import generate

app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    help="Concilia o extrato do banco com a planilha de lançamentos da empresa.",
)


def _version(value: bool) -> None:
    if value:
        typer.echo(f"concilia {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: bool = typer.Option(False, "--version", callback=_version, is_eager=True,
                                 help="Mostra a versão e sai."),
) -> None:
    pass


@app.command("run")
def run(
    statement: Path = typer.Argument(..., exists=True, dir_okay=False,
                                     help="Extrato do banco (OFX, CSV ou Excel)."),
    ledger: Path = typer.Argument(..., exists=True, dir_okay=False,
                                  help="Planilha de lançamentos da empresa (Excel ou CSV)."),
    output: Path = typer.Option(Path("relatorio.xlsx"), "--output", "-o", help="Onde salvar o relatório."),
    tolerance_days: int = typer.Option(3, "--tolerance-days", "-t", min=0, max=15,
                                       help="Dias de diferença aceitos entre banco e empresa."),
) -> None:
    """Concilia os dois arquivos e gera o relatório em Excel."""
    try:
        done = reconcile_files(statement, ledger, Settings(day_tolerance=tolerance_days))
    except ValueError as exc:
        typer.secho(f"Erro ao ler {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    path = write_report(done.result, output, done.statement_name, done.ledger_name, done.skipped)
    typer.echo(f"Extrato: {done.bank_count} movimentos | Planilha: {done.ledger_count} lançamentos")
    for label, count, cents in summary_rows(done.result):
        typer.echo(f"  {label:<36}{count:>4}   {format_brl(cents):>16}")
    if done.skipped:
        typer.secho(f"  {len(done.skipped)} linha(s) ignorada(s) na leitura, veja a aba Resumo.",
                    fg=typer.colors.YELLOW)
    typer.secho(f"Relatório salvo em {path}", fg=typer.colors.GREEN)


@app.command("sample")
def sample(
    out_dir: Path = typer.Option(Path("data/exemplo"), "--out-dir", "-d", help="Pasta dos arquivos de exemplo."),
    seed: int = typer.Option(42, "--seed", help="Muda os movimentos gerados."),
) -> None:
    """Gera extrato e planilha fictícios para testar."""
    files = generate(out_dir, seed)
    for path in files.values():
        typer.echo(f"  {path}")
    typer.secho(
        f"Pronto. Teste com: concilia run {files['ofx']} {files['xlsx']}",
        fg=typer.colors.GREEN,
    )


@app.command("serve")
def serve(
    host: str = typer.Option("127.0.0.1", "--host", help="Endereço. Use 0.0.0.0 para aceitar conexões de fora."),
    port: int = typer.Option(8000, "--port", "-p", min=1, max=65535, help="Porta."),
    reload: bool = typer.Option(False, "--reload", help="Reinicia ao salvar o código (desenvolvimento)."),
) -> None:
    """Sobe a API e a página web."""
    import uvicorn

    typer.secho(f"Concilia em http://{host}:{port}  (documentação em /docs)", fg=typer.colors.GREEN)
    uvicorn.run("concilia.api:app", host=host, port=port, reload=reload)


job_app = typer.Typer(
    no_args_is_help=True,
    help="Rotina automática: concilia nos horários da configuração, guarda log e manda e-mail.",
)
app.add_typer(job_app, name="job")

_CONFIG = typer.Option(Path("concilia.toml"), "--config", "-c", help="Arquivo de configuração.")


def _load(config: Path, verbose: bool = False):
    from .config import ConfigError, load_config
    from .job import setup_logging

    try:
        cfg = load_config(config)
    except ConfigError as exc:
        typer.secho(f"Configuração com problema: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2) from exc
    setup_logging(cfg.log_file, verbose)
    return cfg


@job_app.command("init")
def job_init(
    config: Path = typer.Argument(Path("concilia.toml"), help="Onde criar o arquivo."),
    force: bool = typer.Option(False, "--force", help="Sobrescreve se já existir."),
) -> None:
    """Cria um arquivo de configuração de exemplo e as pastas de entrada."""
    from .config import EXAMPLE

    if config.exists() and not force:
        typer.secho(f"{config} já existe. Use --force para sobrescrever.", fg=typer.colors.YELLOW, err=True)
        raise typer.Exit(code=1)
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(EXAMPLE, encoding="utf-8")
    for folder in ("entrada/extrato", "entrada/planilha", "saida"):
        (config.parent / folder).mkdir(parents=True, exist_ok=True)
    typer.secho(f"Criado {config}. Ajuste os horários e as pastas, depois rode: concilia job check",
                fg=typer.colors.GREEN)


@job_app.command("check")
def job_check(config: Path = _CONFIG) -> None:
    """Confere a configuração e mostra as próximas execuções, sem conciliar nada."""
    from datetime import datetime

    from .job import latest_file
    from .pipeline import SUPPORTED_LEDGER, SUPPORTED_STATEMENT
    from .scheduler import describe, next_run

    cfg = _load(config)
    typer.echo(f"Configuração: {cfg.path}")
    for label, folder, allowed in (("Extrato", cfg.statement_dir, SUPPORTED_STATEMENT),
                                   ("Planilha", cfg.ledger_dir, SUPPORTED_LEDGER)):
        found = latest_file(folder, allowed)
        status = found.name if found else ("pasta vazia" if folder.is_dir() else "pasta não existe")
        typer.echo(f"  {label:<9}{folder}  ->  {status}")
    typer.echo(f"  Saída    {cfg.output_dir}")
    typer.echo(f"  Log      {cfg.log_file}")
    typer.echo(f"  E-mail   {'ligado para ' + ', '.join(cfg.email.recipients) if cfg.email.enabled else 'desligado'}")
    moment = datetime.now(cfg.timezone)
    typer.echo("Próximas execuções:")
    for _ in range(3):
        moment = next_run(moment, cfg.times, cfg.weekdays, cfg.timezone)
        typer.echo(f"  {describe(moment)}")


@job_app.command("run")
def job_run(
    config: Path = _CONFIG,
    force: bool = typer.Option(False, "--force", help="Concilia mesmo que os arquivos não tenham mudado."),
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Log mais detalhado."),
) -> None:
    """Faz uma rodada agora e sai (bom para o Agendador de Tarefas do Windows ou o cron)."""
    from .job import run_job

    outcome = run_job(_load(config, verbose), force=force)
    raise typer.Exit(code=outcome.exit_code)


@job_app.command("schedule")
def job_schedule(
    config: Path = _CONFIG,
    run_now: bool = typer.Option(False, "--run-now", help="Faz uma rodada assim que iniciar."),
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Log mais detalhado."),
) -> None:
    """Fica rodando e concilia nos horários da configuração. Ctrl+C para parar."""
    from .scheduler import run_forever

    cfg = _load(config, verbose)
    try:
        run_forever(cfg, run_now=run_now)
    except KeyboardInterrupt:
        typer.echo("Agendador parado.")


if __name__ == "__main__":
    app()
