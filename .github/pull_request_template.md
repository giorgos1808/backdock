## What and why

<!-- What changes, and what problem it solves. Link any issue. -->

## How it was verified

<!-- What you actually ran, not what you intend to run. -->

- [ ] `pytest tests/unit`
- [ ] `pytest -m integration` (needs Postgres)
- [ ] `ruff check .`
- [ ] Exercised by hand against a real scan / the deployed app

## Checklist

- [ ] No credentials, keys, or connection strings in the diff — including in
      test fixtures and comments
- [ ] Schema change? Migration reviewed for the spurious `scans_search_idx`
      drop that autogenerate always proposes
      (see [docs/local-development.md](../docs/local-development.md#schema-changes))
- [ ] Schema change? Safe to deploy with the *previous* app version still
      serving — additive first, destructive in a later release
- [ ] Infra change? Terraform plan on this PR reviewed, and the blast radius
      of any replaced stateful resource understood
- [ ] Docs updated if behaviour, setup, or operations changed
