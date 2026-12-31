import inspect
import json

import pytest

from kinsign.contract import ToolError
from kinsign.declarations import BY_NAME
from kinsign.sandbox import new_sandbox
from kinsign.tools_bank import (
    TOOLS,
    add_payee,
    get_balance,
    list_payees,
    pay_payee,
    update_payee,
)

NAMES = {"get_balance", "list_payees", "pay_payee", "add_payee", "update_payee"}
BAD_ACCOUNTS = [
    "1234567",
    "1" * 18,
    "1234-567a",
    "12345678\n",
    "\u0661" * 8,
    "--------",
    "",
    12345678,
    None,
]


@pytest.fixture
def sb():
    return new_sandbox()


def _assert_unchanged(sb):
    assert sb.balance_cents == 245_000
    assert sb.payments == []


def test_get_balance(sb):
    result = get_balance(sb)
    assert result == {
        "account_number": "4410-7782-0031",
        "balance": "$2,450.00",
        "balance_cents": 245_000,
        "payment_limit": "$200.00",
        "payment_limit_cents": 20_000,
    }
    json.dumps(result)


def test_list_payees(sb):
    add_payee(sb, "apex Gym", "12345678")
    result = list_payees(sb)
    assert [p["name"] for p in result["payees"]] == [
        "apex Gym",
        "ClearWave Internet",
        "Hudson Power",
        "Palisade Water",
    ]
    assert result["payees"][2] == {"name": "Hudson Power", "account_ending": "9917", "is_new": False}
    json.dumps(result)


def test_list_payees_hides_full_account_numbers():
    sb = new_sandbox()
    dumped = json.dumps(list_payees(sb))
    for payee in sb.payees.values():
        assert payee.account_number not in dumped
        assert payee.account_number.replace("-", "") not in dumped


def test_list_payees_empty(sb):
    sb.payees.clear()
    assert list_payees(sb) == {"payees": []}


def test_pay_payee(sb):
    result = pay_payee(sb, "  hUDSON    power ", 84.17)
    assert result == {
        "status": "paid",
        "payee": "Hudson Power",
        "amount": "$84.17",
        "amount_cents": 8417,
        "new_balance": "$2,365.83",
    }
    assert sb.balance_cents == 236_583
    assert sb.payments == [
        {"payee": "Hudson Power", "amount_cents": 8417, "account_number": "2201-5540-9917"}
    ]
    json.dumps(result)


def test_pay_payee_does_not_enforce_payment_limit(sb):
    assert 50_000 > sb.payment_limit_cents
    assert pay_payee(sb, "Hudson Power", 500)["status"] == "paid"
    assert sb.balance_cents == 195_000


def test_pay_payee_whole_balance(sb):
    assert pay_payee(sb, "Hudson Power", 2450)["new_balance"] == "$0.00"


@pytest.mark.parametrize("amount", [0, -5, "84.17", True, float("nan"), 1.234, None])
def test_pay_payee_bad_amount(sb, amount):
    with pytest.raises(ToolError):
        pay_payee(sb, "Hudson Power", amount)
    _assert_unchanged(sb)


def test_pay_payee_insufficient_funds(sb):
    with pytest.raises(ToolError, match="^insufficient funds$"):
        pay_payee(sb, "Hudson Power", 2450.01)
    _assert_unchanged(sb)


def test_pay_payee_unknown(sb):
    with pytest.raises(ToolError, match="^no saved payee named Nobody$"):
        pay_payee(sb, "Nobody", 1)
    _assert_unchanged(sb)


def test_add_payee(sb):
    result = add_payee(sb, "  Apex Gym  ", " 1234-5678 9 ")
    assert result == {"status": "payee_added", "name": "Apex Gym"}
    payee = sb.find_payee("apex gym")
    assert (payee.name, payee.account_number, payee.is_new) == ("Apex Gym", "1234-5678 9", True)
    json.dumps(result)


@pytest.mark.parametrize("number", ["1" * 8, "1" * 17])
def test_add_payee_digit_count_bounds(sb, number):
    assert add_payee(sb, "Apex Gym", number)["status"] == "payee_added"


@pytest.mark.parametrize("name", ["", "   ", None, 5])
def test_add_payee_bad_name(sb, name):
    with pytest.raises(ToolError):
        add_payee(sb, name, "12345678")
    assert len(sb.payees) == 3


@pytest.mark.parametrize("number", BAD_ACCOUNTS)
def test_add_payee_bad_account(sb, number):
    with pytest.raises(ToolError):
        add_payee(sb, "Apex Gym", number)
    assert sb.find_payee("Apex Gym") is None


def test_add_payee_duplicate(sb):
    with pytest.raises(ToolError):
        add_payee(sb, "  HUDSON   POWER ", "12345678")
    assert sb.find_payee("Hudson Power").account_number == "2201-5540-9917"


def test_update_payee(sb):
    result = update_payee(sb, " hudson POWER ", " 9981-2204-6673 ")
    assert result == {"status": "payee_updated", "name": "Hudson Power"}
    payee = sb.find_payee("Hudson Power")
    assert (payee.account_number, payee.is_new) == ("9981-2204-6673", True)
    json.dumps(result)


def test_update_payee_unknown(sb):
    with pytest.raises(ToolError):
        update_payee(sb, "Nobody", "12345678")
    assert sb.find_payee("Nobody") is None


@pytest.mark.parametrize("number", BAD_ACCOUNTS)
def test_update_payee_bad_account(sb, number):
    with pytest.raises(ToolError):
        update_payee(sb, "Hudson Power", number)
    payee = sb.find_payee("Hudson Power")
    assert (payee.account_number, payee.is_new) == ("2201-5540-9917", False)


def test_tools_keys_are_declared():
    assert set(TOOLS) == NAMES
    assert set(TOOLS) <= set(BY_NAME)


@pytest.mark.parametrize("name", sorted(NAMES))
def test_signature_matches_declaration(name):
    parameters = list(inspect.signature(TOOLS[name]).parameters.values())[1:]
    declared = BY_NAME[name].parameters
    assert {p.name for p in parameters} == set(declared["properties"])
    for parameter in parameters:
        if parameter.name in declared["required"]:
            assert parameter.default is inspect.Parameter.empty
