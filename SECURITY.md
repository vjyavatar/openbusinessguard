# Security policy

This pre-production release is intended for a single trusted business operator. Do not expose the control center, database, MCP stdio or ingestion endpoint publicly. A dedicated provider callback process is the only intended proxy surface.

Never commit secrets, raw payment details, full vendor webhook payloads or customer identifiers. Report vulnerabilities privately using GitHub private vulnerability reporting if enabled, or request a private reporting channel through the repository. Do not disclose credentials in issues.

Recovery requests are limited to an operator reconciliation ticket, not automatic financial mutations. Integrations must use its request ID as an idempotency key and verify the business state before taking action. An approved queue request is not authorization for refunds, charges, data deletion or order creation.

Provider payload verification is tested against constructed signed fixtures, not live provider acceptance; require independent security review, protected secret storage, HTTPS, rate limits, replay/backfill validation, monitoring, retention and tested backups before processing real records. SQLite storage is not encrypted or tamper-proof. A heartbeat proves receipt of a declared successful sync, not independent completeness. Never use the product for safety-critical or regulated processes without separate assurance.
