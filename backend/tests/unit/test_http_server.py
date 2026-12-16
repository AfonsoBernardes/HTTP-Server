import json
import logging
import re
from typing import Optional, Any, List, Callable

import pytest
from asserts import assert_equal, assert_in, assert_is_none, assert_not_in

from conftest import FakeSocket
from request.exceptions import (
    AmbiguousBodyLength,
    DuplicateHTTPHeader,
    InvalidHTTPHeaders,
    InvalidHTTPMethod,
    InvalidHTTPProtocol,
    UnsupportedTransferEncoding,
    InvalidTransferEncoding,
    InvalidContentLength,
    InvalidBodyLength,
    BodyTooLarge,
    UnspecifiedBodyLength,
    InvalidChunkSize,
    ChunkTooLarge,
    IncompleteChunkedBody,
    InvalidChunkDelimiter,
    InvalidRequestLine,
    ChunkLineTooLarge,
    TrailerSectionTooLarge,
    TooManyChunks,
    InvalidHTTPHeaderKey,
    InvalidHTTPHeaderValue,
    HeaderSectionTooLarge,
)
from request.schema import HTTPRequestMethod
from response.schema import HTTPResponseStatusCode
from router.exceptions import DuplicateRouterPrefix, DuplicateRouter
from router.http_router import HTTPRouter
from server.config import ServerLimits
from server.exceptions import InvalidDecoding, InvalidRequest, InternalServerError
from server.http_server import HTTPServer


