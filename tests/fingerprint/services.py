"""Stand-in services of a server BMC for the fingerprinting test (invented values only):
443/tcp  TLS (start.sh's certificate), GET / -> a BMC login page, GET /redfish/v1 -> a Redfish service root
80/tcp   GET / -> a redirect to https (with a Server header)
9100/tcp accepts and closes
623/udp  answers an RMCP presence ping with a pong that says IPMI
"""
import asyncio
import json
import ssl

ROOT = {"@odata.id": "/redfish/v1/", "RedfishVersion": "1.6.0", "Vendor": "HPE", "Product": "Example Server 10",
        "Oem": {"Hpe": {"Manager": [{"ManagerType": "iLO 5"}]}}}
PAGES = {
    (443, "/"): (200, {"Server": "HPE-iLO-Server/1.30", "Content-Type": "text/html"}, b"<html><head><title>iLO 5 - bmc-srv-01</title></head></html>"),
    (443, "/redfish/v1"): (200, {"Content-Type": "application/json"}, json.dumps(ROOT).encode()),
    (80, "/"): (301, {"Server": "HPE-iLO-Server/1.30", "Location": "https://bmc-srv-01.example.com/"}, b""),
}
PONG = bytes([0x06, 0x00, 0xFF, 0x06, 0x00, 0x00, 0x11, 0xBE, 0x40, 0x4F, 0x00, 0x10]) + bytes(12) + bytes([0x81]) + bytes(7)


def web(port):
    async def answer(reader, writer):
        try:
            request = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 5)
            path = request.split(b" ")[1].decode()
            status, headers, body = PAGES.get((port, path), (404, {}, b"not found"))
            head = f"HTTP/1.1 {status} X\r\nContent-Length: {len(body)}\r\nConnection: close\r\n"
            head += "".join(f"{k}: {v}\r\n" for k, v in headers.items())
            writer.write(head.encode() + b"\r\n" + body)
            await writer.drain()
        except (asyncio.TimeoutError, asyncio.IncompleteReadError, ConnectionError, IndexError):
            pass
        finally:
            writer.close()
    return answer


async def close(reader, writer):
    writer.close()


class Rmcp(asyncio.DatagramProtocol):
    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, data, addr):
        if len(data) >= 9 and data[0] == 0x06 and data[8] == 0x80:
            self.transport.sendto(PONG, addr)


async def main():
    context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    context.load_cert_chain("/cert.pem", "/key.pem")
    servers = [await asyncio.start_server(web(443), "0.0.0.0", 443, ssl=context),
               await asyncio.start_server(web(80), "0.0.0.0", 80),
               await asyncio.start_server(close, "0.0.0.0", 9100)]
    await asyncio.get_running_loop().create_datagram_endpoint(Rmcp, local_addr=("0.0.0.0", 623))
    await asyncio.gather(*(server.serve_forever() for server in servers))

asyncio.run(main())
