# Terraform

`dev/` describes the dev project as built by hand in Phases 1–9 and adopts
it with `import` blocks: 62 resources imported on 2026-12-14, plus 13 for
the Phase 10 deploy identity (`cicd.tf`), with nothing created or deleted.
Only `dev` exists; a `prod` root would be a copy with its own project,
state prefix and variables. Design and trade-offs:
`architecture/adr/0009-terraform-import-and-cicd.md`.

## Bootstrap (by hand, not managed here)

1. State bucket `PROJECT_ID-tfstate` (Console → Cloud Storage → Create):
   region `us-central1`, Standard, uniform access, public access prevention
   enforced, object versioning on (keep 5 newer versions, delete noncurrent
   after 7 days), soft delete 7 days. Access is through the legacy project
   roles only, which only the owner holds. State can hold sensitive values;
   do not grant project Viewer casually.
2. `cp backend.example.hcl backend.hcl` and `cp dev.example.tfvars
   dev.tfvars`, fill in real values. Both files are gitignored.

## Commands

```bash
cd infrastructure/terraform/dev
terraform fmt -check -recursive
terraform init -backend-config=backend.hcl
terraform validate
terraform plan -var-file=dev.tfvars -out=tfplan
terraform show tfplan        # review: no create, replace or destroy
# owner only, after review:
# terraform apply tfplan
```

After the import apply, `terraform plan -var-file=dev.tfvars` should report
no changes. Never commit `tfplan`, state, `backend.hcl` or `dev.tfvars`.

## Ownership rules

- Every data-holding or identity resource has `deletion_policy = "PREVENT"`:
  a plan that would delete one fails.
- IAM is non-authoritative (`*_iam_member`) except BigQuery dataset access
  lists, which hold the complete ACL including the authorized view.
- Cloud Run images and client fields are ignored: deploys change images,
  Terraform owns everything else (env vars, scaling, identity, ingress).
- API Gateway configs are immutable: a changed `api/openapi.yaml` needs a new
  config ID.

## Managed by hand

| Resource | Why |
|---|---|
| Project, billing link, budget | Billing-account permissions; owner decision |
| Enabled APIs | Enabled once in Phase 1; disabling from Terraform is risky |
| Identity Platform config, users, browser API key | Users and keys hold personal data and credentials |
| State bucket | Bootstrap; must exist before `init` |
| Table data, vectors, Firestore documents | Written by the ingestion pipeline and the app |
| Eventarc's Pub/Sub topic and subscription | Created and owned by the trigger; the subscription's 600 s ack deadline was set by hand and must be re-set if the trigger is recreated |
| GitHub repository variables and Actions settings | Set in GitHub (Settings → Secrets and variables → Actions → Variables): `GCP_PROJECT_ID`, `GCP_REGION`, `WIF_PROVIDER`, `DEPLOYER_SA`, `GATEWAY_HOST`; no secrets |
| Default and Firebase service accounts | Google-managed |
