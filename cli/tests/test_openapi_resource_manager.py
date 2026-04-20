import pytest

from inspire.platform.openapi.models import GPUType
from inspire.platform.openapi.resources import ResourceManager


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


def test_resource_manager_matches_group_name_when_location_empty() -> None:
    manager = ResourceManager(
        [
            {"name": "GPU组-A", "id": "lcg-gpua-1", "gpu_type": "GPUA", "location": ""},
            {"name": "GPU组-C", "id": "lcg-gpua-3", "gpu_type": "GPUA", "location": ""},
        ]
    )

    spec_id, group_id = manager.get_recommended_config("8xGPUA", prefer_location="GPU组-C")

    assert spec_id == "f23c8d53-395f-473c-81e0-dbd132711861"
    assert group_id == "lcg-gpua-3"


def test_resource_manager_numeric_match_uses_group_name_when_location_empty() -> None:
    manager = ResourceManager(
        [
            {"name": "GPU组-A", "id": "lcg-gpua-1", "gpu_type": "GPUA", "location": ""},
            {"name": "GPU组-C", "id": "lcg-gpua-3", "gpu_type": "GPUA", "location": ""},
        ]
    )

    _, group_id = manager.get_recommended_config("8xGPUA", prefer_location="3号")
    assert group_id == "lcg-gpua-3"


def test_resource_manager_error_lists_non_empty_labels() -> None:
    manager = ResourceManager(
        [
            {"name": "GPU组-A", "id": "lcg-gpua-1", "gpu_type": "GPUA", "location": ""},
            {"name": "GPU组-C", "id": "lcg-gpua-3", "gpu_type": "GPUA", "location": ""},
        ]
    )

    with pytest.raises(ValueError) as exc_info:
        manager.get_recommended_config("8xGPUA", prefer_location="not-found")

    message = str(exc_info.value)
    assert "Available locations: GPU组-A, GPU组-C" in message
    assert "Available locations: , " not in message


def test_resource_manager_no_preference_picks_first_group() -> None:
    """Without prefer_location, get_recommended_config picks the first group.

    This documents the behaviour that caused the queuing bug: when
    _resolve_run_resource_and_location lost the auto-selected group name
    (selected_location was empty and selected_group_name was not forwarded),
    the job was submitted to the first config group regardless of availability.
    """
    manager = ResourceManager(
        [
            {"name": "GPU组-A", "id": "lcg-gpua-1", "gpu_type": "GPUA"},
            {"name": "GPU组-B", "id": "lcg-gpua-2", "gpu_type": "GPUA"},
        ]
    )

    _, group_id = manager.get_recommended_config("8xGPUA", prefer_location=None)
    assert group_id == "lcg-gpua-1"  # always first → wrong if GPUs are on group 2


def test_autoselect_location_fallback_uses_group_name() -> None:
    """Regression: find_best_compute_group_location must return group name
    when location is empty so that run.py can forward it to the API."""
    from unittest.mock import MagicMock

    from inspire.cli.utils.compute_group_autoselect import find_best_compute_group_location
    from inspire.platform.openapi.models import ComputeGroup

    fake_best = MagicMock()
    fake_best.group_id = "lcg-gpua-2"
    fake_best.group_name = "GPU组-B"

    api = MagicMock()
    api.resource_manager.compute_groups = [
        ComputeGroup(
            name="GPU组-A",
            compute_group_id="lcg-gpua-1",
            gpu_type=GPUType.GPUA,
            location="",
        ),
        ComputeGroup(
            name="GPU组-B",
            compute_group_id="lcg-gpua-2",
            gpu_type=GPUType.GPUA,
            location="",
        ),
    ]

    import inspire.cli.utils.compute_group_autoselect as cga_mod

    original = cga_mod.browser_api_module.find_best_compute_group_accurate

    try:
        cga_mod.browser_api_module.find_best_compute_group_accurate = MagicMock(
            return_value=fake_best
        )

        best, selected_location, selected_group_name = find_best_compute_group_location(
            api, gpu_type="GPUA", min_gpus=8
        )

        assert best is fake_best
        # location is empty because config entries have no location field
        assert selected_location == ""
        # group name must be populated so run.py can use it as fallback
        assert selected_group_name == "GPU组-B"

        # Verify the fallback produces correct group selection
        location = selected_location or selected_group_name or None
        manager = ResourceManager(
            [
                {"name": "GPU组-A", "id": "lcg-gpua-1", "gpu_type": "GPUA"},
                {"name": "GPU组-B", "id": "lcg-gpua-2", "gpu_type": "GPUA"},
            ]
        )
        _, group_id = manager.get_recommended_config("8xGPUA", prefer_location=location)
        assert group_id == "lcg-gpua-2"  # must match auto-selected, not first
    finally:
        cga_mod.browser_api_module.find_best_compute_group_accurate = original
