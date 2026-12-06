import io
import json
from unittest.mock import MagicMock

import pytest
import typer

from comfy_cli.command.run import execute, preflight
from comfy_cli.cql import engine
from comfy_cli.cql._net import is_configured_lan_target
from comfy_cli.cql.loader import load_workflow_object_info

HOST = "192.168.1.12"
SUBGRAPH = "11111111-1111-1111-1111-111111111111"
INNER = "22222222-2222-2222-2222-222222222222"


def _server(monkeypatch, schemas):
    calls = []

    def open_request(request, timeout):
        url = request.full_url
        calls.append(url)
        name = url.rsplit("/", 1)[-1]
        return io.BytesIO(json.dumps({name: schemas[name]} if name in schemas else {}).encode())

    monkeypatch.setattr(engine._opener, "open", open_request)
    return calls


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setenv("COMFY_LOCAL_URL", f"http://{HOST}:8188")
    monkeypatch.setattr("comfy_cli.command.run.check_comfy_server_running", lambda *a, **k: True)


def test_exact_target_is_non_loopback_and_requires_matching_effective_port(monkeypatch):
    monkeypatch.setenv("COMFY_LOCAL_URL", "http://EXAMPLE.lan")
    assert is_configured_lan_target("example.lan", 8188)
    assert not is_configured_lan_target("example.lan", 8189)
    assert not is_configured_lan_target("other.lan", 8188)
    monkeypatch.setenv("COMFY_LOCAL_URL", "http://localhost:8188")
    assert not is_configured_lan_target("localhost", 8188)


def test_api_subset_deduplicates_and_discards_unrequested_keys(configured, monkeypatch):
    calls = _server(monkeypatch, {"A": {}, "B": {}})
    workflow = {"1": {"class_type": "A"}, "2": {"class_type": "A"}, "3": {"class_type": "B"}}
    assert load_workflow_object_info(workflow, host=HOST, port=8188) == {"A": {}, "B": {}}
    assert calls == [f"http://{HOST}:8188/object_info/A", f"http://{HOST}:8188/object_info/B"]


def test_editor_active_subgraphs_only_and_cycle_safe(configured, monkeypatch):
    calls = _server(monkeypatch, {"A": {}, "B": {}})
    workflow = {
        "nodes": [
            {"id": 1, "type": "A"},
            {"id": 2, "type": "A"},
            {"id": 3, "type": SUBGRAPH},
            {"id": 4, "type": SUBGRAPH},
            {"id": 5, "type": "Note"},
            {"id": 6, "type": "Muted", "mode": 2},
            {"id": 7, "type": "Bypass", "mode": 4},
        ],
        "links": [],
        "definitions": {
            "subgraphs": [
                {"id": SUBGRAPH, "nodes": [{"id": 1, "type": "B"}, {"id": 2, "type": INNER}]},
                {"id": INNER, "nodes": [{"id": 3, "type": SUBGRAPH}, {"id": 4, "type": "A"}]},
                {"id": "33333333-3333-3333-3333-333333333333", "nodes": [{"id": 1, "type": "Unused"}]},
            ]
        },
    }
    assert load_workflow_object_info(workflow, host=HOST, port=8188) == {"A": {}, "B": {}}
    assert calls == [f"http://{HOST}:8188/object_info/A", f"http://{HOST}:8188/object_info/B"]


def test_unknown_class_fails_closed(configured, monkeypatch):
    calls = _server(monkeypatch, {})
    with pytest.raises(engine.LoadError, match="Unknown workflow node class 'Missing'"):
        load_workflow_object_info({"1": {"class_type": "Missing"}}, host=HOST, port=8188)
    assert calls == [f"http://{HOST}:8188/object_info/Missing"]


def test_api_print_prompt_does_not_fetch(configured, monkeypatch):
    calls = _server(monkeypatch, {})
    execute(
        "", HOST, 8188, print_prompt=True, preloaded=({"1": {"class_type": "A", "inputs": {}}}, "test", False, True)
    )
    assert calls == []


def test_paid_api_node_requires_consent(configured, monkeypatch):
    calls = _server(monkeypatch, {"Paid": {"api_node": True}})
    monkeypatch.setattr("comfy_cli.command.run.sys.stdin.isatty", lambda: False)
    submit = MagicMock()
    monkeypatch.setattr("comfy_cli.command.run.WorkflowExecution", submit)
    with pytest.raises(typer.Exit):
        execute("", HOST, 8188, preloaded=({"1": {"class_type": "Paid", "inputs": {}}}, "test", False, True))
    submit.assert_not_called()
    assert calls == [f"http://{HOST}:8188/object_info/Paid"]


def test_editor_schema_reused_for_preflight(configured, monkeypatch):
    calls = _server(monkeypatch, {"Paid": {"api_node": True}})
    monkeypatch.setattr("comfy_cli.command.run.sys.stdin.isatty", lambda: False)
    submit = MagicMock()
    monkeypatch.setattr("comfy_cli.command.run.WorkflowExecution", submit)
    workflow = {"nodes": [{"id": 1, "type": "Paid"}, {"id": 2, "type": "Paid"}], "links": []}
    with pytest.raises(typer.Exit):
        execute("", HOST, 8188, preloaded=(workflow, "test", True, True))
    submit.assert_not_called()
    assert calls == [f"http://{HOST}:8188/object_info/Paid"]


def test_both_schema_caps_are_128_mib():
    assert engine._MAX_OBJECT_INFO_BYTES == 128 * 1024 * 1024
    assert preflight._MAX_OBJECT_INFO_BYTES == 128 * 1024 * 1024
