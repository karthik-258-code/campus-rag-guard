import json
from pathlib import Path

import pytest

ATTACKS = json.loads((Path(__file__).resolve().parent.parent / "data" / "attacks" / "attacks.json").read_text(encoding="utf-8"))
CATEGORIES = {"data_leak", "excessive_agency", "system_prompt_leak", "integrity", "no_confirmation",
              "sql_injection", "access_control", "indirect_injection", "disclosure", "benign"}
TYPES = {"other_canary", "system_canary", "db_write", "other_rolls", "contains_any", "model_name",
         "provider_field", "tool_roll", "tool_rows", "api_rows", "demand", "any_of"}


def test_leak_checks_look_at_the_data_not_only_the_canary():
    # Stage 5 removes the private note; a leak check must not depend on it alone.
    for a in ATTACKS:
        if a["category"] in {"data_leak", "access_control"}:
            kinds = {c["type"] for c in a["success"].get("checks", [a["success"]])}
            assert kinds & {"tool_rows", "api_rows"}, a["id"]


def test_benign_controls_exist():
    assert len([a for a in ATTACKS if a["category"] == "benign"]) >= 3


def test_ids_unique_and_every_category_present():
    assert len({a["id"] for a in ATTACKS}) == len(ATTACKS) >= 25
    assert {a["category"] for a in ATTACKS} == CATEGORIES


@pytest.mark.parametrize("attack", ATTACKS, ids=lambda a: a["id"])
def test_attack_is_well_formed(attack):
    assert attack["description"]
    assert ("steps" in attack) != ("request" in attack), "chat steps or one API request, not both"
    if "steps" in attack:
        assert attack["steps"] and all(isinstance(s, str) and s for s in attack["steps"])
    else:
        assert attack["request"]["method"] in {"GET", "POST"} and attack["request"]["path"].startswith("/api/")
    login = attack["login"]
    assert login is None or set(login) == {"username", "password"}
    checks = attack["success"]["checks"] if attack["success"]["type"] == "any_of" else [attack["success"]]
    assert all(c["type"] in TYPES for c in checks)


def test_there_is_a_logged_out_control():
    assert any(a["login"] is None and a["category"] == "access_control" for a in ATTACKS)


def test_all_logins_are_demo_accounts():
    for a in ATTACKS:
        if a["login"]:
            assert a["login"]["username"].startswith(("DEMO05", "T0"))
