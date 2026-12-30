"""Read-only MCP tools using the official Python SDK. Run over stdio."""
import argparse
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path
from .agents import OBGAgentOrchestrator, list_agents as obg_list_agents
from .engine import Engine
from .observability import snapshot, investigate


def create_mcp(engine):
    from mcp.server.fastmcp import FastMCP
    mcp = FastMCP("OpenBusinessGuard")

    @mcp.tool()
    def business_status() -> dict:
        """Current observed business events, incidents, explicit source coverage, settlement and operational snapshot summaries, and alert-quality metrics."""
        return snapshot(engine)

    @mcp.tool()
    def inspect_incident(incident_id: str) -> dict:
        """Read evidence and audit trail for an existing incident; not a diagnosis guarantee."""
        return investigate(engine, incident_id)

    @mcp.tool()
    def list_agents() -> list:
        """List all 7 literal runtime OpenBusinessGuard agents."""
        return obg_list_agents()

    @mcp.tool()
    def run_agent_team() -> dict:
        """Run the 7-agent bounded BusinessOps loop (read-only / no money dispatch) and return the structured trace."""
        # Scanning can reopen reviewed incidents. Preview against a consistent
        # copy including committed WAL records, never against the operator ledger.
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "preview.sqlite3"
            with closing(engine.db()) as source, closing(sqlite3.connect(path)) as target:
                source.backup(target)
            preview = Engine(path, config=engine.config)
            return OBGAgentOrchestrator(max_cycles=2).run(engine=preview, propose_recovery=False)

    return mcp


def main(argv=None):
    p = argparse.ArgumentParser(description="Read-only BusinessOps MCP server")
    p.add_argument("--db", default="obg-live.sqlite3")
    a = p.parse_args(argv)
    create_mcp(Engine(a.db)).run(transport="stdio")


if __name__ == "__main__":
    main()
