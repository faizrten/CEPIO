"""Compatibility imports for :mod:`cepio.passports.capability_passport`.

Server integrations should import the installed module directly. All
definitions, including retained helpers, refer to that single implementation.
Reference-host scope and the original SQLite adapter requirements are unchanged.
"""

from cepio.passports.capability_passport import (
    Callable as Callable,
    CapabilityRegistry as CapabilityRegistry,
    capability_passport as capability_passport,
)
