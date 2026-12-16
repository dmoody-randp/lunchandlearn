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


def test_terraform_wiring():
    read = lambda n: open(os.path.join(INFRA, n)).read()  # noqa: E731
    versions, sfn, main, lam = read("versions.tf"), read("sfn.tf"), read("main.tf"), read("lambdas.tf")
    assert re.search(r'backend "s3" \{\}', versions)
    assert 'name     = "${var.prefix}-match"' in sfn
    assert "iam:PassRole" in sfn and "ecs:RunTask" in sfn and "events:PutTargets" in sfn
    assert "lambda:InvokeFunction" in sfn
    assert '"${var.prefix}-contestant-task"' in main and '"${var.prefix}-contestant-exec"' in main
    assert 'family                   = local.task_family' in main
    assert 'task_family      = "${var.prefix}-contestant"' in main
    for fn in ("prepare-match", "collect-kpis", "judge", "update-elo", "finalize"):
        assert '"${var.prefix}-%s"' % fn in lam
    tpl_vars = set(re.findall(r"^\s+(\w+)\s+= ", sfn.split("templatefile(")[1].split("})")[0], re.M))
    assert tpl_vars == set(VARS)
