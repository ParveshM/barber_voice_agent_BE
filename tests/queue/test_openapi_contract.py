from pathlib import Path

import yaml

from app.core.config import Settings
from app.main import create_app

HTTP_METHODS = {"get", "post", "put", "patch", "delete"}


def _resolve_param(param: dict[str, object], contract: dict[str, object]) -> dict[str, object]:
    ref = param.get("$ref")
    if isinstance(ref, str) and ref.startswith("#/components/parameters/"):
        name = ref.removeprefix("#/components/parameters/")
        components = contract["components"]
        assert isinstance(components, dict)
        params = components["parameters"]
        assert isinstance(params, dict)
        resolved = params[name]
        assert isinstance(resolved, dict)
        return resolved
    return param


def test_fastapi_openapi_matches_contract(tmp_path: Path) -> None:
    contract_path = Path("docs/api/openapi.yaml")
    contract = yaml.safe_load(contract_path.read_text(encoding="utf-8"))

    db_path = tmp_path / "contract.db"
    app = create_app(
        Settings(
            app_env="local",
            log_level="INFO",
            database_url=f"sqlite:///{db_path.as_posix()}",
            barber_pin="0000",
        )
    )
    generated = app.openapi()

    contract_ops = {
        (path, method.lower()): spec
        for path, methods in contract["paths"].items()
        for method, spec in methods.items()
        if method.lower() in HTTP_METHODS
    }
    generated_ops = {
        (path, method.lower()): spec
        for path, methods in generated["paths"].items()
        for method, spec in methods.items()
        if method.lower() in HTTP_METHODS
    }

    assert set(generated_ops.keys()) == set(contract_ops.keys())

    for key, contract_spec in contract_ops.items():
        gen_spec = generated_ops[key]

        contract_params = {
            (resolved["name"], resolved["in"])
            for p in contract_spec.get("parameters", [])
            for resolved in [_resolve_param(p, contract)]
        }
        gen_params = {(p["name"], p["in"]) for p in gen_spec.get("parameters", [])}
        assert gen_params == contract_params, f"Parameter mismatch for {key}"

        contract_codes = set(contract_spec.get("responses", {}).keys())
        gen_codes = set(gen_spec.get("responses", {}).keys())
        assert contract_codes.issubset(gen_codes), f"Missing response codes for {key}"

        if key in {("/health", "get"), ("/auth/login", "post")}:
            assert not gen_spec.get("security"), f"Unexpected security on public endpoint {key}"
        else:
            assert {"BearerAuth": []} in gen_spec.get("security", []), (
                f"Missing BearerAuth security on protected endpoint {key}"
            )
