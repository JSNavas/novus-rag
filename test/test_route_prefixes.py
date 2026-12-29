"""The full path of a route when another file writes its prefix."""
import re

import pytest

import index_project as I
import novus_mcp as M
import route_prefixes as R


def _write(folder, files):
    for name, text in files.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def _routes(folder, rel):
    routers = R.Routers(str(folder))
    lang = I.LANG_MAP[rel[rel.rindex("."):]]
    contracts = I.extract_all_chunks(rel, (folder / rel).read_text(encoding="utf-8"), lang, routers)["contracts"]
    return [f"{v} {p}" for c in contracts if c.startswith("ROUTES")
            for v, p in re.findall(r"(?:\| |; )([A-Z]+) (\S+) en ", c)]


FASTAPI = {
    "app/main.py": "from fastapi import FastAPI\nfrom app.api import router as api\napp = FastAPI()\n"
                   "app.include_router(api, prefix=settings.API_PREFIX)\n",
    "app/api.py": "from fastapi import APIRouter\nfrom app.routes import users, items\nfrom .routes.tags import router as tags\n"
                  "router = APIRouter()\nrouter.include_router(users.router, tags=['x'], prefix='/user')\n"
                  "router.include_router(items.router)\nrouter.include_router(tags, prefix='/tags')\n",
    "app/routes/__init__.py": "",
    "app/routes/users.py": "from fastapi import APIRouter\nrouter = APIRouter()\n\n@router.get('', name='me')\n"
                           "async def read_me():\n    pass\n\n@router.put(\n    '/photo',\n    response_model=X,\n)\n"
                           "async def photo():\n    pass\n",
    "app/routes/items.py": "from fastapi import APIRouter\nBASE = '/items'\nrouter = APIRouter(prefix=BASE)\n\n"
                           "@router.delete('/{id}')\ndef remove(id: int):\n    pass\n",
    "app/routes/tags.py": "from fastapi import APIRouter\nrouter = APIRouter()\n\n@router.get('/')\ndef tags():\n    pass\n",
}


def test_fastapi_joins_the_prefix_of_include_router(tmp_path):
    _write(tmp_path, FASTAPI)
    assert _routes(tmp_path, "app/routes/users.py") == ["GET /user", "PUT /user/photo"]
    assert _routes(tmp_path, "app/routes/items.py") == ["DELETE /items/{id}"]
    assert _routes(tmp_path, "app/routes/tags.py") == ["GET /tags"]


def test_flask_blueprints_and_methods(tmp_path):
    _write(tmp_path, {
        "shop/app.py": "from flask import Flask\nfrom shop import orders\n\ndef create_app():\n    app = Flask(__name__)\n"
                       "    app.register_blueprint(orders.views.blueprint, url_prefix='/orders')\n    return app\n",
        "shop/orders/__init__.py": "from . import views\n",
        "shop/orders/views.py": "from flask import Blueprint\nblueprint = Blueprint('orders', __name__)\n\n"
                                "@blueprint.route('/<int:id>', methods=['GET', 'DELETE'])\ndef one(id):\n    pass\n",
    })
    assert _routes(tmp_path, "shop/orders/views.py") == ["DELETE /orders/<int:id>", "GET /orders/<int:id>"]


def test_a_python_client_call_is_not_a_route(tmp_path):
    _write(tmp_path, {"client.py": "def load(api):\n    return api.get('/users')\n",
                      "check.py": "@mock.patch('app.api.get')\ndef test_x():\n    pass\n"})
    assert _routes(tmp_path, "client.py") == [] and _routes(tmp_path, "check.py") == []


@pytest.mark.parametrize("files, rel, expected", [
    ({"src/app.js": "const users = require('./routes/users');\nconst app = express();\napp.use('/api/users', auth, users);\n",
      "src/routes/users.js": "const router = require('express').Router();\nrouter.get('/:id', show);\nmodule.exports = router;\n"},
     "src/routes/users.js", ["GET /api/users/:id"]),
    ({"src/app.ts": "import express from 'express';\nimport { api } from './api/index.js';\nconst app = express();\napp.use('/v1', api);\n",
      "src/api/index.ts": "import orders from './orders';\nexport const api = Router();\napi.use('/orders', orders);\n",
      "src/api/orders.ts": "const ordersRouter = Router();\nordersRouter.route('/')\n  .get(auth('x, y'), list)\n  .post(create);\n"
                           "export default ordersRouter;\n"},
     "src/api/orders.ts", ["GET /v1/orders", "POST /v1/orders"]),
    ({"src/index.js": "const router = express.Router();\nconst all = [{ path: '/auth', route: authRoute }];\n"
                      "all.forEach((r) => {\n  router.use(r.path, r.route);\n});\n",
      "src/auth.js": "const router = express.Router();\nrouter.post('/login', login);\nmodule.exports = router;\n"},
     "src/auth.js", ["POST /login"]),
    ({"src/index.js": "const authRoute = require('./auth');\nconst all = [{ path: '/auth', route: authRoute }];\n"
                      "all.forEach((r) => {\n  router.use(r.path, r.route);\n});\n",
      "src/auth.js": "const router = express.Router();\nrouter.post('/login', login);\nmodule.exports = router;\n"},
     "src/auth.js", ["POST /auth/login"]),
    ({"src/server.js": "fastify.register(require('./items'), { prefix: '/items' });\n",
      "src/items.js": "module.exports = async function (fastify) {\n  fastify.get('/:id', one);\n};\n"},
     "src/items.js", ["GET /items/:id"]),
    ({"src/app.js": "app.use('/static', express.static('public'));\napp.get('/health', ok);\n"},
     "src/app.js", ["GET /health"]),
])
def test_node_routers(tmp_path, files, rel, expected):
    _write(tmp_path, files)
    assert _routes(tmp_path, rel) == expected


def test_routers_that_mount_each_other_do_not_hang(tmp_path):
    _write(tmp_path, {"a.js": "const b = require('./b');\nconst router = Router();\nrouter.use('/a', b);\nrouter.get('/x', f);\n"
                              "module.exports = router;\n",
                      "b.js": "const a = require('./a');\nconst router = Router();\nrouter.use('/b', a);\nrouter.get('/y', f);\n"
                              "module.exports = router;\n"})
    assert len(_routes(tmp_path, "a.js")) == 1


def test_changing_only_the_prefix_warns_about_the_client(tmp_path, monkeypatch):
    """`users.py` does not change: its routes move because `api.py` mounts it elsewhere."""
    _write(tmp_path, FASTAPI)
    old = FASTAPI["app/api.py"]
    new = old.replace("prefix='/user'", "prefix='/me'")
    _write(tmp_path, {"app/api.py": new})
    calls = []

    def consumers(_project, routes, limit=20):
        calls.extend(routes)
        return [("web", "src/api.ts (getUser)", "llama directo a `GET /user`")] if ("GET", "/user") in routes else []
    monkeypatch.setattr(M, "_consumers_of_routes", consumers)
    monkeypatch.setattr(M, "_field_consumer_findings", lambda *_: [])
    out = M.route_consumer_findings("api", {"app/api.py": old}, {"app/api.py": new}, root=str(tmp_path))
    assert len(out) == 1 and "`GET /user` ya no existe" in out[0] and "app/routes/users.py" in out[0]
    assert ("GET", "/tags") not in calls


def test_an_update_also_reads_the_files_a_changed_prefix_moves(tmp_path):
    _write(tmp_path, FASTAPI)
    assert R.Routers(str(tmp_path)).mounted_from({"app/api.py"}) == {
        "app/routes/users.py", "app/routes/items.py", "app/routes/tags.py"}
