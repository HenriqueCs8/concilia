"""Regras que casam movimentos do banco com lançamentos da empresa.

A ordem importa. Primeiro saem os estornos do banco, depois os casamentos
exatos, os com alguns dias de diferença e, por último, os parecidos com valor
diferente, que viram divergência. O que sobra fica pendente de um dos lados.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass
from difflib import SequenceMatcher
from functools import lru_cache

import pandas as pd

from .cleaning import normalize_text

RULE_EXACT = "Valor e data iguais"
RULE_DAYS = "Mesmo valor, data próxima"
RULE_DIVERGENT = "Descrição parecida, valor diferente"

# palavras que todo banco repete e não ajudam a dizer se é o mesmo movimento
_STOPWORDS = frozenset({
    "PIX", "TED", "DOC", "TEF", "TRANSF", "TRANSFERENCIA", "ENVIADO", "ENVIADA", "RECEBIDO",
    "RECEBIDA", "PAGTO", "PAGAMENTO", "PAG", "PGTO", "BOLETO", "TIT", "TITULO", "COMPRA",
    "DEB", "DEBITO", "CRED", "CREDITO", "AUT", "AUTOMATICO", "LTDA", "ME", "EIRELI", "SA",
    "DE", "DA", "DO", "DOS", "DAS", "E", "NF", "NFE", "REF", "CONTA", "CC", "AG",
})
_REVERSAL_WORDS = ("ESTORNO", "DEVOLUCAO", "DEVOL", "CANCELAMENTO", "REVERSAO")
_DUPLICATE_SIMILARITY = 0.8


@dataclass(frozen=True)
class Settings:
    """Parâmetros da conciliação."""

    day_tolerance: int = 3        # dias de diferença aceitos entre banco e empresa
    min_similarity: float = 0.5   # 0 a 1; abaixo disso a descrição não conta como parecida
    max_divergence: float = 0.2   # diferença máxima de valor, em fração, para chamar de divergência
    reversal_window: int = 10     # dias entre o débito e o estorno


@dataclass
class Result:
    """Saída da conciliação, já separada por situação."""

    matched: pd.DataFrame       # pares conciliados (inclui a regra usada)
    divergent: pd.DataFrame     # pares parecidos com valor diferente
    only_bank: pd.DataFrame     # está no extrato e não na planilha
    only_ledger: pd.DataFrame   # está na planilha e não no extrato
    reversals: pd.DataFrame     # débitos estornados no próprio banco
    settings: Settings


def similarity(a: str, b: str) -> float:
    """Quão parecidas são duas descrições, de 0 a 1."""
    return _similarity_of(_tokens(a), _tokens(b))


@lru_cache(maxsize=4096)
def _tokens(text: str) -> frozenset[str]:
    words = normalize_text(text).split()
    return frozenset(w for w in words if w not in _STOPWORDS and not w.isdigit() and len(w) > 1)


@lru_cache(maxsize=200_000)
def _similarity_of(ta: frozenset[str], tb: frozenset[str]) -> float:
    if not ta or not tb:
        return 0.0
    overlap = len(ta & tb) / min(len(ta), len(tb))
    if overlap == 1.0:
        return 1.0
    sequence = SequenceMatcher(None, " ".join(sorted(ta)), " ".join(sorted(tb))).ratio()
    return round(max(overlap, sequence), 3)


class _Side:
    """Um lado da conciliação em listas simples, que são bem mais rápidas que `.at` num laço."""

    def __init__(self, df: pd.DataFrame) -> None:
        self.df = df.reset_index(drop=True)
        self.ids = self.df["id"].tolist()
        self.dates = self.df["date"].tolist()
        self.days = [d.toordinal() for d in self.dates]
        self.texts = self.df["description"].tolist()
        self.amounts = [int(a) for a in self.df["amount"]]
        self.tokens = [_tokens(t) for t in self.texts]
        self.left = set(range(len(self.df)))
        self.by_amount: dict[int, list[int]] = defaultdict(list)
        for i, amount in enumerate(self.amounts):
            self.by_amount[amount].append(i)
        self.order = sorted(range(len(self.df)), key=lambda i: self.days[i])
        self.sorted_days = [self.days[i] for i in self.order]

    def near(self, day: int, max_days: int) -> list[int]:
        """Índices com data a até `max_days` dias de `day`."""
        lo = bisect_left(self.sorted_days, day - max_days)
        hi = bisect_right(self.sorted_days, day + max_days)
        return self.order[lo:hi]


def reconcile(bank: pd.DataFrame, ledger: pd.DataFrame, settings: Settings | None = None) -> Result:
    """Concilia o extrato (`bank`) com a planilha (`ledger`)."""
    settings = settings or Settings()
    b = _Side(bank)
    e = _Side(ledger)

    reversal_pairs = _pair_reversals(b, settings)
    pairs: list[tuple[int, int, str]] = []
    for rule, same_amount, max_days in (
        (RULE_EXACT, True, 0),
        (RULE_DAYS, True, settings.day_tolerance),
        (RULE_DIVERGENT, False, settings.day_tolerance),
    ):
        for bi, ei in _assign(_candidates(b, e, same_amount, max_days, settings)):
            pairs.append((bi, ei, rule))
            b.left.discard(bi)
            e.left.discard(ei)

    joined = _join_pairs(b, e, pairs)
    is_divergent = joined["rule"] == RULE_DIVERGENT
    return Result(
        matched=joined[~is_divergent].reset_index(drop=True),
        divergent=joined[is_divergent].reset_index(drop=True),
        only_bank=_pending(b, _duplicate_notes(b)),
        only_ledger=_pending(e, _reversal_notes(b, e, reversal_pairs, settings), _duplicate_notes(e)),
        reversals=_join_reversals(b, reversal_pairs),
        settings=settings,
    )


def _pair_reversals(b: _Side, settings: Settings) -> list[tuple[int, int]]:
    """Tira do extrato o débito e o estorno que se anulam.

    Só conta como estorno quando a descrição diz isso, para não confundir com
    uma entrada e uma saída legítimas do mesmo valor.
    """
    pairs: list[tuple[int, int]] = []
    flagged = sorted(
        (i for i in b.left if any(w in normalize_text(b.texts[i]) for w in _REVERSAL_WORDS)),
        key=lambda i: b.days[i],
    )
    for rev in flagged:
        if rev not in b.left:
            continue
        options = [
            i for i in b.by_amount.get(-b.amounts[rev], [])
            if i != rev and i in b.left and 0 <= b.days[rev] - b.days[i] <= settings.reversal_window
        ]
        if not options:
            continue
        best = min(options, key=lambda i: (b.days[rev] - b.days[i], -_similarity_of(b.tokens[i], b.tokens[rev])))
        pairs.append((best, rev))
        b.left.discard(best)
        b.left.discard(rev)
    return pairs


def _candidates(b: _Side, e: _Side, same_amount: bool, max_days: int, settings: Settings):
    """Lista os pares possíveis com uma nota para ordenar (menor é melhor)."""
    found = []
    for ei in e.left:
        amount = e.amounts[ei]
        if same_amount:
            options = (bi for bi in b.by_amount.get(amount, []) if bi in b.left)
        else:
            options = (bi for bi in b.near(e.days[ei], max_days) if bi in b.left)
        for bi in options:
            days = abs(b.days[bi] - e.days[ei])
            if days > max_days:
                continue
            if same_amount:
                score = (days, -_similarity_of(b.tokens[bi], e.tokens[ei]), 0)
            else:
                other = b.amounts[bi]
                if (other > 0) != (amount > 0):
                    continue
                gap = abs(other - amount)
                if gap > settings.max_divergence * max(abs(other), abs(amount)):
                    continue
                sim = _similarity_of(b.tokens[bi], e.tokens[ei])
                if sim < settings.min_similarity:
                    continue
                score = (-sim, days, gap)
            found.append((score, bi, ei))
    return found


def _assign(candidates):
    """Escolhe os melhores pares sem repetir ninguém (guloso pela nota)."""
    used_b, used_e, chosen = set(), set(), []
    for _, bi, ei in sorted(candidates):
        if bi in used_b or ei in used_e:
            continue
        used_b.add(bi)
        used_e.add(ei)
        chosen.append((bi, ei))
    return chosen


def _reversal_notes(b: _Side, e: _Side, reversal_pairs, settings: Settings) -> dict[int, str]:
    """Avisa quando um pendente da empresa parece ser o pagamento que o banco estornou."""
    notes: dict[int, str] = {}
    for debit, rev in reversal_pairs:
        options = [
            ei for ei in e.by_amount.get(b.amounts[debit], [])
            if ei in e.left and ei not in notes and abs(b.days[debit] - e.days[ei]) <= settings.day_tolerance
        ]
        if options:
            best = min(options, key=lambda ei: abs(b.days[debit] - e.days[ei]))
            notes[best] = f"Pago e estornado pelo banco em {b.dates[rev]:%d/%m/%Y}"
    return notes


def _duplicate_notes(side: _Side) -> dict[int, str]:
    """Pendente com mesmo dia, valor e descrição de outro movimento do mesmo arquivo."""
    notes: dict[int, str] = {}
    for i in side.left:
        for j in side.by_amount[side.amounts[i]]:
            if j != i and side.days[j] == side.days[i] \
                    and _similarity_of(side.tokens[i], side.tokens[j]) >= _DUPLICATE_SIMILARITY:
                notes[i] = f"Possível duplicidade com {side.ids[j]}"
                break
    return notes


def _pending(side: _Side, *note_maps: dict[int, str]) -> pd.DataFrame:
    rows = sorted(side.left, key=lambda i: (side.days[i], i))
    df = side.df.loc[rows].reset_index(drop=True)
    df["note"] = ["; ".join(m[i] for m in note_maps if i in m) for i in rows]
    return df


def _join_pairs(b: _Side, e: _Side, pairs) -> pd.DataFrame:
    rows = [{
        "bank_id": b.ids[bi],
        "bank_date": b.dates[bi],
        "bank_description": b.texts[bi],
        "bank_amount": b.amounts[bi],
        "ledger_id": e.ids[ei],
        "ledger_date": e.dates[ei],
        "ledger_description": e.texts[ei],
        "ledger_amount": e.amounts[ei],
        "rule": rule,
        "day_diff": b.days[bi] - e.days[ei],
        "amount_diff": b.amounts[bi] - e.amounts[ei],
        "similarity": _similarity_of(b.tokens[bi], e.tokens[ei]),
    } for bi, ei, rule in sorted(pairs, key=lambda p: (b.days[p[0]], p[0]))]
    columns = ["bank_id", "bank_date", "bank_description", "bank_amount", "ledger_id",
               "ledger_date", "ledger_description", "ledger_amount", "rule", "day_diff",
               "amount_diff", "similarity"]
    return pd.DataFrame(rows, columns=columns)


def _join_reversals(b: _Side, pairs) -> pd.DataFrame:
    rows = [{
        "debit_id": b.ids[d], "debit_date": b.dates[d],
        "debit_description": b.texts[d], "amount": b.amounts[d],
        "reversal_id": b.ids[r], "reversal_date": b.dates[r],
        "reversal_description": b.texts[r],
    } for d, r in pairs]
    columns = ["debit_id", "debit_date", "debit_description", "amount",
               "reversal_id", "reversal_date", "reversal_description"]
    return pd.DataFrame(rows, columns=columns)