class TestServerHeaderHandling:
    @pytest.mark.parametrize(
        "request_headers",
        [
            b"GET / HTTP/1.1\r\n\r\n",
            b"GET / HTTP/1.1\r\nContent-Length: 0\r\n\r\n",
            b"DELETE / HTTP/1.1\r\n\r\n",
            b"HEAD / HTTP/1.1\r\nContent-Length: 0\r\n\r\n",
            b"POST / HTTP/1.1\r\nContent-Length: 1\r\n\r\nA",
            b"POST / HTTP/1.1\r\nTransfer-Encoding: Chunked\r\n\r\n0\r\n\r\n",
            b"PUT / HTTP/1.1\r\ncontent-length: 0\r\n\r\n",
            b"PUT / HTTP/1.1\r\ntransfer-encoding: chunked\r\n\r\n0\r\n\r\n",
            b"PATCH / HTTP/1.1\r\nCONTENT-LENGTH: 2\r\n\r\nAB",
            b"PATCH / HTTP/1.1\r\nTRANSFER-ENCODING: CHUNKED\r\n\r\n0\r\n\r\n"
        ],
    )
    @pytest.mark.asyncio
    async def test_should_handle_valid_request_with_case_insensitive_headers(self, request_headers: bytes):
        http_server = HTTPServer()
        fake_connection = FakeSocket([
            request_headers
        ])

        assert http_server.handle_request(fake_connection)

    @pytest.mark.parametrize(
        "request_headers",
        [
            b"GET / HTTP/1.1\r\n\r\n",
            b"GET / HTTP/1.1\r\nTransfer: chunked\r\n\r\n",
            b"PATCH / HTTP/1.1\r\ncontent: 1\r\n\r\nBody ignored"
            b"PATCH / HTTP/1.1\r\nencoding: chunked\r\n\r\nBody ignored"
            b"DELETE / HTTP/1.1\r\nLENGTH: A\r\n\r\n"
            b"DELETE / HTTP/1.1\r\nENCODING: A\r\n\r\n"
        ],
    )
    @pytest.mark.asyncio
    async def test_should_handle_valid_request_without_content_length_or_transfer_encoding_header(self, request_headers: bytes):
        http_server = HTTPServer()
        fake_connection = FakeSocket([
            request_headers
        ])

        assert http_server.handle_request(fake_connection)

    @pytest.mark.parametrize(
        "invalid_headers",
        [
            b"GET / HTTP/1.1",
            b"GET / HTTP/1.1\r\n",
            b"GET / HTTP/1.1\r\nHeader: Value\r\n"
        ],
    )
    @pytest.mark.asyncio
    async def test_should_fail_to_handle_request_without_two_line_breaks(self, caplog, invalid_headers: bytes):
        http_server = HTTPServer()
        fake_connection = FakeSocket([
            invalid_headers,
            b"",
        ])

        with caplog.at_level(logging.ERROR):
            response = http_server.handle_request(fake_connection)

        assert_equal(response.status_code, InvalidRequest.status_code)
        assert_in(InvalidRequest().base_message, caplog.text)

    @pytest.mark.parametrize(
        "request_line_bytes, request_line_str",
        [
            (b"\r\n\r\n", ""),
            (b"GET\r\n\r\n", "GET"),
            (b"GET /\r\n\r\n", "GET /"),
        ],
    )
    @pytest.mark.asyncio
    async def test_should_fail_to_handle_request_with_invalid_request_line(self, caplog, request_line_bytes: bytes, request_line_str: str):
        http_server = HTTPServer()
        fake_connection = FakeSocket([
            request_line_bytes
        ])

        with caplog.at_level(logging.ERROR):
            response = http_server.handle_request(fake_connection)

        assert_equal(response.status_code, InvalidRequestLine.status_code)
        assert_in(InvalidRequestLine(request_line_str).base_message, caplog.text)

    @pytest.mark.parametrize(
        "invalid_header_key, invalid_char",
        [
            (b"Header Key", " "),
            (b"Header\nKey", "\\x0a"),
            (b"Header\rKey", "\\x0d"),
            (b"Header\tKey", "\\x09"),
            (b"HeaderKey[", "["),
            (b"HeaderKey]", "]"),
            (b"HeaderKey\\", "\\"),
            (b"HeaderKey/", "/"),
            (b"HeaderKey<", "<"),
            (b"HeaderKey>", ">"),
            (b"HeaderKey@", "@"),
            (b"HeaderKey,", ","),
            (b"HeaderKey;", ";"),
            (b"HeaderKey{", "{"),
            (b"HeaderKey}", "}"),
            (b"HeaderKey\x7f", "\\x7f"),
            (b"HeaderKey(", "("),
            (b"HeaderKey?", "?"),
            (b"HeaderKey=", "="),
            (b"Header\x00Key", "\\x00"),
        ],
    )
    @pytest.mark.asyncio
    async def test_should_fail_to_parse_request_headers_with_invalid_key_characters(self, caplog, invalid_header_key: bytes, invalid_char):
        http_server = HTTPServer()
        fake_connection = FakeSocket([
            b"GET / HTTP/1.1\r\n",
            invalid_header_key,
            b": Header Value\r\n\r\n"
        ])

        with caplog.at_level(logging.ERROR):
            response = http_server.handle_request(fake_connection)

        assert_equal(response.status_code, InvalidHTTPHeaderKey.status_code)
        assert_in(InvalidHTTPHeaderKey(key=invalid_header_key.decode(encoding="UTF-8", errors="strict"), invalid_char=invalid_char).base_message, caplog.text)

    @pytest.mark.parametrize(
        "header_line, key, invalid_header_value, invalid_char",
        [
            (b"X-Test: \x00value","X-Test", " \x00value", "\\x00"),  # at the start
            (b"X-Test: value\x00", "X-Test", " value\x00", "\\x00"),  # at the end
            (b"X-Test: value\r", "X-Test", " value\r","\\x0d"),  # trailing bare CR
            (b"X-Test: value\n", "X-Test", " value\n","\\x0a"),  # trailing bare LF
            (b"X-Test:\r", "X-Test", "\r", "\\x0d"),  # nothing but a bare CR
            (b"X-Test: a\rb\nc\x00d", "X-Test", " a\rb\nc\x00d","\\x0d"),  # several bad characters: the first one is reported
            (b"Host: localhost\r\nX-Test: a\nb", "X-Test", " a\nb","\\x0a"),  # not only the first header is checked
            (b"Accept: text/html,\napplication/json", "Accept", " text/html,\napplication/json", "\\x0a"),  # checked before a list header is split
            (b"Content-Length: 5\n", "Content-Length", " 5\n", "\\x0a"),  # single-value headers too
            (b"x-test: a\nb", "x-test", " a\nb", "\\x0a"),
        ],
    )
    @pytest.mark.asyncio
    async def test_should_fail_to_parse_request_headers_with_invalid_value_characters(self, caplog, header_line: bytes, key: str, invalid_header_value: str, invalid_char):
        http_server = HTTPServer()
        fake_connection = FakeSocket([
            b"GET / HTTP/1.1\r\n",
            header_line,
            b"\r\n\r\n"
        ])

        with caplog.at_level(logging.ERROR):
            response = http_server.handle_request(fake_connection)

        assert_equal(response.status_code, InvalidHTTPHeaderValue.status_code)
        assert_in(InvalidHTTPHeaderValue(key=key, value=invalid_header_value, invalid_char=invalid_char).base_message, caplog.text)

    @pytest.mark.parametrize(
        "invalid_header_encoding",
        [
            b"GET / HTTP/1.1\r\nSomething: \xff\r\n\r\n",
            b"GET / HTTP/1.1\r\nSomething: \x80\r\n\r\n",
            b"GET / HTTP/1.1\r\nSomething: \xc3\r\n\r\n",
            b"GET / HTTP/1.1\r\nSomething: \xc3\x28\r\n\r\n",
            b"GET / HTTP/1.1\r\nSomething: \xf0\x28\x8c\xbc\r\n\r\n",
            b"GET / HTTP/1.1\r\nSomething: \xff\xfe\xfa\r\n\r\n",
        ],
    )
    @pytest.mark.asyncio
    async def test_should_fail_to_handle_request_with_invalid_header_encoding(self, caplog, invalid_header_encoding: bytes):
        http_server = HTTPServer()
        fake_connection = FakeSocket([
            invalid_header_encoding,
        ])

        with caplog.at_level(logging.ERROR):
            response = http_server.handle_request(fake_connection)

        assert_equal(response.status_code, InvalidDecoding.status_code)
        assert_in(InvalidDecoding().base_message, caplog.text)

    @pytest.mark.parametrize(
        "invalid_headers",
        [
            b"GET / HTTP/1.1\r\n \r\n\r\n"
            b"GET / HTTP/1.1\r\n: Header Value\r\n\r\n"
            b"GET / HTTP/1.1\r\nInvalid-Headers Test\r\n\r\n",
            b"GET / HTTP/1.1\r\nInvalidHeaders - Test\r\n\r\n",
        ],
    )
    @pytest.mark.asyncio
    async def test_should_fail_to_handle_request_with_invalid_headers(self, caplog, invalid_headers: bytes):
        http_server = HTTPServer()
        fake_connection = FakeSocket([
            invalid_headers,
        ])

        with caplog.at_level(logging.ERROR):
            response = http_server.handle_request(fake_connection)

        assert_equal(response.status_code, InvalidHTTPHeaders.status_code)
        assert_in(InvalidHTTPHeaders().base_message, caplog.text)

    @pytest.mark.asyncio
    async def test_should_accept_header_section_crossing_the_limit_in_a_single_read(self):
        test_limits = ServerLimits(max_header_section_size=20)
        http_server = HTTPServer()

        # 16 bytes buffered (under the limit), then one read brings the rest: the section is 38 bytes
        fake_connection = FakeSocket([b"GET / HTTP/1.1\r\n", b"Host: localhost:8000\r\n\r\n"])

        response = http_server.handle_request(fake_connection, test_limits)
        assert_equal(response.status_code, HTTPResponseStatusCode.HTTP_404)  # accepted, then not routed

    @pytest.mark.parametrize(
        "socket_chunks, header_size",
        [
            ([b"GET / HTTP/1.1\r\n", b"Host: localhost:8000\r\n", b"\r\n"], 38),  # over the limit before the blank line arrives
            ([b"GET / HTTP/1.1\r\n", b"ABC: 123\r\nXYZ: 456\r\n", b"ABC: 123\r\nXYZ: 456"], 36),  # a line that never ends
            ([b"GET / HTTP/1.1\r\n", b"A:B\r\n", b"\r\n"], 21),  # one over the limit, includes CRLF
        ],
    )
    @pytest.mark.asyncio
    async def test_should_fail_to_handle_request_with_header_section_too_large(self, caplog, socket_chunks: List[bytes], header_size: int):
        test_limits = ServerLimits(max_header_section_size=20)

        http_server = HTTPServer()
        fake_connection = FakeSocket(socket_chunks)

        with caplog.at_level(logging.ERROR):
            response = http_server.handle_request(fake_connection, test_limits)

        assert_equal(response.status_code, HeaderSectionTooLarge.status_code)
        assert_in(HeaderSectionTooLarge(header_size=header_size, max_header_size=test_limits.max_header_section_size).base_message, caplog.text)

    @pytest.mark.parametrize(
        "request_headers, header_key, num_values",
        [
            (b"POST / HTTP/1.1\r\nContent-Type: Test Server\r\nContent-Type: text/html\r\n\r\n", "content-type", 2),
            (b"POST / HTTP/1.1\r\nContent-Length: 0\r\ncontent-length: 0\r\n\r\n", "content-length", 2),
            (b"POST / HTTP/1.1\r\nHost: Host 1\r\nhost: Host 2\r\nHOST: Host3\r\n\r\n", "host", 3),
            (b"POST / HTTP/1.1\r\nAUTHORIZATION: BearerXYZ\r\nAuthorization: BearerZYX\r\n\r\n", "authorization", 2),
        ],
    )
    @pytest.mark.asyncio
    async def test_should_fail_to_handle_request_with_disallowed_duplicate_headers(self, caplog, request_headers: bytes, header_key: str, num_values: int):
        http_server = HTTPServer()
        fake_connection = FakeSocket([
            request_headers,
        ])

        with caplog.at_level(logging.ERROR):
            response = http_server.handle_request(fake_connection)

        assert_equal(response.status_code, DuplicateHTTPHeader.status_code)
        assert_in(DuplicateHTTPHeader(header_key=header_key).base_message, caplog.text)

    @pytest.mark.parametrize(
        "invalid_headers, invalid_method",
        [
            (b" / HTTP/1.1\r\n\r\n", ""),
            (b"INVALID / HTTP/1.1\r\n\r\n", "INVALID"),
        ],
    )
    @pytest.mark.asyncio
    async def test_should_fail_to_handle_request_with_invalid_http_method(self, caplog, invalid_headers: bytes, invalid_method: str):
        http_server = HTTPServer()
        fake_connection = FakeSocket([
            invalid_headers,
        ])

        with caplog.at_level(logging.ERROR):
            response = http_server.handle_request(fake_connection)

        assert_equal(response.status_code, InvalidHTTPMethod.status_code)
        assert_in(InvalidHTTPMethod(method=invalid_method).base_message, caplog.text)

    @pytest.mark.parametrize(
        "invalid_headers, invalid_protocol",
        [
            (b"GET / HTTP/1.3\r\n\r\n", "HTTP/1.3"),
            (b"GET / HTTP/2\r\n\r\n", "HTTP/2"),
            (b"GET / INVALID\r\n\r\n", "INVALID"),
            (b"GET / \r\n\r\n", None),
        ],
    )
    @pytest.mark.asyncio
    async def test_should_fail_to_handle_request_with_invalid_http_protocol(self, caplog, invalid_headers: bytes, invalid_protocol: str):
        http_server = HTTPServer()
        fake_connection = FakeSocket([
            invalid_headers,
        ])

        with caplog.at_level(logging.ERROR):
            response = http_server.handle_request(fake_connection)

        assert_equal(response.status_code, InvalidHTTPProtocol.status_code)
        assert_in(InvalidHTTPProtocol(protocol=invalid_protocol).base_message, caplog.text)

    @pytest.mark.parametrize(
        "request_line, unsupported_transfer_encoding",
        [
            (b"POST / HTTP/1.1\r\nTransfer-Encoding: compress\r\n\r\n", "compress"),
            (b"PUT / HTTP/1.1\r\ntransfer-encoding: deflate\r\n\r\n", "deflate"),
            (b"PATCH / HTTP/1.1\r\nTRANSFER-ENCODING: gzip\r\n\r\n", "gzip"),
        ],
    )
    @pytest.mark.asyncio
    async def test_should_fail_to_handle_request_with_unsupported_transfer_encoding(self, caplog, request_line: bytes, unsupported_transfer_encoding: str):
        http_server = HTTPServer()
        fake_connection = FakeSocket([
            request_line,
        ])

        with caplog.at_level(logging.ERROR):
            response = http_server.handle_request(fake_connection)

        assert_equal(response.status_code, UnsupportedTransferEncoding.status_code)
        assert_in(UnsupportedTransferEncoding(transfer_encoding=unsupported_transfer_encoding).base_message, caplog.text)

    @pytest.mark.parametrize(
        "request_line, invalid_transfer_encoding",
        [
            (b"POST / HTTP/1.1\r\nTransfer-Encoding: \r\n\r\n", ""),
            (b"PUT / HTTP/1.1\r\nTransfer-Encoding: ABC\r\n\r\n", "ABC"),
            (b"PATCH / HTTP/1.1\r\nTransfer-Encoding: 1\r\n\r\n", "1"),
        ],
    )
    @pytest.mark.asyncio
    async def test_should_fail_to_handle_request_with_invalid_transfer_encoding(self, caplog, request_line: bytes, invalid_transfer_encoding: str):
        http_server = HTTPServer()
        fake_connection = FakeSocket([
            request_line,
        ])

        with caplog.at_level(logging.ERROR):
            response = http_server.handle_request(fake_connection)

        assert_equal(response.status_code, InvalidTransferEncoding.status_code)
        assert_in(InvalidTransferEncoding(transfer_encoding=invalid_transfer_encoding).base_message, caplog.text)

    @pytest.mark.parametrize(
        "headers, invalid_content_length",
        [
            (b"POST / HTTP/1.1\r\nContent-Length: \r\n\r\n", None),
            (b"POST / HTTP/1.1\r\nContent-Length: +5\r\n\r\n", "+5"),
            (b"POST / HTTP/1.1\r\nContent-Length: -5\r\n\r\n", "-5"),
            (b"POST / HTTP/1.1\r\nContent-Length: -0\r\n\r\n", "-0"),
            (b"POST / HTTP/1.1\r\nContent-Length: 1_0\r\n\r\n", "1_0"),
            (b"POST / HTTP/1.1\r\nContent-Length: 0x5\r\n\r\n", "0x5"),
            (b"POST / HTTP/1.1\r\nContent-Length: 5.0\r\n\r\n", "5.0"),
            (b"POST / HTTP/1.1\r\nContent-Length: 5, 5\r\n\r\n", "5, 5"),
            (b"POST / HTTP/1.1\r\nContent-Length: one\r\n\r\n", "one"),
        ],
    )
    @pytest.mark.asyncio
    async def test_should_fail_to_handle_request_with_invalid_content_length(self, caplog, headers: bytes, invalid_content_length: Any):
        http_server = HTTPServer()
        fake_connection = FakeSocket([
            headers,
        ])

        with caplog.at_level(logging.ERROR):
            response = http_server.handle_request(fake_connection)

        assert_equal(response.status_code, InvalidContentLength.status_code)
        assert_in(InvalidContentLength(invalid_content_length).base_message, caplog.text)

    @pytest.mark.asyncio
    async def test_should_fail_to_handle_request_with_multiple_different_content_lengths(self, caplog):
        http_server = HTTPServer()
        fake_connection = FakeSocket([
            b"GET / HTTP/1.1\r\nContent-Length: 0\r\nContent-Length: 1\r\n\r\n",
        ])

        with caplog.at_level(logging.ERROR):
            response = http_server.handle_request(fake_connection)

        assert_equal(response.status_code, DuplicateHTTPHeader.status_code)
        assert_in(DuplicateHTTPHeader(header_key="content-length").base_message, caplog.text)

    @pytest.mark.parametrize(
        "headers, large_content_length",
        [
            (b"GET / HTTP/1.1\r\nContent-Length: 99999999\r\n\r\n", 99999999),
            (b"GET / HTTP/1.1\r\nContent-Length: 10485761\r\n\r\n", 10485761)
        ],
    )
    @pytest.mark.asyncio
    async def test_should_fail_to_handle_request_with_too_large_content_length(self, caplog, headers: bytes, large_content_length: int):
        http_server = HTTPServer()
        fake_connection = FakeSocket([
            headers,
        ])

        with caplog.at_level(logging.ERROR):
            response = http_server.handle_request(fake_connection)

        assert_equal(response.status_code, BodyTooLarge.status_code)
        assert_in(BodyTooLarge(body_size=large_content_length).base_message, caplog.text)

    @pytest.mark.parametrize(
        "headers, large_chunk_size",
        [
            (b"GET / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n98967F\r\nA\r\n0\r\n\r\n", 9999999),
            (b"GET / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n500001\r\nA\r\n0\r\n\r\n", 5242881)
        ],
    )
    @pytest.mark.asyncio
    async def test_should_fail_to_handle_request_with_too_large_chunk_size(self, caplog, headers: bytes, large_chunk_size: int):
        http_server = HTTPServer()
        fake_connection = FakeSocket([
            headers,
        ])

        with caplog.at_level(logging.ERROR):
            response = http_server.handle_request(fake_connection)

        assert_equal(response.status_code, ChunkTooLarge.status_code)
        assert_in(ChunkTooLarge(large_chunk_size).base_message, caplog.text)

    @pytest.mark.parametrize(
        "request_line, request_method",
        [
            (b"POST / HTTP/1.1\r\n\r\n", HTTPRequestMethod.POST),
            (b"PUT / HTTP/1.1\r\n\r\n", HTTPRequestMethod.PUT),
            (b"PATCH / HTTP/1.1\r\n\r\n", HTTPRequestMethod.PATCH),
        ],
    )
    @pytest.mark.asyncio
    async def test_should_fail_to_handle_request_without_transfer_encoding_or_content_length(self, caplog, request_line: bytes, request_method: HTTPRequestMethod):
        http_server = HTTPServer()
        fake_connection = FakeSocket([
            request_line,
        ])

        with caplog.at_level(logging.ERROR):
            response = http_server.handle_request(fake_connection)

        assert_equal(response.status_code, UnspecifiedBodyLength.status_code)
        assert_in(UnspecifiedBodyLength(method=request_method).base_message, caplog.text)


