// Página do Concilia: envia os arquivos para a API e mostra o que ficou pendente.
const form = document.getElementById('form');
const aviso = document.getElementById('aviso');
const resultado = document.getElementById('resultado');
const botao = document.getElementById('conciliar');
const baixar = document.getElementById('baixar');

const reais = new Intl.NumberFormat('pt-BR', { style: 'currency', currency: 'BRL' });
const brl = (centavos) => reais.format(centavos / 100);
const dataBR = (iso) => (iso ? iso.split('-').reverse().join('/') : '');

function el(tag, texto, classe) {
  const e = document.createElement(tag);
  if (texto !== undefined) e.textContent = texto; // sempre texto, nunca HTML: nomes de arquivo vêm do usuário
  if (classe) e.className = classe;
  return e;
}

function mostraAviso(msg) {
  aviso.textContent = msg;
  aviso.hidden = false;
}

async function mensagemDeErro(resp) {
  try {
    const corpo = await resp.json();
    if (typeof corpo.detail === 'string') return corpo.detail;
    if (Array.isArray(corpo.detail)) return 'Confira os campos: os dois arquivos são obrigatórios e a tolerância vai de 0 a 15 dias.';
  } catch { /* resposta sem JSON */ }
  return `A API respondeu com erro ${resp.status}.`;
}

function dados() {
  const fd = new FormData(form);
  for (const campo of ['statement', 'ledger']) {
    const f = fd.get(campo);
    if (!f || !f.name) {
      throw new Error(campo === 'statement' ? 'Escolha o extrato do banco.' : 'Escolha a planilha da empresa.');
    }
  }
  return fd;
}

function tabela(titulo, colunas, linhas) {
  const bloco = el('div');
  bloco.append(el('h3', `${titulo} (${linhas.length})`));
  if (!linhas.length) {
    bloco.append(el('p', 'Nada aqui.', 'vazio'));
    return bloco;
  }
  const envolve = el('div', undefined, 'tabela');
  const t = el('table');
  const cab = t.createTHead().insertRow();
  for (const c of colunas) {
    const th = el('th', c.titulo, c.num ? 'num' : '');
    th.scope = 'col';
    cab.append(th);
  }
  const corpo = t.createTBody();
  for (const linha of linhas) {
    const tr = corpo.insertRow();
    for (const c of colunas) {
      const v = linha[c.chave];
      let classe = c.num ? 'num' : c.classe || '';
      if (c.num && v < 0) classe += ' neg';
      tr.append(el('td', c.formato ? c.formato(v) : (v ?? ''), classe));
    }
  }
  envolve.append(t);
  bloco.append(envolve);
  return bloco;
}

function mostraResultado(r) {
  document.getElementById('titulo-resultado').textContent =
    r.pending ? `${r.pending} item(ns) para revisar` : 'Tudo conciliado';

  const corpo = document.querySelector('#resumo tbody');
  corpo.replaceChildren();
  for (const s of r.summary) {
    const tr = corpo.insertRow();
    tr.append(el('td', s.label), el('td', String(s.count)), el('td', brl(s.net_cents)));
  }

  const simples = [
    { titulo: 'Data', chave: 'date', formato: dataBR },
    { titulo: 'Descrição', chave: 'description' },
    { titulo: 'Valor', chave: 'amount', num: true, formato: brl },
    { titulo: 'Observação', chave: 'note', classe: 'obs' },
  ];
  const pares = [
    { titulo: 'Banco', chave: 'bank_date', formato: dataBR },
    { titulo: 'Descrição no banco', chave: 'bank_description' },
    { titulo: 'Valor no banco', chave: 'bank_amount', num: true, formato: brl },
    { titulo: 'Descrição na empresa', chave: 'ledger_description' },
    { titulo: 'Valor na empresa', chave: 'ledger_amount', num: true, formato: brl },
    { titulo: 'Diferença', chave: 'amount_diff', num: true, formato: brl },
  ];
  document.getElementById('pendencias').replaceChildren(
    tabela('Valor diferente', pares, r.divergent),
    tabela('Só no banco', simples, r.only_bank),
    tabela('Só na empresa', simples, r.only_ledger),
  );

  const ignoradas = document.getElementById('ignoradas');
  ignoradas.replaceChildren(...r.skipped.map((s) => el('li', s)));

  resultado.hidden = false;
  resultado.scrollIntoView({ behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' });
}

form.addEventListener('change', (ev) => {
  if (ev.target.type === 'file') ev.target.closest('.arquivo').classList.toggle('ok', ev.target.files.length > 0);
});

form.addEventListener('submit', async (ev) => {
  ev.preventDefault();
  aviso.hidden = true;
  let fd;
  try { fd = dados(); } catch (e) { mostraAviso(e.message); return; }
  botao.disabled = true;
  botao.textContent = 'Conciliando…';
  try {
    const resp = await fetch('/reconcile/json', { method: 'POST', body: fd });
    if (!resp.ok) { mostraAviso(await mensagemDeErro(resp)); return; }
    mostraResultado(await resp.json());
  } catch {
    mostraAviso('Não consegui falar com a API. Ela está rodando?');
  } finally {
    botao.disabled = false;
    botao.textContent = 'Conciliar';
  }
});

baixar.addEventListener('click', async () => {
  aviso.hidden = true;
  let fd;
  try { fd = dados(); } catch (e) { mostraAviso(e.message); return; }
  baixar.disabled = true;
  try {
    const resp = await fetch('/reconcile', { method: 'POST', body: fd });
    if (!resp.ok) { mostraAviso(await mensagemDeErro(resp)); return; }
    const nome = /filename="([^"]+)"/.exec(resp.headers.get('Content-Disposition') || '')?.[1] || 'conciliacao.xlsx';
    const url = URL.createObjectURL(await resp.blob());
    const a = el('a');
    a.href = url;
    a.download = nome;
    document.body.append(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch {
    mostraAviso('Não consegui baixar o relatório.');
  } finally {
    baixar.disabled = false;
  }
});
