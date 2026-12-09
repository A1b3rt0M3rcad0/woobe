"""Unregistered Hermes process-isolation proof of concept.

This package is deliberately not connected to the Agent strategy resolver or
any default runtime. Process separation and ``HERMES_SAFE_MODE`` are not an OS
sandbox; this POC accepts only loopback model endpoints and an empty tool
surface.
"""

from .protocol import HermesExecutionEnvelope, HermesExecutionEvent, HermesExecutionResult

__all__ = ["HermesExecutionEnvelope", "HermesExecutionEvent", "HermesExecutionResult"]
