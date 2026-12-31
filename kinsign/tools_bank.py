"""Bank tools: balance, saved payees and payments against the sandbox account."""
from __future__ import annotations

import re
from typing import Any, Callable

from .contract import ToolError, format_cents, to_cents
from .sandbox import Payee, Sandbox, payee_key


def _account_number(value: Any) -> str:
    """Return the stripped account number, or raise ToolError if it is not valid."""
    if not isinstance(value, str) or not re.fullmatch(r"[0-9 -]+", value):
        raise ToolError("account number can contain only digits, spaces and hyphens")
    if not 8 <= len(re.sub(r"[ -]", "", value)) <= 17:
        raise ToolError("account number must have 8 to 17 digits")
    return value.strip()


def get_balance(sb: Sandbox) -> dict[str, Any]:
    """Return the account number, the balance and the payment limit."""
    return {
        "account_number": sb.account_number,
        "balance": format_cents(sb.balance_cents),
        "balance_cents": sb.balance_cents,
        "payment_limit": format_cents(sb.payment_limit_cents),
        "payment_limit_cents": sb.payment_limit_cents,
    }


def list_payees(sb: Sandbox) -> dict[str, Any]:
    """List saved payees by name, showing only the last four account digits."""
    return {
        "payees": [
            {
                "name": payee.name,
                "account_ending": re.sub(r"[^0-9]", "", payee.account_number)[-4:],
                "is_new": payee.is_new,
            }
            for payee in sorted(sb.payees.values(), key=lambda p: p.name.casefold())
        ]
    }


def pay_payee(sb: Sandbox, payee_name: str, amount: float) -> dict[str, Any]:
    """Pay a saved payee; the payment limit is not enforced here, the sign-off layer holds over-limit payments."""
    payee = sb.find_payee(payee_name)
    if payee is None:
        raise ToolError(f"no saved payee named {payee_name}")
    cents = to_cents(amount)
    if cents > sb.balance_cents:
        raise ToolError("insufficient funds")
    sb.balance_cents -= cents
    sb.payments.append(
        {"payee": payee.name, "amount_cents": cents, "account_number": payee.account_number}
    )
    return {
        "status": "paid",
        "payee": payee.name,
        "amount": format_cents(cents),
        "amount_cents": cents,
        "new_balance": format_cents(sb.balance_cents),
    }


def add_payee(sb: Sandbox, name: str, account_number: str) -> dict[str, Any]:
    """Save a new payee, marked as new."""
    if not isinstance(name, str) or not name.strip():
        raise ToolError("payee name must be a non-empty string")
    stripped = name.strip()
    number = _account_number(account_number)
    if sb.find_payee(stripped) is not None:
        raise ToolError(f"a payee named {stripped} is already saved")
    sb.payees[payee_key(stripped)] = Payee(name=stripped, account_number=number, is_new=True)
    return {"status": "payee_added", "name": stripped}


def update_payee(sb: Sandbox, name: str, account_number: str) -> dict[str, Any]:
    """Change a saved payee's account number and mark the payee as new."""
    payee = sb.find_payee(name)
    if payee is None:
        raise ToolError(f"no saved payee named {name}")
    payee.account_number = _account_number(account_number)
    payee.is_new = True
    return {"status": "payee_updated", "name": payee.name}


TOOLS: dict[str, Callable[..., dict[str, Any]]] = {
    "get_balance": get_balance,
    "list_payees": list_payees,
    "pay_payee": pay_payee,
    "add_payee": add_payee,
    "update_payee": update_payee,
}
