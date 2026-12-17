import logging
import os
from abc import ABC, abstractmethod
from socket import AF_INET, SO_REUSEADDR, SOCK_STREAM, SOL_SOCKET, socket

logger = logging.getLogger(__name__)


class TCPServer(ABC):
    def __init__(self):
        # AF_INET is the Internet address family for IPv4.
        # SOCK_STREAM is the socket type for TCP, the protocol that will be used to transport messages in the network.
        self.server_socket = socket(family=AF_INET, type=SOCK_STREAM)

        # SOL_SOCKET -> there are socket-level options, IP-level options, TCP-level options, SOL_SOCKET makes option affect the socket object itself as a whole.
        # REUSEADDR -> socket-level option which allows the server to bind to the same ip and port while a previous connection on it is still in the TIME_WAIT state.
        self.server_socket.setsockopt(SOL_SOCKET, SO_REUSEADDR, 1)

        self.host = os.getenv("HOST", "0.0.0.0")
        self.port = int(os.getenv("BACKEND_PORT", "8000"))

    def run_server(self) -> None:
        # associate the socket with the server address
        self.server_socket.bind((self.host, self.port))

        # puts the socket into server mode, accepting a backlog of up to "n" connections
        self.server_socket.listen(0)

        logger.info(f"Server started on {self.host}:{self.port}")
        try:
            while True:
                # waits for an incoming connection
                # client_connection is a new socket object usable to send and receive data on the connection,
                # address is the address bound to the socket on the other end of the connection.
                client_connection, client_address = self.server_socket.accept()
                logger.info(f"Client {client_address} connected")

                try:
                    self.handle_request(client_connection)
                except OSError:
                    # socket errors (subclasses of OSError: ConnectionResetError, BrokenPipeError) mean this client's connection broke, e.g. it disconnected before the response was sent.
                    # only this client is affected: log it, close its socket in `finally`, and accept the next one.
                    logger.exception(f"Connection error with client {client_address}")
                finally:
                    logger.info(f"Closing client {client_address} connection")
                    client_connection.close()
        finally:
            self.server_socket.close()

    @abstractmethod
    def handle_request(self, client_connection: socket):
        pass
