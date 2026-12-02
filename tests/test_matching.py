from concilia.matching import RULE_DAYS, RULE_DIVERGENT, RULE_EXACT, Settings, reconcile, similarity

from .conftest import frame


def test_exact_match():
    r = reconcile(frame([(5, "PIX ENVIADO ACME", -1000)], "B"), frame([(5, "Pagamento Acme", -1000)], "E"))
    assert r.matched["rule"].tolist() == [RULE_EXACT]
    assert r.only_bank.empty and r.only_ledger.empty


def test_compensation_delay_within_tolerance():
    bank = frame([(8, "TED RECEBIDA CLIENTE", 5000)], "B")
    ledger = frame([(6, "Recebimento cliente", 5000)], "E")
    assert reconcile(bank, ledger).matched["rule"].tolist() == [RULE_DAYS]
    tight = reconcile(bank, ledger, Settings(day_tolerance=1))
    assert tight.matched.empty and len(tight.only_bank) == 1 and len(tight.only_ledger) == 1


def test_same_amount_near_dates_pairs_the_closest():
    bank = frame([(11, "PIX MARIA", -35000), (12, "PIX MARIA", -35000)], "B")
    ledger = frame([(10, "Diarista Maria", -35000), (12, "Diarista Maria", -35000)], "E")
    m = reconcile(bank, ledger).matched.set_index("ledger_id")
    assert m.loc["E2", "bank_id"] == "B2" and m.loc["E2", "day_diff"] == 0
    assert m.loc["E1", "bank_id"] == "B1" and m.loc["E1", "day_diff"] == 1


def test_same_day_same_amount_uses_description():
    bank = frame([(3, "PIX ENVIADO GRAFICA", -12000), (3, "PIX ENVIADO PADARIA", -12000)], "B")
    ledger = frame([(3, "Padaria do bairro", -12000), (3, "Gráfica", -12000)], "E")
    m = reconcile(bank, ledger).matched.set_index("ledger_id")
    assert m.loc["E1", "bank_id"] == "B2"
    assert m.loc["E2", "bank_id"] == "B1"


def test_cents_and_fees_become_divergent():
    bank = frame([(9, "PIX ENVIADO PAPELARIA CENTRAL", -149990), (17, "PAGTO CPFL ENERGIA", -42840)], "B")
    ledger = frame([(9, "Papelaria Central", -150000), (15, "Energia CPFL", -42000)], "E")
    r = reconcile(bank, ledger)
    assert r.matched.empty
    assert r.divergent["rule"].tolist() == [RULE_DIVERGENT, RULE_DIVERGENT]
    assert sorted(r.divergent["amount_diff"].tolist()) == [-840, 10]


def test_different_supplier_is_not_divergent():
    r = reconcile(frame([(9, "PIX ENVIADO PAPELARIA CENTRAL", -149990)], "B"),
                  frame([(9, "Oficina Ribeiro", -150000)], "E"))
    assert r.divergent.empty and len(r.only_bank) == 1 and len(r.only_ledger) == 1


def test_big_difference_is_not_divergent():
    r = reconcile(frame([(9, "PAGTO CPFL ENERGIA", -90000)], "B"), frame([(9, "Energia CPFL", -42000)], "E"))
    assert r.divergent.empty


def test_reversal_leaves_ledger_payment_pending_with_note():
    bank = frame([(14, "PIX ENVIADO JOAO MATERIAIS", -78000), (15, "ESTORNO PIX JOAO MATERIAIS", 78000)], "B")
    ledger = frame([(14, "Compra João Materiais", -78000)], "E")
    r = reconcile(bank, ledger)
    assert len(r.reversals) == 1 and r.matched.empty and r.only_bank.empty
    assert r.only_ledger["note"].iloc[0].startswith("Pago e estornado")


def test_opposite_amounts_without_reversal_word_are_kept():
    bank = frame([(14, "PIX ENVIADO JOAO", -78000), (15, "PIX RECEBIDO JOAO", 78000)], "B")
    r = reconcile(bank, frame([], "E"))
    assert r.reversals.empty and len(r.only_bank) == 2


def test_similarity_ignores_bank_noise():
    assert similarity("PIX ENVIADO PAPELARIA CENTRAL LTDA", "Papelaria Central") == 1.0
    assert similarity("TARIFA", "Aluguel") < 0.5


def test_full_sample(sample_files):
    from concilia.readers import read_transactions
    r = reconcile(read_transactions(sample_files["ofx"], "B").data,
                  read_transactions(sample_files["xlsx"], "E").data)
    counts = (len(r.matched), len(r.divergent), len(r.only_bank), len(r.only_ledger), len(r.reversals))
    assert counts == (24, 2, 2, 2, 1)


def test_duplicate_entry_is_flagged():
    bank = frame([(3, "PIX ENVIADO GRAFICA", -12000)], "B")
    ledger = frame([(3, "Gráfica", -12000), (3, "Gráfica", -12000)], "E")
    r = reconcile(bank, ledger)
    assert len(r.matched) == 1
    assert r.only_ledger["note"].iloc[0].startswith("Possível duplicidade com E")


def test_large_volume_is_fast():
    import random
    import time
    rng = random.Random(7)
    rows = [(rng.randint(1, 31), f"FORNECEDOR {rng.randint(1, 200)}", rng.randint(1000, 900000)) for _ in range(5000)]
    start = time.perf_counter()
    r = reconcile(frame(rows, "B"), frame(rows, "E"))
    assert time.perf_counter() - start < 5
    assert len(r.matched) == 5000
