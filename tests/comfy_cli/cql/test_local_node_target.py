"""Non-loopback object_info access requires an exact operator opt-in."""

import io

import pytest

from comfy_cli.cql import engine


class _Response:
    def __enter__(self):
        return io.BytesIO(b'{"Node /?#": {}}')

    def __exit__(self, *args):
        pass


def test_configured_exact_node_uses_encoded_path(monkeypatch):
    monkeypatch.setenv("COMFY_LOCAL_URL", "http://192.168.1.4:8188")
    requests = []
    monkeypatch.setattr(engine._opener, "open", lambda req, **kw: requests.append(req.full_url) or _Response())

    result = engine._load_from_target(mode="local", node_class="Node /?#")

    assert result == {"Node /?#": {}}
    assert requests == ["http://192.168.1.4:8188/object_info/Node%20%2F%3F%23"]


@pytest.mark.parametrize(
    ("configured", "host", "port", "node_class"),
    [
        (None, "192.168.1.4", 8188, "Node"),
        ("http://192.168.1.5:8188", "192.168.1.4", 8188, "Node"),
        ("http://192.168.1.4:8189", "192.168.1.4", 8188, "Node"),
        ("http://192.168.1.4", "192.168.1.4", 8189, "Node"),
        ("http://192.168.1.4:8188", "192.168.1.4", 8188, None),
        ("http://192.168.1.4:8188", "192.168.1.4", 8188, ""),
        ("http://192.168.1.4:notaport", "192.168.1.4", 8188, "Node"),
    ],
)
def test_unapproved_non_loopback_is_rejected_before_request(monkeypatch, configured, host, port, node_class):
    if configured is None:
        monkeypatch.delenv("COMFY_LOCAL_URL", raising=False)
    else:
        monkeypatch.setenv("COMFY_LOCAL_URL", configured)
    requests = []
    monkeypatch.setattr(engine._opener, "open", lambda *args, **kw: requests.append(args))

    with pytest.raises(engine.LoadError, match="non-loopback"):
        engine._load_from_target(mode="local", host=host, port=port, node_class=node_class)

    assert requests == []


def test_host_only_configuration_allows_default_port(monkeypatch):
    monkeypatch.setenv("COMFY_LOCAL_URL", "http://192.168.1.4")
    requests = []
    monkeypatch.setattr(engine._opener, "open", lambda req, **kw: requests.append(req.full_url) or _Response())

    engine._load_from_target(mode="local", host="192.168.1.4", port=8188, node_class="Node")

    assert requests == ["http://192.168.1.4:8188/object_info/Node"]
