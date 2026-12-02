"""Servidor SMTP de mentira para os testes: aceita a mensagem e guarda na memória."""

import socketserver
import threading


class _Handler(socketserver.StreamRequestHandler):
    def handle(self):
        box = self.server.box
        self.wfile.write(b"220 teste\r\n")
        while line := self.rfile.readline():
            cmd = line.decode().strip().upper()
            if cmd.startswith(("EHLO", "HELO")):
                self.wfile.write(b"250-teste\r\n250-AUTH PLAIN LOGIN\r\n250 OK\r\n")
            elif cmd.startswith("AUTH"):
                ok = self.server.password is None or self.server.password in _decode_plain(line)
                self.wfile.write(b"235 OK\r\n" if ok else b"535 negado\r\n")
            elif cmd.startswith(("MAIL", "RCPT", "RSET", "NOOP")):
                self.wfile.write(b"250 OK\r\n")
            elif cmd == "DATA":
                self.wfile.write(b"354 manda\r\n")
                data = []
                while (chunk := self.rfile.readline()) not in (b".\r\n", b""):
                    data.append(chunk)
                box.append(b"".join(data))
                self.wfile.write(b"250 OK\r\n")
            elif cmd == "QUIT":
                self.wfile.write(b"221 tchau\r\n")
                return
            else:
                self.wfile.write(b"502 ?\r\n")


def _decode_plain(line: bytes) -> str:
    import base64
    try:
        return base64.b64decode(line.split()[-1]).decode(errors="ignore")
    except Exception:
        return ""


class FakeSMTP:
    def __init__(self, password=None):
        self.server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), _Handler)
        self.server.daemon_threads = True
        self.server.box = []
        self.server.password = password
        self.port = self.server.server_address[1]
        self.messages = self.server.box
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
