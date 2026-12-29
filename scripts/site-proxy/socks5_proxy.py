#!/usr/bin/env python3
"""Minimal, zero-dependency SOCKS5 proxy bound strictly to localhost.

Intended to run on a trusted residential/office machine (e.g. a Mac mini)
and be forwarded to an Aquarium server over an SSH reverse tunnel so Sites
browser crawls exit from a residential IP without opening any inbound port.
"""

from __future__ import annotations

import argparse
import asyncio
import ipaddress
import socket
import struct
import sys
from typing import Tuple

SOCKS_VERSION = 5
AUTH_NONE = 0x00
CMD_CONNECT = 0x01
ATYP_IPV4 = 0x01
ATYP_DOMAIN = 0x03
ATYP_IPV6 = 0x04

REP_SUCCEEDED = 0x00
REP_GENERAL_FAILURE = 0x01
REP_NOT_ALLOWED = 0x02
REP_CMD_NOT_SUPPORTED = 0x07
REP_ATYP_NOT_SUPPORTED = 0x08


def _is_private_or_loopback(host: str) -> bool:
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return host.lower() in ("localhost", "localhost.localdomain")
    return (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
    )


async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while True:
            data = await reader.read(65536)
            if not data:
                break
            writer.write(data)
            await writer.drain()
    except (ConnectionError, OSError, asyncio.CancelledError):
        pass
    finally:
        try:
            writer.close()
        except Exception:
            pass


async def _reply(writer: asyncio.StreamWriter, code: int) -> None:
    writer.write(struct.pack("!BBBB4sH", SOCKS_VERSION, code, 0x00, ATYP_IPV4, b"\x00\x00\x00\x00", 0))
    await writer.drain()


async def _read_target(reader: asyncio.StreamReader, atyp: int) -> Tuple[str, int]:
    if atyp == ATYP_IPV4:
        raw = await reader.readexactly(4)
        host = socket.inet_ntop(socket.AF_INET, raw)
    elif atyp == ATYP_DOMAIN:
        length = (await reader.readexactly(1))[0]
        host = (await reader.readexactly(length)).decode("utf-8", errors="strict")
    elif atyp == ATYP_IPV6:
        raw = await reader.readexactly(16)
        host = socket.inet_ntop(socket.AF_INET6, raw)
    else:
        raise ValueError(f"unsupported atyp {atyp}")
    port = struct.unpack("!H", await reader.readexactly(2))[0]
    return host, port


async def _handle_client(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    *,
    allow_private: bool,
) -> None:
    remote_writer = None
    try:
        ver, nmethods = await reader.readexactly(2)
        if ver != SOCKS_VERSION:
            return
        methods = await reader.readexactly(nmethods)
        if AUTH_NONE not in methods:
            writer.write(bytes([SOCKS_VERSION, 0xFF]))
            await writer.drain()
            return
        writer.write(bytes([SOCKS_VERSION, AUTH_NONE]))
        await writer.drain()

        ver, cmd, _rsv, atyp = await reader.readexactly(4)
        if ver != SOCKS_VERSION:
            return
        if cmd != CMD_CONNECT:
            await _reply(writer, REP_CMD_NOT_SUPPORTED)
            return
        try:
            host, port = await _read_target(reader, atyp)
        except ValueError:
            await _reply(writer, REP_ATYP_NOT_SUPPORTED)
            return

        if not allow_private:
            if _is_private_or_loopback(host):
                await _reply(writer, REP_NOT_ALLOWED)
                return
            loop = asyncio.get_running_loop()
            try:
                infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
            except OSError:
                await _reply(writer, REP_GENERAL_FAILURE)
                return
            if not infos or any(_is_private_or_loopback(info[4][0]) for info in infos):
                await _reply(writer, REP_NOT_ALLOWED)
                return

        try:
            remote_reader, remote_writer = await asyncio.wait_for(
                asyncio.open_connection(host, port), timeout=20.0
            )
        except Exception:
            await _reply(writer, REP_GENERAL_FAILURE)
            return

        await _reply(writer, REP_SUCCEEDED)
        t1 = asyncio.create_task(_pipe(reader, remote_writer))
        t2 = asyncio.create_task(_pipe(remote_reader, writer))
        await asyncio.gather(t1, t2, return_exceptions=True)
    except (asyncio.IncompleteReadError, ConnectionError, OSError):
        pass
    finally:
        for w in (remote_writer, writer):
            if w is not None:
                try:
                    w.close()
                except Exception:
                    pass


async def _serve(host: str, port: int, allow_private: bool) -> None:
    server = await asyncio.start_server(
        lambda r, w: _handle_client(r, w, allow_private=allow_private),
        host=host,
        port=port,
    )
    print(f"socks5_proxy listening on {host}:{port}", flush=True)
    async with server:
        await server.serve_forever()


def main() -> int:
    parser = argparse.ArgumentParser(description="Local-only SOCKS5 proxy for Aquarium Sites")
    parser.add_argument("--host", default="127.0.0.1", help="Bind address (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=10801, help="Bind port (default: 10801)")
    parser.add_argument(
        "--allow-private",
        action="store_true",
        help="Allow connections to private/loopback targets (off by default)",
    )
    args = parser.parse_args()
    if args.host not in ("127.0.0.1", "::1", "localhost"):
        print("refusing to bind SOCKS5 proxy to a non-loopback address", file=sys.stderr)
        return 2
    try:
        asyncio.run(_serve(args.host, args.port, args.allow_private))
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
