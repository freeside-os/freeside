"""Use-case workflow functions for the Freeside installer.

Use cases are stateless functions that coordinate services to accomplish
a high-level workflow. They handle:
  - Input capture orchestration (TUI wizard → InstallationPlan)
  - Service instantiation and dependency wiring
  - Sequential step execution with progress reporting
  - Cleanup coordination on success or failure

Use cases do NOT contain low-level subprocess calls or state tracking —
that responsibility belongs to the service layer.
"""
