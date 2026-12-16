import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest  # noqa: E402
from botocore.exceptions import ClientError  # noqa: E402

import update_elo  # noqa: E402


def cancelled():
    return ClientError({"Error": {"Code": "TransactionCanceledException", "Message": "conditional"}},
                       "TransactWriteItems")


class FakeDdb:
    """In-memory typed DynamoDB supporting the exact conditions update_elo uses."""

    def __init__(self, ratings=None, matches=None, conflicts=0, bump_on_conflict=None):
        self.tables = {"R": dict(ratings or {}), "M": dict(matches or {"m-1": {"match_id": {"S": "m-1"}}})}
        self.conflicts = conflicts
        self.bump_on_conflict = bump_on_conflict
        self.transactions = 0

    def get_item(self, TableName, Key, ConsistentRead=False):
        k = list(Key.values())[0]["S"]
        item = self.tables[TableName].get(k)
        return {"Item": item} if item else {}

    def transact_write_items(self, TransactItems):
        self.transactions += 1
        if self.conflicts:
            self.conflicts -= 1
            if self.bump_on_conflict:
                self.bump_on_conflict(self)
            raise cancelled()
        for it in TransactItems:  # check all conditions first (atomic)
            if "Put" in it:
                p = it["Put"]
                key = p["Item"]["model_key"]["S"]
                cur = self.tables[p["TableName"]].get(key)
                cond = p["ConditionExpression"]
                if cond == "attribute_not_exists(model_key)":
                    ok = cur is None
                else:
                    assert cond == "matches = :m"
                    ok = cur is not None and cur["matches"]["N"] == p["ExpressionAttributeValues"][":m"]["N"]
                if not ok:
                    raise cancelled()
            else:
                u = it["Update"]
                cur = self.tables[u["TableName"]].get(u["Key"]["match_id"]["S"])
                if cur is None or "elo_delta" in cur:
                    raise cancelled()
        for it in TransactItems:
            if "Put" in it:
                p = it["Put"]
                self.tables[p["TableName"]][p["Item"]["model_key"]["S"]] = p["Item"]
            else:
                u = it["Update"]
                self.tables[u["TableName"]][u["Key"]["match_id"]["S"]]["elo_delta"] = u["ExpressionAttributeValues"][":d"]


def run(ddb, winner="red", red="ergo", blue="opus-5-5", match="m-1"):
    return update_elo.apply_elo(match, red, blue, winner, ddb, "R", "M", sleep=lambda s: None)


def rating(ddb, key):
    r = ddb.tables["R"][key]
    return {k: float(v["N"]) if "N" in v else v["S"] for k, v in r.items()}


def test_new_models_start_at_1500_and_win_moves_16():
    ddb = FakeDdb()
    delta = run(ddb, "red")
    assert delta == {"red": 16.0, "blue": -16.0}
    r, b = rating(ddb, "ergo"), rating(ddb, "opus-5-5")
    assert (r["elo"], b["elo"]) == (1516.0, 1484.0)
    assert (r["wins"], r["losses"], r["draws"], r["matches"]) == (1, 0, 0, 1)
    assert (b["wins"], b["losses"], b["draws"], b["matches"]) == (0, 1, 0, 1)
    assert float(ddb.tables["M"]["m-1"]["elo_delta"]["M"]["red"]["N"]) == 16.0


def test_draw_counts_and_zero_delta_for_equal():
    ddb = FakeDdb()
    delta = run(ddb, "draw")
    assert delta == {"red": 0.0, "blue": 0.0}
    assert rating(ddb, "ergo")["draws"] == 1 and rating(ddb, "opus-5-5")["draws"] == 1


def test_blue_win_and_existing_ratings_used():
    ddb = FakeDdb(ratings={
        "ergo": {"model_key": {"S": "ergo"}, "elo": {"N": "1900"}, "wins": {"N": "5"}, "losses": {"N": "0"},
                 "draws": {"N": "0"}, "matches": {"N": "5"}, "updated_at": {"S": "x"}},
        "opus-5-5": {"model_key": {"S": "opus-5-5"}, "elo": {"N": "1500"}, "wins": {"N": "0"},
                     "losses": {"N": "0"}, "draws": {"N": "0"}, "matches": {"N": "0"}, "updated_at": {"S": "x"}}})
    delta = run(ddb, "blue")
    assert delta["red"] == pytest.approx(-32 * 10 / 11, abs=0.01)
    assert delta["blue"] == pytest.approx(32 * 10 / 11, abs=0.01)
    assert rating(ddb, "ergo")["matches"] == 6 and rating(ddb, "ergo")["losses"] == 1


