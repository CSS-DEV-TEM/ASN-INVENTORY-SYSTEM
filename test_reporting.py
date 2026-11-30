"""Finalize exports preserve detection history separately from current results."""
import unittest
from unittest.mock import patch

import pandas as pd

import reporting


class FinalizeHistoryTests(unittest.TestCase):
    def test_history_keeps_all_statuses_and_original_quantities(self):
        disc = pd.DataFrame([
            {"HU ID": "HTRT8436", "STATUS": "RESOLVED", "ASN QTY": "1320",
             "INV QTY": "1319", "QTY DIFF": "-1", "CLOSED AT": "2026-11-30 17:49:55"},
            {"HU ID": "HU2", "STATUS": "OPEN", "ASN QTY": "10", "INV QTY": "9", "QTY DIFF": "-1"},
            {"HU ID": "HU3", "STATUS": "CLOSED", "ASN QTY": "5", "INV QTY": "4", "QTY DIFF": "-1"},
        ])
        original = disc.copy(deep=True)
        detail = pd.DataFrame([{"HU ID": "HTRT8436", "QTY": "1320", "INV QTY": "1320",
                                "QTY DIFF": "0", "MATCH STATUS": "MATCHED"}])
        with patch.object(reporting, "build_excel", return_value=b"workbook") as export:
            reporting.finalize_report(pd.DataFrame(), detail, disc, pd.DataFrame(), pd.DataFrame())
        sheets = export.call_args.args[0]
        self.assertEqual(sheets["Discrepancies"]["HU ID"].tolist(), ["HU2"])
        history = sheets["Discrepancy history"]
        self.assertEqual(history["STATUS"].tolist(), ["RESOLVED", "OPEN", "CLOSED"])
        resolved = history.iloc[0]
        self.assertEqual([resolved[c] for c in ["ORIGINAL ASN QTY", "ORIGINAL INV QTY", "ORIGINAL QTY DIFF"]],
                         ["1320", "1319", "-1"])
        self.assertEqual(resolved["RESOLVED / CLOSED AT"], "2026-11-30 17:49:55")
        self.assertEqual(sheets["Line details"].iloc[0]["INV QTY"], "1320")
        pd.testing.assert_frame_equal(disc, original)

    def test_empty_history_has_clear_message(self):
        with patch.object(reporting, "build_excel", return_value=b"workbook") as export:
            reporting.finalize_report(*[pd.DataFrame() for _ in range(5)])
        self.assertEqual(export.call_args.args[0]["Discrepancy history"].iloc[0]["Info"],
                         "No discrepancy history")


if __name__ == "__main__":
    unittest.main()
