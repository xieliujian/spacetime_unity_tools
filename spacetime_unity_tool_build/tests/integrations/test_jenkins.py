"""验证 Jenkins HTTP 适配器的 Authorization binding 和短期租约边界。"""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from typing import cast

import pytest

from configuration.model import SecretRef
from integrations.http import UrllibHttpTransport
from integrations.jenkins import JenkinsJobClient
from ports.ci import CiJobRequest
from ports.http import HttpRequest, HttpResponse, SecretHttpTarget
from ports.secrets import SecretLease, SecretLeaseRequest


class _Lease(SecretLease):
    """保存一次 Jenkins 请求的测试租约。"""

    def __init__(self) -> None:
        """初始化关闭计数和解析记录。"""
        self.close_calls = 0
        self.resolve_calls: list[str] = []

    def resolve(self, binding_id: str) -> str:
        """返回测试 Authorization 值并记录 opaque binding。"""
        self.resolve_calls.append(binding_id)
        return "Bearer jenkins-secret"

    def close(self) -> None:
        """记录租约关闭。"""
        self.close_calls += 1

    def __repr__(self) -> str:
        """返回不含秘密的租约表示。"""
        return "JenkinsLease(<redacted>)"


class _SecretProvider:
    """为每次 Jenkins HTTP 操作申请独立租约。"""

    def __init__(self) -> None:
        """初始化租约和申请记录。"""
        self.leases: list[_Lease] = []
        self.requests: list[SecretLeaseRequest] = []

    def acquire(self, request: SecretLeaseRequest) -> SecretLease:
        """记录申请并返回本次操作专用租约。"""
        self.requests.append(request)
        lease = _Lease()
        self.leases.append(lease)
        return lease


class _Transport:
    """验证 Authorization binding 后返回固定 Jenkins 响应。"""

    def __init__(self, responses: list[HttpResponse]) -> None:
        """保存响应序列和请求记录。"""
        self.responses = responses
        self.requests: list[HttpRequest] = []

    def send(self, request: HttpRequest) -> HttpResponse:
        """确认 transport 在发送边界解析秘密。"""
        self.requests.append(request)
        assert len(request.secret_bindings) == 1
        binding = request.secret_bindings[0]
        assert binding.target is SecretHttpTarget.AUTHORIZATION
        assert binding.slot == "Authorization"
        assert request.secret_lease is not None
        assert request.secret_lease.resolve(binding.binding_id) == "Bearer jenkins-secret"
        if not self.responses:
            raise AssertionError("fake Jenkins 响应队列为空")
        return self.responses.pop(0)


def test_jenkins_client_uses_short_lived_authorization_lease_for_each_operation() -> None:
    """验证触发、查询、取消均使用独立 lease 且不泄漏秘密。"""
    provider = _SecretProvider()
    transport = _Transport(
        [
            HttpResponse(201, (("Location", "https://jenkins.example/queue/item/7/"),), b""),
            HttpResponse(200, (), b'{"executable":{"number":12},"result":null,"building":true}'),
            HttpResponse(200, (), b""),
        ]
    )
    client = JenkinsJobClient(
        "https://jenkins.example",
        transport,
        credential=SecretRef("secret://env/JENKINS_TOKEN"),
        secret_provider=provider,
    )

    handle = client.trigger(CiJobRequest("build-job", (("BUILD_ID", "b1"),), "req-1"))
    client.get_status(handle)
    assert client.cancel(handle)

    assert len(provider.requests) == 3
    assert all(request.binding_ids == ("jenkins-authorization",) for request in provider.requests)
    assert all(lease.close_calls == 1 for lease in provider.leases)
    assert all("jenkins-secret" not in repr(request) for request in transport.requests)


def test_jenkins_client_closes_lease_when_transport_fails() -> None:
    """验证 Jenkins transport 异常路径也释放已经获取的租约。"""
    provider = _SecretProvider()

    class FailingTransport:
        """注入网络失败的 transport。"""

        def send(self, request: HttpRequest) -> HttpResponse:
            """抛出不含秘密的连接异常。"""
            raise ConnectionError("jenkins unavailable")

    client = JenkinsJobClient(
        "https://jenkins.example",
        FailingTransport(),
        credential=SecretRef("secret://env/JENKINS_TOKEN"),
        secret_provider=provider,
    )

    with pytest.raises(ConnectionError):
        client.trigger(CiJobRequest("build-job", (), "req-1"))

    assert len(provider.leases) == 1
    assert provider.leases[0].close_calls == 1


