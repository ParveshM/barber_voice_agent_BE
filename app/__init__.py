"""Barber AI Receptionist backend (single app, modular monolith)."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("barber-ai-receptionist")
except PackageNotFoundError:  # running from source without install
    __version__ = "0.0.0"
