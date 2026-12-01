"""Build LACT profiles from daemon discovery, retaining existing user settings."""

import re
from typing import Any

from ansible.errors import AnsibleFilterError
from ansible.utils.display import Display

# AMD settings the role wrote before it used power profile modes, then the
# fixed indexes it wrote next. An entry that still holds exactly one of these
# values, or the resolved value or fallback of its profile, follows the role;
# any other value is a user choice and is kept.
PREVIOUS_AMD_DEFAULTS = {
    "Auto": {"performance_level": "auto"},
    "Adaptive": {"performance_level": "auto"},
    "PreferMaximumPerformance": {"performance_level": "high"},
}
FIXED_INDEX_AMD_DEFAULTS = {
    "Auto": {"performance_level": "manual", "power_profile_mode_index": 0},
    "Adaptive": {"performance_level": "manual", "power_profile_mode_index": 2},
    "PreferMaximumPerformance": {
        "performance_level": "manual",
        "power_profile_mode_index": 1,
    },
}
# Keys the role manages in an AMD entry; other keys, such as fans, are kept.
AMD_MODE_KEYS = ("performance_level", "power_profile_mode_index")
# Role-only keys, resolved per GPU and never written to the LACT file.
MODE_NAME_KEY = "power_profile_mode"
FALLBACK_KEY = "fallback"
DEFAULT_FALLBACK = {"performance_level": "auto"}

# A mode line of pp_power_profile_mode: index, upper-case name, an optional
# '*' for the active mode, then ':' or the end of the line. Clock rows such as
# "0(  GFXCLK)" and table headers do not match.
_MODE_LINE = re.compile(r"^\s*(\d+)\s+((?=[0-9_]*[A-Z])[A-Z0-9_]+)\s*\*?\s*(?::|$)")
_PCI_SLOT = re.compile(r"^[0-9a-fA-F]{4}:[0-9a-fA-F]{2}:[0-9a-fA-F]{2}\.[0-7]$")

LEGACY_PROFILE_NAMES = {
    "Balance": "Auto",
    "Silence": "Adaptive",
    "Performance": "PreferMaximumPerformance",
    "Jeux-perf": "PreferMaximumPerformance",
}


def lact_gpu_ids(output: str) -> list[str]:
    """Read canonical IDs from `lact cli list`, without reconstructing PCI IDs."""
    ids = []
    for line in output.splitlines():
        if not line.strip():
            continue
        match = re.match(r"^\d+: (\S+) \(", line)
        if not match:
            raise AnsibleFilterError(f"Unrecognized LACT GPU listing: {line}")
        ids.append(match.group(1))
    if len({gpu.casefold() for gpu in ids}) != len(ids):
        raise AnsibleFilterError("LACT reported ambiguous GPU identifiers")
    return ids


def lact_pci_slot(gpu_id: Any) -> str:
    """Return the PCI slot ending a LACT GPU ID, or '' when it has none.

    LACT IDs read VVVV:DDDD-SSSS:SSSS-<domain:bus:device.function>. The
    result is used in a sysfs path, so anything else is refused, and it is
    lower-cased like the entries of /sys/bus/pci/devices.
    """
    if not isinstance(gpu_id, str):
        return ""
    parts = gpu_id.split("-")
    if len(parts) != 3 or not _PCI_SLOT.match(parts[2]):
        return ""
    return parts[2].lower()


def lact_power_profile_modes(text: Any) -> dict[str, int]:
    """Read the modes amdgpu lists in pp_power_profile_mode, by name.

    Indexes are global to amdgpu, but each GPU lists only the modes it
    supports. Unreadable or ambiguous content gives no mode, so the caller
    falls back instead of writing an index the kernel would reject.
    """
    if not isinstance(text, str):
        return {}
    modes: dict[str, int] = {}
    for line in text.replace("\x00", "").splitlines():
        match = _MODE_LINE.match(line.rstrip())
        if not match:
            continue
        index, name = int(match.group(1)), match.group(2)
        if modes.get(name, index) != index:
            return {}
        modes[name] = index
    return modes


