"""Normalize independently sourced posted bank credits from a reviewed CSV.

The manifest explicitly supplies coverage and stable payout mapping. No matching
by amount, no bank credentials, no automatic assumption that a file is complete.
"""
import argparse,csv,json,os,re,time
from pathlib import Path
from .settlement import validate,fields
from .sdk import Client

def bank_snapshot(csv_file,manifest,now=None):
    now=int(time.time()) if now is None else now
    fields(manifest,("id","provider","account","payout","currency","observed","bank_alias","covered_from","covered_through","complete"))
    path=Path(csv_file)
    if path.stat().st_size>4*1024*1024:raise ValueError("CSV exceeds 4 MiB")
    deposits=[]
    with path.open(encoding="utf-8-sig",newline="") as f:
        reader=csv.DictReader(f)
        columns=["id","currency","amount_minor","posted","payout_trace"]
        if reader.fieldnames!=columns:raise ValueError("CSV header must match normalized bank contract")
        for row in reader:
            if set(row)!=set(columns) or any(v is None for v in row.values()) or row["currency"]!=manifest["currency"]:
                raise ValueError("Invalid row or currency")
            if not re.fullmatch("[0-9]{1,13}",row["amount_minor"]) or not re.fullmatch("[0-9]{1,13}",row["posted"]):
                raise ValueError("Integer minor units and epoch seconds required")
            deposits.append(dict(id=row["id"],amount=int(row["amount_minor"]),posted=int(row["posted"]),payout_trace=row["payout_trace"]))
            if len(deposits)>10000:raise ValueError("Too many bank credits")
    record={k:manifest[k] for k in ("id","provider","account","payout","currency","observed")}
    record.update(stream="bank",data={**{k:manifest[k] for k in ("bank_alias","covered_from","covered_through","complete")},"deposits":deposits})
    validate(record,now)
    return record

def main(argv=None):
    p=argparse.ArgumentParser(description="Import reviewed independently sourced posted bank credits")
    p.add_argument("--csv",required=True);p.add_argument("--manifest",required=True);p.add_argument("--port",type=int,default=8787)
    a=p.parse_args(argv)
    try:
        path=Path(a.manifest)
        if path.stat().st_size>65536:raise ValueError("Manifest exceeds 64 KiB")
        r=bank_snapshot(a.csv,json.loads(path.read_text(encoding="utf-8")))
        result=Client(os.environ.get("OBG_API_KEY"),a.port).settlement(r)
        print(json.dumps(result))
    except Exception:p.exit(1,"Bank import failed. Check independent statement coverage, trace mapping, schema and local ingestion.\n")
