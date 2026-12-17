"""Optional plugin adapters for OpsRelay."""

from opsrelay.plugins.sk_adapter import SK_AVAILABLE, OpsRelaySKPlugin, register_with_kernel

__all__ = ["SK_AVAILABLE", "OpsRelaySKPlugin", "register_with_kernel"]
