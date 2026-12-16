"""Contract + handler smoke tests: the rendered ASL payloads must feed the five real handlers.

A tiny Step Functions interpreter resolves each `lambda:invoke` state's Parameters/ResultSelector/
ResultPath/OutputPath against a sample execution state and calls the actual `handler(event)` with
boto3 faked at the module level. This catches renamed keys, missing payload keys and env-var drift
between the code and infra/orchestration/lambdas.tf.
"""
import io
import json
import os
import re
import sys
from decimal import Decimal

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, os.path.join(HERE, "..", "..", "judge"))
os.environ["JUDGE_RETRY_DELAY_S"] = "0"

import boto3  # noqa: E402
import pytest  # noqa: E402
from botocore.exceptions import ClientError  # noqa: E402

import collect_kpis  # noqa: E402
import finalize  # noqa: E402
import judge  # noqa: E402
import prepare_match  # noqa: E402
import update_elo  # noqa: E402
from test_asl import INFRA, TEMPLATE, VARS  # noqa: E402

HANDLERS = {
    "PrepareMatch": prepare_match,
    "CollectKpis": collect_kpis,
    "Judge": judge,
    "UpdateElo": update_elo,
    "Finalize": finalize,
}
LAMBDA_STATES = list(HANDLERS)
SOURCES = [prepare_match, collect_kpis, judge, update_elo, finalize]
# Tuning knobs with in-code defaults that Terraform deliberately does not set.
NOT_SET_BY_TERRAFORM = {"SUBNET_IDS_PARAM", "SG_ID_PARAM", "JUDGE_RETRY_DELAY_S"}


def tf_text(name):
    with open(os.path.join(INFRA, name)) as fh:
        return fh.read()


def tf_lambda_env():
    block = re.search(r"lambda_env = \{(.*?)\n  \}", tf_text("lambdas.tf"), re.S).group(1)
    return re.findall(r"^\s+([A-Z_]+)\s+= ", block, re.M)


@pytest.fixture(scope="module")
def asl():
    text = open(TEMPLATE).read()
    return json.loads(re.sub(r"\$\{(\w+)\}", lambda m: VARS[m.group(1)], text))


# --------------------------------------------------------------------------- mini Step Functions

def resolve(path, root, ctx):
    if path == "$":
        return root
    node, rest = (ctx, path[3:]) if path.startswith("$$.") else (root, path[2:])
    for part in rest.split("."):
        node = node[part]
    return node


def resolve_params(template, root, ctx):
    if isinstance(template, dict):
        out = {}
        for key, value in template.items():
            if key.endswith(".$"):
                out[key[:-2]] = resolve(value, root, ctx)
            else:
                out[key] = resolve_params(value, root, ctx)
        return out
    return template


class Recorder(dict):
    """dict that records which keys a handler reads, split into required ([]) and optional (.get)."""

    def __init__(self, data, prefix="", required=None, optional=None):
        super().__init__(data)
        self.prefix = prefix
        self.required = required if required is not None else set()
        self.optional = optional if optional is not None else set()

    def _wrap(self, key, value):
        if isinstance(value, dict) and not isinstance(value, Recorder):
            return Recorder(value, self.prefix + key + ".", self.required, self.optional)
        return value

    def __getitem__(self, key):
        self.required.add(self.prefix + key)
        return self._wrap(key, super().__getitem__(key))

    def get(self, key, default=None):
        self.optional.add(self.prefix + key)
        return self._wrap(key, super().get(key, default))


def has_path(payload, dotted):
    node = payload
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            return False
        node = node[part]
    return True


# --------------------------------------------------------------------------- fake AWS

class FakeContext:
    def __init__(self, ms=600000):
        self.ms = ms

    def get_remaining_time_in_millis(self):
        return self.ms


class FakeS3:
    def __init__(self, objects):
        self.objects = dict(objects)
        self.puts = {}

    def get_object(self, Bucket, Key):
        assert Bucket == ENV["ARTIFACTS_BUCKET"], "S3 bucket must come from the ARTIFACTS_BUCKET env var"
        if Key not in self.objects:
            raise ClientError({"Error": {"Code": "NoSuchKey", "Message": "x"}}, "GetObject")
        data = self.objects[Key]
        return {"Body": io.BytesIO(data), "ContentLength": len(data)}

    def put_object(self, Bucket, Key, Body, ContentType=None):
        assert Bucket == ENV["ARTIFACTS_BUCKET"]
        self.puts[Key] = Body