def test_jenkins_client_fetches_crumb_before_parameterized_upload_trigger() -> None:
    """验证安全开启时先取 crumb，再携带授权头触发参数化 Upload 任务。"""
    provider = _SecretProvider()
    transport = _Transport(
        [
            HttpResponse(
                200,
                (),
                b'{"crumbRequestField":"Jenkins-Crumb","crumb":"crumb-value"}',
            ),
            HttpResponse(201, (("Location", "https://jenkins.example/queue/item/8/"),), b""),
        ]
    )
    client = JenkinsJobClient(
        "https://jenkins.example",
        transport,
        credential=SecretRef("secret://env/JENKINS_TOKEN"),
        secret_provider=provider,
    )
    request = CiJobRequest(
        "upload-job",
        (("PLATFORM", "android"), ("RESOURCE_COMMIT", "a" * 40)),
        "req-upload",
    )

    handle = client.trigger_parameterized_with_crumb(request)

    assert handle.queue_id == "8"
    assert transport.requests[0].method.value == "GET"
    assert transport.requests[0].url.endswith("/crumbIssuer/api/json")
    assert transport.requests[1].method.value == "POST"
    assert transport.requests[1].url.endswith("/job/upload-job/buildWithParameters")
    assert ("Jenkins-Crumb", "crumb-value") in transport.requests[1].headers
    assert len(provider.leases) == 2
    assert all(lease.close_calls == 1 for lease in provider.leases)


def test_jenkins_client_falls_back_when_crumb_endpoint_is_disabled() -> None:
    """验证关闭安全校验的本地 Jenkins 返回 404 后仍可触发 Upload。"""
    class NoAuthTransport:
        """保存无认证请求并依次返回 404 与触发响应。"""

        def __init__(self) -> None:
            """初始化响应队列和请求记录。"""
            self.responses = [
                HttpResponse(404, (), b""),
                HttpResponse(201, (("Location", "/queue/item/9/"),), b""),
            ]
            self.requests: list[HttpRequest] = []

        def send(self, request: HttpRequest) -> HttpResponse:
            """记录请求并弹出队首响应。"""
            self.requests.append(request)
            return self.responses.pop(0)

    transport = NoAuthTransport()
    client = JenkinsJobClient("http://127.0.0.1:8080", transport)

    handle = client.trigger_parameterized_with_crumb(
        CiJobRequest("upload-job", (), "req-local")
    )

    assert handle.queue_id == "9"
    assert len(transport.requests) == 2
    assert all(len(request.secret_bindings) == 0 for request in transport.requests)


def test_jenkins_client_keeps_crumb_session_cookie_between_http_requests() -> None:
    """验证真实 HTTP 传输在取 crumb 与触发之间保留 JSESSIONID 会话 Cookie。"""
    class Handler(BaseHTTPRequestHandler):
        """模拟绑定会话 Cookie 并校验 CSRF crumb 的 Jenkins。"""

        protocol_version = "HTTP/1.1"

        def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler 固定回调名
            """返回 Crumb 并为当前客户端建立会话 Cookie。"""
            if self.path != "/crumbIssuer/api/json":
                self.send_error(404)
                return
            body = b'{"crumbRequestField":"Jenkins-Crumb","crumb":"crumb-cookie"}'
            self.send_response(200)
            self.send_header("Set-Cookie", "JSESSIONID=test-session; Path=/")
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler 固定回调名
            """要求同一会话 Cookie 和 crumb 后返回 Jenkins 队列 Location。"""
            cookie = self.headers.get("Cookie", "")
            crumb = self.headers.get("Jenkins-Crumb", "")
            content_length = int(self.headers.get("Content-Length", "0"))
            self.rfile.read(content_length)
            has_session = "JSESSIONID=test-session" in cookie
            if not has_session or crumb != "crumb-cookie":
                self.send_error(403)
                return
            self.send_response(201)
            self.send_header("Location", "/queue/item/12/")
            self.send_header("Content-Length", "0")
            self.send_header("Connection", "close")
            self.end_headers()

        def log_message(self, format: str, *args: object) -> None:
            """禁止测试服务器向标准错误输出访问日志。"""
            del format, args

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        host, port = cast(tuple[str, int], server.server_address)
        client = JenkinsJobClient(
            f"http://{host}:{port}",
            UrllibHttpTransport(),
        )
        handle = client.trigger_parameterized_with_crumb(
            CiJobRequest("upload-job", (("PLATFORM", "android"),), "cookie-test")
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    assert handle.queue_id == "12"
