#!/usr/bin/env python3
"""Takes TLS connections on this computer and passes what they say on to a
server without TLS (mac_profile.py: the API of the test's server as https).

    tls_front.py <port> <port of the server> <certificate> <key> [http]

With http it is a reverse proxy for HTTP (mac_join.py: the console as https):
the server learns the caller's address and that the request came over https,
and every request is a line on the output, without its query.
"""

import asyncio
import ssl
import sys


async def pump(reader, writer):
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
    except (OSError, ssl.SSLError):
        pass
    finally:
        writer.close()


def forwarded(head, caller):
    """The head of a request as a reverse proxy sends it on. One request per
    connection, so that no later one goes past this."""
    lines = head.decode("latin-1").split("\r\n")
    print(lines[0].split("?")[0], flush=True)
    names = [line.split(":")[0].lower() for line in lines]
    dropped = {"x-forwarded-for", "x-forwarded-proto"} | (set() if "upgrade" in names else {"connection"})
    kept = [line for line, name in zip(lines, names) if name not in dropped]
    more = [f"X-Forwarded-For: {caller}", "X-Forwarded-Proto: https"] + ([] if "upgrade" in names else ["Connection: close"])
    return "\r\n".join([kept[0], *more, *kept[1:]]).encode("latin-1")


async def main(port, server, certificate, key, http=False):
    async def client(reader, writer):
        try:
            head = await reader.readuntil(b"\r\n\r\n") if http else b""
            to = await asyncio.open_connection("127.0.0.1", server)
        except (OSError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
            return writer.close()
        if http:
            to[1].write(forwarded(head, writer.get_extra_info("peername")[0]))
        await asyncio.gather(pump(reader, to[1]), pump(to[0], writer))

    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(certificate, key)
    front = await asyncio.start_server(client, "127.0.0.1", port, ssl=context)
    async with front:
        await front.serve_forever()


asyncio.run(main(int(sys.argv[1]), int(sys.argv[2]), sys.argv[3], sys.argv[4], "http" in sys.argv[5:]))