def test_conflict_retries_with_fresh_read():
    def bump(d):  # someone else rated ergo meanwhile
        d.tables["R"]["ergo"] = {"model_key": {"S": "ergo"}, "elo": {"N": "1532"}, "wins": {"N": "1"},
                                 "losses": {"N": "0"}, "draws": {"N": "0"}, "matches": {"N": "1"},
                                 "updated_at": {"S": "x"}}
    ddb = FakeDdb(conflicts=1, bump_on_conflict=bump)
    run(ddb, "red")
    assert ddb.transactions == 2
    assert rating(ddb, "ergo")["matches"] == 2
    # fresh read: ergo 1532 vs opus 1500, red wins -> delta = 32 * (1 - 1 / (1 + 10 ** (-32 / 400))) = 14.5305
    # (stored ratings are rounded to 4 decimals)
    assert rating(ddb, "ergo")["elo"] == 1546.5305
    assert rating(ddb, "opus-5-5")["elo"] == 1485.4695
    assert float(ddb.tables["M"]["m-1"]["elo_delta"]["M"]["red"]["N"]) == 14.53


class RacingDdb(FakeDdb):
    """Another invocation commits ratings + elo_delta between this one's reads and its transaction."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.rating_writes = 0
        self.raced = False

    def transact_write_items(self, TransactItems):
        if not self.raced:
            self.raced = True
            other = FakeDdb.transact_write_items  # the competing writer commits first
            other(self, TransactItems)
            self.rating_writes += 2
            self.transactions -= 1  # only count this invocation's attempts below
        before = {k: dict(v) for k, v in self.tables["R"].items()}
        try:
            super().transact_write_items(TransactItems)
        except ClientError:
            assert self.tables["R"] == before  # cancelled transaction wrote nothing
            raise
        self.rating_writes += 2


def test_concurrent_writer_commits_elo_delta_first_stored_delta_returned_no_second_rating_write():
    ddb = RacingDdb()
    delta = run(ddb, "red")
    assert delta == {"red": 16.0, "blue": -16.0}  # the stored delta of the winning writer
    assert ddb.transactions == 1  # our transaction was cancelled; the retry short-circuited on elo_delta
    assert ddb.rating_writes == 2  # exactly one pair of rating writes (the other writer's)
    assert rating(ddb, "ergo")["matches"] == 1 and rating(ddb, "opus-5-5")["matches"] == 1
    assert rating(ddb, "ergo")["elo"] == 1516.0 and rating(ddb, "opus-5-5")["elo"] == 1484.0
    assert float(ddb.tables["M"]["m-1"]["elo_delta"]["M"]["blue"]["N"]) == -16.0


def test_gives_up_after_max_attempts():
    ddb = FakeDdb(conflicts=100)
    with pytest.raises(RuntimeError):
        run(ddb)
    assert ddb.transactions == update_elo.MAX_ATTEMPTS


def test_idempotent_for_same_match():
    ddb = FakeDdb()
    first = run(ddb, "red")
    second = run(ddb, "red")
    assert first == second
    assert rating(ddb, "ergo")["matches"] == 1  # not double counted
    assert ddb.transactions == 1


def test_non_conflict_error_propagates():
    class Boom(FakeDdb):
        def transact_write_items(self, TransactItems):
            raise ClientError({"Error": {"Code": "AccessDeniedException", "Message": "no"}}, "TransactWriteItems")
    with pytest.raises(ClientError):
        run(Boom())


def test_invalid_inputs():
    with pytest.raises(ValueError):
        run(FakeDdb(), winner="nobody")
    with pytest.raises(ValueError):
        run(FakeDdb(), red="ergo", blue="ergo")


def test_elo_module_is_identical_to_judge_copy():
    here = os.path.dirname(__file__)
    with open(os.path.join(here, "..", "elo.py")) as a, open(os.path.join(here, "..", "..", "judge", "elo.py")) as b:
        assert a.read() == b.read()
    with open(os.path.join(here, "..", "models.py")) as a, open(os.path.join(here, "..", "..", "judge", "models.py")) as b:
        assert a.read() == b.read()