def _plain_copy(value: Any) -> Any:
    """Deep-copy YAML data into plain dicts and lists.

    copy.deepcopy would also copy the templar behind Ansible's lazy containers,
    and rebuilding its plugin loaders raises a PluginLoader aliases deprecation
    warning. Scalars from YAML are immutable and are shared.
    """
    if isinstance(value, dict):
        return {key: _plain_copy(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_plain_copy(item) for item in value]
    return value


def lact_config(
    existing: Any,
    gpu_ids: list[str],
    amd_gpu_ids: list[str],
    profiles: dict[str, dict[str, Any]],
    nvidia_gpu_ids: list[str] | None = None,
    nvidia_profiles: dict[str, dict[str, Any]] | None = None,
    amd_power_profile_modes: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Repair GPU ID casing and add defaults for supported AMD and NVIDIA GPUs.

    amd_power_profile_modes maps an AMD GPU ID to the content of its
    pp_power_profile_mode file. A profile names its mode with
    power_profile_mode; the index comes from that file. When a GPU lacks the
    mode of any profile, every profile with a mode uses its fallback on that
    GPU: LACT keeps the last applied mode for a profile without one.
    """
    nvidia_gpu_ids = [] if nvidia_gpu_ids is None else nvidia_gpu_ids
    nvidia_profiles = {} if nvidia_profiles is None else nvidia_profiles
    amd_power_profile_modes = (
        {} if amd_power_profile_modes is None else amd_power_profile_modes
    )
    if not isinstance(amd_power_profile_modes, dict):
        raise AnsibleFilterError("AMD power profile mode files must be a mapping")
    profile_sources = (
        ("AMD", amd_gpu_ids, profiles),
        ("NVIDIA", nvidia_gpu_ids, nvidia_profiles),
    )
    if not isinstance(existing, dict):
        raise AnsibleFilterError("The existing LACT configuration must be a mapping")
    for vendor, device_ids, defaults in profile_sources:
        if not isinstance(device_ids, list):
            raise AnsibleFilterError(f"{vendor} LACT GPU identifiers must be a list")
        if not isinstance(defaults, dict):
            raise AnsibleFilterError(
                f"Default {vendor} LACT profiles must be a mapping"
            )
    supported_gpu_ids = [
        gpu for _, device_ids, _ in profile_sources for gpu in device_ids
    ]
    if not supported_gpu_ids:
        raise AnsibleFilterError("No validated AMD or NVIDIA GPU selection for LACT")
    if not set(supported_gpu_ids).issubset(gpu_ids):
        raise AnsibleFilterError("LACT profile GPU selection contains an unknown GPU")
    canonical = {gpu.casefold(): gpu for gpu in gpu_ids}
    if len(canonical) != len(gpu_ids):
        raise AnsibleFilterError("LACT reported ambiguous GPU identifiers")
    amd_settings = _resolve_amd_profiles(profiles, amd_gpu_ids, amd_power_profile_modes)

    config = _plain_copy(existing)
    config.setdefault("version", 7)
    if config["version"] != 7:
        raise AnsibleFilterError("Unsupported LACT configuration version; expected 7")
    stored_profiles = config.setdefault("profiles", {})
    if not isinstance(stored_profiles, dict):
        raise AnsibleFilterError("LACT profiles must be a mapping")
    had_profiles = bool(stored_profiles)

    def remap(container: dict[str, Any]) -> None:
        settings = container.get("gpus", {})
        if not isinstance(settings, dict):
            raise AnsibleFilterError("LACT GPU settings must be a mapping")
        mapped = {}
        for gpu, values in settings.items():
            if not isinstance(gpu, str) or not isinstance(values, dict):
                raise AnsibleFilterError("Invalid LACT GPU configuration")
            if gpu.casefold() not in canonical:
                raise AnsibleFilterError(
                    f"GPU {gpu} is not detected. Review its settings before migration; "
                    "they will not be assigned to another GPU automatically."
                )
            target = canonical[gpu.casefold()]
            if target in mapped:
                raise AnsibleFilterError(f"Conflicting LACT entries for GPU {target}")
            mapped[target] = values
        if "gpus" in container:
            container["gpus"] = mapped

    remap(config)
    for profile in stored_profiles.values():
        if not isinstance(profile, dict):
            raise AnsibleFilterError("Each LACT profile must be a mapping")
        remap(profile)
    for old_name, new_name in LEGACY_PROFILE_NAMES.items():
        if old_name in stored_profiles:
            old_profile = stored_profiles.pop(old_name)
            stored_profiles.setdefault(new_name, old_profile)
            if config.get("current_profile") == old_name:
                config["current_profile"] = new_name
    for name, defaults in profiles.items():
        stored = stored_profiles.get(name)
        if (
            not isinstance(defaults, dict)
            or not isinstance(stored, dict)
            or not isinstance(stored.get("gpus"), dict)
        ):
            continue
        for gpu in amd_gpu_ids:
            entry = stored["gpus"].get(gpu)
            if not isinstance(entry, dict):
                continue
            target = amd_settings[gpu][name]
            role_values = [
                PREVIOUS_AMD_DEFAULTS.get(name),
                FIXED_INDEX_AMD_DEFAULTS.get(name),
                _mode_projection(target),
                _mode_projection(defaults.get(FALLBACK_KEY, DEFAULT_FALLBACK)),
            ]
            if _mode_projection(entry) in role_values:
                for key in AMD_MODE_KEYS:
                    entry.pop(key, None)
                entry.update(_plain_copy(target))
    profile_names = dict.fromkeys(
        name for _, _, defaults in profile_sources for name in defaults
    )
    for name in profile_names:
        if not isinstance(name, str):
            raise AnsibleFilterError("Invalid default LACT profile name")
        profile_gpus = {}
        for vendor, device_ids, defaults in profile_sources:
            if name not in defaults:
                continue
            settings = defaults[name]
            if not isinstance(settings, dict):
                raise AnsibleFilterError(f"Invalid default {vendor} LACT profile")
            if vendor == "AMD":
                profile_gpus.update(
                    {gpu: _plain_copy(amd_settings[gpu][name]) for gpu in device_ids}
                )
            else:
                profile_gpus.update({gpu: _plain_copy(settings) for gpu in device_ids})
        if not profile_gpus:
            continue
        profile = stored_profiles.setdefault(name, {"gpus": {}})
        existing_gpu_settings = profile.setdefault("gpus", {})
        if not isinstance(existing_gpu_settings, dict):
            raise AnsibleFilterError("LACT GPU settings must be a mapping")
        # Keep saved per-GPU settings and add defaults for newly detected GPUs.
        for gpu, settings in profile_gpus.items():
            existing_gpu_settings.setdefault(gpu, settings)
    if not had_profiles and config.get("current_profile") is None:
        config["current_profile"] = (
            "Auto" if "Auto" in stored_profiles else next(iter(stored_profiles), None)
        )
        config["auto_switch_profiles"] = False
    selected = config.get("current_profile")
    if selected is not None and selected not in stored_profiles:
        raise AnsibleFilterError("The selected LACT profile does not exist")
    return config


def _mode_projection(settings: Any) -> dict[str, Any] | None:
    """Keep only the keys the role manages, to compare AMD entries."""
    if not isinstance(settings, dict):
        return None
    return {key: settings[key] for key in AMD_MODE_KEYS if key in settings}


def _resolve_amd_profiles(
    profiles: dict[str, Any],
    amd_gpu_ids: list[str],
    mode_files: dict[str, Any],
) -> dict[str, dict[str, dict[str, Any]]]:
    """Return the LACT settings of each AMD profile, per AMD GPU."""
    wanted: set[str] = set()
    for settings in profiles.values():
        if not isinstance(settings, dict):
            continue  # Reported by the caller with the profile name.
        fallback = settings.get(FALLBACK_KEY, DEFAULT_FALLBACK)
        if not isinstance(fallback, dict) or {MODE_NAME_KEY, FALLBACK_KEY} & set(
            fallback
        ):
            raise AnsibleFilterError(
                "A LACT profile fallback must be a mapping without a mode name"
            )
        if MODE_NAME_KEY in settings:
            if not isinstance(settings[MODE_NAME_KEY], str):
                raise AnsibleFilterError("power_profile_mode must be a mode name")
            wanted.add(settings[MODE_NAME_KEY])
    resolved: dict[str, dict[str, dict[str, Any]]] = {}
    for gpu in amd_gpu_ids:
        content = mode_files.get(gpu)
        modes = lact_power_profile_modes(content)
        missing = sorted(wanted - set(modes))
        if missing and not isinstance(content, str):
            Display().warning(
                f"Could not read pp_power_profile_mode for LACT GPU {gpu}; "
                "its profiles use their fallback settings."
            )
        elif missing:
            Display().warning(
                f"LACT GPU {gpu} does not offer the power profile modes "
                f"{', '.join(missing)}; its profiles use their fallback settings."
            )
        gpu_settings: dict[str, dict[str, Any]] = {}
        for name, settings in profiles.items():
            if not isinstance(settings, dict):
                continue
            if MODE_NAME_KEY not in settings:
                result = {
                    key: value for key, value in settings.items() if key != FALLBACK_KEY
                }
            elif missing:
                result = dict(settings.get(FALLBACK_KEY, DEFAULT_FALLBACK))
            else:
                result = {
                    key: value
                    for key, value in settings.items()
                    if key not in (MODE_NAME_KEY, FALLBACK_KEY)
                }
                result["power_profile_mode_index"] = modes[settings[MODE_NAME_KEY]]
            gpu_settings[name] = result
        resolved[gpu] = gpu_settings
    return resolved


class FilterModule:
    def filters(self) -> dict[str, Any]:
        return {
            "lact_gpu_ids": lact_gpu_ids,
            "lact_config": lact_config,
            "lact_pci_slot": lact_pci_slot,
        }
