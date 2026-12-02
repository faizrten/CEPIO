"""Compatibility imports for :mod:`cepio.passports.decision_record`.

Server integrations should import the installed module directly. All
definitions, including retained helpers, refer to that single implementation.
Reference-host scope and the original SQLite adapter requirements are unchanged.
"""

from cepio.passports.decision_record import (
    AuditEntry as AuditEntry,
    Callable as Callable,
    Decision as Decision,
    WorkflowOutcome as WorkflowOutcome,
    decision_record as decision_record,
    linked_outcome as linked_outcome,
)