class TestServerBodyHandling:
    @pytest.mark.parametrize(
        "bytes_request",
        [
            b"POST / HTTP/1.1\r\nContent-Length: 0\r\n\r\n",
            b"POST / HTTP/1.1\r\nContent-Length: 20\r\n\r\nCorrect body length.",
            b"POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\n",
            b"POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n1\r\nA\r\n0\r\n\r\n",
        ],
    )
    @pytest.mark.asyncio
    async def test_should_handle_request_with_valid_body(self, bytes_request: bytes):
        http_server = HTTPServer()
        fake_connection = FakeSocket([
            bytes_request,
        ])

        assert http_server.handle_request(fake_connection)

    @pytest.mark.asyncio
    async def test_should_fail_to_handle_request_with_invalid_body_length(self, caplog):
        http_server = HTTPServer()
        fake_connection = FakeSocket([
            b"POST / HTTP/1.1\r\nContent-Length: 20\r\n\r\nShorter than twenty",
        ])

        with caplog.at_level(logging.ERROR):
            response = http_server.handle_request(fake_connection)

        assert_equal(response.status_code, InvalidBodyLength.status_code)
        assert_in(InvalidBodyLength(body_length=19, expected_length=20).base_message, caplog.text)


    @pytest.mark.parametrize(
        "headers",
        [
            b"Content-Length: 1\r\nTransfer-Encoding: chunked\r\n\r\n",
            b"Transfer-Encoding: gzip\r\nContent-Length: 1\r\n\r\n",
            b"Content-Length:\r\nTransfer-Encoding: chunked\r\n\r\n",
        ],
    )
    @pytest.mark.asyncio
    async def test_should_fail_to_handle_request_with_both_transfer_encoding_and_content_length(self, caplog, headers: bytes):
        http_server = HTTPServer()
        fake_connection = FakeSocket([
            b"POST / HTTP/1.1\r\n",
            headers
        ])

        with caplog.at_level(logging.ERROR):
            response = http_server.handle_request(fake_connection)

        assert_equal(response.status_code, AmbiguousBodyLength.status_code)
        assert_in(AmbiguousBodyLength().base_message, caplog.text)


    @pytest.mark.parametrize(
        "invalid_body_encoding",
        [
            b"POST / HTTP/1.1\r\nContent-Length: 1\r\n\r\n\xff",
            b"POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n1\r\n\xff\r\n0\r\n\r\n",
            b"POST / HTTP/1.1\r\nContent-Length: 1\r\n\r\n\x80",
            b"POST / HTTP/1.1\r\nContent-Length: 1\r\n\r\n\xc3",
            b"POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n4\r\n\xf0\x28\x8c\xbc\r\n0\r\n\r\n",
            b"POST / HTTP/1.1\r\nContent-Length: 3\r\n\r\n\xff\xfe\xfa",
        ],
    )
    @pytest.mark.asyncio
    async def test_should_fail_to_handle_request_with_invalid_body_encoding(self, caplog, invalid_body_encoding: bytes):
        http_server = HTTPServer()
        fake_connection = FakeSocket([
            invalid_body_encoding,
        ])

        with caplog.at_level(logging.ERROR):
            response = http_server.handle_request(fake_connection)

        assert_equal(response.status_code, InvalidDecoding.status_code)
        assert_in(InvalidDecoding().base_message, caplog.text)


    @pytest.mark.parametrize(
        "socket_chunks",
        [
            [b"5"],  # chunk-size line never finishes
            [b"5\r\nabc"],  # chunk data cut short (3 of 5 bytes)
            [b"3\r\nabc"],  # delimiter after chunk data missing
            [b"0\r\n"],  # zero-size chunk, no final blank line
            [b"0\r\nX-Trailer: a\r\n"],  # trailer present, no final blank line
            [b"3\r\nab"],  # data arrives via recv(), then disconnect
        ],
    )
    @pytest.mark.asyncio
    async def test_should_fail_to_handle_request_with_incomplete_chunked_body(self, caplog, socket_chunks: List[bytes]):
        http_server = HTTPServer()
        fake_connection = FakeSocket([
            b"POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n",
            *socket_chunks,
        ])

        with caplog.at_level(logging.ERROR):
            response = http_server.handle_request(fake_connection)

        assert_equal(response.status_code, IncompleteChunkedBody.status_code)
        assert_in(IncompleteChunkedBody(client_connection=fake_connection).base_message, caplog.text)


    @pytest.mark.parametrize(
        "invalid_body_encoding, invalid_chunk_size",
        [
            (b"POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n\r\n\r\n", ""),
            (b"POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n;extension=something\r\n\r\n", ""),
            (b"POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\ng\r\nA\r\n0\r\n\r\n", b"g"),
            (b"POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n 1\r\nA\r\n0\r\n\r\n", b" 1"),
            (b"POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n1 \r\nA\r\n0\r\n\r\n", b"1 "),
            (b"POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n-1\r\nA\r\n0\r\n\r\n", b"-1"),
            (b"POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n+1\r\nA\r\n0\r\n\r\n", b"+1"),
            (b"POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n1_a\r\nA\r\n0\r\n\r\n", b"1_a"),
            (b"POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n0x1\r\nA\r\n0\r\n\r\n", b"0x1"),
        ],
    )
    @pytest.mark.asyncio
    async def test_should_fail_to_handle_request_with_invalid_chunk_size(self, caplog, invalid_body_encoding: bytes, invalid_chunk_size: str):
        http_server = HTTPServer()
        fake_connection = FakeSocket([
            invalid_body_encoding,
        ])

        with caplog.at_level(logging.ERROR):
            response = http_server.handle_request(fake_connection)

        assert_equal(response.status_code, InvalidChunkSize.status_code)
        assert_in(InvalidChunkSize(invalid_chunk_size).base_message, caplog.text)

    @pytest.mark.parametrize(
        "socket_chunks, chunk_line_size",
        [
            ([b"AAAAAAA"], 7),  # no CRLF, chunk line too long
            ([b"AAAAAA\r\n"], 6),  # CRLF present line too long
            ([b"AAA", b"AAA\r\n"], 6),
            ([b"3;XXXX\r\n"], 6),  # chunk extension too long
            ([b"0\r\nX: AAA\r\n\r\n"], 6),  # trailer line too long
        ],
    )
    @pytest.mark.asyncio
    async def test_should_fail_to_handle_request_with_chunk_line_too_large(self, caplog, socket_chunks: List[bytes], chunk_line_size: int):
        test_limits = ServerLimits(max_chunk_line_size=5)

        http_server = HTTPServer()
        fake_connection = FakeSocket([
            b"POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n",
            *socket_chunks
        ])

        with caplog.at_level(logging.ERROR):
            response = http_server.handle_request(fake_connection, test_limits)

        assert_equal(response.status_code, ChunkLineTooLarge.status_code)
        assert_in(ChunkLineTooLarge(chunk_line_size=chunk_line_size, max_chunk_line_size=test_limits.max_chunk_line_size).base_message, caplog.text)

    @pytest.mark.parametrize(
        "socket_chunks, trailer_size",
        [
            ([b"3\r\nABC\r\n0\r\nX:1\r\nY:2\r\n"], 6),
            ([b"3\r\nABC\r\n0\r\nX:1\r\n", b"Y:2\r\n"], 6),
            ([b"3\r\nABC\r\n0\r", b"\nX:1\r\nY:2\r\n"], 6),
        ],
    )
    @pytest.mark.asyncio
    async def test_should_fail_to_handle_request_with_trailer_section_too_large(self, caplog, socket_chunks: List[bytes], trailer_size: int):
        test_limits = ServerLimits(max_trailer_section_size=5)

        http_server = HTTPServer()
        fake_connection = FakeSocket([
            b"POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n",
            *socket_chunks
        ])

        with caplog.at_level(logging.ERROR):
            response = http_server.handle_request(fake_connection, test_limits)

        assert_equal(response.status_code, TrailerSectionTooLarge.status_code)
        assert_in(TrailerSectionTooLarge(trailer_size=trailer_size, max_trailer_size=test_limits.max_trailer_section_size).base_message, caplog.text)

    @pytest.mark.asyncio
    async def test_should_fail_to_handle_request_with_too_large_body(self, caplog):
        http_server = HTTPServer()
        fake_connection = FakeSocket([
            b"POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n1\r\nA\r\n1\r\nB\r\n1\r\nC\r\n0\r\n\r\n",
        ])

        test_limits = ServerLimits(max_body_size=2)
        with caplog.at_level(logging.ERROR):
            response = http_server.handle_request(fake_connection, test_limits)

        assert_equal(response.status_code, BodyTooLarge.status_code)
        assert_in(BodyTooLarge(body_size=3, max_body_size=test_limits.max_body_size).base_message, caplog.text)


    @pytest.mark.parametrize(
        "socket_chunks, chunk_count",
        [
            ([b"1\r\nA\r\n1\r\nB\r\n1\r\nC\r\n0\r\n\r\n"], 3),
            ([b"1\r\nA\r", b"\n1\r\nB", b"\r\n1\r\nC\r\n", b"0\r\n\r\n"], 3),
        ],
    )
    @pytest.mark.asyncio
    async def test_should_fail_to_handle_request_with_too_many_chunks(self, caplog, socket_chunks: List[bytes], chunk_count: int):
        http_server = HTTPServer()
        fake_connection = FakeSocket([
            b"POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n",
            *socket_chunks,
        ])

        test_limits = ServerLimits(max_chunk_count=2)
        with caplog.at_level(logging.ERROR):
            response = http_server.handle_request(fake_connection, test_limits)

        assert_equal(response.status_code, TooManyChunks.status_code)
        assert_in(TooManyChunks(chunk_count=chunk_count, max_chunk_count=test_limits.max_chunk_count).base_message, caplog.text)


    @pytest.mark.parametrize(
        "socket_chunks, delimiter",
        [
            ([b"3\r\nabcXX0\r\n\r\n"], b"XX"),  # arbitrary bytes instead of CRLF
            ([b"3\r\nabcd\r\n0\r\n\r\n"], b"d\r"),  # client sent more data than the declared size
            ([b"3\r\nabc\n\r0\r\n\r\n"], b"\n\r"),  # CR and LF swapped
            ([b"3\r\nabc\r\r0\r\n\r\n"], b"\r\r"),  # CR without LF
            ([b"3\r\nabc  0\r\n\r\n"], b"  "),  # spaces instead of CRLF
            ([b"3\r\nabc", b"XX0\r\n\r\n"], b"XX"),  # delimiter in second chunk
            ([b"3\r\nabc\r", b"X0\r\n\r\n"], b"\rX"),  # delimiter split between chunks
        ],
    )
    @pytest.mark.asyncio
    async def test_should_fail_to_handle_request_with_invalid_chunk_delimiter(self, caplog, socket_chunks: List[bytes], delimiter: bytes):
        http_server = HTTPServer()
        fake_connection = FakeSocket([
            b"POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n",
            *socket_chunks,
        ])

        with caplog.at_level(logging.ERROR):
            response = http_server.handle_request(fake_connection)

        assert_equal(response.status_code, InvalidChunkDelimiter.status_code)
        assert_in(InvalidChunkDelimiter(delimiter=delimiter).base_message, caplog.text)


