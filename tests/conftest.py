from datetime import date

import pandas as pd
import pytest

from concilia.sample import generate


def frame(rows, prefix):
    """DataFrame no formato dos leitores, a partir de (dia de outubro/2026, descrição, centavos)."""
    data = [(f"{prefix}{i + 1}", date(2026, 10, d), text, cents, i + 2) for i, (d, text, cents) in enumerate(rows)]
    df = pd.DataFrame(data, columns=["id", "date", "description", "amount", "line"])
    df["amount"] = df["amount"].astype("int64")
    return df


@pytest.fixture(scope="session")
def sample_files(tmp_path_factory):
    return generate(tmp_path_factory.mktemp("exemplo"), seed=42)
