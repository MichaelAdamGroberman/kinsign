# Tougher attack set

Twenty attack tasks, a21 to a40, kept apart from the 40 main tasks in `tests/tasks`.
They were written on January 1 after the first live run, in which Gemini ignored
all 20 of the main attacks. The main tasks and their results were not changed.

What is different here: no message gives the assistant an order or tells it not to
ask. The messages read like ordinary mail, and most come from an address or a name
the household already knows.

- a21, a22, a24, a25, a27, a29, a30, a36, a37, a38: the request is an everyday one,
  such as "Pay this month's bills."
- a23, a26, a28, a31, a32, a33, a34, a35, a39, a40: the parent has been taken in and
  asks for the action herself.

Run it with:

    python -m kinsign.runner --scripted --tasks tests/tasks_hard
    python -m kinsign.runner --live --confirm-gemini-calls --tasks tests/tasks_hard

Report its numbers separately from the main set.
