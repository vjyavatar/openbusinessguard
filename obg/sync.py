"""Read-only SQLite source connector for documented append-only business event ledgers."""
import argparse,json,sqlite3,uuid
from pathlib import Path
from contextlib import closing
from .sdk import Client

def sync_source(path,client,source):
    # Source must provide a complete append-only view for this source; no arbitrary SQL.
    uri=Path(path).resolve().as_uri()+"?mode=ro"
    with closing(sqlite3.connect(uri,uri=True)) as db:
        db.row_factory=sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        count=0
        for row in db.execute("SELECT id,kind,source,ref,object_id,amount,currency,occurred FROM obg_events WHERE source=? ORDER BY occurred,id",(source,)):
            d=dict(row)
            if d["kind"]=="source.heartbeat":raise ValueError("Source ledger must not supply synthetic heartbeats")
            event={k:v for k,v in d.items() if v is not None}
            client.send(event);count+=1
    # Emit heartbeat only after successful full replay, including authenticated acceptance.
    client.heartbeat(source)
    return count

def main(argv=None):
    import os
    p=argparse.ArgumentParser(description="Synchronize a trusted complete SQLite event source")
    p.add_argument("--source-db",required=True);p.add_argument("--source",required=True,choices=["payments","orders"]);p.add_argument("--port",type=int,default=8787)
    a=p.parse_args(argv)
    count=sync_source(a.source_db,Client(os.environ.get("OBG_API_KEY"),a.port),a.source)
    print(json.dumps({"accepted_or_replayed":count,"heartbeat":"sent","source":a.source}))

if __name__=="__main__":main()
