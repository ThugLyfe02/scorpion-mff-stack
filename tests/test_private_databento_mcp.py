import sys
from datetime import UTC, datetime
from unittest import IsolatedAsyncioTestCase, TestCase

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from scorpion.private_databento_mcp import Limits, MetadataTransport, PrivateMetadata, Refused

START = "2026-01-01T00:00:00Z"
END = "2026-01-01T00:01:00Z"


class TestPrivateMetadata(TestCase):
    def setUp(self) -> None:
        self.calls: list[tuple[str, str, dict[str, str]]] = []
        self.cost = "0.0000001"
        self.service = PrivateMetadata(self.transport, Limits(max_calls=8),
                                       now=lambda: datetime(2026, 12, 28, tzinfo=UTC))

    def transport(self, method: str, operation: str, params: dict[str, str]) -> object:
        self.calls.append((method, operation, params))
        return {"list_datasets": ["OPRA.PILLAR", "FOREIGN"],
                "list_schemas": ["mbp-1", "foreign"],
                "get_dataset_range": {"start": "2025-01-01", "end": "2026-01-01"},
                "get_cost": self.cost, "get_billable_size": 100, "get_record_count": 10}[operation]

    def test_filtered_catalog_and_estimates(self) -> None:
        self.assertEqual(self.service.catalog()["datasets"], ["OPRA.PILLAR"])
        self.assertEqual(self.service.dataset("OPRA.PILLAR")["schemas"], ["mbp-1"])
        report = self.service.estimate("GLBX.MDP3", "mbp-1", [123], START, END)
        self.assertEqual(report["status"], "ESTIMATE_WITHIN_LIMITS")
        self.assertEqual(report["cost_micro_usd"], 1)
        self.assertFalse(report["authorizes_download"])
        self.assertEqual(report["purchase_limit_usd"], 0)
        self.assertEqual(len(self.calls), 6)

    def test_cost_cap_stops_before_size_requests(self) -> None:
        self.cost = "30.01"
        self.assertEqual(self.service.estimate("GLBX.MDP3", "mbp-1", [1], START, END)["status"],
                         "ESTIMATE_COST_CAP_EXCEEDED")
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.service.estimate("GLBX.MDP3", "mbp-1", [1], START, END)["status"],
                         "ESTIMATE_REFUSED")
        self.assertEqual(len(self.calls), 1)

    def test_invalid_scope_never_calls_provider(self) -> None:
        for dataset, ids, end in (("FOREIGN", [1], END), ("GLBX.MDP3", [0], END),
                                  ("GLBX.MDP3", [1, 1], END),
                                  ("GLBX.MDP3", [1], "2026-01-03T00:00:00Z")):
            self.assertEqual(
                self.service.estimate(dataset, "mbp-1", ids, START, end)["status"],
                "SCOPE_REFUSED",
            )
        self.assertEqual(self.calls, [])
        with self.assertRaises(Refused):
            MetadataTransport("fixture")("POST", "timeseries.get_range", {})

    def test_failure_consumes_rate_budget_and_redacts(self) -> None:
        def broken(*args):  # type: ignore[no-untyped-def]
            raise ValueError("SECRET-IN-ERROR")
        svc = PrivateMetadata(broken, Limits(max_calls=1))
        self.assertEqual(svc.catalog()["status"], "CATALOG_REFUSED")
        self.assertNotIn("SECRET", str(svc.catalog()))
        self.assertEqual(svc.calls, 1)


class TestStdioMCP(IsolatedAsyncioTestCase):
    async def test_real_protocol_handshake_and_tool_call(self) -> None:
        code = (
            "from scorpion.private_databento_mcp import build_server,PrivateMetadata;"
            "build_server(PrivateMetadata(lambda method,op,params: "
            "['OPRA.PILLAR'])).run(transport='stdio')"
        )
        async with (
            stdio_client(StdioServerParameters(command=sys.executable, args=["-c", code]))
            as (read, write),
            ClientSession(read, write) as session,
        ):
            await session.initialize()
            listing = await session.list_tools()
            self.assertEqual({t.name for t in listing.tools},
                             {"capabilities", "catalog", "dataset", "estimate"})
            result = await session.call_tool("catalog", {})
            self.assertFalse(result.isError)
            self.assertIn("OPRA.PILLAR", str(result.structuredContent))
            self.assertIn("METADATA_ONLY", str(result.structuredContent))