class FakeTable:
    def __init__(self, items=None):
        self.items = items or {}
        self.updates = []

    def get_item(self, Key):
        k = list(Key.values())[0]
        return {"Item": self.items[k]} if k in self.items else {}

    def update_item(self, **kw):
        self.updates.append(kw)


class FakeDynamoResource:
    def __init__(self, tables):
        self.tables = tables
        self.requested = []

    def Table(self, name):  # noqa: N802 - boto3 API
        self.requested.append(name)
        return self.tables[name]


class FakeSsm:
    def get_parameter(self, Name):
        return {"Parameter": {"Value": {"/llm-arena/subnet_ids": "subnet-a,subnet-b",
                                        "/llm-arena/contestant_sg_id": "sg-1"}[Name]}}


class FakeDdbClient:
    def __init__(self):
        self.gets = []
        self.transactions = []

    def get_item(self, TableName, Key, ConsistentRead=False):
        self.gets.append(TableName)
        return {}

    def transact_write_items(self, TransactItems):
        self.transactions.append(TransactItems)
        return {}


class FakeBedrock:
    def __init__(self):
        self.requests = []

    def converse(self, **kw):
        self.requests.append(kw)
        text = json.dumps({"X": {"score": 80, "strengths": "s", "weaknesses": "w"},
                           "Y": {"score": 60, "strengths": "s", "weaknesses": "w"},
                           "winner": "X", "rationale": "ok"})
        return {"output": {"message": {"content": [{"text": text}]}}}


ENV = {}


@pytest.fixture
def aws(monkeypatch):
    """Fake boto3 + the exact env vars Terraform sets on the Lambdas (values are sentinels)."""
    ENV.clear()
    for name in tf_lambda_env():
        ENV[name] = "sentinel-" + name.lower().replace("_", "-")
        monkeypatch.setenv(name, ENV[name])
    good = {"match_id": "m-1", "side": "red", "model_key": "ergo", "status": "finished", "final_answer": "done",
            "kpis": {"turns": 4, "tool_calls": 5, "tool_errors": 0, "input_tokens": 100, "output_tokens": 50,
                     "cost_usd": 0.01, "wall_clock_s": 12.5, "check_passed": True, "check_output": "ok",
                     "files_changed": 1}}
    s3 = FakeS3({"matches/m-1/red/result.json": json.dumps(good).encode(),
                 "matches/m-1/red/workspace.diff": b"+ added line\n"})  # blue never wrote result/diff
    tables = {
        ENV["MATCHES_TABLE"]: FakeTable({"m-1": {
            "match_id": "m-1", "task_id": "t-1", "red": {"model_key": "ergo"}, "blue": {"model_key": "nova-pro"},
            "judge": {"model_key": "sonnet-5-5", "mode": "single"}}}),
        ENV["TASKS_TABLE"]: FakeTable({"t-1": {"task_id": "t-1", "prompt": "Write add()", "rubric": "r",
                                               "check_command": "pytest -q", "limits": {"max_turns": Decimal(40)}}}),
    }
    resource = FakeDynamoResource(tables)
    ddb, bedrock, configs = FakeDdbClient(), FakeBedrock(), {}

    def client(name, config=None):
        configs[name] = config
        return {"s3": s3, "ssm": FakeSsm(), "dynamodb": ddb, "bedrock-runtime": bedrock}[name]

    monkeypatch.setattr(boto3, "client", client)
    monkeypatch.setattr(boto3, "resource", lambda name, **kw: resource)
    return {"s3": s3, "tables": tables, "resource": resource, "ddb": ddb, "bedrock": bedrock, "configs": configs}


