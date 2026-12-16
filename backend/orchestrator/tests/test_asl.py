import json
import os
import re

import pytest

INFRA = os.path.join(os.path.dirname(__file__), "..", "..", "..", "infra", "orchestration")
TEMPLATE = os.path.join(INFRA, "asl", "match.asl.json.tftpl")

VARS = {
    "prepare_match_arn": "arn:aws:lambda:us-east-1:123456789012:function:llm-arena-prepare-match",
    "collect_kpis_arn": "arn:aws:lambda:us-east-1:123456789012:function:llm-arena-collect-kpis",
    "judge_arn": "arn:aws:lambda:us-east-1:123456789012:function:llm-arena-judge",
    "update_elo_arn": "arn:aws:lambda:us-east-1:123456789012:function:llm-arena-update-elo",
    "finalize_arn": "arn:aws:lambda:us-east-1:123456789012:function:llm-arena-finalize",
    "cluster_arn": "arn:aws:ecs:us-east-1:123456789012:cluster/llm-arena",
    "task_family": "llm-arena-contestant",
    "artifacts_bucket": "llm-arena-artifacts-123456789012",
    "tasks_table": "llm-arena-tasks",
    "matches_table": "llm-arena-matches",
    "contestant_timeout_seconds": "1800",
}


@pytest.fixture(scope="module")
def asl():
    text = open(TEMPLATE).read()
    used = set(re.findall(r"\$\{(\w+)\}", text))
    assert used == set(VARS), "template variables and test/terraform vars differ: %s" % (used ^ set(VARS))
    return json.loads(re.sub(r"\$\{(\w+)\}", lambda m: VARS[m.group(1)], text))


def all_states(asl):
    """Yield (name, state) including those inside Parallel branches."""
    for name, st in asl["States"].items():
        yield name, st
        for br in st.get("Branches", []):
            yield from all_states(br)


def test_top_level_flow(asl):
    assert asl["StartAt"] == "PrepareMatch"
    names = ["PrepareMatch", "Contestants", "CollectKpis", "Judge", "UpdateElo", "Finalize"]
    for a, b in zip(names, names[1:], strict=False):
        assert asl["States"][a]["Next"] == b
    assert asl["States"]["Finalize"]["End"] is True


def test_step_functions_structural_validity(asl):
    def check(machine):
        states = machine["States"]
        assert machine["StartAt"] in states
        for name, st in states.items():
            targets = [st["Next"]] if "Next" in st else []
            targets += [c["Next"] for c in st.get("Catch", [])]
            for t in targets:
                assert t in states, "%s -> %s missing" % (name, t)
            assert ("Next" in st) ^ bool(st.get("End")) or st["Type"] in ("Succeed", "Fail"), name
            for br in st.get("Branches", []):
                check(br)
    check(asl)


def test_parallel_has_two_ecs_runtask_sync_branches(asl):
    par = asl["States"]["Contestants"]
    assert par["Type"] == "Parallel"
    assert len(par["Branches"]) == 2
    sides = []
    for br in par["Branches"]:
        task = br["States"][br["StartAt"]]
        assert task["Resource"] == "arn:aws:states:::ecs:runTask.sync"
        p = task["Parameters"]
        assert p["Cluster"] == VARS["cluster_arn"]
        assert p["TaskDefinition"] == "llm-arena-contestant"
        assert p["LaunchType"] == "FARGATE"
        assert p["NetworkConfiguration"]["AwsvpcConfiguration"]["AssignPublicIp"] == "ENABLED"
        assert p["NetworkConfiguration"]["AwsvpcConfiguration"]["Subnets.$"] == "$.prepare.subnets"
        co = p["Overrides"]["ContainerOverrides"]
        assert len(co) == 1 and co[0]["Name"] == "contestant"
        env = {e["Name"]: e.get("Value", e.get("Value.$")) for e in co[0]["Environment"]}
        assert set(env) == {"MATCH_ID", "SIDE", "MODEL_KEY", "BEDROCK_ID", "TASK_ID", "ARTIFACTS_BUCKET", "TASKS_TABLE"}
        side = env["SIDE"]
        sides.append(side)
        assert env["MODEL_KEY"] == "$.prepare.%s.model_key" % side
        assert env["BEDROCK_ID"] == "$.prepare.%s.bedrock_id" % side
        assert env["ARTIFACTS_BUCKET"] == VARS["artifacts_bucket"]
        assert env["TASKS_TABLE"] == "llm-arena-tasks"
        # per-branch Catch records {"failed": true} so one crash does not abort the match
        catch = task["Catch"]
        assert catch[0]["ErrorEquals"] == ["States.ALL"]
        failed = br["States"][catch[0]["Next"]]
        assert failed["Type"] == "Pass" and failed["Result"]["failed"] is True
        ok = br["States"][task["Next"]]
        assert ok["Result"]["failed"] is False
    assert sorted(sides) == ["blue", "red"]


def test_overall_catch_goes_to_finalize_with_error(asl):
    for name in ("PrepareMatch", "Contestants", "CollectKpis", "Judge", "UpdateElo"):
        c = asl["States"][name]["Catch"]
        assert c[0]["Next"] == "Finalize", name
        assert c[0]["ErrorEquals"] == ["States.ALL"]
        assert c[0]["ResultPath"] == "$.error"
    fin = asl["States"]["Finalize"]
    assert fin["Parameters"]["Payload.$"] == "$"  # carries error (failure) or verdict/elo_delta (success)


