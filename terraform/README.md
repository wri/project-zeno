# ECS Fargate environments

Ephemeral deployments of a specific commit, plus persistent environments such as
staging. The load balancer, cluster and bastion are shared.

```
terraform/shared/      long-lived: load balancer, cluster, bastion, IAM, secrets
terraform/deployment/  one API deployment: service, target group, listener,
                       security group, and an ephemeral deployment's database
```

Split so that destroying a deployment cannot take the shared infrastructure with
it. The deployment stack finds shared resources by name (`var.shared_prefix`).

Both kinds of deployment use `terraform/deployment`; variables decide which:

| | Ephemeral | Persistent (e.g. staging) |
|---|---|---|
| Variables | defaults, plus `seed_snapshot_id` and `db_password` | `vars/<name>.tfvars` |
| State | `vars/backend-ephemeral.tfvars`, one workspace per commit | `vars/backend-<name>.tfvars` |
| Name | the workspace, i.e. the commit SHA | `environment` |
| Database | its own, restored from the reference snapshot | an existing one (`db_security_group_id`) |
| Tasks | one | autoscaled |
| Retiring tasks drain for | 5 seconds | long enough for streamed chats |

Every task runs the database migrations before it serves. Tasks that start
together take turns on a Postgres advisory lock (`db/alembic/env.py`), so only
the first changes the schema.

Locally, switching between the two backends needs `terraform init -reconfigure`.

Day to day, use the **Ephemeral Environment** workflow rather than running Terraform
directly; it takes a commit SHA and a create/destroy action.

## Reaching an environment

Deployments share one load balancer and are separated by port, derived from the
workspace name so it is stable across applies:

```
http://<shared-alb-dns>:<port>     # terraform -chdir=terraform/deployment output api_base_url
```

**HTTP, not HTTPS.** TLS needs either a domain we control or a CloudFront
distribution per deployment. Revisit if these stop being short-lived.

Persistent environments are not reachable this way. Their ports (staging:
31000) only accept the VPC's NAT gateway, which is where the EKS ingress proxy
connects from, because that traffic carries users' tokens over plain HTTP. Reach
staging on ECS through the proxy instead:

```bash
curl -H "X-Backend: ecs" https://api.staging.globalnaturewatch.org/openapi.json
```

## First-time setup

### 1. Secrets

Written once, out of band. Terraform references them by ARN, so the values never
enter state.

```bash
for name in GOOGLE_API_KEY ANTHROPIC_API_KEY WRI_BEARER_TOKEN \
            LANGFUSE_PUBLIC_KEY LANGFUSE_SECRET_KEY \
            OPENROUTER_API_KEY MAPBOX_API_TOKEN; do
  aws ssm put-parameter --type SecureString \
    --name "/horizon-ephemeral/$name" --value "..."
done
```

An ephemeral deployment's `DATABASE_URL` is built by Terraform, since it
depends on the RDS endpoint.

### 2. Shared stack

```bash
cd terraform/shared
terraform init -backend-config=vars/backend-shared.tfvars
terraform apply
```

### 3. Reference snapshot

Deployments restore their database from a snapshot holding the reference data.
Set its id as the `EPHEMERAL_SEED_SNAPSHOT_ID` repository variable. See
**`docs/deployment-database.md`** for rebuilding it.

## Notes

- Each ephemeral deployment restores its own database instance from the
  snapshot, then migrates it. Commits older than the snapshot cannot run; rebuild it to move
  that floor.
- **Every ephemeral deployment is a real RDS instance**, roughly $1.50/day. Destroy the ones
  you're finished with; `docs/deployment-database.md` has a query for finding
  orphans. A scheduled sweep would be a sensible addition.
- Databases are private; reach one through the bastion via SSM port forwarding.
  Requires the Session Manager plugin locally.
- Set `desired_count = 0` to park a deployment without destroying it.
- **Encryption at rest is off**, inherited from the snapshot. To enable it, copy
  the snapshot with a KMS key (`aws rds copy-db-snapshot --kms-key-id <key>`) and
  point `EPHEMERAL_SEED_SNAPSHOT_ID` at the copy.

## Persistent environments

`terraform/deployment` with `vars/<name>.tfvars` and `vars/backend-<name>.tfvars`.
Deploy with that environment's workflow (e.g. **Deploy Staging**): it takes a
commit SHA on `main` and rolls the service; the new tasks migrate as they start.
A manual run defaults to a dry run.

The database is not managed here. Before the first deploy, write its connection
string:

```bash
aws ssm put-parameter --type SecureString \
  --name "/horizon-ephemeral/<name>/DATABASE_URL" \
  --value "postgresql+asyncpg://<user>:<password>@<host>/<database>"
```

Other secrets come from the same `/horizon-ephemeral/<NAME>` parameters as
ephemeral deployments (`secret_env_names`).

Only one deployment should migrate a given database. Before a persistent
environment takes over a database that something else also deploys to, stop
the other one migrating it.
