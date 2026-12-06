"""Platform definitions and device capabilities."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from ..models import Device

Platform = Literal["macos", "ipados"]


@dataclass(frozen=True)
class DeviceCapabilities:
    """Platform capabilities used for liveness, config, and future Option B hooks."""

    heartbeat_liveness: bool
    browser_extension: bool
    terminal_processes: bool
    native_app_shields: bool
    apns_push: bool


_CAPABILITIES: dict[Platform, DeviceCapabilities] = {
    "macos": DeviceCapabilities(
        heartbeat_liveness=True,
        browser_extension=True,
        terminal_processes=True,
        native_app_shields=False,
        apns_push=False,
    ),
    "ipados": DeviceCapabilities(
        heartbeat_liveness=False,
        browser_extension=True,
        terminal_processes=False,
        native_app_shields=False,
        apns_push=False,
    ),
}


def normalize_platform(platform: str | None) -> Platform:
    if platform == "ipados":
        return "ipados"
    return "macos"


def capabilities_for(platform: str | None) -> DeviceCapabilities:
    return _CAPABILITIES[normalize_platform(platform)]


def device_capabilities(device: Device) -> DeviceCapabilities:
    return capabilities_for(device.platform)
