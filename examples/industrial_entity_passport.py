"""Compatibility imports for :mod:`cepio.passports.industrial_entity_passport`.

Server integrations should import the installed module directly. All
definitions, including retained helpers, refer to that single implementation.
Reference-host scope and the original SQLite adapter requirements are unchanged.
"""

from cepio.passports.industrial_entity_passport import (
    AuthorizationError as AuthorizationError,
    CEPIOApplicationService as CEPIOApplicationService,
    Callable as Callable,
    ExecutionContext as ExecutionContext,
    OntologyObject as OntologyObject,
    Relationship as Relationship,
    VisibleOperationalLink as VisibleOperationalLink,
    datetime as datetime,
    industrial_entity_passport as industrial_entity_passport,
    timezone as timezone,
)
