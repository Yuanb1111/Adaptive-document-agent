"""Explicitly pin a billed but unpublished narrative for a targeted new request."""
from hashlib import sha256
import json

from adaptive_document_agent.services.decision_evidence import digest
from .budget import BudgetStop, LUNA
from .live import load


def story_pin(folder):
    return digest({name: sha256((folder / name).read_bytes()).hexdigest() for name in (
        "001-DecisionStoryboard.json","002-DecisionDraft.json","preflight.json","planned_panels.json",
        "calls.json","llm_usage.json","run_summary.json","first_error.json")})


def checked_story(folder, pin, agenda, panels):
    if not panels or story_pin(folder) != pin:
        raise BudgetStop("Changed storyboard, proposal, charges or preflight")
    meta = load(folder/"run_summary.json")
    error = load(folder/"first_error.json")
    calls = load(folder/"calls.json")
    receipts = load(folder/"llm_usage.json")
    if (meta["complete"] or meta["status"]!="failed" or error["error_type"]!="ValueError"
            or meta["llm_calls"]!=2 or error["requests"]!=2 or len(calls)!=2 or len(receipts)!=2
            or load(folder/"preflight.json")!=agenda or load(folder/"planned_panels.json")!=panels
            or meta["agenda_checksum"]!=agenda["checksum"] or (folder/"compiled.json").exists()):
        raise BudgetStop("Targeted writing requires one uncompiled, rejected draft on the same agenda")
    data = {}
    for i,(name,op) in enumerate([("plan","DecisionStoryboard"),("draft","DecisionDraft")],1):
        call, receipt = calls[i-1],receipts[i-1]
        raw = (folder / f"{i:03}-{op}.json").read_bytes()
        if (call["operation"]!=op or call["model"]!=LUNA or call["request"]!=i
                or call["state"]!="settled" or call["http_status"]!=200
                or receipt["operation"]!=op or receipt["resolved_model"]!=LUNA
                or receipt["status"]!="success" or receipt["input_tokens"]!=call["inputs"]
                or receipt["output_tokens"]!=call["outputs"]
                or call.get("artifact_sha256",sha256(raw).hexdigest())!=sha256(raw).hexdigest()):
            raise BudgetStop("Unverified storyboard or narrative receipt")
        data[name] = json.loads(raw)
    return data
