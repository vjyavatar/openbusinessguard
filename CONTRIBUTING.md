# Contributing

1. Fork or clone the source. Run `pip install -e '.[mcp]'`.
2. Add tests for both successful operations and fail-closed behavior. Run `python -m unittest discover -s tests -v` and `python -m obg resilience`.
3. For UI changes use `pip install playwright`, `playwright install chromium`, then `python qa/browser_smoke.py`.
4. Never add real provider secrets or customer data. Use synthetic event fixtures only in tests.
5. Explain dependencies, event schema changes and security boundary changes in the PR. Keep the core lightweight.
