"""ResourceManager tests.

With the hardcoded spec table gone (spec resolution moved to
``inspire.cli.utils.spec_resolver.resolve_train_spec``), ResourceManager
is now a thin wrapper around compute-group parsing. These tests cover
that residual surface only.
"""

from __future__ import annotations

from inspire.platform.openapi.models import GPUType
from inspire.platform.openapi.resources import ResourceManager, select_compute_group


def test_resource_manager_ignores_compute_groups_without_supported_gpu_type() -> None:
    manager = ResourceManager(
        [
            {"name": "CPU", "id": "lcg-cpu", "gpu_type": ""},
            {"name": "GPUC", "id": "lcg-GPUC", "gpu_type": "GPUC"},
            {"name": "GPUB", "id": "lcg-gpub", "gpu_type": "gpub"},
        ]
    )

    assert len(manager.compute_groups) == 1
    assert manager.compute_groups[0].compute_group_id == "lcg-gpub"
    assert manager.compute_groups[0].gpu_type == GPUType.GPUB


def test_resource_manager_ignores_compute_group_without_id() -> None:
    manager = ResourceManager([{"name": "GPUA missing id", "gpu_type": "GPUA"}])
    assert manager.compute_groups == []


def test_resource_manager_accepts_discovered_gpu_type_labels() -> None:
    manager = ResourceManager(
        [
            {"name": "GPUA-1", "id": "lcg-gpua-1", "gpu_type": "NVIDIA GPUA (80GB)"},
            {"name": "GPUB-1", "id": "lcg-gpub-1", "gpu_type": "NVIDIA GPUB (80GB)"},
        ]
    )

    ids_to_types = {group.compute_group_id: group.gpu_type for group in manager.compute_groups}
    assert ids_to_types["lcg-gpua-1"] == GPUType.GPUA
    assert ids_to_types["lcg-gpub-1"] == GPUType.GPUB


def test_select_compute_group_prefers_location_name() -> None:
    """``select_compute_group(prefer_location=...)`` should match by name
    when the config entries have no explicit location field."""
    manager = ResourceManager(
        [
            {"name": "GPU组-A", "id": "lcg-gpua-1", "gpu_type": "GPUA"},
            {"name": "GPU组-C", "id": "lcg-gpua-3", "gpu_type": "GPUA"},
        ]
    )
    selected = select_compute_group(
        manager.find_compute_groups(GPUType.GPUA),
        prefer_location="GPU组-C",
    )
    assert selected.compute_group_id == "lcg-gpua-3"


def test_select_compute_group_partial_match() -> None:
    manager = ResourceManager(
        [
            {"name": "GPU组-A", "id": "lcg-gpua-1", "gpu_type": "GPUA"},
            {"name": "GPU组-C", "id": "lcg-gpua-3", "gpu_type": "GPUA"},
        ]
    )
    selected = select_compute_group(
        manager.find_compute_groups(GPUType.GPUA), prefer_location="3号"
    )
    assert selected.compute_group_id == "lcg-gpua-3"


def test_select_compute_group_no_preference_picks_first() -> None:
    manager = ResourceManager(
        [
            {"name": "GPU组-A", "id": "lcg-gpua-1", "gpu_type": "GPUA"},
            {"name": "GPU组-B", "id": "lcg-gpua-2", "gpu_type": "GPUA"},
        ]
    )
    selected = select_compute_group(
        manager.find_compute_groups(GPUType.GPUA), prefer_location=None
    )
    assert selected.compute_group_id == "lcg-gpua-1"
