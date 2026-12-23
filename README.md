# CloudOps MCP

[![CI](https://github.com/oscarmarkiewicz-aws/cloudops-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/oscarmarkiewicz-aws/cloudops-mcp/actions/workflows/ci.yml)

Read-only **MCP (Model Context Protocol)** server that lets an MCP client such as Claude Code or Claude Desktop inspect one AWS account in plain language: forgotten cost-generating resources, month-to-date costs by service, active CloudWatch alarms, a resource inventory and basic security checks.
Built with **Python** and the official MCP Python SDK, **boto3**, **Terraform** and **IAM** (a dedicated read-only role). The server runs locally over stdio.

> **Read-only:** no tool can create, change or delete anything in AWS. The role it uses has only `Describe`, `List` and `Get` permissions.

---

## Tools

| # | Tool | What it answers | AWS APIs used |
| --- | --- | --- | --- |
| 1 | `find_idle_resources` | What is costing money for nothing? Unattached EBS volumes, old snapshots, stopped EC2 instances, unassociated Elastic IPs, NAT Gateways, log groups without retention, untagged resources, each with a short "why it costs money" | `ec2:DescribeVolumes`, `DescribeSnapshots`, `DescribeInstances`, `DescribeAddresses`, `DescribeNatGateways`, `DescribeRegions`, `logs:DescribeLogGroups` |
| 2 | `get_cost_summary` | How much did each service cost month to date or in the last N days? | `ce:GetCostAndUsage` (USD 0.01 per request) |
| 3 | `list_active_alarms` | Which CloudWatch alarms are in ALARM, on which metric and threshold, and since when? | `cloudwatch:DescribeAlarms` |
| 4 | `get_resource_inventory` | What runs in the account? EC2 by state, EBS, RDS, Lambda, ECS, load balancers, NAT Gateways, S3 buckets | `ec2:DescribeInstances`, `DescribeVolumes`, `DescribeNatGateways`, `rds:DescribeDBInstances`, `lambda:ListFunctions`, `ecs:ListClusters`, `elasticloadbalancing:DescribeLoadBalancers`, `s3:ListAllMyBuckets` |
| 5 | `check_security_basics` | Root MFA, IAM users without MFA, access keys older than 90 days, S3 buckets without Block Public Access, security groups open to the internet on ports other than 80/443 | `iam:GetAccountSummary`, `ListUsers`, `ListMFADevices`, `ListAccessKeys`, `s3:GetBucketPublicAccessBlock`, `GetAccountPublicAccessBlock`, `ec2:DescribeSecurityGroups`, `sts:GetCallerIdentity` (needs no permission) |

Tools 1, 3, 4 and 5 take `region` (`eu-west-3` by default, or `all` for every enabled region). The checks in tool 1 come from [aws-cost-hygiene](https://github.com/oscarmarkiewicz-aws/aws-cost-hygiene).

---

## Architecture

```text
MCP client (Claude Code / Claude Desktop) → stdio → cloudops-mcp (Python, boto3) → assumed role cloudops-mcp-readonly → AWS read-only APIs
```

---

## How it works

1. The MCP client starts `cloudops-mcp` as a local process and talks to it over stdio.
2. On start the client lists the tools. Their names, docstrings and typed parameters become the tool descriptions the model sees.
3. When the model calls a tool, the server creates boto3 clients from the `cloudops-mcp` profile. The profile assumes the read-only IAM role for at most 1 hour, and botocore refreshes the credentials.
4. The tool fetches all pages of each API call, runs its checks and returns compact JSON. Lists are capped at 50 items and the whole answer at 20,000 characters.
5. AWS errors (missing permission, Cost Explorer without data, unknown profile) come back as a short message with a hint, so the model can explain them instead of the server crashing. With `region=all`, one failing region is reported and skipped.

---

## Repository structure

```text
cloudops-mcp/
├── src/cloudops_mcp/
│   ├── server.py            # MCP server (stdio), registers the 5 tools
│   ├── aws.py               # boto3 session, regions, pagination, output limits, error messages
│   └── tools/               # idle.py, cost.py, alarms.py, inventory.py, security.py
├── tests/                   # pytest + moto, through an in-memory MCP client
├── infra/                   # Terraform: read-only IAM role and policy
├── examples/                # Claude Code, Claude Desktop and AWS profile examples
├── .github/workflows/ci.yml # ruff, mypy, pytest on Python 3.12 and 3.13
├── docs/screenshots/
├── pyproject.toml           # package and console script "cloudops-mcp"
├── .gitignore
└── README.md
```

---

## Configuration

| Variable | Default | Description |
| --- | --- | --- |
| `AWS_PROFILE` | `cloudops-mcp` | Profile that assumes the read-only role |
| `CLOUDOPS_DEFAULT_REGION` | `eu-west-3` | Region for regional calls when a tool gets no `region` |
| `CLOUDOPS_MAX_ITEMS` | `50` | Max items per list in a tool answer |
| `CLOUDOPS_MAX_OUTPUT_CHARS` | `20000` | Max size of one tool answer |

Client and profile examples, with placeholders only:

- [`examples/aws-config.example`](examples/aws-config.example): the `cloudops-mcp` profile for `~/.aws/config` (`role_arn`, `source_profile = default`, no credentials)
- [`examples/claude-code.md`](examples/claude-code.md): `claude mcp add` for project scope and a non-interactive run
- [`examples/mcp.json.example`](examples/mcp.json.example): the `.mcp.json` that command writes
- [`examples/claude_desktop_config.json`](examples/claude_desktop_config.json): Claude Desktop

---

## Deployment

#### Part 1 — MCP server, tools and tests

**What I did:** Wrote the server with the official MCP Python SDK and one module per tool group, reusing the seven checks from aws-cost-hygiene. Every tool is marked read-only and idempotent, has typed parameters with limits, and returns JSON. Tests run each tool through an in-memory MCP client against moto: a happy path, an empty account and an access-denied path.

| Setting | Value |
|---|---|
| Python | 3.12 (local), 3.12 and 3.13 in CI |
| MCP SDK | `mcp` 2.4.1, `MCPServer`, stdio transport |
| AWS SDK | `boto3` 1.45 |
| Tool annotations | `readOnlyHint`, `idempotentHint`, not destructive |
| Output limits | 50 items per list, 20,000 characters per answer, always valid JSON |
| Tests | 27 (pytest + moto 5.2), no real AWS calls |
| Lint / types | ruff, mypy |

![Pytest](docs/screenshots/cloudops-mcp-p1-pytest.png)

#### Part 2 — Read-only IAM role and AWS profile

**What I did:** Created the role in Terraform with a customer managed policy that lists exactly the API calls the tools make, applied a saved plan, added the `cloudops-mcp` profile to `~/.aws/config` and checked with `sts get-caller-identity` that the profile assumes the role. I chose an explicit list over the AWS managed `ReadOnlyAccess` policy, which also allows reading data such as S3 objects (`s3:Get*`) and DynamoDB items (`dynamodb:Get*`, `Scan`, `Query`) that the server never needs.

| Setting | Value |
|---|---|
| Path | `infra/` |
| Provider | `hashicorp/aws ~> 6.75` |
| Role | `cloudops-mcp-readonly` |
| Policy | `cloudops-mcp-readonly-policy`: 21 `Describe`/`List`/`Get` actions, no write actions |
| Trust | Own account, limited with `aws:PrincipalArn` to the identity that runs `terraform apply` |
| MFA condition | Not used: the server runs as a background process and cannot answer an MFA prompt |
| Max session duration | 1 hour |
| Backend | S3, key `cloudops-mcp/terraform.tfstate`, `use_lockfile = true`, `encrypt = true`, bucket name passed at `init` |
| Workflow | `plan -out tfplan` → `apply tfplan` |
| Tags | `Project = cloudops-mcp`, `ManagedBy = terraform` |
| Profile | `cloudops-mcp`: `role_arn`, `source_profile = default`, `region = eu-west-3` |

![IAM apply](docs/screenshots/cloudops-mcp-p2-iam-apply.png)

#### Part 3 — Test with MCP Inspector

**What I did:** Created two demo resources in eu-west-3 that cost money while idle: a 1 GiB gp3 EBS volume (unattached) and an Elastic IP (unassociated), both tagged `Project = cloudops-mcp-demo`. Then connected MCP Inspector to the server over stdio with `AWS_PROFILE=cloudops-mcp`, listed the tools and called `find_idle_resources` and `get_resource_inventory`. Both demo resources showed up with their "why" text.

| Setting | Value |
|---|---|
| Inspector | `@modelcontextprotocol/inspector` 2.20.0, web UI on `127.0.0.1` |
| Transport | stdio, `-e AWS_PROFILE=cloudops-mcp` |
| Demo resources | `vol-016a…` (1 GiB gp3), `eipalloc-0089…`, created 18:55 UTC |
| `find_idle_resources` | 2 findings: unattached volume, unassociated Elastic IP (3.9 s) |
| `get_resource_inventory` | 1 EBS volume (1 GiB, unattached), 1 Lambda function, 6 S3 buckets |

![Inspector tools](docs/screenshots/cloudops-mcp-p3-inspector-tools.png)

![Idle resources](docs/screenshots/cloudops-mcp-p3-inspector-idle.png)

#### Part 4 — Claude Code

**What I did:** Registered the server in Claude Code for this project only and ran one non-interactive prompt with only the cloudops MCP server loaded. The model called `find_idle_resources`, `get_cost_summary` and `get_resource_inventory`, ranked the Elastic IP first and the volume second, and left the cleanup to me because the tools are read-only. I also called `list_active_alarms` (no alarms in ALARM) and `check_security_basics` once.

| Setting | Value |
|---|---|
| Registration | `claude mcp add --scope project`, written to `.mcp.json` (in `.gitignore`, it contains a local path) |
| Run | `claude -p`, `--strict-mcp-config --mcp-config .mcp.json`, `--allowedTools "mcp__cloudops__*"` |
| Tools called | `find_idle_resources`, `get_cost_summary`, `get_resource_inventory` |
| Cost Explorer requests | 1 |
| `check_security_basics` | Ran once against my account; the findings are not published |

![Claude Code answer](docs/screenshots/cloudops-mcp-p4-claude-code-answer.png)

#### Part 5 — CI

**What I did:** Added a GitHub Actions workflow that runs ruff, mypy and pytest on every push and pull request, on Python 3.12 and 3.13. It has read-only repository permissions and no AWS access: all AWS calls in tests go to moto.

| Setting | Value |
|---|---|
| Workflow | `.github/workflows/ci.yml` |
| Triggers | `push`, `pull_request` |
| Permissions | `contents: read` |
| Actions | `actions/checkout@v7` (`persist-credentials: false`), `actions/setup-python@v7` with pip cache |
| Steps | install → ruff → mypy → pytest |
| AWS credentials | None |

![CI run](docs/screenshots/cloudops-mcp-p5-ci-run.png)

#### Part 6 — Cleanup

**What I did:** Deleted the demo volume and released the Elastic IP six minutes after creating them, checked with the AWS CLI that nothing tagged `cloudops-mcp-demo` was left, and ran `find_idle_resources` again: no findings. The IAM role and the profile stay, because they cost nothing and the server needs them.

- [x] Delete demo EBS volume `vol-016a…`
- [x] Release demo Elastic IP `eipalloc-0089…`
- [x] Checked with the AWS CLI: no volume or address tagged `Project = cloudops-mcp-demo`
- [x] `find_idle_resources`: 0 findings
- [x] Kept: role `cloudops-mcp-readonly`, policy `cloudops-mcp-readonly-policy`, profile `cloudops-mcp`
- [x] `.mcp.json` kept locally, not committed

![Cleanup](docs/screenshots/cloudops-mcp-p6-cleanup.png)

---

## Cost estimate

The demo volume and Elastic IP existed for about 6 minutes, well under 1 cent. The IAM role, policy and profile are free. Cost Explorer API requests are billed at USD 0.01 each; `get_cost_summary` makes one request per call (at most 5 when results are paginated), and the demo made 2. All other tools use free `Describe`/`List`/`Get` calls.

---

## Security

- **Read-only by design:** the server has no tool that writes, and the role it assumes has no write permissions. Even a model that asks for a change cannot make one.
- **Scoped role:** 21 explicit read actions instead of `ReadOnlyAccess`, so the server cannot read S3 objects, DynamoDB items or any other data the tools do not use.
- **Short sessions:** role sessions last at most 1 hour; only the identity that created the role can assume it.
- **No credentials in the repo:** the profile borrows credentials from `source_profile`; account IDs, ARNs and the state bucket name are not stored in files.
- **Output limits:** capped lists and answer size, so a large account cannot flood the model's context.
- **What the model sees:** resource IDs, `Name` tags, sizes, costs, alarm details, IAM user names and the last 4 characters of old access key IDs. It never sees credentials, secret values or object contents. The account ID is used for one call and not returned as a field, but it can appear inside resource names, for example in some S3 bucket names.

---

## Next steps

- **More checks** from aws-cost-hygiene v2: idle load balancers, old AMIs, stopped RDS instances
- **Multi-account** via AWS Organizations: assume the read-only role in each member account
- **HTTP transport with auth** (streamable HTTP and OAuth) to share the server with a team

---

## Summary

- **MCP server in Python:** five typed, read-only tools built with the official MCP Python SDK, usable from Claude Code, Claude Desktop or any MCP client.
- **boto3 with safe defaults:** pagination everywhere, per-region error handling, readable error messages and capped output.
- **Least-privilege IAM in Terraform:** a dedicated role with exactly the read actions the tools need, 1-hour sessions and remote state in S3.
- **Tested without AWS:** 27 pytest tests with moto through an in-memory MCP client, run by GitHub Actions on every push.

---

## License

MIT, see [`LICENSE`](LICENSE).
