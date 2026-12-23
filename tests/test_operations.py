"""Coverage for every new rule plus operational ingestion, replay and recovery safety."""
import copy,json,re,tempfile,threading,time,unittest
from pathlib import Path
from urllib.request import Request,urlopen
from urllib.error import HTTPError
from obg.engine import Engine,Config,RULES
from obg import operations
from obg.ops_rules import RULES as OP_RULES
from obg.ops_examples import cases,observation
from obg.demo import seed_operations
from obg.recovery import Recovery
from obg.server import make_server
from obg.worker import Investigator
from obg.scenarios import catalog

T=10000
class OperationsTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.engine=Engine(Path(self.tmp.name)/"ops.sqlite3",Config(10,20,30))
    def record(self,rule,kind,facts,at=T,id="r1",account="acct",complete=True):
        return observation(rule,kind,facts,at,id,account,complete)
    def rules(self,t=T):
        return {i["rule"]:i for i in self.engine.scan(t)["incidents"]}
    def test_catalog(self):
        self.assertEqual(len(RULES),100)
        self.assertEqual(len(OP_RULES),83)
        self.assertCountEqual([c[0] for c in cases(T)],OP_RULES)
        self.assertCountEqual([r["rule"] for r in catalog()],RULES)
    def test_demo_idempotent(self):
        for _ in range(2):
            state=seed_operations(self.engine)
            self.assertCountEqual([i["rule"] for i in state["incidents"]],OP_RULES)
            self.assertEqual(len(state["operations"]),83)
    def test_stale_cutoff_never_ages_into_a_new_deadline(self):
        r=self.record("shipment","shipment",{"dispatch_required":True,"dispatch_status":"pending","dispatch_due":T+10})
        operations.ingest(self.engine,r,T)
        self.assertNotIn("ops_dispatch_overdue",self.rules(T+100))
        r.update(id="r2",observed=T+101)
        operations.ingest(self.engine,r,T+101)
        self.assertEqual(self.rules(T+101)["ops_dispatch_overdue"]["state"],"open")
        # Revised future deadline does not close an existing delay.
        r.update(id="r3",observed=T+102);r["facts"]["dispatch_due"]=T+200
        operations.ingest(self.engine,r,T+102)
        self.assertEqual(self.rules(T+102)["ops_dispatch_overdue"]["state"],"open")
    def test_unknown_does_not_resolve_and_invalidates_approval(self):
        r=self.record("stock","stock",{"on_hand":-1,"negative_stock_prohibited":True})
        operations.ingest(self.engine,r,T);i=self.rules()["ops_negative_stock"];key=i["id"]
        rec=Recovery(self.engine);p=rec.propose(key,T)
        r.update(id="r2",observed=T+1,complete=False);r["facts"]["on_hand"]=0
        operations.ingest(self.engine,r,T+1)
        self.assertEqual(self.rules(T+1)["ops_negative_stock"]["state"],"open")
        with self.assertRaises(ValueError):rec.approve(p["id"],p["digest"],T+1)
        r.update(id="r3",observed=T+2,complete=True)
        operations.ingest(self.engine,r,T+2)
        self.assertEqual(self.rules(T+2)["ops_negative_stock"]["state"],"resolved")
    def test_missing_facts_and_same_reference_are_unknown(self):
        r=self.record("count","stock",{"count_comparable":True,"physical_qty":0,"book_qty":10,"count_tolerance":0})
        r["evidence"]["physical_qty"]=r["evidence"]["book_qty"]
        operations.ingest(self.engine,r,T)
        self.assertNotIn("ops_stock_count_mismatch",self.rules())
        r.update(id="r2",observed=T+1);r["evidence"]["physical_qty"]="independent-count"
        operations.ingest(self.engine,r,T+1)
        self.assertIn("ops_stock_count_mismatch",self.rules(T+1))
        r.update(id="r3",observed=T+2);del r["facts"]["physical_qty"];del r["evidence"]["physical_qty"]
        operations.ingest(self.engine,r,T+2)
        self.assertEqual(self.rules(T+2)["ops_stock_count_mismatch"]["state"],"open")
    def test_replay_same_cutoff_and_late_old_snapshot(self):
        r=self.record("stock","stock",{"on_hand":-4,"negative_stock_prohibited":True})
        self.assertTrue(operations.ingest(self.engine,r,T))
        self.assertFalse(operations.ingest(self.engine,r,T+1))
        duplicate={**r,"id":"r-alt"}
        self.assertFalse(operations.ingest(self.engine,duplicate,T+1))
        conflict=copy.deepcopy(duplicate);conflict["facts"]["on_hand"]=0
        with self.assertRaises(ValueError):operations.ingest(self.engine,conflict,T+1)
        self.rules()
        corrected=copy.deepcopy(r);corrected.update(id="r2",observed=T+2);corrected["facts"]["on_hand"]=0
        operations.ingest(self.engine,corrected,T+2)
        old=copy.deepcopy(r);old.update(id="r-late",observed=T+1)
        operations.ingest(self.engine,old,T+2)
        self.assertEqual(self.rules(T+2)["ops_negative_stock"]["state"],"resolved")
        self.assertEqual(self.engine.history("ops_negative_stock:stock:acct:stock")[-1]["action"],"resolved")
        bad=copy.deepcopy(r);bad.update(id="r3",observed=T+3);operations.ingest(self.engine,bad,T+3)
        self.assertEqual(self.rules(T+3)["ops_negative_stock"]["state"],"open")
        self.assertEqual(self.engine.history("ops_negative_stock:stock:acct:stock")[-1]["action"],"reopened")
    def test_clock_regression_cannot_reopen_or_clear_newer_status(self):
        healthy=self.record("stock","stock",{"on_hand":0,"negative_stock_prohibited":True})
        operations.ingest(self.engine,healthy,T)
        late=self.record("stock","stock",{"on_hand":-2,"negative_stock_prohibited":True},T+1,id="late")
        operations.ingest(self.engine,late,T+1)
        self.assertEqual(self.rules(T+1)["ops_negative_stock"]["state"],"open")
        self.assertEqual(self.rules(T)["ops_negative_stock"]["state"],"open")
    def test_stalled_requires_real_progress_not_revised_threshold(self):
        r=self.record("run","workflow_run",{"run_status":"running","last_progress":T-100,"max_idle_seconds":30})
        operations.ingest(self.engine,r,T);self.assertEqual(self.rules()["ops_workflow_stalled"]["state"],"open")
        r.update(id="r2",observed=T+1);r["facts"]["max_idle_seconds"]=1000
        operations.ingest(self.engine,r,T+1);self.assertEqual(self.rules(T+1)["ops_workflow_stalled"]["state"],"open")
        r.update(id="r3",observed=T+2);r["facts"]["last_progress"]=T+2
        operations.ingest(self.engine,r,T+2);self.assertEqual(self.rules(T+2)["ops_workflow_stalled"]["state"],"resolved")
    def test_account_isolation_atomic_batch_and_invalid_values(self):
        a=self.record("stock","stock",{"on_hand":-2,"negative_stock_prohibited":True})
        b=self.record("stock","stock",{"on_hand":5,"negative_stock_prohibited":True},id="b",account="other")
        bad=copy.deepcopy(b);bad["facts"]["on_hand"]=True
        with self.assertRaises(ValueError):operations.ingest_many(self.engine,[a,bad],T)
        self.assertEqual(self.engine.scan(T)["operations"],[])
        self.assertEqual(operations.ingest_many(self.engine,[a,b],T),[True,True])
        self.assertEqual(len(self.engine.scan(T)["incidents"]),1)
        self.assertEqual(self.engine.scan(T)["incidents"][0]["ref"],"stock:acct:stock")
        c=copy.deepcopy(b);c.update(id="c",observed=T+1);c["facts"]["on_hand"]=-5
        conflict=copy.deepcopy(a);conflict["facts"]["on_hand"]=-99
        with self.assertRaises(ValueError):operations.ingest_many(self.engine,[c,conflict],T+1)
        self.assertEqual(len(self.engine.scan(T+1)["incidents"]),1)
    def test_schema_negative_cases(self):
        r=self.record("x","vendor_payment",{"approval_required":True,"issued_at":T+1,"approved_at":0})
        with self.assertRaises(ValueError):operations.ingest(self.engine,r,T)
        r=self.record("x","vendor_bill_group",{"active_document_ids":["one","one"]})
        with self.assertRaises(ValueError):operations.ingest(self.engine,r,T)
        r=self.record("x","stock",{"on_hand":-2,"negative_stock_prohibited":True})
        for mutant in ({**r,"observed":T+1},{**r,"complete":"true"},{**r,"entity":"../secret"},{**r,"extra":"sensitive"},
                       {**r,"facts":{"raw_customer":"no"},"evidence":{"raw_customer":"r"}}):
            with self.subTest(mutant=mutant),self.assertRaises(ValueError):operations.ingest(self.engine,mutant,T)
    def test_incomplete_snapshot_no_detection(self):
        r=self.record("stock","stock",{"on_hand":-2,"negative_stock_prohibited":True},complete=False)
        operations.ingest(self.engine,r,T);self.assertEqual(self.rules(),{})
    def test_operation_http_integrated(self):
        key="a"*32;server,stop=make_server(self.engine,0,False,key=key)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        base=f"http://127.0.0.1:{server.server_port}"
        try:
            token=re.search(r'const token="([^"]+)"',urlopen(base).read().decode())[1]
            def post(path,data,headers):
                req=Request(base+path,data=json.dumps(data).encode(),headers={"Content-Type":"application/json",**headers})
                with urlopen(req) as response:return response.status,json.load(response)
            r=self.record("stock","stock",{"on_hand":-2,"negative_stock_prohibited":True},at=int(time.time()))
            with self.assertRaises(HTTPError) as e:post("/api/operations",r,{})
            self.assertEqual(e.exception.code,401)
            self.assertEqual(post("/api/operations",r,{"X-API-Key":key})[0],201)
            self.assertEqual(post("/api/operations",r,{"X-API-Key":key})[0],200)
            with urlopen(Request(base+"/api/operations",headers={"X-UI-Token":token})) as response:
                self.assertEqual(json.load(response)["operations"][0]["matched_rules"],1)
            with self.assertRaises(HTTPError) as e:post("/api/demo/operations",{},{"X-UI-Token":token})
            self.assertEqual(e.exception.code,404)
            inc=self.engine.scan()["incidents"][0];self.assertEqual(Investigator(self.engine).run_once(),1)
            self.assertTrue(Investigator(self.engine).latest(inc["id"])["report"]["hypotheses"])
        finally:stop.set();server.shutdown();server.server_close();thread.join()

