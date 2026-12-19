# Automated releases and public registries

Each new version on main gets the Python test matrix, five isolated fault scenarios, packaging, and mandatory rendered dashboard browser QA. The existing QA workflow publishes an immutable GitHub developer prerelease. A distinct Publish registries workflow runs after QA succeeds for a push to main from this repository. It checks that the tested commit is the same commit as the release tag. Old versions are not republished from changed source.

## One-time PyPI project owner authorization

An authenticated PyPI account must configure a pending Trusted Publisher at https://pypi.org/manage/account/publishing/ for the first release:

| Field | Value |
|---|---|
| PyPI project | openbusinessguard |
| GitHub owner | vjyavatar |
| GitHub repository | openbusinessguard |
| Workflow filename | publish.yml |
| Environment | pypi |

For an already-owned project, configure its project-level Trusted Publisher instead. Do not authorize a different repository or owner. Do not put API tokens in the repository. The GitHub environment should be restricted to main. Refer to https://docs.pypi.org/trusted-publishers/creating-a-project-through-oidc/ for current account instructions.

After authorization, retry the failed registry workflow jobs from the GitHub Actions page. Future version increments trigger the same workflow automatically. PyPI publication is not considered verified until both distribution hashes match the public JSON API. MCP publication follows that verification and uses the GitHub OIDC identity.

The version in pyproject.toml, obg/__init__.py, README.md, the UI, and server.json must match. Registry metadata identifies the read-only MCP interface. The standard Python install now includes the official MCP SDK. Before starting MCP, choose an explicit protected SQLite path; no financial actions are available via MCP.

## Quality and adoption

This is a developer preview. SDK and signed fixture tests do not establish real merchant connectivity. Registry publication does not certify system security or real-world outcomes. Measure organic installs and active adoption without manufactured download traffic. Prioritize independent merchant pilots and reliability improvements before broad promotion.
