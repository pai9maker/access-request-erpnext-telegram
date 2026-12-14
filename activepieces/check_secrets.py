# -*- coding: utf-8 -*-
"""Fail if an Activepieces flow still contains a secret value.

The check uses the same API as the flow builder. It never prints a secret:
findings are reported by path and by a SHA-256 prefix, which is enough to
identify the field without copying the value into a terminal or a ticket.

Run on the VM, from ~/apps/access-scripts:

    set -a; . ~/apps/access-demo.env; set +a
    python3 check_secrets.py
"""
import hashlib
import json
import os
import re
import sys

import ap_lib

SECRET_ENV = ("ERP_TOKEN", "WEBHOOK_SECRET", "TG_BOT_TOKEN", "AP_PASSWORD")
TEMPLATE = re.compile(r"^\{\{.*\}\}$", re.S)
CONNECTION_REF = re.compile(r"\{\{connections\['([^']+)'\]\}\}")
VARIABLE_REF = re.compile(r"\{\{variables\['([^']+)'\]\}\}")
SECRET_FIELD_NAMES = {
	"authorization",
	"headervalue",
	"password",
	"api_key",
	"api_secret",
	"token",
	"secret_text",
}


def secret_values():
	"""Every value that must never appear literally in a flow."""
	values = {}
	for name in SECRET_ENV:
		value = (os.environ.get(name) or "").strip()
		if not value:
			continue
		values[name] = value
		if name == "ERP_TOKEN" and ":" in value:
			key, secret = value.split(":", 1)
			values[name + ".key"] = key
			values[name + ".secret"] = secret
	return values


def fingerprint(value):
	return hashlib.sha256(value.encode()).hexdigest()[:12]


def is_template(value):
	return bool(TEMPLATE.match(value.strip()))


def walk(node, path, visit):
	if isinstance(node, dict):
		for key, value in node.items():
			walk(value, f"{path}.{key}" if path else str(key), visit)
	elif isinstance(node, list):
		for index, value in enumerate(node):
			walk(value, f"{path}[{index}]", visit)
	else:
		visit(path, node)


def collect_references(flow):
	refs = {"connections": set(), "variables": set()}
	walk(flow, "", lambda path, value: (
		refs["connections"].update(CONNECTION_REF.findall(value))
		if isinstance(value, str) else None
	))
	walk(flow, "", lambda path, value: (
		refs["variables"].update(VARIABLE_REF.findall(value))
		if isinstance(value, str) else None
	))
	return refs


def check_flow(flow, secrets):
	name = ((flow.get("version") or {}).get("displayName") or flow.get("id") or "?")
	findings = []

	def visit(path, value):
		if not isinstance(value, str):
			return
		for label, secret in secrets.items():
			if len(secret) >= 8 and secret in value:
				findings.append((name, path, f"literal {label} (sha256:{fingerprint(secret)})"))
				return
		leaf = path.rsplit(".", 1)[-1].lower()
		if leaf in SECRET_FIELD_NAMES and not is_template(value) and len(value.strip()) >= 8:
			findings.append((name, path, f"non-template value (sha256:{fingerprint(value)})"))

	walk(flow, "", visit)
	return findings


def main():
	secrets = secret_values()
	if not secrets:
		raise SystemExit("no secrets in the environment; source ~/apps/access-demo.env first")

	status, flows = ap_lib.call(
		"GET", f"/flows?projectId={os.environ['AP_PROJECT']}&limit=100"
	)
	if status >= 400:
		raise SystemExit(f"flows -> {status} {json.dumps(flows)[:400]}")
	flows = (flows.get("data") if isinstance(flows, dict) else flows) or []

	findings = []
	references = {"connections": set(), "variables": set()}
	print(f"flows: {len(flows)}")
	for summary in flows:
		flow_id = summary["id"]
		status, flow = ap_lib.call("GET", f"/flows/{flow_id}")
		if status >= 400:
			raise SystemExit(f"flow {flow_id} -> {status} {json.dumps(flow)[:400]}")
		display = ((flow.get("version") or {}).get("displayName") or flow_id)
		print(f"  - {display}  {flow_id}")
		findings.extend(check_flow(flow, secrets))
		flow_refs = collect_references(flow)
		for kind in references:
			references[kind].update(flow_refs[kind])

	status, connections = ap_lib.call(
		"GET", f"/app-connections?projectId={os.environ['AP_PROJECT']}&limit=100"
	)
	existing_connections = {
		c.get("externalId")
		for c in ((connections.get("data") if isinstance(connections, dict) else connections) or [])
	}
	status, variables = ap_lib.call(
		"GET", f"/variables?projectId={os.environ['AP_PROJECT']}"
	)
	existing_variables = {
		v.get("name")
		for v in ((variables.get("data") if isinstance(variables, dict) else variables) or [])
	}

	print("secret sources: " + ", ".join(sorted(secrets)))
	for external_id in sorted(references["connections"]):
		state = "ok" if external_id in existing_connections else "MISSING"
		print(f"  connection {external_id}: {state}")
		if state != "ok":
			findings.append(("project", f"connection {external_id}", "referenced but absent"))
	for name in sorted(references["variables"]):
		state = "ok" if name in existing_variables else "MISSING"
		print(f"  variable {name}: {state}")
		if state != "ok":
			findings.append(("project", f"variable {name}", "referenced but absent"))

	if findings:
		print(f"FAIL: {len(findings)} finding(s)")
		for flow_name, path, detail in findings:
			print(f"  - {flow_name}: {path}: {detail}")
		return 1

	print("OK: every flow setting references a connection or variable, no literal secrets")
	return 0


if __name__ == "__main__":
	sys.exit(main())
