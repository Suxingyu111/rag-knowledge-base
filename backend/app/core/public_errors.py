"""把依赖异常转换为可展示的原因，原始异常由调用方记录。"""

from http import HTTPStatus

import httpx
import openai
from redis.exceptions import RedisError
from sqlalchemy.exc import DBAPIError, IntegrityError, OperationalError

from app.core.exceptions import AppException, ConflictError


def public_error(exc: Exception, *, code: str, message: str) -> AppException:
    if isinstance(exc, AppException):
        return exc
    if isinstance(exc, (openai.APITimeoutError, httpx.TimeoutException, TimeoutError)):
        return AppException("服务响应超时，请稍后重试。", code="dependency_timeout",
                            http_status=HTTPStatus.GATEWAY_TIMEOUT)
    if isinstance(exc, openai.APIStatusError):
        reason = {
            400: "模型服务拒绝了请求，请联系管理员检查模型配置或输入长度。",
            401: "模型服务凭据无效，请联系管理员检查配置。",
            403: "模型服务拒绝访问，请联系管理员检查模型权限。",
            404: "配置的模型不可用，请联系管理员检查模型名称和地址。",
            429: "模型服务达到速率或额度限制，请稍后重试。",
        }.get(exc.status_code, "模型服务请求失败，请稍后重试。")
        return AppException(reason, code="model_service_error", http_status=HTTPStatus.BAD_GATEWAY)
    if isinstance(exc, (openai.APIConnectionError, httpx.NetworkError)):
        return AppException("无法连接上游服务，请检查网络或稍后重试。",
                            code="dependency_connection_failed", http_status=HTTPStatus.BAD_GATEWAY)
    if isinstance(exc, IntegrityError):
        driver_error = exc.orig.__cause__
        constraint = getattr(driver_error, "constraint_name", None)
        reason = {
            "users_username_key": "该账号已存在，请使用其他账号名称。",
            "roles_name_key": "该角色已存在，请使用其他角色名称。",
            "ix_documents_file_hash": "文件内容已存在，请选择不同内容的文件。",
        }.get(constraint)
        if reason:
            return ConflictError(reason)
    if isinstance(exc, OperationalError) or (isinstance(exc, DBAPIError) and exc.connection_invalidated):
        return AppException("数据库连接中断或暂时不可用，请稍后重试。",
                            code="database_unavailable", http_status=HTTPStatus.SERVICE_UNAVAILABLE)
    if isinstance(exc, RedisError):
        return AppException("Redis 服务暂时不可用，请稍后重试。",
                            code="redis_unavailable", http_status=HTTPStatus.SERVICE_UNAVAILABLE)
    return AppException(message, code=code)
