"""Configured LAN validation uses only workflow-specific metadata."""

from unittest.mock import Mock

import pytest

from comfy_cli.command import workflow as workflow_cmd
from comfy_cli.cql import _net, loader
from comfy_cli.cql.engine import LoadError
from comfy_cli.output.renderer import reset_renderer_for_testing
from tests.comfy_cli.command.test_workflow_validate import (
    _object_info,
    _run,
    _valid_workflow,
    _write,
)
from tests.comfy_cli.test_validate_lowers_ui import _object_info as _ui_object_info
from tests.comfy_cli.test_validate_lowers_ui import _sd15_ui

HOST = "192.168.1.77"
PORT = 8188


@pytest.fixture(autouse=True)
def reset_renderer():
    reset_renderer_for_testing()
    yield
    reset_renderer_for_testing()


@pytest.mark.parametrize("host", [HOST, "127.0.0.1"])
@pytest.mark.parametrize(
    ("workflow_factory", "catalog_factory", "is_ui"),
    [(_valid_workflow, _object_info, False), (_sd15_ui, _ui_object_info, True)],
)
def test_configured_target_loads_only_workflow_classes(
    tmp_path, capsys, monkeypatch, workflow_factory, catalog_factory, is_ui, host
):
    monkeypatch.delenv("COMFY_OBJECT_INFO_FILE", raising=False)
    monkeypatch.setenv("COMFY_EXACT_WORKFLOW_SCHEMAS", "1")
    monkeypatch.setenv("COMFY_LOCAL_URL", f"http://{host}:{PORT}")
    wf = workflow_factory()
    path = _write(tmp_path, "workflow.json", wf)
    subset = Mock(return_value=catalog_factory())
    full = Mock(side_effect=AssertionError("full catalog must not be fetched"))
    monkeypatch.setattr(loader, "load_workflow_object_info", subset)
    monkeypatch.setattr(loader, "resilient_load_object_info", full)

    code, envelope, _ = _run(
        workflow_cmd.app,
        ["validate", "--workflow", path, "--where", "local", "--host", host, "--port", str(PORT)],
        capsys,
    )

    assert code == 0
    assert envelope["data"]["valid"] is True
    assert bool(envelope["data"].get("converted_from_ui")) is is_ui
    subset.assert_called_once_with(wf, host=host, port=PORT)
    full.assert_not_called()


@pytest.mark.parametrize("offline_source", ["input", "environment"])
def test_offline_catalog_takes_precedence(tmp_path, capsys, monkeypatch, offline_source):
    wf = _write(tmp_path, "workflow.json", _valid_workflow())
    catalog = _write(tmp_path, "object_info.json", _object_info())
    monkeypatch.setattr(_net, "is_configured_lan_target", Mock(return_value=True))
    subset = Mock(side_effect=AssertionError("offline validation must not fetch metadata"))
    monkeypatch.setattr(loader, "load_workflow_object_info", subset)
    args = ["validate", "--workflow", wf, "--where", "local", "--host", HOST, "--port", str(PORT)]
    if offline_source == "input":
        # Explicit input wins even over an environment-pinned catalog.
        monkeypatch.setenv("COMFY_OBJECT_INFO_FILE", str(tmp_path / "missing.json"))
        args.extend(["--input", catalog])
    else:
        monkeypatch.setenv("COMFY_OBJECT_INFO_FILE", catalog)

    code, envelope, _ = _run(workflow_cmd.app, args, capsys)

    assert code == 0
    assert envelope["data"]["valid"] is True
    subset.assert_not_called()


def test_lan_metadata_failure_uses_existing_error_envelope(tmp_path, capsys, monkeypatch):
    monkeypatch.delenv("COMFY_OBJECT_INFO_FILE", raising=False)
    path = _write(tmp_path, "workflow.json", _valid_workflow())
    monkeypatch.setattr(_net, "is_configured_lan_target", Mock(return_value=True))
    monkeypatch.setattr(
        loader, "load_workflow_object_info", Mock(side_effect=LoadError("missing class", details={"node": "X"}))
    )
    full = Mock(side_effect=AssertionError("must not fall back to full catalog"))
    monkeypatch.setattr(loader, "resilient_load_object_info", full)

    code, envelope, _ = _run(
        workflow_cmd.app,
        ["validate", "--workflow", path, "--where", "local", "--host", HOST, "--port", str(PORT)],
        capsys,
    )

    assert code == 1
    assert envelope["error"]["code"] == "cql_no_graph"
    assert envelope["error"]["details"]["node"] == "X"
    full.assert_not_called()


@pytest.mark.parametrize(("where", "matching"), [("local", False), ("cloud", True)])
def test_other_targets_keep_full_loader(tmp_path, capsys, monkeypatch, where, matching):
    monkeypatch.delenv("COMFY_OBJECT_INFO_FILE", raising=False)
    path = _write(tmp_path, "workflow.json", _valid_workflow())
    monkeypatch.setattr(_net, "is_configured_lan_target", Mock(return_value=matching))
    subset = Mock(side_effect=AssertionError("other targets use the existing loader"))
    full = Mock(return_value=_object_info())
    monkeypatch.setattr(loader, "load_workflow_object_info", subset)
    monkeypatch.setattr(loader, "resilient_load_object_info", full)

    code, envelope, _ = _run(
        workflow_cmd.app,
        ["validate", "--workflow", path, "--where", where, "--host", HOST, "--port", str(PORT)],
        capsys,
    )

    assert code == 0
    assert envelope["data"]["valid"] is True
    subset.assert_not_called()
    full.assert_called_once()
