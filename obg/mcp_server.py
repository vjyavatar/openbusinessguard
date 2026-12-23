"""Read-only MCP tools using the official Python SDK. Run over stdio."""
import argparse
from .engine import Engine
from .observability import snapshot,investigate

def create_mcp(engine):
    from mcp.server.fastmcp import FastMCP
    mcp=FastMCP("OpenBusinessGuard")
    @mcp.tool()
    def business_status() -> dict:
        """Current observed business events, incidents, explicit source coverage, settlement and operational snapshot summaries, and alert-quality metrics."""
        return snapshot(engine)
    @mcp.tool()
    def inspect_incident(incident_id:str) -> dict:
        """Read evidence and audit trail for an existing incident; not a diagnosis guarantee."""
        return investigate(engine,incident_id)
    return mcp

def main(argv=None):
    p=argparse.ArgumentParser(description="Read-only BusinessOps MCP server")
    p.add_argument("--db",default="obg-live.sqlite3")
    a=p.parse_args(argv)
    create_mcp(Engine(a.db)).run(transport="stdio")

if __name__=="__main__":main()