def invoke(asl, name, state, ctx, wrap=None):
    """Run one lambda:invoke state like Step Functions would, calling the real handler."""
    st = asl["States"][name]
    assert st["Resource"] == "arn:aws:states:::lambda:invoke"
    params = st["Parameters"]
    if "Payload.$" in params:
        payload = resolve(params["Payload.$"], state, ctx)
    else:
        payload = resolve_params(params["Payload"], state, ctx)
    event = wrap(payload) if wrap else payload
    out = HANDLERS[name].handler(event, FakeContext())
    json.dumps(out)  # Step Functions needs JSON-serializable (Decimal-free) output
    return payload, {"Payload": json.loads(json.dumps(out))}


def apply_output(st, raw, state, ctx):
    result = resolve_params(st["ResultSelector"], raw, ctx) if "ResultSelector" in st else raw
    if "OutputPath" in st:
        return resolve(st["OutputPath"], raw, ctx)
    new_state = dict(state)
    assert st["ResultPath"].startswith("$.")
    new_state[st["ResultPath"][2:]] = result
    return new_state


CTX = {"Execution": {"Id": "arn:aws:states:us-east-1:123456789012:execution:llm-arena-match:abc"}}


def run_chain(asl, aws):
    """PrepareMatch -> (Contestants stubbed) -> CollectKpis -> Judge -> UpdateElo -> Finalize."""
    state = {"match_id": "m-1"}
    payloads = {}
    for name in ("PrepareMatch", "Contestants", "CollectKpis", "Judge", "UpdateElo", "Finalize"):
        if name == "Contestants":
            state["contestants"] = [{"side": "red", "failed": False}, {"side": "blue", "failed": True}]
            continue
        payloads[name], raw = invoke(asl, name, state, CTX)
        st = asl["States"][name]
        if name == "Finalize":
            return payloads, raw["Payload"]
        state = apply_output(st, raw, state, CTX)
    raise AssertionError("unreachable")


# --------------------------------------------------------------------------- tests

def test_full_chain_with_asl_shaped_events(asl, aws):
    payloads, final = run_chain(asl, aws)
    assert final == {"match_id": "m-1", "status": "complete"}
    # PrepareMatch got execution_arn from the context object and marked the match running
    prep_update = aws["tables"][ENV["MATCHES_TABLE"]].updates[0]
    assert prep_update["ExpressionAttributeValues"][":a"] == CTX["Execution"]["Id"]
    # CollectKpis: red parsed, blue synthesized (its branch failed and wrote nothing)
    results = payloads["Judge"]["results"]
    assert results["red"]["status"] == "finished"
    assert results["blue"]["status"] == "error" and "contestant task failed" in results["blue"]["error"]
    # Judge wrote its verdict to the artifacts bucket named by ARTIFACTS_BUCKET
    assert "matches/m-1/verdict.json" in aws["s3"].puts
    verdict = json.loads(aws["s3"].puts["matches/m-1/verdict.json"])
    assert verdict["judge_model_key"] == "sonnet-5-5" and verdict["mode"] == "single"
    assert aws["bedrock"].requests[0]["modelId"] == "us.anthropic.claude-sonnet-5-5"
    # UpdateElo used the ratings/matches tables named by the env vars, both ratings + elo_delta in one tx
    tx = aws["ddb"].transactions[0]
    assert {it["Put"]["TableName"] for it in tx if "Put" in it} == {ENV["RATINGS_TABLE"]}
    assert [it["Update"]["TableName"] for it in tx if "Update" in it] == [ENV["MATCHES_TABLE"]]
    assert {ENV["MATCHES_TABLE"], ENV["RATINGS_TABLE"]} == set(aws["ddb"].gets)
    # Finalize payload is the UpdateElo output and wrote status=complete on the matches table
    assert set(payloads["Finalize"]) == {"match_id", "verdict", "elo_delta"}
    last = aws["tables"][ENV["MATCHES_TABLE"]].updates[-1]
    assert last["ExpressionAttributeValues"][":s"] == "complete"
    assert set(aws["resource"].requested) == {ENV["MATCHES_TABLE"], ENV["TASKS_TABLE"]}


