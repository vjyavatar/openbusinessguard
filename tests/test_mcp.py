import asyncio,importlib.util,sys,tempfile,unittest,json
from pathlib import Path
from obg.engine import Engine
@unittest.skipUnless(importlib.util.find_spec("mcp"),"Optional MCP SDK not installed")
class MCPIntegration(unittest.TestCase):
    def test_stdio_client(self):
        from mcp import ClientSession,StdioServerParameters
        from mcp.client.stdio import stdio_client
        with tempfile.TemporaryDirectory() as tmp:
            db=Path(tmp)/"mcp.sqlite3";Engine(db)
            async def run():
                params=StdioServerParameters(command=sys.executable,args=["-m","obg","mcp","--db",str(db)])
                async with stdio_client(params) as (reader,writer):
                    async with ClientSession(reader,writer) as session:
                        await session.initialize()
                        tools=await session.list_tools()
                        self.assertEqual({x.name for x in tools.tools},{"business_status","inspect_incident","list_agents","run_agent_team"})
                        result=await session.call_tool("business_status",{})
                        self.assertFalse(result.isError)
                        payload=result.structuredContent if result.structuredContent is not None else json.loads(result.content[0].text)
                        self.assertIn("incidents",payload)
                        self.assertIn("settlements",payload)
            asyncio.run(asyncio.wait_for(run(),20))
