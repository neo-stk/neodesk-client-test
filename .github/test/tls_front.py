#!/usr/bin/env python3
"""Takes TLS connections on this computer and passes what they say on to a
server without TLS (mac_profile.py: the API of the test's server as https).

    tls_front.py <port> <port of the server> <certificate> <key>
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


async def main(port, server, certificate, key):
    async def client(reader, writer):
        try:
            to = await asyncio.open_connection("127.0.0.1", server)
        except OSError:
            return writer.close()
        await asyncio.gather(pump(reader, to[1]), pump(to[0], writer))

    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(certificate, key)
    front = await asyncio.start_server(client, "127.0.0.1", port, ssl=context)
    async with front:
        await front.serve_forever()


asyncio.run(main(int(sys.argv[1]), int(sys.argv[2]), sys.argv[3], sys.argv[4]))
