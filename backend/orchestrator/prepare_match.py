"""PrepareMatch (llm-arena-prepare-match): load match + task, mark running, return run config."""
from models import DEFAULT_JUDGE, bedrock_id
from orch_util import env, from_dynamo, log, matches_table, tasks_table

SUBNETS_PARAM = "/llm-arena/subnet_ids"
SG_PARAM = "/llm-arena/contestant_sg_id"


def load_network(ssm):
    """Read Fargate subnets / security group from the foundation SSM parameters."""
    subnets = ssm.get_parameter(Name=env("SUBNET_IDS_PARAM", SUBNETS_PARAM))["Parameter"]["Value"]
    sg = ssm.get_parameter(Name=env("SG_ID_PARAM", SG_PARAM))["Parameter"]["Value"]
    subnet_list = [s.strip() for s in subnets.split(",") if s.strip()]
    if not subnet_list or not sg.strip():
        raise ValueError("subnet/security group SSM parameters are empty")
    return subnet_list, sg.strip()


def prepare(match_id, execution_arn, matches, tasks, ssm):
    resp = matches.get_item(Key={"match_id": match_id})
    match = from_dynamo(resp.get("Item"))
    if not match:
        raise ValueError("match not found: %s" % match_id)
    task = from_dynamo(tasks.get_item(Key={"task_id": match["task_id"]}).get("Item"))
    if not task:
        raise ValueError("task not found: %s" % match["task_id"])

    red_key = match["red"]["model_key"]
    blue_key = match["blue"]["model_key"]
    judge = dict(match.get("judge") or {})
    judge.setdefault("model_key", DEFAULT_JUDGE)
    judge["mode"] = judge.get("mode") or "single"

    subnets, sg = load_network(ssm)

    names = {"#s": "status"}
    values = {":s": "running"}
    expr = "SET #s = :s"
    if execution_arn:
        expr += ", execution_arn = :a"
        values[":a"] = execution_arn
    matches.update_item(Key={"match_id": match_id}, UpdateExpression=expr,
                        ExpressionAttributeNames=names, ExpressionAttributeValues=values)
    log(event="prepared", match_id=match_id, task_id=task["task_id"], red=red_key, blue=blue_key)

    return {
        "match_id": match_id,
        "task": task,
        "red": {"model_key": red_key, "bedrock_id": bedrock_id(red_key)},
        "blue": {"model_key": blue_key, "bedrock_id": bedrock_id(blue_key)},
        "judge": judge,
        "subnets": subnets,
        "sg": sg,
    }


def handler(event, context=None):
    import boto3
    return prepare(event["match_id"], event.get("execution_arn"),
                   matches_table(), tasks_table(), boto3.client("ssm"))
