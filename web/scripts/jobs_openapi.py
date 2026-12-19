"""Export the Studio job list contract without starting the service."""
import json
import sys
from pathlib import Path

from fastapi.openapi.utils import get_openapi

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))

from ilbench.server.api.routes_jobs import router

routes = [route for route in router.routes if route.path == '/jobs']
schema = get_openapi(title='Studio jobs', version='1', routes=routes)
schema['paths']['/api/jobs'] = schema['paths'].pop('/jobs')
print(json.dumps(schema))
