import io
import json
from unittest.mock import MagicMock

import pytest
import typer

from comfy_cli.command.run import execute, preflight
from comfy_cli.cql import engine
from comfy_cli.cql._net import is_configured_lan_target, uses_exact_workflow_schemas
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
    monkeypatch.setenv("COMFY_LOCAL_URL", "http://[fd00::12]:8188")
    assert is_configured_lan_target("[fd00::12]", 8188)
    assert not is_configured_lan_target("[fd00::13]", 8188)


@pytest.mark.parametrize(
    ("opt_in", "url", "host", "port", "expected"),
    [
        ("1", "http://127.0.0.1:19268", "127.0.0.1", 19268, True),
        ("1", "http://[::1]:19268", "[::1]", 19268, True),
        ("0", "http://127.0.0.1:19268", "127.0.0.1", 19268, False),
        (None, "http://127.0.0.1:19268", "127.0.0.1", 19268, False),
        ("1", "http://127.0.0.1:19268", "127.0.0.1", 8188, False),
        ("1", "http://127.0.0.1:19268", "localhost", 19268, False),
        ("1", "http://127.0.0.1", "127.0.0.1", 8188, False),
        ("1", "http://127.0.0.1:invalid", "127.0.0.1", 19268, False),
        ("1", None, "127.0.0.1", 8188, False),
    ],
)
def test_exact_relay_requires_opt_in_and_matching_explicit_authority(monkeypatch, opt_in, url, host, port, expected):
    monkeypatch.delenv("COMFY_OBJECT_INFO_FILE", raising=False)
    for name, value in [("COMFY_EXACT_WORKFLOW_SCHEMAS", opt_in), ("COMFY_LOCAL_URL", url)]:
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)

    assert uses_exact_workflow_schemas(host, port) is expected
    assert not is_configured_lan_target(host, port)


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


def test_slots_include_dormant_and_legacy_named_subgraphs(configured, monkeypatch):
    calls = _server(monkeypatch, {"Dormant": {}})
    workflow = {
        "nodes": [{"id": 1, "type": "Old Subgraph", "mode": 2}],
        "links": [],
        "definitions": {
            "subgraphs": [
                {
                    "id": SUBGRAPH,
                    "name": "Old Subgraph",
                    "nodes": [
                        {"id": 2, "type": "Dormant", "mode": 4},
                        {"id": 3, "type": "Missing"},
                    ],
                }
            ]
        },
    }
    assert load_workflow_object_info(workflow, host=HOST, port=8188, for_slots=True) == {"Dormant": {}}
    assert [url.rsplit("/", 1)[-1] for url in calls] == ["Dormant", "Missing"]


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


@pytest.mark.parametrize("host", [HOST, "127.0.0.1"])
def test_paid_api_node_requires_consent(configured, monkeypatch, host):
    monkeypatch.setenv("COMFY_LOCAL_URL", f"http://{host}:8188")
    monkeypatch.setenv("COMFY_EXACT_WORKFLOW_SCHEMAS", "1")
    monkeypatch.delenv("COMFY_OBJECT_INFO_FILE", raising=False)
    calls = _server(monkeypatch, {"Paid": {"api_node": True}})
    monkeypatch.setattr("comfy_cli.command.run.sys.stdin.isatty", lambda: False)
    submit = MagicMock()
    monkeypatch.setattr("comfy_cli.command.run.WorkflowExecution", submit)
    with pytest.raises(typer.Exit):
        execute("", host, 8188, preloaded=({"1": {"class_type": "Paid", "inputs": {}}}, "test", False, True))
    submit.assert_not_called()
    assert calls == [f"http://{host}:8188/object_info/Paid"]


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


@pytest.mark.parametrize("ambiguous", [False, True])
@pytest.mark.parametrize("requested", ["vae.safetensors", "old/vae.safetensors"])
def test_run_normalizes_only_a_unique_installed_model_path(configured, monkeypatch, tmp_path, ambiguous, requested):
    options = ["models-x/vae.safetensors", "models-x/._vae.safetensors", "../vae.safetensors"]
    if ambiguous:
        options += ["models-y/vae.safetensors"]
    calls = _server(
        monkeypatch,
        {
            "VAELoader": {"input": {"required": {"vae_name": [options]}}, "output": ["VAE"]},
            "VAEOutput": {"input": {"required": {"vae": ["VAE"]}}, "output_node": True},
        },
    )
    workflow = {
        "1": {"class_type": "VAELoader", "inputs": {"vae_name": requested}},
        "2": {"class_type": "VAEOutput", "inputs": {"vae": ["1", 0]}},
    }
    path = tmp_path / "workflow.json"
    original = json.dumps(workflow)
    path.write_text(original)
    submit = MagicMock(side_effect=RuntimeError("mock submit"))
    monkeypatch.setattr("comfy_cli.command.run.WorkflowExecution", submit)
    if ambiguous:
        with pytest.raises(typer.Exit):
            execute(str(path), HOST, 8188)
        submit.assert_not_called()
    else:
        with pytest.raises(RuntimeError, match="mock submit"):
            execute(str(path), HOST, 8188)
        assert submit.call_args.args[0]["1"]["inputs"]["vae_name"] == "models-x/vae.safetensors"
    assert [url.rsplit("/", 1)[-1] for url in calls] == ["VAELoader", "VAEOutput"]
    assert path.read_text() == original


@pytest.mark.parametrize("node_class", [".", ".."])
def test_workflow_class_cannot_change_the_exact_lookup_endpoint(configured, monkeypatch, node_class):
    calls = _server(monkeypatch, {})
    with pytest.raises(engine.LoadError, match="Invalid class name"):
        load_workflow_object_info({"1": {"class_type": node_class}}, host=HOST, port=8188)
    assert not calls


def test_both_schema_caps_are_128_mib():
    assert engine._MAX_OBJECT_INFO_BYTES == 128 * 1024 * 1024
    assert preflight._MAX_OBJECT_INFO_BYTES == 128 * 1024 * 1024
