"""Operator-triggered acceptance against a real Manager and an existing public chart."""
import json
import os
import unittest

from app.team.upstream import review_public_research


@unittest.skipUnless(os.environ.get("MAKEMONEY_AGENTTEAMS_LIVE_ARTIFACT_ID"),
                     "requires an explicitly selected real public chart and connected Manager")
class AgentTeamsLiveTest(unittest.IsolatedAsyncioTestCase):
    async def test_real_manager_and_authorized_worker_retrieve_the_chart(self):
        from app.core.database import SessionLocal
        from app.models.entities import TeamArtifact

        with SessionLocal() as db:
            row = db.get(TeamArtifact, int(os.environ["MAKEMONEY_AGENTTEAMS_LIVE_ARTIFACT_ID"]))
            self.assertIsNotNone(row, "selected local chart missing")
            self.assertEqual(row.artifact_type, "research")
            chart = json.loads(row.payload_json)
            self.assertEqual(chart["kind"], "kline")
            self.assertFalse(chart.get("account"))
            self.assertTrue(chart["bars"])
            last = chart["bars"][-1]
            receipt = await review_public_research(session_id=str(row.session_id),
                                                   turn_id=str(row.ref_id), symbol=chart["spec"]["symbol"],
                                                   evidence=chart)
        self.assertIsNotNone(receipt, "bridge disabled")
        self.assertEqual(receipt["status"], "received", receipt)
        self.assertTrue(receipt["request_event_id"].startswith("$"))
        self.assertTrue(receipt["response_event_id"].startswith("$"))
        self.assertGreater(receipt["evidence_reads"], 0, "no assigned MCP evidence read")
        self.assertIn(last["date"], receipt["text"], "last chart date missing from Manager reply")
        self.assertIn(f'{last["close"]:.2f}', receipt["text"].replace(",", ""),
                      "compare last published bar close with Manager's answer")