@pytest.mark.parametrize("name", ["PrepareMatch", "CollectKpis", "Judge", "UpdateElo"])
def test_asl_payload_keys_cover_handler_reads(asl, aws, name):
    """Every key the handler reads must be supplied by the state's Payload template."""
    state = {"match_id": "m-1"}
    recorded = []
    for step in ("PrepareMatch", "CollectKpis", "Judge", "UpdateElo"):
        if step == "CollectKpis":
            state["contestants"] = [{"side": "red", "failed": False}, {"side": "blue", "failed": False}]
        wrap = (lambda p: recorded.append(Recorder(p)) or recorded[0]) if step == name else None
        payload, raw = invoke(asl, step, state, CTX, wrap=wrap)
        if step == name:
            break
        state = apply_output(asl["States"][step], raw, state, CTX)
    declared = {k[:-2] if k.endswith(".$") else k for k in asl["States"][name]["Parameters"]["Payload"]}
    assert set(payload) == declared
    rec = recorded[0]
    assert rec.required  # the handler really did read from its event
    top_level_reads = {p.split(".")[0] for p in rec.required | rec.optional}
    assert top_level_reads <= declared, "handler reads keys the ASL does not send: %s" % (top_level_reads - declared)
    for path in rec.required:
        assert has_path(payload, path), path


def test_finalize_payload_covers_success_and_failure_state_reads(asl, aws):
    fin = asl["States"]["Finalize"]
    assert fin["Parameters"]["Payload.$"] == "$"  # the whole state is passed on
    success = {"match_id": "m-1", "verdict": {"winner": "red", "total": {"red": 1.5}}, "elo_delta": {"red": 1.0, "blue": -1.0}}
    failure = {"match_id": "m-1", "prepare": {"task": {}}, "error": {"Error": "States.TaskFailed", "Cause": "boom"}}
    union = set(success) | set(failure)
    for sample in (success, failure):
        rec = Recorder(resolve(fin["Parameters"]["Payload.$"], sample, CTX))
        out = finalize.handler(rec, FakeContext())
        assert out["match_id"] == "m-1"
        assert {p.split(".")[0] for p in rec.required | rec.optional} <= union
        for path in rec.required:
            assert has_path(sample, path), path
    # Failure path is written by the same handler with the Catch error from the state
    upd = aws["tables"][ENV["MATCHES_TABLE"]].updates
    assert upd[-1]["ExpressionAttributeValues"][":s"] == "failed"
    assert upd[-1]["ExpressionAttributeValues"][":e"] == "States.TaskFailed: boom"


def test_mark_failed_direct_reads_match_id_and_error_present_in_every_finalize_input(asl):
    direct = asl["States"]["MarkFailedDirect"]["Parameters"]
    paths = [direct["Key"]["match_id"]["S.$"], re.search(r"\$\.error\.\w+", direct["ExpressionAttributeValues"][":e"]["S.$"]).group(0)]
    # states that Catch into Finalize keep $.match_id; Finalize's own Catch writes $.error
    finalize_catch = asl["States"]["Finalize"]["Catch"][0]
    assert finalize_catch["ResultPath"] == "$.error"
    state = {"match_id": "m-1", "error": {"Error": "Lambda.Unknown", "Cause": "x"}}
    assert [resolve(p, state, CTX) for p in paths] == ["m-1", "Lambda.Unknown"]


def test_handler_names_match_terraform(asl):
    tf = tf_text("lambdas.tf")
    declared = re.findall(r'handler\s+= "(\w+\.handler)"', tf)
    assert declared == ["prepare_match.handler", "collect_kpis.handler", "judge.handler", "update_elo.handler",
                        "finalize.handler"]
    for decl in declared:
        module = {"prepare_match": prepare_match, "collect_kpis": collect_kpis, "judge": judge,
                  "update_elo": update_elo, "finalize": finalize}[decl.split(".")[0]]
        assert callable(module.handler)


def test_env_var_names_read_by_code_are_set_by_terraform():
    tf_env = set(tf_lambda_env())
    assert tf_env == {"ARTIFACTS_BUCKET", "TASKS_TABLE", "MATCHES_TABLE", "RATINGS_TABLE"}
    read = set()
    for module in SOURCES + [sys.modules["orch_util"]]:
        with open(module.__file__) as fh:
            src = fh.read()
        read |= set(re.findall(r'(?:env|os\.environ\.get)\("([A-Z_]+)"', src))
        read |= set(re.findall(r'os\.environ\["([A-Z_]+)"\]', src))
    assert read - NOT_SET_BY_TERRAFORM == tf_env


