"""LLM Arena API Lambda (stdlib + boto3 only).

Single Lambda behind an API Gateway HTTP API (payload format 2.0). Implements
every SPEC section 8 route except ``POST /api/auth/redeem`` (owned by the auth
bolt's ``llm-arena-auth-redeem`` Lambda).
"""

import base64
import binascii
import io
import json
import os
import re
import zipfile
from collections import deque

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from common import ddb, ids, models
from common.jsonlog import log
from common.responses import ApiError, error, ok

PREFIX = os.environ.get("PREFIX", "llm-arena")
TASKS_TABLE = os.environ.get("TASKS_TABLE", PREFIX + "-tasks")
MATCHES_TABLE = os.environ.get("MATCHES_TABLE", PREFIX + "-matches")
RATINGS_TABLE = os.environ.get("RATINGS_TABLE", PREFIX + "-ratings")
ARTIFACTS_BUCKET = os.environ.get("ARTIFACTS_BUCKET", "")
STATE_MACHINE_ARN = os.environ.get("STATE_MACHINE_ARN", "")

MATCHES_GSI = "by_created"
MATCHES_GSI_PK = "MATCH"
LIST_MATCHES_LIMIT = 50
TRANSCRIPT_MAX_EVENTS = 500
MAX_WORKSPACE_BYTES = 200 * 1024

MAX_NAME_LEN = 200
MAX_PROMPT_LEN = 50000
MAX_RUBRIC_LEN = 20000
MAX_CHECK_COMMAND_LEN = 1000
LIMIT_BOUNDS = {
    "max_turns": (1, 200),
    "timeout_s": (1, 3600),
    "max_tokens": (1, 2000000),
}

_s3 = None
_sfn = None


def get_s3():
    global _s3
    if _s3 is None:
        _s3 = boto3.client("s3")
    return _s3


def get_sfn():
    global _sfn
    if _sfn is None:
        _sfn = boto3.client("stepfunctions")
    return _sfn


# --------------------------------------------------------------------------
# request helpers
# --------------------------------------------------------------------------


def parse_json_body(event):
    raw = event.get("body")
    if raw is None or raw == "":
        raise ApiError(400, "request body is required")
    if event.get("isBase64Encoded"):
        try:
            raw = base64.b64decode(raw).decode("utf-8")
        except (binascii.Error, UnicodeDecodeError, ValueError):
            raise ApiError(400, "request body is not valid base64/utf-8")
    try:
        body = json.loads(raw)
    except (TypeError, ValueError):
        raise ApiError(400, "request body is not valid JSON")
    if not isinstance(body, dict):
        raise ApiError(400, "request body must be a JSON object")
    return body


def _require_str(body, field, max_len):
    value = body.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ApiError(400, "%s is required and must be a non-empty string" % field)
    if len(value) > max_len:
        raise ApiError(400, "%s must be at most %d characters" % (field, max_len))
    return value.strip() if field == "name" else value


def _optional_str(body, field, max_len):
    value = body.get(field)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ApiError(400, "%s must be a string or null" % field)
    if len(value) > max_len:
        raise ApiError(400, "%s must be at most %d characters" % (field, max_len))
    return value if value.strip() else None


# --------------------------------------------------------------------------
# ratings / catalog
# --------------------------------------------------------------------------


def _rating_view(model, rating):
    """Catalog entry merged with its rating row (default elo 1500)."""
    rating = rating or {}
    wins = int(rating.get("wins", 0))
    losses = int(rating.get("losses", 0))
    draws = int(rating.get("draws", 0))
    played = int(rating.get("matches", wins + losses + draws))
    view = dict(model)
    view.update(
        {
            "elo": float(rating.get("elo", models.INITIAL_ELO)),
            "wins": wins,
            "losses": losses,
            "draws": draws,
            "matches": played,
            "win_pct": round(100.0 * wins / played, 1) if played else 0.0,
            "updated_at": rating.get("updated_at"),
        }
    )
    return view


def _rated_models():
    ratings = {r["model_key"]: r for r in ddb.scan_all(RATINGS_TABLE) if "model_key" in r}
    return [_rating_view(m, ratings.get(m["model_key"])) for m in models.catalog()]


# --------------------------------------------------------------------------
# route handlers
# --------------------------------------------------------------------------


def health(event, params):
    return ok({"ok": True})


def list_models(event, params):
    return ok(_rated_models())


def leaderboard(event, params):
    rows = _rated_models()
    rows.sort(key=lambda r: (-r["elo"], r["model_key"]))
    return ok(rows)


