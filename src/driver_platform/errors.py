"""统一错误契约。

原则「接口先行」：任何失败响应都必须是同一个形状，调用方（Agent / MCP 客户端）
只按 ``error.code`` 分支，不解析自然语言 ``message``，也不依赖 HTTP 状态码之外的信息。

    {"error": {"code": "tool_not_found", "message": "...", "details": null}}

``code`` 是稳定标识，属于对外契约；新增 code 算兼容变更，改名必须升 ``contract_version`` 主版本。

阶段 5 起信封里会**多一个可选的** ``request_id``（有请求/调用上下文时才出现）：HTTP 侧
本来可以靠响应头 ``X-Request-ID`` 关联日志，但 **stdio MCP 没有响应头**——如果不写进载荷，
MCP 调用方拿到失败就再也无法与服务端日志对上号。``code`` / ``message`` / ``details``
的形状与语义不变，这是兼容扩展（调用方本来就该忽略不认识的字段）。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from driver_platform.observability.context import current_request_id


class PlatformError(Exception):
    """平台内所有**预期**失败的基类。未预期异常不冒充这类错误。"""

    code = "internal_error"
    status_code = 500

    def __init__(self, message: str, *, details: list[dict[str, Any]] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details

    def to_payload(self, request_id: str | None = None) -> dict[str, Any]:
        """转成对外信封。

        ``request_id`` 不传就取当前上下文（HTTP 请求、MCP 调用都会先发号）；
        显式传值只给测试用——这样「信封里的 id」与「响应头/日志里的 id」只可能有一个来源。
        """
        payload: dict[str, Any] = {
            "error": {"code": self.code, "message": self.message, "details": self.details}
        }
        resolved = current_request_id() if request_id is None else request_id
        if resolved is not None:
            payload["error"]["request_id"] = resolved
        return payload


class InvalidRequestError(PlatformError):
    """请求体不符合接口约定（字段缺失、类型错误）。"""

    code = "invalid_request"
    status_code = 422


class ToolNotFoundError(PlatformError):
    """请求的工具名没有注册。"""

    code = "tool_not_found"
    status_code = 404


class InvalidArgumentsError(PlatformError):
    """工具存在，但 arguments 不满足该工具的 input_schema。"""

    code = "invalid_arguments"
    status_code = 422


class InvalidToolError(PlatformError):
    """插件作者写错了契约（工具名/版本号非法），属于启动期错误。"""

    code = "invalid_tool"
    status_code = 500


class DuplicateToolError(PlatformError):
    """同一工具名被注册两次。后者被拒绝，避免静默覆盖。"""

    code = "duplicate_tool"
    status_code = 500


class ToolExecutionError(PlatformError):
    """工具内部抛错。对外只暴露一个稳定的 code，细节留在服务端日志。"""

    code = "tool_execution_failed"
    status_code = 500


class InvalidConfigurationError(PlatformError):
    """配置缺失或非法。属于启动期错误：宁可起不来，也不静默降级。"""

    code = "invalid_configuration"
    status_code = 500


class UnknownPluginError(PlatformError):
    """配置里写了目录中不存在的插件 id。"""

    code = "unknown_plugin"
    status_code = 500


class InvalidPluginError(PlatformError):
    """插件作者写错了元数据（id / 版本格式非法）。"""

    code = "invalid_plugin"
    status_code = 500


class PluginNotFoundError(PlatformError):
    """要卸载的插件没有装载。"""

    code = "plugin_not_found"
    status_code = 404


class PluginLoadError(PlatformError):
    """插件装载失败（初始化抛错、工具名冲突）。此时注册表已回滚干净。"""

    code = "plugin_load_failed"
    status_code = 500


class UnknownProtocolError(PlatformError):
    """配置里写了不支持的协议名（阶段 3 支持的协议在 ``config.PROTOCOL_NAMES``）。"""

    code = "unknown_protocol"
    status_code = 500


class ProtocolNotEnabledError(PlatformError):
    """协议适配器没被启用（特性开关默认关），请求按「资源不存在」处理。"""

    code = "protocol_not_enabled"
    status_code = 404


class MissingCredentialsError(PlatformError):
    """鉴权已开，但请求没带凭证。"""

    code = "missing_credentials"
    status_code = 401


class InvalidCredentialsError(PlatformError):
    """凭证不在服务端清单里（或用了不支持的 Authorization 方案）。"""

    code = "invalid_credentials"
    status_code = 401


class PermissionDeniedError(PlatformError):
    """凭证有效，但该工具不在它的作用域内——越权是 403，不是 404。"""

    code = "permission_denied"
    status_code = 403


class NoteNotFoundError(PlatformError):
    """要给 PhoNote 笔记做操作，但那个节点不存在（或不是笔记）。

    与 ``tool_not_found`` 分开：前者是「工具没注册」，后者是「数据里没这条」，
    调用方要做的补救完全不同（换工具 vs 换 id）。
    """

    code = "note_not_found"
    status_code = 404


class NoteChangedError(PlatformError):
    code = "note_changed"
    status_code = 409


class NodeNameConflictError(PlatformError):
    """同层已经有同名节点。409 而不是 422：请求本身合法，只是和现有数据撞了，改个名字就能过。"""

    code = "node_name_conflict"
    status_code = 409


class NodeMoveInvalidError(PlatformError):
    """移动目标非法：父节点不是目录，或目标在自己这棵子树里（会撕成环）。"""

    code = "node_move_invalid"
    status_code = 422


class AiNotConfiguredError(PlatformError):
    """AI 没开或缺配置。400 而不是 500：调用方改环境变量就能恢复。"""

    code = "ai_not_configured"
    status_code = 400


class AiUnavailableError(PlatformError):
    """模型服务连不上/返回异常。502：这是我们上游的故障，不是请求写错。"""

    code = "ai_unavailable"
    status_code = 502


class AiReplyUnparsableError(PlatformError):
    """模型回复不符合约定的 JSON 补丁格式（可能是被截断或跑偏）。"""

    code = "ai_reply_unparsable"
    status_code = 422


class SyncNotConfiguredError(PlatformError):
    """WebDAV 目标没配（``DRIVER_NOTES_WEBDAV_URL`` 为空）。"""

    code = "sync_not_configured"
    status_code = 400


class SyncFailedError(PlatformError):
    """同步失败：连不上、校验不过、或本地有未推送的改动。"""

    code = "sync_failed"
    status_code = 502


class RemotePluginDisabledError(PlatformError):
    """远程插件管理接口没打开（``DRIVER_REMOTE_PLUGIN_ENABLED`` 默认关）。

    与 ``/metrics`` 的「开关关就不注册路由」刻意不同：这条路由的程序性调用方会把
    FastAPI 默认的 ``{"detail": "Not Found"}`` 读成「URL 写错了」，而它其实是
    「这个特性被关掉了」。所以路由**始终存在**，关的时候给一个说得清的 code。
    """

    code = "remote_plugin_disabled"
    status_code = 404


class RemoteUnavailableError(PlatformError):
    """远端连不上、超时或 TLS 失败——是**远端**的可用性问题，不是调用方写错了什么。"""

    code = "remote_unavailable"
    status_code = 502


class RemoteToolFailedError(PlatformError):
    """远端返回了非契约内容，或它自己的错误信封（``remote_unavailable`` 之外的失败）。

    远端信封里的 ``code`` 会**原样透出**（见 ``plugins/remote.py``）：调用方只需要认识一套
    词汇，而不是「平台的 code + 远端的 code」两套。``status_code`` 随之映射，认不出的
    code 一律 502——远端内部的问题不该伪装成调用方的 4xx。
    """

    code = "remote_tool_failed"
    status_code = 502

    def __init__(
        self,
        message: str,
        *,
        code: str = "remote_tool_failed",
        status_code: int = 502,
        details: list[dict[str, Any]] | None = None,
    ) -> None:
        super().__init__(message, details=details)
        self.code = code
        self.status_code = status_code


def sanitize_validation_errors(errors: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """剥掉 pydantic 报错里的 ``ctx`` / ``input`` / ``url``。

    这些字段可能含异常对象（不可 JSON 序列化）或回显用户原文，只保留
    ``type`` / ``loc`` / ``msg`` 这三个定位字段。
    """
    return [
        {key: value for key, value in error.items() if key in {"type", "loc", "msg"}}
        for error in errors
    ]


def register_error_handlers(app: FastAPI) -> None:
    """把平台错误与 FastAPI 自带校验错误统一到同一个信封里。"""

    @app.exception_handler(PlatformError)
    async def _handle_platform_error(_: Request, exc: PlatformError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content=exc.to_payload())

    @app.exception_handler(RequestValidationError)
    async def _handle_request_validation(_: Request, exc: RequestValidationError) -> JSONResponse:
        error = InvalidRequestError(
            "请求体不符合接口约定", details=sanitize_validation_errors(exc.errors())
        )
        return JSONResponse(status_code=error.status_code, content=error.to_payload())
