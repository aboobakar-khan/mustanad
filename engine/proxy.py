import asyncio, os

LISTEN = ('127.0.0.1', 8080)
PORTFILE = '/tmp/rag_active_port'
DEFAULT_PORT = 8081


def target_port():
    try:
        return int(open(PORTFILE).read().strip())
    except Exception:
        return DEFAULT_PORT


async def pipe(reader, writer):
    try:
        while True:
            data = await reader.read(65536)
            if not data:
                break
            writer.write(data)
            await writer.drain()
    except Exception:
        pass
    finally:
        try:
            writer.close()
        except Exception:
            pass


async def handle(cr, cw):
    try:
        sr, sw = await asyncio.open_connection('127.0.0.1', target_port())
    except Exception:
        try:
            cw.close()
        except Exception:
            pass
        return
    await asyncio.gather(pipe(cr, sw), pipe(sr, cw))


async def main():
    server = await asyncio.start_server(handle, *LISTEN, backlog=128)
    async with server:
        await server.serve_forever()


asyncio.run(main())
