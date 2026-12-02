# Concilia

[![testes](https://github.com/HenriqueCs8/concilia/actions/workflows/testes.yml/badge.svg)](https://github.com/HenriqueCs8/concilia/actions/workflows/testes.yml)
![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-3776AB)
![Licença MIT](https://img.shields.io/badge/licen%C3%A7a-MIT-555)

Ferramenta que compara o extrato do banco com a planilha de lançamentos da empresa e mostra o que bate, o que tem valor diferente e o que só aparece de um lado. O resultado sai num Excel com uma aba para cada situação. Dá para usar pela linha de comando, por uma página no navegador, por uma API ou como rotina automática, que concilia sozinha nos horários marcados e manda o relatório por e-mail. Tudo roda em Docker.

Fiz porque conciliação manual é linha por linha, e os casos chatos se repetem todo mês: boleto que compensa dois dias depois, pagamento com multa, tarifa que ninguém lançou, Pix estornado. O Concilia trata esses casos com regras simples e deixa para a pessoa só o que precisa de olho humano.

![Página do Concilia com o resumo da conciliação e os itens para revisar](docs/pagina.png)

Os dados da imagem são fictícios, gerados pelo próprio programa (`concilia sample`).

## O que ele faz

- Lê o extrato em **OFX**, **CSV** ou **Excel** e a planilha da empresa em **Excel** ou **CSV**.
- Acha o cabeçalho sozinho, mesmo com linhas de título em cima, e entende colunas como Data, Histórico, Valor, Entrada/Saída e D/C.
- Aceita valores em formatos como `1.234,56`, `-1.234,56`, `1.234,56 D` e `(99,90)`, e datas em `dd/mm/aaaa`, `aaaa-mm-dd` e no formato do OFX.
- Pula as linhas de saldo do extrato e avisa, com o número da linha, quando alguma não pôde ser lida ou veio com valor zerado.
- Marca como possível duplicidade o pendente que tem mesmo dia, valor e descrição de outro lançamento do mesmo arquivo.
- Gera o relatório com as abas Resumo, Conciliado, Divergente, Só no banco, Só na empresa e Estornos.

## Como as regras funcionam

A conciliação roda em etapas, e cada movimento entra em no máximo um par:

1. **Estornos.** Um débito e um crédito de mesmo valor no extrato, com até 10 dias de distância e a palavra ESTORNO ou DEVOLUÇÃO na descrição, se anulam. Se a empresa lançou esse pagamento, ele fica pendente com o aviso de que o banco estornou.
2. **Valor e data iguais.** Quando há mais de um candidato, fica o de descrição mais parecida.
3. **Mesmo valor, data próxima.** Até 3 dias de diferença (dá para mudar com `--tolerance-days`). O par mais próximo no tempo ganha.
4. **Descrição parecida, valor diferente.** Mesma direção (entrada ou saída), datas dentro da tolerância e diferença de até 20% do valor. Esses casos vão para a aba Divergente, porque alguém precisa conferir se foi juros, desconto ou erro de digitação.

Para comparar descrições, o programa tira acentos e as palavras que todo banco repete (PIX, TED, PAGTO, BOLETO, LTDA...). Assim "PIX ENVIADO PAPELARIA CENTRAL LTDA" e "Papelaria Central" contam como a mesma coisa.

Os valores são guardados em centavos inteiros, para não ter erro de arredondamento na comparação. A busca de pares usa índices por valor e por data, então um ano de movimentos (20 mil linhas) concilia em menos de um segundo.

## Instalação

Precisa de Python 3.12 ou mais novo.

```bash
git clone https://github.com/HenriqueCs8/concilia.git
cd concilia
python -m venv .venv
```

Ative o ambiente:

```bash
# Windows (PowerShell)
.venv\Scripts\Activate.ps1
# Linux ou macOS
source .venv/bin/activate
```

Se o PowerShell bloquear o script de ativação, rode uma vez `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`.

Depois instale:

```bash
pip install -e ".[dev]"
```

## Uso

Para testar sem dados reais, gere os arquivos de exemplo (empresa e movimentos fictícios de outubro de 2026):

```bash
concilia sample
```

Isso cria `data/exemplo/extrato.ofx`, `data/exemplo/extrato.csv` (o mesmo extrato, no formato que os bancos exportam) e `data/exemplo/lancamentos.xlsx`.

Agora concilie:

```bash
concilia run data/exemplo/extrato.ofx data/exemplo/lancamentos.xlsx
```

```
Extrato: 30 movimentos | Planilha: 28 lançamentos
  Conciliados                           24        R$ 2.918,03
  Divergentes (soma das diferenças)      2           -R$ 8,30
  Só no banco                            2          -R$ 63,02
  Só na empresa                          2       -R$ 1.630,00
  Estornos no banco                      1         -R$ 780,00
Relatório salvo em relatorio.xlsx
```

Opções do `run`:

| Opção | Padrão | Para que serve |
|---|---|---|
| `--output`, `-o` | `relatorio.xlsx` | onde salvar o relatório |
| `--tolerance-days`, `-t` | `3` | dias de diferença aceitos entre banco e empresa |

`concilia --help` e `concilia run --help` mostram tudo.

## Página e API

```bash
concilia serve
```

Abra http://127.0.0.1:8000, escolha os dois arquivos e clique em Conciliar. A página mostra o resumo e os itens pendentes, e o botão "Baixar relatório em Excel" entrega a mesma planilha da linha de comando.

A mesma conciliação está disponível como API. A documentação interativa fica em http://127.0.0.1:8000/docs.

| Rota | O que faz |
|---|---|
| `GET /health` | responde `{"status": "ok"}` quando a API está de pé |
| `POST /reconcile` | recebe `statement`, `ledger` e `tolerance_days` (opcional) e devolve o relatório em Excel |
| `POST /reconcile/json` | o mesmo resultado em JSON, com datas em `aaaa-mm-dd` e valores em centavos |

Exemplo com curl:

```bash
curl -F statement=@data/exemplo/extrato.ofx \
     -F ledger=@data/exemplo/lancamentos.xlsx \
     -F tolerance_days=3 \
     -o relatorio.xlsx http://127.0.0.1:8000/reconcile
```

Os arquivos enviados ficam numa pasta temporária só durante a conciliação e são apagados em seguida. Cada arquivo pode ter até 10 MB (mude com a variável `CONCILIA_MAX_UPLOAD_MB`). Formato errado, arquivo vazio ou ilegível voltam com uma mensagem dizendo qual dos dois deu problema.

## Rotina automática

A rotina olha duas pastas, uma para o extrato e outra para a planilha, e concilia o arquivo mais recente de cada uma nos horários que você definir. O relatório vai para a pasta de saída, tudo fica registrado num log e, se você ligar, o relatório segue por e-mail.

Para começar:

```bash
concilia job init          # cria concilia.toml e as pastas entrada/extrato, entrada/planilha e saida
concilia job check         # confere a configuração e mostra as próximas execuções
concilia job run           # faz uma rodada agora
concilia job schedule      # fica rodando nos horários do arquivo (Ctrl+C para parar)
```

O `concilia.toml` tem comentários explicando cada opção. O principal:

```toml
[agenda]
horarios = ["08:00", "17:30"]
dias = ["seg", "ter", "qua", "qui", "sex"]
fuso = "America/Sao_Paulo"

[email]
ativo = false
```

Como a rotina se comporta:

- Se os arquivos forem os mesmos da rodada anterior, ela não faz nada. Assim não sai relatório nem e-mail repetido. `concilia job run --force` concilia de novo mesmo assim.
- Ela ignora os arquivos temporários que o Excel cria enquanto a planilha está aberta (`~$...`).
- Um arquivo com problema não derruba o agendador: o erro vai para o log e a próxima rodada acontece normalmente.
- O log fica em `logs/concilia.log`. A cada 1 MB ele gira, e os 5 últimos ficam guardados.
- Se o PC ficar desligado ou hibernando no horário, a rodada acontece assim que ele voltar.

### E-mail

Vem desligado. Para ligar, preencha a seção `[email]` com servidor, porta, remetente e destinatários e mude `ativo` para `true`. A senha nunca vai no arquivo: ela fica na variável de ambiente indicada em `senha_env` (por padrão `CONCILIA_SMTP_SENHA`). Se o arquivo tiver uma chave `senha`, a configuração é recusada.

```powershell
# Windows (PowerShell), só para a sessão atual
$env:CONCILIA_SMTP_SENHA = "sua senha de app"
```

Com `so_com_pendencias = true` (o padrão), o e-mail só sai quando há algo para revisar. O assunto já diz quantos itens são, e o relatório vai anexado. Se o envio falhar, o relatório continua salvo e a próxima rodada tenta mandar de novo.

No Gmail e no Outlook, use uma senha de app, não a senha da conta.

### Agendador de Tarefas do Windows

Se preferir que o Windows cuide do horário, agende o `job run`, que faz uma rodada e sai. Exemplo para os dias úteis às 8h (troque os caminhos):

```powershell
schtasks /Create /TN "Concilia" /SC WEEKLY /D MON,TUE,WED,THU,FRI /ST 08:00 `
  /TR "C:\caminho\concilia\.venv\Scripts\concilia.exe job run -c C:\caminho\concilia.toml"
```

O `job run` termina com código 0 quando deu certo ou não havia novidade, 1 quando houve erro e 3 quando o relatório saiu mas o e-mail falhou.

## Docker

```bash
docker compose up --build
```

A página e a API ficam em http://127.0.0.1:8000. A imagem roda com usuário sem privilégios e sistema de arquivos somente leitura, e tem verificação de saúde pela rota `/health`.

Para a rotina automática em Docker, crie a configuração na pasta `rotina` e suba o serviço dela:

```bash
concilia job init rotina/concilia.toml
docker compose --profile rotina up -d
```

Coloque os arquivos em `rotina/entrada/extrato` e `rotina/entrada/planilha`; os relatórios aparecem em `rotina/saida` e o log em `rotina/logs`. Se ligar o e-mail, crie um arquivo `.env` na pasta do projeto com a linha `CONCILIA_SMTP_SENHA=sua senha de app`. Ele não vai para o Git.

Sem o Compose:

```bash
docker build -t concilia .
docker run --rm -p 127.0.0.1:8000:8000 concilia
```

## Testes

```bash
pytest
```

A cada push, o GitHub Actions roda o lint e os testes no Linux e no Windows, com Python 3.12 e 3.13. Ele também constrói a imagem Docker, espera ela ficar saudável e faz uma conciliação pela API e outra pela rotina.

Os testes cobrem a leitura de cada formato, a limpeza de valores e datas, cada regra de conciliação (incluindo os casos difíceis do exemplo), o relatório, os comandos, a API (respostas, limites de envio, arquivos inválidos e cabeçalhos de segurança) e a rotina automática (configuração, agendador com relógio simulado e envio de e-mail para um servidor SMTP local).

## Estrutura

```
src/concilia/
  cleaning.py   limpeza de valores, datas e textos
  readers.py    leitura de OFX, CSV e Excel
  matching.py   regras de conciliação
  report.py     relatório em Excel
  sample.py     gerador dos dados de exemplo
  pipeline.py   leitura + conciliação, usado pela CLI e pela API
  api.py        API em FastAPI
  web/          página (HTML, CSS e JS, sem dependências externas)
  config.py     leitura e validação do concilia.toml
  job.py        uma rodada da rotina (escolhe arquivos, concilia, registra)
  scheduler.py  agendador
  mailer.py     envio por e-mail
  cli.py        comandos run, sample, serve e job
tests/
Dockerfile
compose.yaml
```

## Licença

MIT
