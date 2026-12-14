# ADR 0009: Terraform by import, credential-free CI, manual WIF deploy

Status: **accepted** (Phase 10, 2026-12-14)

## Context

Phases 1–9 built the dev project by hand in the Console: six service
accounts and their grants, four BigQuery datasets with an authorized view,
three Firestore databases, the Agent Retrieval collection, four Cloud Run
services, Eventarc, API Gateway and monitoring. The project must become
reproducible without recreating any of it (data, vectors and users live
there), and changes must stop being made by hand. The Agent Starter Pack
scaffold in `deployment/terraform/` and `.github/workflows/` assumed a
fresh project, created its own identities and buckets, and deployed with a
staging/prod pair that does not exist. Installed versions: Terraform 1.17.3,
providers `google` and `google-beta` 8.12.0. The repository is private on
GitHub Free.

## Decision

- **Import, not recreate.** `infrastructure/terraform/dev/` describes the
  existing resources and adopts them with `import` blocks (75 resources:
  62 in the first apply, 13 for the deploy identity). The first plan was
  bootstrapped with `-generate-config-out`, then rewritten by hand.
  Both applies created and destroyed nothing; the owner ran them from a
  reviewed saved plan.
- **Remote state** in a hand-made GCS bucket (`backend "gcs" {}` with a
  gitignored `backend.hcl`): uniform access, public access prevention,
  versioning (5 newer versions, 7 days noncurrent), 7-day soft delete,
  native state locking.
- **Guard rails in the config:** `deletion_policy = "PREVENT"` on every
  data and identity resource; non-authoritative `*_iam_member` everywhere
  except BigQuery dataset access lists, which hold the full ACL including
  the authorized view; Cloud Run ignores image and client fields so deploys
  do not fight Terraform; the API Gateway config ignores `gateway_config`
  (not returned by the API) to avoid a forced replacement.
- **CI with no cloud credentials** (`ci.yaml`, every push and pull request
  to `main`): `uv sync --locked`, ruff, unit tests, Firestore emulator
  tests, frontend lint/typecheck/build, `terraform fmt` and `validate`
  without a backend. `permissions: contents: read`; checkout does not keep
  the token. Pull requests from forks get nothing worth stealing.
- **Manual deploy through Workload Identity Federation** (`deploy.yaml`,
  `workflow_dispatch` only). Reruns CI, then authenticates as
  `civic-deployer` with a short-lived token, builds one image tagged
  `git-<sha12>`, deploys it to each service by digest, checks that the new
  revision serves 100 % and that services and gateway still refuse
  unauthenticated calls, and moves traffic back to the previous revisions if
  any step fails.
- **Who can get a token:** the provider's attribute condition requires
  this repository's and owner's numeric IDs, `ref == refs/heads/main`,
  `event_name == workflow_dispatch` and `workflow_ref` equal to
  `deploy.yaml` on main. `workloadIdentityUser` is granted only to the
  repository-ID principal set. `civic-deployer` has no project roles and no
  keys: `run.developer` on the four services, `serviceAccountUser` on the
  four runtime accounts, `artifactregistry.writer` on `civic-images`.
- **Configuration as repository variables**, not secrets: project ID,
  region, provider name, deployer email and gateway host. The repository
  has no secrets.
- **Every action pinned to a full commit SHA** (version in a comment).
- The scaffold's Terraform and workflows are deleted.

## Alternatives

- **Recreate in a clean project with the scaffold Terraform:** rejected;
  it would duplicate identities, lose Firestore data and vectors, and
  re-run ingestion and embeddings for no benefit.
- **Service account JSON key in a GitHub secret:** rejected; a long-lived
  credential that works from anywhere. WIF tokens last an hour and only a
  matching workflow run can mint one.
- **Cloud Build triggers for builds:** not needed for one image; building
  on the GitHub runner keeps one pipeline and avoids granting Cloud Build
  extra roles. Revisit if builds need private networking.
- **Deploy on every push to main:** rejected for the lab; each deploy
  costs cold starts and image storage, and a human decides when to ship.
- **GitHub environment with required reviewers:** not available for
  private repositories on GitHub Free; the WIF condition and the repository's
  single writer are the gate instead.
- **Terraform owning images:** rejected; every deploy would show as drift.
  Terraform owns configuration, the pipeline owns images.

## Consequences

- `terraform plan` reports no changes after both applies and after the
  first pipeline deploy (2026-12-14), so env vars, scaling, identity and IAM
  now change only through reviewed plans.
- First deploy (run on `main` at `2eeb915`): new revisions on all four
  services from one digest, smoke test passed, rollback skipped. Audit logs
  show only `civic-deployer` updating services.
- The keyless sign-in itself is not visible in audit logs: STS and IAM
  Credentials token exchanges are Data Access logs, which are off.
- `firebase-adminsdk-fbsvc` holds project-level Token Creator (added by
  Firebase), so it could mint tokens for `civic-deployer` without passing
  the WIF condition. It has no user-managed keys; owner review pending.
- No branch protection or required reviewers (plan limit); anyone with
  write access can dispatch the deploy. Only the owner has write access.
- The pipeline does not run the critical eval; the owner runs
  `scripts/eval_cases.py` after a deploy that changes behaviour.
- Each deploy adds an image that the cleanup policy cannot delete
  (immutable tags); old tags need manual deletion.
- The `import` blocks are no-ops now and can be removed in a later change.
- Still by hand: project, billing and budget, API enablement, Identity
  Platform, the state bucket, data, Eventarc's Pub/Sub subscription (its
  600 s ack deadline must be re-set if the trigger is recreated).
