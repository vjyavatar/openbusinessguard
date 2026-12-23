"""Cross-cutting QA for new profile rules and CLI-to-HTTP ingestion."""
import copy,io,os,tempfile,threading,time,unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch
from obg.engine import Engine
from obg.ops_examples import observation
from obg.expanded_examples import cases
from obg.ops_rules import RULES
from obg.operations import ingest
from obg.native_sync import main
from obg.server import make_server
T=10000
class Boundaries(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.engine=Engine(Path(temp.name)/"db.sqlite")
    def test_every_cross_source_rule_requires_distinct_references(self):
        checked=0
        for key,kind,bad,_ in cases(T):
            if not RULES[key].independent:continue
            checked+=1
            r=observation(key,kind,bad,T,"ref-"+key)
            r["evidence"]={k:"single-source" for k in bad}
            ingest(self.engine,r,T)
        self.assertGreaterEqual(checked,20)
        self.assertEqual(self.engine.scan(T)["incidents"],[])
    def test_pending_deadlines_never_age_into_incident_from_old_snapshot(self):
        checked=0
        for key,kind,bad,_ in cases(T):
            if not key.endswith("_overdue"):continue
            fields=[k for k in bad if k.endswith("_due")]
            if len(fields)!=1:continue
            checked+=1;facts={**bad,fields[0]:T+10}
            ingest(self.engine,observation(key,kind,facts,T,"early-"+key),T)
        self.assertGreaterEqual(checked,5)
        self.assertEqual(self.engine.scan(T+100)["incidents"],[])
    def test_all_new_comparability_gates_fail_closed(self):
        checked=0
        for key,kind,bad,_ in cases(T):
            flags=[k for k in bad if k.endswith("_comparable") or k.endswith("_complete") or k.endswith("_applies")]
            if not flags:continue
            checked+=1;facts={**bad,flags[0]:False}
            ingest(self.engine,observation(key,kind,facts,T,"unknown-"+key),T)
        self.assertGreaterEqual(checked,20)
        self.assertEqual(self.engine.scan(T)["incidents"],[])
    def test_native_readiness_only_reports_presence(self):
        from obg.pilot import readiness
        env={"OBG_WOO_ORIGIN":"https://merchant.example","OBG_WOO_READ_KEY":"ck_sensitive","OBG_WOO_READ_SECRET":"cs_sensitive",
             "OBG_XERO_TENANT_ID":"private-tenant","OBG_XERO_READ_TOKEN":"private-token"}
        report=readiness(self.engine,env)
        self.assertTrue(report["woo_read_config_present"])
        self.assertTrue(report["xero_read_config_present"])
        self.assertFalse(report["live_provider_certified"])
        for secret in env.values():self.assertNotIn(secret,str(report))
    def test_actual_cli_to_local_live_http_authenticated_ingestion(self):
        key="a"*32;server,stop=make_server(self.engine,0,False,key=key)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            fixture={"id":7,"type":"simple","manage_stock":True,"stock_quantity":-1,
                     "backorders_allowed":False,"stock_status":"instock"}
            with patch.dict(os.environ,{"OBG_API_KEY":key,"OBG_WOO_ORIGIN":"https://merchant.example",
                                         "OBG_WOO_READ_KEY":"ck_read","OBG_WOO_READ_SECRET":"cs_read"}), \
                 patch("obg.native_sync.WooReader.read",return_value=fixture) as mocked,redirect_stdout(io.StringIO()) as output:
                main(["woo-product","--id","7","--port",str(server.server_port)])
                self.assertEqual(mocked.call_count,2)
                self.assertIn('"accepted_or_replayed": 2',output.getvalue())
            self.assertCountEqual([i["rule"] for i in self.engine.scan()["incidents"]],
                                  ["ops_negative_stock","ops_stock_status_inconsistent"])
        finally:stop.set();server.shutdown();server.server_close();thread.join()
