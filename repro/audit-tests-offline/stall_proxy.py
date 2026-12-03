"""Forward proxy: CONNECT to STALL_HOST is accepted but never answered; everything else is
tunnelled through the upstream proxy ($UPSTREAM, e.g. the session proxy)."""
import asyncio, os, sys, urllib.parse
STALL = os.environ.get("STALL_HOST", "packagist.org")
up = urllib.parse.urlparse(os.environ["UPSTREAM"])

async def pipe(r, w):
    try:
        while (d := await r.read(65536)):
            w.write(d); await w.drain()
    except Exception: pass
    finally: w.close()

async def handle(r, w):
    head = await r.readuntil(b"\r\n\r\n")
    target = head.split(b" ")[1].decode()
    host = target.split(":")[0]
    if host == STALL:
        print("stalling", target, flush=True); await asyncio.sleep(3600); return
    ur, uw = await asyncio.open_connection(up.hostname, up.port)
    uw.write(head); await uw.drain()
    await asyncio.gather(pipe(r, uw), pipe(ur, w))

async def main():
    s = await asyncio.start_server(handle, "127.0.0.1", int(sys.argv[1]))
    async with s: await s.serve_forever()
asyncio.run(main())
