import unittest
from unittest.mock import patch

from obg.ai_gateway import AIGateway, AIGatewayRouteError as GatewayRouteError


class GatewayPolicyTests(unittest.TestCase):
    def setUp(self):
        self.provider = patch("urllib.request.urlopen")
        self.call = self.provider.start()
        self.addCleanup(self.provider.stop)
        self.call.return_value.__enter__.return_value.read.return_value = b'{"response":"ok"}'

    def test_denial_precedes_transport_and_accounting(self):
        for enabled, model in [(False, "local"), (True, "other"), (True, "ollama:local"),
                               (True, ""), (True, "ollama: ")]:
            with self.subTest(enabled=enabled, model=model):
                gateway = AIGateway(allow_ollama=enabled, allowed_models=("local", "", "ollama: "))
                before = gateway.economics().copy()
                with self.assertRaises(GatewayRouteError):
                    gateway.invoke(model=model, prompt="synthetic")
                self.assertEqual(gateway.economics(), before)
                self.call.assert_not_called()

    def test_revocation_precedes_cache_lookup(self):
        for model in ("local", "ollama:local"):
            with self.subTest(model=model):
                self.call.reset_mock()
                gateway = AIGateway(allow_ollama=True, allowed_models=(model,), cost_per_1k_input_usd=1)
                self.assertGreater(gateway.invoke(model=model, prompt="example")["meta"]["cost_usd"], 0)
                self.assertEqual(gateway.invoke(model=model, prompt="example")["meta"]["cost_usd"], 0)
                gateway.allow_ollama = False
                with self.assertRaises(GatewayRouteError):
                    gateway.invoke(model=model, prompt="example")
                self.call.assert_called_once()

    def test_deterministic_fallback_stays_local(self):
        gateway = AIGateway(allowed_models=())
        self.assertEqual(gateway.invoke(prompt="example", deterministic_fn=str.upper)["text"], "EXAMPLE")
        self.call.assert_not_called()
