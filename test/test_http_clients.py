"""Outbound calls are found by following the code to a real HTTP client, not by the client's name."""
import pytest

import index_project


@pytest.fixture
def project(tmp_path):
    def build(files):
        for name, text in files.items():
            target = tmp_path / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")

        def calls(path):
            found = index_project._outbound_http_calls(path, files[path], root=str(tmp_path))
            return {(c["method"], c["path"], c["caller"]) for c in found}
        return calls
    return build


def test_wrapper_object_without_leading_slash_from_a_vue_store(project):
    calls = project({
        "src/common/api.service.js": """
import axios from "axios";
import { API_URL } from "@/common/config";
const ApiService = {
  init() { axios.defaults.baseURL = API_URL; },
  post(resource, params) { return axios.post(`${resource}`, params); },
  get(resource, slug = "") { return axios.get(`${resource}/${slug}`); },
};
export default ApiService;
export const CommentsService = {
  get(slug) { return ApiService.get("articles", `${slug}/comments`); },
};
""",
        "src/common/config.js": 'export const API_URL = "https://api.example.test/api";\n',
        "src/store/auth.js": """
import ApiService from "@/common/api.service";
const actions = {
  login(context, credentials) { return ApiService.post("users/login", { user: credentials }); },
};
""",
    })
    assert calls("src/store/auth.js") == {("POST", "/users/login", "login")}
    # The wrapper itself does not know the route, so it is not a consumer of any.
    assert calls("src/common/api.service.js") == {("GET", "/articles/{id}/comments", "get")}


def test_request_function_with_a_configuration_object(project):
    calls = project({
        "src/utils/request.js": """
import axios from 'axios'
const service = axios.create({ baseURL: process.env.VUE_APP_BASE_API, timeout: 5000 })
export default service
""",
        "src/api/article.js": """
import request from '@/utils/request'
export function createArticle(data) { return request({ url: '/article/create', method: 'post', data }) }
export function fetchList(query) { return request({ url: '/article/list', params: query }) }
""",
    })
    assert calls("src/api/article.js") == {("POST", "/article/create", "createArticle"),
                                           ("GET", "/article/list", "fetchList")}


def test_angular_service_injected_in_another_service(project):
    calls = project({
        "src/app/api.service.ts": """
import { HttpClient } from '@angular/common/http';
export class ApiService {
  constructor(private http: HttpClient) {}
  put(path: string, body: Object = {}) { return this.http.put(`${environment.api_url}${path}`, body); }
}
""",
        "src/app/user.service.ts": """
import { ApiService } from './api.service';
export class UserService {
  constructor(private apiService: ApiService) {}
  update(user) { return this.apiService.put('/user', { user }); }
}
""",
    })
    assert calls("src/app/user.service.ts") == {("PUT", "/user", "update")}


def test_generated_client_that_receives_the_options_as_an_object(project):
    calls = project({
        "src/http-client.ts": """
export class HttpClient2 {
  baseUrl = "https://api.example.test/api";
  request = async ({ path, method, ...params }) => {
    return fetch(`${this.baseUrl}${path}`, { ...params, method });
  };
}
""",
        "src/api.ts": """
import { HttpClient2 } from "./http-client";
export class Api extends HttpClient2 {
  articles = {
    deleteArticle: (slug: string) => this.request({ path: `/articles/${slug}`, method: "DELETE" }),
  };
}
""",
    })
    # `this` belongs to the class even inside an arrow function of an object literal.
    assert calls("src/api.ts") == {("DELETE", "/api/articles/{id}", "deleteArticle")}


def test_instance_of_a_class_over_ky_and_plain_fetch(project):
    calls = project({
        "src/http.ts": """
import ky from 'ky'
class Http {
  private client = ky.create({ prefixUrl: '/api' })
  get(url: string) { return this.client.get(url).json() }
}
export const http = new Http()
""",
        "src/songs.ts": """
import { http } from './http'
export const songs = {
  fetch: async (id: string) => await http.get(`songs/${id}`),
  async like() { await fetch('/api/interaction/like', { method: 'POST' }) },
}
""",
    })
    assert calls("src/songs.ts") == {("GET", "/api/songs/{id}", "fetch"), ("POST", "/api/interaction/like", "like")}


def test_client_returned_by_a_hook(project):
    calls = project({
        "src/useApi.ts": """
import { useCallback } from 'react';
export function useApi() {
  const post = useCallback((url: string, body: any) => fetch(url, { method: 'POST', body }), []);
  return { post };
}
""",
        "src/Form.tsx": """
import { useApi } from './useApi';
export function Form() {
  const { post } = useApi();
  const save = () => post('/teams/join', {});
  return <button onClick={save} />;
}
""",
    })
    assert calls("src/Form.tsx") == {("POST", "/teams/join", "save")}


@pytest.mark.parametrize("source", [
    "const cache = new Map(); export const a = () => cache.get('users/login');",
    "import _ from 'lodash'; export const a = (o) => _.get(o, 'users/login');",
    "export const a = (router) => router.push('/users/login');",
    "export const a = (path) => fetch(path);",
    "export const a = () => fetch('https://api.github.com/repos/a/b');",
    "export const a = () => fetch('/i18n/es.json');",
    "app.get('/users/login', (req, res) => res.send(''));",
])
def test_nothing_is_reported_without_a_known_route_and_a_real_client(project, source):
    assert project({"src/a.js": source})("src/a.js") == set()


def test_code_that_calls_itself_ends(project):
    calls = project({"src/a.js": """
export const get = (url) => again(url);
export const again = (url) => (url ? get(url) : fetch(url));
export const a = () => get('/loop/end');
"""})
    assert calls("src/a.js") == {("GET", "/loop/end", "a")}


def test_calls_already_known_are_not_repeated(tmp_path):
    source = "export const a = () => fetch('/orders');\n"
    (tmp_path / "a.js").write_text(source, encoding="utf-8")
    assert index_project._outbound_http_calls("a.js", source, ["CROSS_CALL: GET /orders FROM a"], str(tmp_path)) == []