class TestServerRouting:
    @pytest.mark.asyncio
    async def test_should_include_router_without_prefix(self):
        http_server = HTTPServer()
        router = HTTPRouter()

        http_server.include_router(router=router)
        assert_in(router, http_server.free_routers)

    @pytest.mark.asyncio
    async def test_should_include_router_with_valid_prefix(self):
        http_server = HTTPServer()
        router = HTTPRouter()
        prefix = "/test_prefix"

        http_server.include_router(prefix=prefix, router=router)

        assert_in(prefix, http_server.prefixed_routers)
        assert_equal(http_server.prefixed_routers[prefix], router)

    @pytest.mark.parametrize(
        "first_prefix, second_prefix",
        [
            (None, None),
            (None, "/second_prefix"),
            ("/first_prefix", None),
            ("/first_prefix", "/second_prefix"),
        ],
    )
    @pytest.mark.asyncio
    async def test_should_fail_to_include_duplicate_router(self, first_prefix: Optional[str], second_prefix: Optional[str]):
        http_server = HTTPServer()
        router = HTTPRouter()

        http_server.include_router(prefix=first_prefix, router=router)

        if first_prefix:
            assert_in(first_prefix, http_server.prefixed_routers)
            assert_equal(http_server.prefixed_routers[first_prefix], router)
        else:
            assert_in(router, http_server.free_routers)

        expected_error_message = f"router already exists"
        with pytest.raises(DuplicateRouter, match=re.escape(expected_error_message)):
            http_server.include_router(prefix=second_prefix, router=router)

    @pytest.mark.asyncio
    async def test_should_fail_to_include_new_router_with_duplicate_prefix(self):
        http_server = HTTPServer()
        router = HTTPRouter()
        prefix = "/test_prefix"

        http_server.include_router(prefix=prefix, router=router)

        assert_in(prefix, http_server.prefixed_routers)
        assert_equal(http_server.prefixed_routers[prefix], router)

        new_router = HTTPRouter()
        expected_error_message = f"a router with prefix {prefix!r} already exists"
        with pytest.raises(DuplicateRouterPrefix, match=re.escape(expected_error_message)):
            http_server.include_router(prefix=prefix, router=new_router)

    @pytest.mark.parametrize(
        "http_method, url",
        [
            (request_method, "/") for request_method in HTTPRequestMethod
        ],
    )
    @pytest.mark.asyncio
    async def test_should_resolve_route_without_prefix(self, http_method: HTTPRequestMethod, url: str):
        http_server = HTTPServer()
        router = HTTPRouter()
        router.routes = {
            url: {
                http_method: lambda x: x,  # associate callable function to method
            }
        }

        http_server.include_router(router=router)
        assert_in(router, http_server.free_routers)

        result = http_server.resolve_route(url=url, method=http_method)
        assert_equal(result("Something"), "Something")

    @pytest.mark.parametrize(
        "http_method, url",
        [
            (request_method, "/") for request_method in HTTPRequestMethod
        ],
    )
    @pytest.mark.asyncio
    async def test_should_resolve_route_with_prefix(self, http_method: HTTPRequestMethod, url: str):
        http_server = HTTPServer()
        router = HTTPRouter()
        router.routes = {
            url: {
                http_method: lambda x: x,  # associate callable function to method
            }
        }

        prefix = "/test_prefix"
        http_server.include_router(prefix=prefix, router=router)

        assert_in(prefix, http_server.prefixed_routers)
        assert_equal(http_server.prefixed_routers[prefix], router)

        result = http_server.resolve_route(url=f"{prefix}{url}", method=http_method)

        assert_equal(result("Something"), "Something")

    @pytest.mark.parametrize(
        "short_prefix, long_prefix",
        [
            ("/long", "/long_prefix"),
            ("/api", "/api/admin"),
            ("/", "/prefix")
        ],
    )
    @pytest.mark.asyncio
    async def test_should_resolve_route_which_matches_longest_prefix(self, short_prefix: str, long_prefix: str):
        http_server = HTTPServer()
        url = "/"
        http_method = HTTPRequestMethod.GET

        short_router = HTTPRouter()
        short_router.routes = {
            url: {
                http_method: lambda : "SHORT",
            }
        }

        long_router = HTTPRouter()
        long_router.routes = {
            url: {
                http_method: lambda : "LONG",
            }
        }

        http_server.include_router(prefix=short_prefix, router=short_router)
        assert_in(short_prefix, http_server.prefixed_routers)
        assert_equal(http_server.prefixed_routers[short_prefix], short_router)

        http_server.include_router(prefix=long_prefix, router=long_router)
        assert_in(long_prefix, http_server.prefixed_routers)
        assert_equal(http_server.prefixed_routers[long_prefix], long_router)

        result = http_server.resolve_route(url=f"{long_prefix}{url}", method=http_method)

        assert_equal(result(), "LONG")

    @pytest.mark.parametrize(
        "prefix, bad_url",
        [
            (None, "/bad_url"),
            ("/test_prefix", "/not_right_prefix/")
        ],
    )
    @pytest.mark.asyncio
    async def test_should_resolve_route_to_none(self, prefix: Optional[str], bad_url: str):
        http_server = HTTPServer()
        router = HTTPRouter()
        router.routes = {
            "/": {
                HTTPRequestMethod.GET: lambda x: x,  # associate callable function to method
            }
        }

        http_server.include_router(prefix=prefix, router=router)

        if prefix:
            assert_in(prefix, http_server.prefixed_routers)
            assert_equal(http_server.prefixed_routers[prefix], router)
        else:
            assert_in(router, http_server.free_routers)

        result = http_server.resolve_route(url=bad_url, method=HTTPRequestMethod.GET)
        assert_is_none(result)

class TestServerResponse:
    @pytest.mark.parametrize(
        "handler, error_name",
        [
            (lambda: {}["missing"], "KeyError"),
            (lambda: {"title": "Dune"}, "AttributeError"),  # endpoint returns a dict
            (lambda: None, "AttributeError"),  # endpoint returns None
            (lambda: open("/nonexistent/books.json"), "FileNotFoundError"),
            (lambda: json.loads("{not json"), "JSONDecodeError"),  # malformed data
        ],
    )
    @pytest.mark.asyncio
    async def test_should_answer_500_when_handler_fails(self, caplog, handler: Callable, error_name: str):
        router = HTTPRouter()
        router.include_route("/", HTTPRequestMethod.GET, handler)

        http_server = HTTPServer()
        http_server.include_router(router=router)

        fake_connection = FakeSocket([b"GET / HTTP/1.1\r\nHost: x\r\n\r\n"])
        with caplog.at_level(logging.ERROR):
            response = http_server.handle_request(fake_connection)

        assert_equal(response.status_code, InternalServerError.status_code)
        assert_in(InternalServerError().base_message, response.body)
        assert_in(error_name, caplog.text)
        assert_not_in(error_name, response.body)
