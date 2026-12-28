"""Every example body in the Postman collection is valid for the API request model it is sent to."""

import json
import re

import pytest

from forgeops.docsgen import BODY_EXAMPLES, PATH_VARIABLES

pytestmark = pytest.mark.unit

DEFAULTS = {**PATH_VARIABLES, "period_start": "2026-12-20", "period_end": "2026-12-26"}


def _request_models() -> dict[str, type]:
    """Map OpenAPI component names to the Pydantic models FastAPI generated them from."""
    from fastapi.routing import APIRoute

    from forgeops.api.app import create_app
    from forgeops.docsgen import _api_routes

    models = {}
    for route in _api_routes(create_app()):
        original = route.original_route if hasattr(route, "original_route") else route
        assert isinstance(original, APIRoute)
        for param in original.dependant.body_params:
            annotation = param.field_info.annotation
            if isinstance(annotation, type):
                models[annotation.__name__] = annotation
    return models


MODELS = _request_models()


@pytest.mark.parametrize("schema_name", sorted(BODY_EXAMPLES))
def test_example_matches_request_model(schema_name):
    assert schema_name in MODELS, f"{schema_name} is not a request body of any endpoint"
    raw = json.dumps(BODY_EXAMPLES[schema_name])
    raw = re.sub(r"\{\{(\w+)\}\}", lambda m: str(DEFAULTS[m.group(1)]), raw)
    MODELS[schema_name].model_validate(json.loads(raw))
