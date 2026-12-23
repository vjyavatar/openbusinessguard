import argparse,importlib.util,json,os,sys
def main(argv=None):
    argparse.ArgumentParser(description="Local capabilities and configuration check").parse_args(argv)
    print(json.dumps(dict(python=sys.version.split()[0],mcp_sdk=bool(importlib.util.find_spec("mcp")),
      local_model_configured=bool(os.environ.get("OBG_OLLAMA_MODEL")),stripe_gateway_configured=bool(os.environ.get("OBG_STRIPE_WEBHOOK_SECRET")),
      shopify_gateway_configured=bool(os.environ.get("OBG_SHOPIFY_WEBHOOK_SECRET") and os.environ.get("OBG_SHOPIFY_SHOP")),
      woo_read_configured=all(bool(os.environ.get(k)) for k in ("OBG_WOO_ORIGIN","OBG_WOO_READ_KEY","OBG_WOO_READ_SECRET")),
      xero_read_configured=all(bool(os.environ.get(k)) for k in ("OBG_XERO_TENANT_ID","OBG_XERO_READ_TOKEN")),
      ingestion_key_configured=len(os.environ.get("OBG_API_KEY",""))>=24,
      note="Configuration presence is not live provider verification"),indent=2))
