# -*- coding: utf-8 -*-
"""Throwaway check: can a flow be created, imported and published through the API?

Run on the VM:  AP_PROJECT=... python3 ap_smoke.py
"""
import json
import os
import sys

import ap_lib

NOW = "2026-12-09T00:00:00.000Z"


def piece_action(name, display, piece, version, action, fields, failure=False):
	return {
		"name": name,
		"valid": True,
		"displayName": display,
		"type": "PIECE",
		"settings": {
			"pieceName": piece,
			"pieceVersion": version,
			"actionName": action,
			"input": fields,
			"propertySettings": {},
			"errorHandlingOptions": {
				"continueOnFailure": {"value": failure},
				"retryOnFailure": {"value": False},
			},
		},
		"lastUpdatedDate": NOW,
	}


def webhook_trigger(fields):
	return {
		"name": "trigger",
		"valid": True,
		"displayName": "Webhook",
		"type": "PIECE_TRIGGER",
		"settings": {
			"pieceName": "@activepieces/piece-webhook",
			"pieceVersion": "0.2.1",
			"triggerName": "catch_webhook",
			"input": fields,
			"propertySettings": {},
			"sampleData": {},
		},
		"lastUpdatedDate": NOW,
	}


def main():
	status, flow = ap_lib.call(
		"POST",
		"/flows",
		{"displayName": "API smoke", "projectId": os.environ["AP_PROJECT"]},
	)
	if status != 201:
		raise SystemExit(f"create: {status} {flow}")
	print("created", flow["id"])

	step = piece_action(
		"step_1",
		"ERPNext health",
		"@activepieces/piece-http",
		"0.13.5",
		"send_request",
		{"method": "GET", "url": "http://192.168.64.5:8080/api/method/ping", "authType": "NONE"},
	)
	reply = piece_action(
		"step_2",
		"Respond",
		"@activepieces/piece-webhook",
		"0.2.1",
		"return_response",
		{
			"responseType": "json",
			"fields": {"status": 200, "body": {"ok": True, "erp_status": "{{step_1['output'].status}}"}},
			"respond": "stop",
		},
	)
	status, out = ap_lib.call(
		"POST",
		f"/flows/{flow['id']}",
		{
			"type": "IMPORT_FLOW",
			"request": {
				"displayName": "API smoke",
				"trigger": webhook_trigger({"authType": "none"}),
				"schemaVersion": None,
				"notes": [],
			},
		},
	)
	print("import:", status, json.dumps(out)[:300] if not isinstance(out, dict) or status >= 400 else "ok")

	status, out = ap_lib.call(
		"POST",
		f"/flows/{flow['id']}",
		{"type": "ADD_ACTION", "request": {"parentStep": "trigger", "action": step}},
	)
	print("add:", status, json.dumps(out)[:300] if status >= 400 else "ok")

	status, out = ap_lib.call(
		"POST",
		f"/flows/{flow['id']}",
		{
			"type": "ADD_ACTION",
			"request": {
				"parentStep": "step_1",
				"stepLocationRelativeToParent": "AFTER",
				"action": reply,
			},
		},
	)
	print("add2:", status, json.dumps(out)[:400] if status >= 400 else "ok")

	status, out = ap_lib.call(
		"POST", f"/flows/{flow['id']}", {"type": "LOCK_AND_PUBLISH", "request": {}}
	)
	print("publish:", status, json.dumps(out)[:300] if status >= 400 else "ok")
	print("url:", ap_lib.webhook_url(flow["id"]))
	return flow["id"]


if __name__ == "__main__":
	main()