# One named test per scenario, independent expected rule and corrected observation.
def rule_test(case):
    key,kind,bad,fix=case
    def test(self):
        incomplete=self.record(key,kind,bad,T-1,id="incomplete",complete=False)
        self.assertTrue(operations.ingest(self.engine,incomplete,T))
        self.assertNotIn(key,self.rules())
        open_rec=self.record(key,kind,bad)
        self.assertTrue(operations.ingest(self.engine,open_rec,T))
        self.assertEqual(self.rules()[key]["state"],"open")
        inc=self.rules()[key]
        self.assertEqual(self.engine.evidence(inc["id"])[-1]["data"]["facts"],bad)
        self.assertFalse(operations.ingest(self.engine,open_rec,T))
        self.assertEqual(self.engine.disposition(inc["id"])["outcome"],None)
        corrected={**bad,**fix}
        missing=self.record(key,kind,{},T+1,id="missing")
        operations.ingest(self.engine,missing,T+1)
        self.assertEqual(self.rules(T+1)[key]["state"],"open")
        r=self.record(key,kind,corrected,T+2,id="fixed")
        operations.ingest(self.engine,r,T+2)
        self.assertEqual(self.rules(T+2)[key]["state"],"resolved")
        self.assertEqual(self.engine.history(inc["id"])[-1]["action"],"resolved")
        # A healthy scope observed first must not create this incident.
        r=self.record(key,kind,corrected,T+2,id="healthy",account="healthy")
        operations.ingest(self.engine,r,T+2)
        self.assertEqual(len([i for i in self.engine.scan(T+2)["incidents"] if i["rule"]==key]),1)
    return test
for case in cases(T):
    setattr(OperationsTests,"test_rule_"+case[0],rule_test(case))