def test_finalize_failure_goes_to_mark_failed_direct(asl):
    fin = asl["States"]["Finalize"]
    assert fin["End"] is True
    assert fin["Retry"][0]["MaxAttempts"] == 3
    assert fin["Catch"] == [{"ErrorEquals": ["States.ALL"], "ResultPath": "$.error", "Next": "MarkFailedDirect"}]
    assert list(fin).index("Retry") < list(fin).index("Catch")
    direct = asl["States"]["MarkFailedDirect"]
    assert direct["Type"] == "Task" and direct["End"] is True
    assert "Next" not in direct and "Catch" not in direct
    assert direct["Resource"] == "arn:aws:states:::dynamodb:updateItem"
    p = direct["Parameters"]
    assert p["TableName"] == VARS["matches_table"]
    assert p["Key"] == {"match_id": {"S.$": "$.match_id"}}
    assert p["UpdateExpression"] == "SET #s = :s, #e = :e, completed_at = :c"
    assert p["ExpressionAttributeNames"] == {"#s": "status", "#e": "error"}
    values = p["ExpressionAttributeValues"]
    assert values[":s"] == {"S": "failed"}
    assert values[":e"] == {"S.$": "States.Format('Finalize failed: {}', $.error.Error)"}
    assert values[":c"] == {"S.$": "$$.State.EnteredTime"}


def test_only_finalize_can_reach_mark_failed_direct(asl):
    sources = [n for n, st in asl["States"].items()
               if st.get("Next") == "MarkFailedDirect" or any(c["Next"] == "MarkFailedDirect" for c in st.get("Catch", []))]
    assert sources == ["Finalize"]


def test_lambda_tasks_reference_the_five_functions(asl):
    expected = {"PrepareMatch": "prepare_match_arn", "CollectKpis": "collect_kpis_arn", "Judge": "judge_arn",
                "UpdateElo": "update_elo_arn", "Finalize": "finalize_arn"}
    for state, var in expected.items():
        st = asl["States"][state]
        assert st["Resource"] == "arn:aws:states:::lambda:invoke"
        assert st["Parameters"]["FunctionName"] == VARS[var]


def test_json_paths_are_consistent_with_result_paths(asl):
    s = asl["States"]
    assert s["PrepareMatch"]["ResultPath"] == "$.prepare"
    assert s["Contestants"]["ResultPath"] == "$.contestants"
    assert s["CollectKpis"]["ResultPath"] == "$.collected"
    assert s["Judge"]["ResultPath"] == "$.judged"
    assert s["Judge"]["Parameters"]["Payload"]["results.$"] == "$.collected.results"
    assert s["UpdateElo"]["Parameters"]["Payload"]["verdict.$"] == "$.judged.verdict"
    assert s["UpdateElo"]["OutputPath"] == "$.Payload"


def _sfn_statements(sfn):
    """{sid: set(actions)} for the named IAM statements of the state machine role policy."""
    out = {}
    for block in re.findall(r"statement \{(.*?)\n  \}", sfn, re.S):
        sid = re.search(r'sid\s*= "(\w+)"', block)
        if not sid:  # the unnamed assume-role statement
            continue
        actions = re.search(r"actions\s*=\s*\[(.*?)\]", block, re.S)
        out[sid.group(1)] = (set(re.findall(r'"([^"]+)"', actions.group(1))), block)
    return out


def test_terraform_wiring():
    read = lambda n: open(os.path.join(INFRA, n)).read()  # noqa: E731
    versions, sfn, main, lam = read("versions.tf"), read("sfn.tf"), read("main.tf"), read("lambdas.tf")
    assert re.search(r'backend "s3" \{\}', versions)
    assert 'name     = "${var.prefix}-match"' in sfn
    stmts = _sfn_statements(sfn)
    assert {sid: acts for sid, (acts, _) in stmts.items()} == {
        "RunContestantTasks": {"ecs:RunTask"},
        "ManageContestantTasks": {"ecs:StopTask", "ecs:DescribeTasks"},
        "PassContestantRoles": {"iam:PassRole"},
        "SyncEvents": {"events:PutTargets", "events:PutRule", "events:DescribeRule"},
        "MarkMatchFailedDirect": {"dynamodb:UpdateItem"},
        "InvokeMatchLambdas": {"lambda:InvokeFunction"},
    }
    # the state machine may only touch the matches table in DynamoDB
    direct = stmts["MarkMatchFailedDirect"][1]
    assert re.search(r"resources\s*=\s*\[local\.table_arn\.matches\]", direct)
    assert sfn.count("dynamodb:") == 1 and "table_arn.ratings" not in sfn and "table_arn.tasks" not in sfn
    assert 'actions = ["bedrock:InvokeModel"]' in lam and "bedrock:Converse" not in lam + sfn
    assert '"${var.prefix}-contestant-task"' in main and '"${var.prefix}-contestant-exec"' in main
    assert 'family                   = local.task_family' in main
    assert 'task_family      = "${var.prefix}-contestant"' in main
    names = re.findall(r'name\s+= "\$\{var\.prefix\}-([a-z-]+)"\n\s+handler', lam)
    assert names == ["prepare-match", "collect-kpis", "judge", "update-elo", "finalize"]
    tpl_vars = set(re.findall(r"^\s+(\w+)\s+= ", sfn.split("templatefile(")[1].split("})")[0], re.M))
    assert tpl_vars == set(VARS)
