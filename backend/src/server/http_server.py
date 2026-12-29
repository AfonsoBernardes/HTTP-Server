import logging
from socket import socket
from typing import Callable, Dict, List, Optional

from api.schema import ContentType
from displayable_exceptions.http_exception import HTTPServerException
from request.exceptions import HeaderSectionTooLarge
from request.http_request import HTTPRequest, parse_headers
from request.schema import HTTPRequestMethod
from response.http_response import HTTPResponse
from response.schema import HTTPResponseStatusCode
from router.exceptions import (
    DuplicateRouter,
    DuplicateRouterPrefix,
)
from router.http_router import HTTPRouter
from server.config import DEFAULT_LIMITS, ServerLimits
from server.exceptions import (
    InternalServerError,
    InvalidDecoding,
    InvalidRequest,
)
from server.tcp_server import TCPServer

logger = logging.getLogger(__name__)


class HTTPServer(TCPServer):
    def __init__(self):
        super().__init__()
        self.prefixed_routers: Dict[str, HTTPRouter] = {}
        self._sorted_prefixes: List[str] = []
        self.free_routers: List[HTTPRouter] = []

    def include_router(self, router: HTTPRouter, prefix: Optional[str] = None) -> None:
        if router in self.free_routers or router in self.prefixed_routers.values():
            raise DuplicateRouter()

        if prefix:
            if prefix in self.prefixed_routers:
                raise DuplicateRouterPrefix(prefix=prefix)
            self.prefixed_routers[prefix] = router

            # avoids recomputing sorted list per request when resolving route
            self._sorted_prefixes = sorted(self.prefixed_routers.keys(), key=len, reverse=True)
        else:
            self.free_routers.append(router)

    def resolve_route(self, url: str, method: HTTPRequestMethod) -> Optional[Callable]:
        # loop over longer keys first to match longest possible prefix
        for prefix in self._sorted_prefixes:
            if url.startswith(prefix):
                router = self.prefixed_routers[prefix]
                sub_path = url[len(prefix) :]

                return router.resolve(sub_path, method)

        for free_router in self.free_routers:
            if free_router.routes.get(url):
                return free_router.resolve(url, method)

        return None

    def handle_request(self, client_connection: socket, limits: ServerLimits = DEFAULT_LIMITS) -> HTTPResponse:
        http_response = HTTPResponse(client_connection=client_connection)
        try:
            # data might arrive in chunks loop makes sure all headers are present in the request
            raw_data = b""
            while b"\r\n\r\n" not in raw_data:
                # soft limit which prevents the loop from receiving data forever
                if len(raw_data) > limits.max_header_section_size:
                    raise HeaderSectionTooLarge(
                        header_size=len(raw_data), max_header_size=limits.max_header_section_size
                    )

                # receive data from the socket. The return value is a bytes object representing the data received.
                # maximum amount of data to be received at once is specified by bufsize.
                chunk_data = client_connection.recv(1024)
                if not chunk_data:
                    break
                raw_data += chunk_data

            try:
                headers, body_buffer = raw_data.split(b"\r\n\r\n", maxsplit=1)
                headers = headers.decode(encoding="UTF-8", errors="strict")  # decode only headers
            except UnicodeDecodeError:
                raise InvalidDecoding()
            except ValueError:
                raise InvalidRequest()

            method, url, protocol, headers = parse_headers(request_headers=headers)
            http_request = HTTPRequest(method, url, protocol, headers)
            http_response.set_protocol(protocol)

            request_body = http_request.parse_body(
                client_connection=client_connection, body_buffer=body_buffer, limits=limits
            )

            request_handler = self.resolve_route(url=url, method=method)

            if request_handler:
                endpoint_response = request_handler()
                http_response.set_status_code(status_code=endpoint_response.status_code)
                http_response.set_body(body=endpoint_response.data, content_type=endpoint_response.content_type)
            else:
                http_response.set_status_code(HTTPResponseStatusCode.HTTP_404)

        except HTTPServerException as http_exception:
            logger.error(http_exception.message)
            http_response.set_status_code(http_exception.status_code)
            http_response.set_body({"error": http_exception.message}, content_type=ContentType.JSON)

        except Exception:
            internal_error = InternalServerError()
            logger.exception(internal_error.message)
            http_response.set_status_code(internal_error.status_code)
            http_response.set_body({"error": internal_error.message}, content_type=ContentType.JSON)

        finally:
            http_response.send_headers()
            http_response.send_body()

        return http_response