def list_tasks(event, params):
    tasks = ddb.scan_all(TASKS_TABLE)
    tasks.sort(key=lambda t: (t.get("created_at", ""), t.get("name", "")))
    return ok(tasks)


def get_task(event, params):
    task = ddb.get_item(TASKS_TABLE, {"task_id": params["task_id"]})
    if not task:
        raise ApiError(404, "task not found")
    return ok(task)


def _principal(event):
    """Authorizer-context ``sub`` (HTTP API simple-response authorizer), else ``"user"``."""
    try:
        sub = event["requestContext"]["authorizer"]["lambda"]["sub"]
    except (KeyError, TypeError):
        return "user"
    return sub if isinstance(sub, str) and sub else "user"


def _validate_limits(raw):
    limits = dict(models.DEFAULT_LIMITS)
    if raw is None:
        return limits
    if not isinstance(raw, dict):
        raise ApiError(400, "limits must be an object")
    for key, value in raw.items():
        if key not in LIMIT_BOUNDS:
            raise ApiError(400, "unknown limits field: %s" % key)
        low, high = LIMIT_BOUNDS[key]
        if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
            raise ApiError(400, "limits.%s must be an integer between %d and %d" % (key, low, high))
        limits[key] = value
    return limits


def _validate_workspace_files(raw):
    """Return a normalised {path: content} dict (possibly empty)."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ApiError(400, "workspace_files must be an object mapping path to content")
    total = 0
    files = {}
    for path, content in raw.items():
        if not isinstance(content, str):
            raise ApiError(400, "workspace_files contents must be strings")
        norm = path.replace("\\", "/") if isinstance(path, str) else ""
        parts = norm.split("/")
        if (
            not norm
            or norm.startswith("/")
            or "\x00" in norm
            or any(p in ("", ".", "..") for p in parts)
        ):
            raise ApiError(400, "invalid workspace file path: %r" % (path,))
        if norm in files:
            raise ApiError(400, "duplicate workspace file path: %s" % norm)
        total += len(norm.encode("utf-8")) + len(content.encode("utf-8"))
        files[norm] = content
    if total > MAX_WORKSPACE_BYTES:
        raise ApiError(400, "workspace_files exceed %d KB total" % (MAX_WORKSPACE_BYTES // 1024))
    return files


def _zip_workspace(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(files):
            info = zipfile.ZipInfo(path, date_time=(2020, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            zf.writestr(info, files[path].encode("utf-8"))
    return buf.getvalue()


def create_task(event, params):
    body = parse_json_body(event)
    name = _require_str(body, "name", MAX_NAME_LEN)
    prompt = _require_str(body, "prompt", MAX_PROMPT_LEN)

    task_type = body.get("type")
    if task_type not in models.TASK_TYPES:
        raise ApiError(400, "type must be one of: %s" % ", ".join(models.TASK_TYPES))
    difficulty = body.get("difficulty")
    if difficulty not in models.DIFFICULTIES:
        raise ApiError(400, "difficulty must be one of: %s" % ", ".join(models.DIFFICULTIES))

    tools = body.get("tools")
    if (
        not isinstance(tools, list)
        or not tools
        or not all(isinstance(t, str) and t in models.TOOLS for t in tools)
    ):
        raise ApiError(400, "tools must be a non-empty list drawn from: %s" % ", ".join(models.TOOLS))
    tools = [t for t in models.TOOLS if t in tools]  # dedupe, canonical order

    check_command = _optional_str(body, "check_command", MAX_CHECK_COMMAND_LEN)
    rubric = _optional_str(body, "rubric", MAX_RUBRIC_LEN)
    limits = _validate_limits(body.get("limits"))
    files = _validate_workspace_files(body.get("workspace_files"))

    created_by = _principal(event)
    task_id = ids.new_task_id()
    task = {
        "task_id": task_id,
        "name": name,
        "type": task_type,
        "difficulty": difficulty,
        "prompt": prompt,
        "tools": tools,
        "check_command": check_command,
        "rubric": rubric,
        "limits": limits,
        "created_at": ids.now_iso(),
        "created_by": created_by,
    }
    if files:
        key = "tasks/%s/workspace.zip" % task_id
        get_s3().put_object(
            Bucket=ARTIFACTS_BUCKET,
            Key=key,
            Body=_zip_workspace(files),
            ContentType="application/zip",
        )
        task["workspace_s3_key"] = key

    try:
        ddb.put_item(TASKS_TABLE, task, condition_expression="attribute_not_exists(task_id)")
    except Exception:
        if "workspace_s3_key" in task:
            _delete_orphan_workspace(task["workspace_s3_key"])
        raise
    log("task_created", task_id=task_id, created_by=created_by, workspace_files=len(files))
    return ok(task, 201)


def _delete_orphan_workspace(key):
    try:
        get_s3().delete_object(Bucket=ARTIFACTS_BUCKET, Key=key)
    except (ClientError, BotoCoreError) as exc:  # best effort; the put_item error is re-raised
        log("orphan_workspace_delete_error", key=key, error=str(exc))


def _model_key_field(body, field):
    value = body.get(field)
    if isinstance(value, dict):  # tolerate {"model_key": "..."}
        value = value.get("model_key")
    if not isinstance(value, str) or not value:
        raise ApiError(400, "%s is required (a model_key string)" % field)
    if not models.is_valid_model_key(value):
        raise ApiError(400, "unknown model key for %s: %s" % (field, value))
    return value


def create_match(event, params):
    body = parse_json_body(event)
    task_id = body.get("task_id")
    if not isinstance(task_id, str) or not task_id:
        raise ApiError(400, "task_id is required")
    red = _model_key_field(body, "red")
    blue = _model_key_field(body, "blue")
    if red == blue:
        raise ApiError(400, "red and blue must be different models")

    judge_key = body.get("judge_model_key")
    if judge_key is None:
        judge_key = models.DEFAULT_JUDGE_MODEL_KEY
    if not models.is_valid_model_key(judge_key):
        raise ApiError(400, "unknown model key for judge_model_key: %s" % (judge_key,))
    judge_mode = body.get("judge_mode")
    if judge_mode is None:
        judge_mode = "single"
    if judge_mode not in models.JUDGE_MODES:
        raise ApiError(400, "judge_mode must be one of: %s" % ", ".join(models.JUDGE_MODES))

    task = ddb.get_item(TASKS_TABLE, {"task_id": task_id})
    if not task:
        raise ApiError(400, "task_id does not exist: %s" % task_id)

    created_by = _principal(event)
    match_id = ids.new_match_id()
    match = {
        "match_id": match_id,
        "gsi_pk": MATCHES_GSI_PK,
        "created_at": ids.now_iso(),
        "task_id": task_id,
        "task_name": task.get("name"),
        "red": {"model_key": red},
        "blue": {"model_key": blue},
        "judge": {"model_key": judge_key, "mode": judge_mode},
        "status": "queued",
        "execution_arn": None,
        "error": None,
        "created_by": created_by,
    }
    ddb.put_item(MATCHES_TABLE, match, condition_expression="attribute_not_exists(match_id)")

    try:
        resp = get_sfn().start_execution(
            stateMachineArn=STATE_MACHINE_ARN,
            name=match_id,
            input=json.dumps({"match_id": match_id}),
        )
    except (ClientError, BotoCoreError) as exc:
        log("start_execution_failed", match_id=match_id, error=str(exc))
        _mark_failed(match_id, "failed to start execution")
        raise ApiError(500, "failed to start match execution")

    execution_arn = resp["executionArn"]
    try:
        ddb.update_item(
            MATCHES_TABLE,
            {"match_id": match_id},
            "SET execution_arn = :a",
            values={":a": execution_arn},
        )
    except (ClientError, BotoCoreError) as exc:  # best effort; the execution is already running
        log("execution_arn_store_error", match_id=match_id, error=str(exc))
    match["execution_arn"] = execution_arn
    log("match_created", match_id=match_id, task_id=task_id, created_by=created_by, red=red, blue=blue)
    return ok(match, 201)


def _mark_failed(match_id, message):
    try:
        ddb.update_item(
            MATCHES_TABLE,
            {"match_id": match_id},
            "SET #s = :s, #e = :e",
            names={"#s": "status", "#e": "error"},
            values={":s": "failed", ":e": message},
        )
    except (ClientError, BotoCoreError) as exc:  # best effort; the original error is what matters
        log("mark_failed_error", match_id=match_id, error=str(exc))


def _slim_match(match):
    """Drop bulky fields from list responses (detail route returns all)."""
    slim = dict(match)
    verdict = slim.get("verdict")
    if isinstance(verdict, dict):
        slim["verdict"] = {k: v for k, v in verdict.items() if k != "raw_judgements"}
    results = slim.get("results")
    if isinstance(results, dict):
        slim["results"] = {
            side: (
                {k: v for k, v in r.items() if k not in ("final_answer", "check_output")}
                if isinstance(r, dict)
                else r
            )
            for side, r in results.items()
        }
    return slim


def list_matches(event, params):
    items = ddb.query_latest(
        MATCHES_TABLE, MATCHES_GSI, "gsi_pk", MATCHES_GSI_PK, LIST_MATCHES_LIMIT
    )
    return ok([_slim_match(m) for m in items])


def _is_missing_key(exc):
    code = exc.response.get("Error", {}).get("Code", "")
    return code in ("NoSuchKey", "404", "NotFound")


def _read_progress(match_id, side):
    key = "matches/%s/%s/progress.json" % (match_id, side)
    try:
        obj = get_s3().get_object(Bucket=ARTIFACTS_BUCKET, Key=key)
        data = json.loads(obj["Body"].read().decode("utf-8"))
        return data if isinstance(data, dict) else None
    except ClientError as exc:
        if not _is_missing_key(exc):
            log("progress_read_error", match_id=match_id, side=side, error=str(exc))
        return None
    except BotoCoreError as exc:
        log("progress_read_error", match_id=match_id, side=side, error=str(exc))
        return None
    except (ValueError, UnicodeDecodeError):
        log("progress_parse_error", match_id=match_id, side=side)
        return None


def get_match(event, params):
    match_id = params["match_id"]
    match = ddb.get_item(MATCHES_TABLE, {"match_id": match_id})
    if not match:
        raise ApiError(404, "match not found")
    if match.get("status") == "running":
        match["progress"] = {side: _read_progress(match_id, side) for side in models.SIDES}
    return ok(match)


def get_transcript(event, params):
    match_id = params["match_id"]
    side = params["side"]
    if side not in models.SIDES:
        raise ApiError(400, "side must be one of: %s" % ", ".join(models.SIDES))
    if not ddb.get_item(MATCHES_TABLE, {"match_id": match_id}):
        raise ApiError(404, "match not found")

    key = "matches/%s/%s/transcript.jsonl" % (match_id, side)
    try:
        obj = get_s3().get_object(Bucket=ARTIFACTS_BUCKET, Key=key)
    except ClientError as exc:
        if _is_missing_key(exc):
            return ok([])
        raise

    tail = deque(maxlen=TRANSCRIPT_MAX_EVENTS)
    for line in obj["Body"].iter_lines():
        line = line.strip()
        if not line:
            continue
        try:
            tail.append(json.loads(line))
        except ValueError:
            tail.append({"type": "raw", "line": line.decode("utf-8", "replace")})
    return ok(list(tail))


# --------------------------------------------------------------------------
# routing
# --------------------------------------------------------------------------

ROUTES = [
    ("GET", re.compile(r"^/api/health$"), health),
    ("GET", re.compile(r"^/api/models$"), list_models),
    ("GET", re.compile(r"^/api/tasks$"), list_tasks),
    ("POST", re.compile(r"^/api/tasks$"), create_task),
    ("GET", re.compile(r"^/api/tasks/(?P<task_id>[^/]+)$"), get_task),
    ("GET", re.compile(r"^/api/matches$"), list_matches),
    ("POST", re.compile(r"^/api/matches$"), create_match),
    (
        "GET",
        re.compile(r"^/api/matches/(?P<match_id>[^/]+)/transcript/(?P<side>[^/]+)$"),
        get_transcript,
    ),
    ("GET", re.compile(r"^/api/matches/(?P<match_id>[^/]+)$"), get_match),
    ("GET", re.compile(r"^/api/leaderboard$"), leaderboard),
]


def dispatch(event):
    http = event.get("requestContext", {}).get("http", {})
    method = (http.get("method") or event.get("httpMethod") or "").upper()
    path = event.get("rawPath") or event.get("path") or ""
    if len(path) > 1:
        path = path.rstrip("/")

    if method == "OPTIONS":
        response = ok({}, 204)
        response["body"] = ""
        return response

    path_matched = False
    for route_method, pattern, fn in ROUTES:
        m = pattern.match(path)
        if not m:
            continue
        path_matched = True
        if route_method == method:
            return fn(event, m.groupdict())
    if path_matched:
        raise ApiError(404, "method not allowed for %s" % path)
    raise ApiError(404, "route not found")


def lambda_handler(event, context):
    try:
        response = dispatch(event)
    except ApiError as exc:
        response = error(exc.status, exc.message)
    except Exception as exc:  # noqa: BLE001 - last-resort guard, details only in logs
        log("unhandled_error", error=repr(exc))
        response = error(500, "internal server error")
    http = event.get("requestContext", {}).get("http", {})
    log(
        "request",
        method=http.get("method"),
        path=event.get("rawPath"),
        status=response["statusCode"],
    )
    return response
