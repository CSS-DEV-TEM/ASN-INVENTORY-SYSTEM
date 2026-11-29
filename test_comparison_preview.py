"""Read-only preview must preserve the production eligibility and matching rules."""
import unittest
from unittest.mock import patch

import pandas as pd

import pipeline
import schema


class ComparisonPreviewTests(unittest.TestCase):
    def setUp(self):
        self.details = pd.DataFrame([
            {"ASN NO": "A", "HU ID": "HU1", "QTY": "10", "LAST RECON": ""},
            {"ASN NO": "B", "HU ID": "HU2", "QTY": "5", "LAST RECON": ""},
            {"ASN NO": "C", "HU ID": "HU3", "QTY": "7", "LAST RECON": ""},
        ]).reindex(columns=schema.ASN_DETAIL_HEADERS, fill_value="").fillna("")
        self.summary = pd.DataFrame([
            {"ASN NO": "A", "OVERALL": schema.S_AWAITING_INVENTORY},
            {"ASN NO": "B", "OVERALL": schema.S_AWAITING_INVENTORY},
            {"ASN NO": "C", "OVERALL": schema.S_COMPLETE},
        ])
        self.inv = pd.DataFrame([
            {"PALLET": "HU1", "ACTUAL_QTY": "10", "ASN_NUMBER": "A"},
            {"PALLET": "HU3", "ACTUAL_QTY": "7", "ASN_NUMBER": "C"},
        ])
        self.cfg = {"check_item": False, "check_lot": False,
                    "check_asn": False, "flag_extra": False}

    def test_preview_has_no_storage_calls_and_preserves_inputs(self):
        before = self.details.copy(deep=True)
        with patch.multiple(pipeline.gsheets,
                            get_df=unittest.mock.Mock(side_effect=AssertionError("storage read")),
                            upsert=unittest.mock.Mock(side_effect=AssertionError("storage write")),
                            overwrite=unittest.mock.Mock(side_effect=AssertionError("storage write")),
                            append_rows=unittest.mock.Mock(side_effect=AssertionError("storage write"))):
            result = pipeline.preview_reconcile(self.inv, self.cfg, self.details, self.summary)
        self.assertEqual(result["asns"], ["A"])
        self.assertEqual(result["awaiting_asns"], ["B"])
        self.assertEqual(result["stats"]["matched"], 1)
        self.assertEqual(result["stats"]["missing"], 0)
        self.assertEqual(result["ax_pushed"], [])
        pd.testing.assert_frame_equal(before, self.details)

    def test_previously_checked_receipt_is_rechecked_when_hu_disappears(self):
        self.details.loc[self.details["ASN NO"].eq("B"), "LAST RECON"] = "2026-11-28"
        result = pipeline.preview_reconcile(self.inv, self.cfg, self.details, self.summary)
        self.assertEqual(result["asns"], ["A", "B"])
        self.assertEqual(result["stats"]["missing"], 1)

    def test_quantity_mismatch_and_no_related_inventory(self):
        self.inv.loc[0, "ACTUAL_QTY"] = "9"
        result = pipeline.preview_reconcile(self.inv, self.cfg, self.details, self.summary)
        self.assertEqual(result["stats"]["mismatch"], 1)
        self.assertFalse(result["discrepancies"].empty)
        empty = pipeline.preview_reconcile(self.inv.iloc[0:0], self.cfg, self.details, self.summary)
        self.assertTrue(empty["skipped"])

    def test_saved_pipeline_still_persists_only_eligible_receipts(self):
        tables = {"ASN_DETAIL": self.details, "ASN_SUMMARY": self.summary,
                  "AX_GRN": pd.DataFrame()}
        with patch.object(pipeline.gsheets, "get_df", side_effect=lambda key: tables[key]), \
             patch.object(pipeline.gsheets, "upsert") as write, \
             patch.object(pipeline.gsheets, "append_rows") as log, \
             patch.object(pipeline, "_ax_completed", return_value=set()), \
             patch.object(pipeline, "_auto_resolve", return_value=[]), \
             patch.object(pipeline, "pending_enabled", return_value=False), \
             patch.object(pipeline, "sync_pending", return_value={"opened": 0, "cleared": 0}):
            result = pipeline.auto_reconcile(self.inv, self.cfg, user="test",
                                             make_email=False, settings={"test": "1"})
        self.assertEqual(result["ax_pushed"], ["A"])
        self.assertEqual(result["awaiting_asns"], ["B"])
        for call in write.call_args_list:
            self.assertTrue(all(row["ASN NO"] == "A" for row in call.args[1]))
        log.assert_called_once()


if __name__ == "__main__":
    unittest.main()
