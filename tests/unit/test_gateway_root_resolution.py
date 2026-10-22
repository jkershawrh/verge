"""TDD — gateway root resolution for env-configured deployments.

Regression (found live on OpenShift): ``python -m verge.gateway`` calls
``create_gateway(token=...)`` without ``verge_root``. The registry root
falls back to the ``VERGE_ROOT`` env var, but sibling paths (token store,
domains, access log, events) check the raw ``verge_root`` parameter and
fall back to ``Path.home()`` — under OpenShift's arbitrary UID, ``$HOME``
resolves to ``/`` and the TokenStore mkdir crashes every authenticated
/mcp call with a 500. The env-resolved root must drive every sibling
path, not just the registry.
"""

import pytest

pytestmark = pytest.mark.unit


def test_sibling_paths_resolve_from_verge_root_env_not_home(
    tmp_path, monkeypatch
):
    from fastapi.testclient import TestClient

    from verge.gateway import create_gateway

    registry = tmp_path / "registry"
    registry.mkdir()
    home_canary = tmp_path / "home-canary"
    home_canary.mkdir()

    monkeypatch.setenv("VERGE_ROOT", str(registry))
    monkeypatch.setenv("HOME", str(home_canary))

    # Exactly how python -m verge.gateway builds the app: token only.
    app = create_gateway(token="secret-token")
    client = TestClient(app)

    response = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        headers={"Authorization": "Bearer secret-token"},
    )
    assert response.status_code == 200, response.text

    # Token store must be a sibling of the env-resolved registry root…
    assert (tmp_path / "tokens").is_dir()
    # …and must never fall back to $HOME.
    assert not (home_canary / ".verge-tokens").exists()
