# Security

## Reporting a vulnerability

Report privately through GitHub's security advisories
(**Security → Advisories → Report a vulnerability**), not as a public issue.

## Secrets

This repository contains **no** credentials, and must not start containing
any.

- `.env` holds live Azure keys and the database password. It is gitignored.
  Never commit it, never `git add -f` it, and never paste its contents into
  an issue or PR. `.env.example` is the template and carries placeholders
  only.
- Terraform state contains secrets in plaintext. Both `terraform/.gitignore`
  and the root `.gitignore` exclude `*.tfstate*` and `.terraform/`. The
  bootstrap directory holds **local** state on disk — keep it out of the
  repository and off shared machines.
- The CI/CD identity uses **OIDC federation**, so there is no long-lived
  Azure credential in GitHub at all. The `AZURE_CLIENT_ID` /
  `AZURE_TENANT_ID` / `AZURE_SUBSCRIPTION_ID` values are identifiers, not
  secrets, which is why they are repository *variables* rather than secrets.

**If a credential is ever committed, rotate it.** Rewriting history does not
help once the commit has been pushed — assume anything that reached GitHub
was captured. Rotation steps are in
[docs/runbook.md](docs/runbook.md#rotate-a-credential).

Enable **secret scanning** and **push protection** on this repository
(Settings → Code security). They are the cheapest control here by a wide
margin.

## Production posture

The deployed app authenticates to Azure AI Vision, Document Intelligence, and
Blob Storage with **Managed Identity** (`DefaultAzureCredential`), not keys —
`AZURE_VISION_KEY` and `AZURE_DOCUMENT_INTELLIGENCE_KEY` are left unset in
production and the Storage client uses `AZURE_STORAGE_ACCOUNT_URL`. Postgres,
Blob Storage, Key Vault, and the container registry sit behind private
endpoints inside a VNet.

Known weaknesses, tracked in
[docs/runbook.md](docs/runbook.md#known-gaps):

- Dependency versions are ranges, not a lockfile, so builds are not
  reproducible.
- ACR public network access is enabled so that `az acr build` works from a
  GitHub-hosted runner. A VNet-injected ACR Tasks agent pool would remove
  the exposure.
- There is no authentication in front of the app itself. Do not put real
  customer data in a deployment that is reachable from the internet until
  there is.
