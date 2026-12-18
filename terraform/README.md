# ECS Fargate environments

Ephemeral deployments of a specific commit, plus long-lived environments such as
staging. The load balancer, cluster and bastion are shared.

```
terraform/shared/       long-lived: load balancer, cluster, bastion, IAM, secrets
terraform/ephemeral/    one workspace per commit: database, service, target group,
                        listener
terraform/environment/  one state per long-lived environment: autoscaled service,
                        migration task; uses an existing database
terraform/modules/api/  the API service, target group and listener, used by both
```

Split so that destroying a deployment cannot take the shared infrastructure with
it. The env stack finds shared resources by name (`var.shared_prefix`).

Both deployment stacks run the API through `modules/api`, so a container change
lands in both. What differs between them is a module input: task count and
autoscaling, how long retiring tasks drain, and whether a task migrates its
database as it starts.

Day to day, use the **Ephemeral Environment** workflow rather than running Terraform
directly; it takes a commit SHA and a create/destroy action.

## Reaching an environment

Deployments share one load balancer and are separated by port, derived from the
workspace name so it is stable across applies:

```
http://<shared-alb-dns>:<port>     # terraform -chdir=terraform/ephemeral output api_base_url
```

**HTTP, not HTTPS.** TLS needs either a domain we control or a CloudFront
distribution per deployment. Revisit if these stop being short-lived.

Long-lived environments are not reachable this way. Their ports (staging:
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
            LANGFUSE_PUBLIC_KEY LANGFUSE_SECRET_KEY; do
  aws ssm put-parameter --type SecureString \
    --name "/horizon-ephemeral/$name" --value "..."
done
```

`DATABASE_URL` is built by Terraform, since it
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

- Each deployment restores its own database instance from the snapshot, then
  migrates it. Commits older than the snapshot cannot run; rebuild it to move
  that floor.
- **Every deployment is a real RDS instance**, roughly $1.50/day. Destroy the ones
  you're finished with; `docs/deployment-database.md` has a query for finding
  orphans. A scheduled sweep would be a sensible addition.
- Databases are private; reach one through the bastion via SSM port forwarding.
  Requires the Session Manager plugin locally.
- Set `desired_count = 0` to park a deployment without destroying it.
- **Encryption at rest is off**, inherited from the snapshot. To enable it, copy
  the snapshot with a KMS key (`aws rds copy-db-snapshot --kms-key-id <key>`) and
  point `EPHEMERAL_SEED_SNAPSHOT_ID` at the copy.

## Long-lived environments

`terraform/environment` with `vars/<name>.tfvars` and `vars/backend-<name>.tfvars`.
Deploy with that environment's workflow (e.g. **Deploy Staging**): it takes a
commit SHA, runs migrations with the new image as a one-off task, then rolls the
service. A manual run defaults to a dry run.

The database is not managed here. Before the first deploy, write its connection
string:

```bash
aws ssm put-parameter --type SecureString \
  --name "/horizon-ephemeral/<name>/DATABASE_URL" \
  --value "postgresql+asyncpg://<user>:<password>@<host>/<database>"
```

Secrets come from the same `/horizon-ephemeral/<NAME>` parameters as ephemeral
deployments; `secret_env_names` in `terraform/environment/variables.tf` lists the
ones it reads, which includes `OPENROUTER_API_KEY` and `MAPBOX_API_TOKEN`. Write
any that are missing before deploying, or the tasks cannot start.

Scheduled jobs such as the daily Langfuse trace ingest are not here: EKS still
runs them against the shared database.

### Moving staging onto `modules/api` (once)

The deploy workflow applies with `-target`, which Terraform refuses while
`moved` blocks are pending. Move the state once by hand before the first deploy
of this change:

```bash
cd terraform/environment
terraform init -backend-config=vars/backend-staging.tfvars
terraform state mv module.api module.app.module.service
terraform state mv aws_lb_target_group.api module.app.aws_lb_target_group.api
terraform state mv aws_lb_listener.api module.app.aws_lb_listener.api
```

The `moved` blocks in `service.tf` then do nothing. They stay so that skipping
this step fails the deploy with an error instead of recreating the service.
