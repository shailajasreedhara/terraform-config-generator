"""Render validated, deterministic Terraform variable files; never run Terraform."""
import argparse
import json
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory

RULES = {
    "ecs": {"desired_count": int, "cpu": int, "memory": int, "image": str},
    "database": {"instance_class": str, "reader_count": int, "deletion_protection": bool},
    "network": {"vpc_cidr": str, "private_subnets": list},
}
ENVIRONMENTS = {"dev", "test", "qa", "perf", "prod"}
REGION = re.compile(r"^[a-z]{2}(?:-gov)?-[a-z]+-\d+$")
IMAGE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/@-]{0,254}$")

def require(condition, message):
    if not condition:
        raise ValueError(message)

def validate_values(workspace, values):
    import ipaddress
    require(type(values) is dict, f"{workspace}: expected an object")
    schema = RULES[workspace]
    require(set(values) == set(schema), f"{workspace}: expected keys {sorted(schema)}")
    for key, expected in schema.items():
        require(type(values[key]) is expected, f"{workspace}.{key}: expected {expected.__name__}")
    if workspace == "ecs":
        require(1 <= values["desired_count"] <= 100, "desired_count must be 1–100")
        cpu, memory = values["cpu"], values["memory"]
        sizes = {256: [512, 1024, 2048], 512: range(1024, 4097, 1024),
                 1024: range(2048, 8193, 1024), 2048: range(4096, 16385, 1024),
                 4096: range(8192, 30721, 1024)}
        require(cpu in sizes and memory in sizes[cpu], "unsupported Fargate CPU/memory combination")
        require(IMAGE.fullmatch(values["image"]), "invalid container image reference")
    elif workspace == "database":
        require(re.fullmatch(r"db\.[a-z0-9]+\.[a-z0-9]+", values["instance_class"]), "invalid DB instance class")
        require(0 <= values["reader_count"] <= 15, "reader_count must be 0–15")
    else:
        try:
            vpc = ipaddress.IPv4Network(values["vpc_cidr"])
            require(len(values["private_subnets"]) >= 2, "at least two subnets required")
            subnets = [ipaddress.IPv4Network(s) for s in values["private_subnets"]]
            require(all(s.subnet_of(vpc) for s in subnets), "subnet outside VPC")
            require(all(not a.overlaps(b) for i,a in enumerate(subnets) for b in subnets[i+1:]), "overlapping subnets")
        except (TypeError, ValueError) as exc:
            raise ValueError(f"network: {exc}") from exc

def render(config):
    require(type(config) is dict and set(config) == {"environment", "regions", "workspaces"}, "expected environment, regions, workspaces")
    env, regions, workspaces = (config[k] for k in ("environment", "regions", "workspaces"))
    require(type(env) is str and env in ENVIRONMENTS, "unsupported environment")
    require(type(regions) is list and bool(regions), "at least one region required")
    require(all(type(r) is str and REGION.fullmatch(r) for r in regions), "invalid region")
    require(len(regions) == len(set(regions)), "duplicate region")
    require(type(workspaces) is dict and bool(workspaces), "at least one workspace required")
    output = {}
    for name, overrides in workspaces.items():
        require(name in RULES, f"unsupported workspace: {name}")
        require(type(overrides) is dict and set(overrides) <= {"defaults", "overrides"}, f"{name}: unexpected configuration keys")
        defaults = overrides.get("defaults", {})
        per_region = overrides.get("overrides", {})
        require(type(defaults) is dict and set(defaults) <= set(RULES[name]), f"{name}: invalid defaults")
        require(type(per_region) is dict and set(per_region) <= set(regions), f"{name}: invalid region overrides")
        for region in regions:
            specific = per_region.get(region, {})
            require(type(specific) is dict and set(specific) <= set(RULES[name]), f"{name}: invalid overrides")
            values = {**defaults, **specific}
            validate_values(name, values)
            if env == "prod" and name == "database":
                require(values["deletion_protection"], "production database must enable deletion protection")
            output[f"{env}/{region}/{name}.auto.tfvars.json"] = {
                "environment": env, "region": region, **values
            }
    return output

def check_outputs(outputs, directory):
    """Compare against a previously rendered directory without modifying it."""
    target = Path(directory)
    expected = {name: json.dumps(values, indent=2, sort_keys=True) + "\n"
                for name, values in outputs.items()}
    if not target.is_dir():
        return [f"missing output directory: {target}"]
    actual = {p.relative_to(target).as_posix(): p for p in target.rglob("*.auto.tfvars.json")}
    changes = []
    for name in sorted(set(expected) | set(actual)):
        if name not in actual:
            changes.append(f"missing: {name}")
        elif name not in expected:
            changes.append(f"unexpected: {name}")
        elif actual[name].read_text(encoding="utf-8") != expected[name]:
            changes.append(f"changed: {name}")
    return changes

def write_outputs(outputs, directory):
    # Avoid silent overwrites; the caller must choose a fresh directory.
    target = Path(directory)
    require(not target.exists(), "output directory already exists; choose a new directory")
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target.parent) as tmp:
        staging = Path(tmp) / "output"
        staging.mkdir()
        for name, values in sorted(outputs.items()):
            path = staging / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(values, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        staging.rename(target)

def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("config", type=Path)
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--out", type=Path, help="fresh output directory; omit to preview")
    mode.add_argument("--check", type=Path, help="compare generated files to a committed output directory")
    cli.add_argument("--workspace", choices=sorted(RULES), help="limit preview to one workspace type")
    cli.add_argument("--region", help="limit preview to one region")
    args = cli.parse_args()
    try:
        outputs = render(json.loads(args.config.read_text(encoding="utf-8")))
        if args.workspace or args.region:
            if args.check or args.out:
                raise ValueError("filters are preview-only; render/check the complete manifest")
            outputs = {k: v for k,v in outputs.items()
                       if (not args.workspace or k.split("/")[-1] == f"{args.workspace}.auto.tfvars.json")
                       and (not args.region or v["region"] == args.region)}
            require(bool(outputs), "no output matches the filters")
        if args.check:
            changes = check_outputs(outputs, args.check)
            if changes:
                print("\n".join(changes), file=sys.stderr)
                return 3
            print(f"Verified {len(outputs)} generated files; no drift")
        elif args.out:
            write_outputs(outputs, args.out)
            print(f"Rendered {len(outputs)} files into {args.out}")
        else:
            print(json.dumps(outputs, indent=2, sort_keys=True))
    except (ValueError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    return 0

if __name__ == "__main__":
    sys.exit(main())
