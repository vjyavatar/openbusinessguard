"""Discover the exact supported detection rules, without starting a server."""
import argparse
import json
from .engine import RULES
from .ops_rules import RULES as OP_RULES

# Groups describe input evidence, not claims of integration certification.
GROUPS={
    "commerce": ("missing_order","duplicate_payment","amount_mismatch","payment_total_mismatch","fulfilment_delay","cancelled_paid","missing_prepaid_payment"),
    "refunds": ("refund_without_payment","refund_integrity"),
    "settlement": tuple(k for k in RULES if k.startswith("settlement_")),
}

GROUPS={k:list(v) for k,v in GROUPS.items()}
for rule in OP_RULES.values():
    GROUPS.setdefault(rule.domain,[]).append(rule.key)

def catalog(query=""):
    rows=[{"rule":key,"category":category,"title":RULES[key][0],"severity":RULES[key][1],"next_check":RULES[key][2]}
          for category,keys in GROUPS.items() for key in keys]
    q=query.casefold()
    return [r for r in rows if q in " ".join(r.values()).casefold()]

def main(argv=None):
    p=argparse.ArgumentParser(description="List deterministic business detection rules")
    p.add_argument("--search",default="",help="Filter by rule, category, title or next check")
    p.add_argument("--json",action="store_true")
    a=p.parse_args(argv); rows=catalog(a.search)
    if a.json:print(json.dumps({"count":len(rows),"total_rules":len(RULES),"rules":rows},indent=2))
    else:
        print(f"{len(rows)} of {len(RULES)} business detection rules (trusted observed data required)")
        for r in rows:print(f"[{r['category']}] {r['title']} ({r['rule']}, {r['severity']})")
