"""A bounded stdio research MCP; never registers upstream write/admin tools."""
import argparse
from .evidence import Ledger
from .quant import analyze


def server_for(ledger):
    from fastmcp import FastMCP
    server = FastMCP("scorpion-institutional-research")

    @server.tool()
    def snapshot_page(snapshot: str, offset: int = 0, limit: int = 100) -> dict:
        """Read a bounded page of an immutable synthetic research snapshot."""
        return ledger.page(snapshot, offset, limit)

    @server.tool()
    def snapshot_statistics(snapshot: str) -> dict:
        """Compute independent non-trading descriptive statistics."""
        return analyze(ledger, snapshot)
    return server


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--ledger", required=True)
    args = p.parse_args()
    server_for(Ledger(args.ledger)).run(transport="stdio")


if __name__ == "__main__":
    main()
