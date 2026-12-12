"""Compatibility imports for :mod:`cepio.passports.decision_evidence`.

Server integrations should import the installed module directly. All
definitions, including retained helpers, refer to that single implementation.
Reference-host scope and the original SQLite adapter requirements are unchanged.
"""

from cepio.passports.decision_evidence import (
    Callable as Callable,
    EvidenceEnvelope as EvidenceEnvelope,
    EvidencePin as EvidencePin,
    ExternalRecordReference as ExternalRecordReference,
    _digest as _digest,
    capture as capture,
    dataclass as dataclass,
    datetime as datetime,
    json as json,
    replay as replay,
    sha256 as sha256,
)
