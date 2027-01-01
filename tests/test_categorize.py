import pandas as pd

from moneytrail.categorize import categorize_transactions


def frame(*descriptions):
    return pd.DataFrame({"description": descriptions, "direction": "debit",
                         "debit": 10.0, "own_account_transfer": False,
                         "source_row": range(len(descriptions))})


def test_rules_and_correction():
    data = frame("UPI/P2M/1/AAMAR KOLKATA METRO /UPI/HDFC BANK",
                 "UPI/P2M/2/TAPAN JANA /UPI/AIRTEL PAYMENTS BANK",
                 "UPI/P2M/3/Indian Cl/HDFC BANK/x",
                 "UPI/P2M/4/Indian Cl/HDFC BANK/y")
    assert list(categorize_transactions(data)["category"]) == [
        "Transport & Travel"] + ["Miscellaneous"] * 3
    fixed = categorize_transactions(data, corrections={"indian cl": "Investments"})
    assert list(fixed["category"])[2:] == ["Investments"] * 2
    assert not fixed["is_spending"].iloc[2]
