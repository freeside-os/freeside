"""Freeside installer service layer.

Services are stateful classes that encapsulate a domain of operations,
track internal state (e.g., active LUKS mappers, mounted filesystems),
and expose a high-level interface. They hide subprocess complexity and
cleanup concerns from the outside world.

Each service receives a CommandRunner instance at construction time,
enabling dry-run testing without mocking subprocess internals.
"""
