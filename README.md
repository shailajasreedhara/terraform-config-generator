# Terraform configuration generator

Reviewing configuration changes for a multi-region service should not require editing the same variables in several workspace directories. This utility converts a JSON environment manifest into one `*.auto.tfvars.json` per region and workspace. Region overrides are explicit and the generated files are deterministic, making changes easy to review in Git.

## Run

Requires Python 3.11+ (standard library only).

```bash
python generator.py platform.json --workspace ecs --region us-east-2
python generator.py platform.json --out generated
python generator.py platform.json --check generated
python -m unittest discover -v
```

The sample produces six files: ECS, database and network settings for each of two regions. In the second region, the ECS desired count is overridden to 1. The generator rejects unrecognized fields, invalid Fargate sizing, overlapping subnets, and disabled database deletion protection in production. `--check` returns 3 when existing files differ; it never modifies them. Output mode refuses to overwrite an existing directory.

```mermaid
flowchart LR
  A[Manifest] --> B[Merge defaults and region overrides]
  B --> C[Validate inputs and policies]
  C --> D[Workspace tfvars files]
  D --> E[Review / plan]
```

## Terraform contract

The provider-free `contract-*.tf.example` files declare the variables expected by each workspace. For example, if Terraform is installed, try the ECS contract (no AWS provider/resources):

```bash
mkdir -p /tmp/ecs-contract
cp contract-ecs.tf.example /tmp/ecs-contract/variables.tf
terraform -chdir=/tmp/ecs-contract init
terraform -chdir=/tmp/ecs-contract plan -var-file="$PWD/generated/qa/us-east-2/ecs.auto.tfvars.json"
```

For a real Terraform Enterprise workspace, use the generated file corresponding to its environment, region and module contract. Do not put secrets in the manifest. The CLI uses JSON rather than YAML to keep the utility dependency-free; the format can be adapted if teams already maintain a YAML inventory.

## Boundaries

The example uses synthetic service configuration. It generates and checks variable files; it does not provision infrastructure, contact Terraform Enterprise or validate that an AWS region is currently available. The included Terraform contracts are examples, not AWS modules.
