# -*- coding: utf-8 -*-
"""Minimal Activepieces API client used by the build scripts.

Runs on the VM host (or anywhere that can reach the Activepieces instance).
The token is a normal user JWT: sign in once, keep it in a file.
"""
import json
import os
import urllib.error
import urllib.request

BASE = os.environ.get("AP_URL", "http://127.0.0.1:8081").rstrip("/") + "/api/v1"
TOKEN_FILE = os.environ.get("AP_TOKEN_FILE", "/tmp/ap_token")
PROJECT = os.environ.get("AP_PROJECT", "")


def token():
	try:
		return open(TOKEN_FILE).read().strip()
	except FileNotFoundError:
		if not (os.environ.get("AP_EMAIL") and os.environ.get("AP_PASSWORD")):
			raise SystemExit("no API token and no AP_EMAIL/AP_PASSWORD to sign in")
		sign_in(os.environ["AP_EMAIL"], os.environ["AP_PASSWORD"])
		return open(TOKEN_FILE).read().strip()


def call(method, path, body=None, token_value=None, timeout=90):
	headers = {
		"Authorization": "Bearer " + (token_value if token_value is not None else token()),
		"Accept": "application/json",
	}
	data = None
	if body is not None:
		headers["Content-Type"] = "application/json"
		data = json.dumps(body).encode()
	req = urllib.request.Request(BASE + path, method=method, data=data, headers=headers)
	try:
		with urllib.request.urlopen(req, timeout=timeout) as response:
			raw = response.read().decode()
			return response.status, (json.loads(raw) if raw else None)
	except urllib.error.HTTPError as exc:
		raw = exc.read().decode()
		try:
			parsed = json.loads(raw)
		except ValueError:
			parsed = raw
		return exc.code, parsed


def sign_in(email, password):
	status, data = call(
		"POST",
		"/authentication/sign-in",
		{"email": email, "password": password},
		token_value="",
	)
	if status != 200:
		raise SystemExit(f"sign-in failed: {status} {data}")
	with open(TOKEN_FILE, "w") as handle:
		handle.write(data["token"])
	return data


def list_flows():
	status, data = call("GET", f"/flows?projectId={PROJECT}&limit=100")
	if status != 200:
		raise SystemExit(f"list flows failed: {status} {data}")
	return data.get("data", data)


def delete_flow(flow_id):
	return call("DELETE", f"/flows/{flow_id}")


def webhook_url(flow_id):
	return os.environ.get("AP_URL", "http://127.0.0.1:8081").rstrip("/") + "/api/v1/webhooks/" + flow_id
