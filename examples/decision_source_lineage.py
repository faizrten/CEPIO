"""Compatibility imports for :mod:`cepio.passports.decision_source_lineage`.

Server integrations should import the installed module directly. All
definitions, including retained helpers, refer to that single implementation.
Reference-host scope and the original SQLite adapter requirements are unchanged.
"""

from cepio.passports.decision_source_lineage import (
    AtomicSourceRepository as AtomicSourceRepository,
    ExternalRecordReference as ExternalRecordReference,
    Path as Path,
    PropertyProvenance as PropertyProvenance,
    SQLiteProvenanceRepository as SQLiteProvenanceRepository,
    SourceReference as SourceReference,
    TemporalSQLiteRepository as TemporalSQLiteRepository,
    TransformationRun as TransformationRun,
    _digest as _digest,
    _fingerprint as _fingerprint,
    _intent as _intent,
    _operation_id as _operation_id,
    contextmanager as contextmanager,
    datetime as datetime,
    ingest_field as ingest_field,
    json as json,
    reconcile_ingestion as reconcile_ingestion,
    sha256 as sha256,
    source_for_field as source_for_field,
    timezone as timezone,
)