def test_ssm_parameter_names_match_iam_in_terraform():
    tf = tf_text("lambdas.tf")
    assert prepare_match.SUBNETS_PARAM == "/llm-arena/subnet_ids"
    assert prepare_match.SG_PARAM == "/llm-arena/contestant_sg_id"
    assert "parameter/${var.prefix}/subnet_ids" in tf and "parameter/${var.prefix}/contestant_sg_id" in tf


# --------------------------------------------------------------------------- per-handler smoke

def test_prepare_match_handler_smoke(aws):
    out = prepare_match.handler({"match_id": "m-1", "execution_arn": "arn:x"}, FakeContext())
    assert out["match_id"] == "m-1" and out["red"]["model_key"] == "ergo"
    assert out["judge"] == {"model_key": "sonnet-5-5", "mode": "single"}
    assert out["subnets"] == ["subnet-a", "subnet-b"] and out["sg"] == "sg-1"
    assert aws["resource"].requested == [ENV["MATCHES_TABLE"], ENV["TASKS_TABLE"]]
    json.dumps(out)


def test_collect_kpis_handler_smoke(aws):
    event = {"match_id": "m-1", "red": {"model_key": "ergo", "bedrock_id": "us.amazon.ergo-1.0"},
             "blue": {"model_key": "nova-pro", "bedrock_id": "us.amazon.nova-pro-v1:0"},
             "contestants": [{"side": "red", "failed": False}, {"side": "blue", "failed": False}]}
    out = collect_kpis.handler(event, FakeContext())
    assert out["match_id"] == "m-1"
    assert out["results"]["red"]["kpis"]["turns"] == 4
    assert out["results"]["blue"]["status"] == "error"
    assert aws["resource"].requested == [ENV["MATCHES_TABLE"]]
    assert aws["tables"][ENV["MATCHES_TABLE"]].updates[0]["ExpressionAttributeValues"][":s"] == "judging"


def test_judge_handler_smoke_wires_budget_and_timeout(aws):
    results = {s: {"side": s, "status": "finished", "final_answer": "a", "kpis": {"check_passed": True}} for s in ("red", "blue")}
    out = judge.handler({"match_id": "m-1", "task": {"prompt": "p", "check_command": "x"}, "results": results,
                         "judge": {"model_key": "opus-5-5", "mode": "single"}}, FakeContext())
    assert out["winner"] in ("red", "blue", "draw") and out["mode"] == "single"
    assert "matches/m-1/verdict.json" in aws["s3"].puts
    cfg = aws["configs"]["bedrock-runtime"]
    assert cfg.read_timeout == judge.BEDROCK_READ_TIMEOUT_S == 120
    assert cfg.retries["max_attempts"] == judge.BEDROCK_SDK_RETRIES
    # the handler passes the Lambda context's remaining-time function down to the judging calls
    low = FakeContext(ms=judge.MIN_REMAINING_MS - 1)
    out = judge.handler({"match_id": "m-1", "task": {"prompt": "p"}, "results": results}, low)
    assert out["raw_judgements"][0]["fallback"] is True and out["raw_judgements"][0]["attempts"] == 0
    assert len(aws["bedrock"].requests) == 1  # only the first (well-funded) invocation called Bedrock


def test_update_elo_handler_smoke(aws):
    verdict = {"winner": "red"}
    out = update_elo.handler({"match_id": "m-1", "red_model_key": "ergo", "blue_model_key": "nova-pro",
                              "verdict": verdict}, FakeContext())
    assert out == {"match_id": "m-1", "verdict": verdict, "elo_delta": {"red": 16.0, "blue": -16.0}}
    assert len(aws["ddb"].transactions) == 1


def test_finalize_handler_smoke(aws):
    out = finalize.handler({"match_id": "m-1", "verdict": {"winner": "draw"}, "elo_delta": {"red": 0.0, "blue": 0.0}},
                           FakeContext())
    assert out == {"match_id": "m-1", "status": "complete"}
    assert aws["resource"].requested == [ENV["MATCHES_TABLE"]]
