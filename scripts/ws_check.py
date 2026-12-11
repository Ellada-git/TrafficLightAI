import argparse
import asyncio
import getpass
import json
import os
import urllib.request

from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

def get_token(http_base: str, login: str, password: str) -> str:
    request = urllib.request.Request(
        f"{http_base}/api/v1/auth/login",
        data=json.dumps({"login": login, "password": password}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request) as response:
        return json.load(response)["access_token"]

async def send_and_print(ws, payload: dict) -> None:
    print(f"-> {json.dumps(payload, ensure_ascii=False)}")
    await ws.send(json.dumps(payload))
    print(f"<- {await ws.recv()}")

async def run(args: argparse.Namespace) -> None:
    password = os.environ.get("TLAI_CHECK_PASSWORD") or getpass.getpass(
        "Пароль: "
    )
    token = get_token(args.http, args.login, password)
    ws_url = args.http.replace("http", "ws", 1) + "/api/v1/ws"

    print("Подключение с корректным токеном")
    async with connect(f"{ws_url}?token={token}") as ws:
        print(f"<- {await ws.recv()}")  # начальное сообщение subscribed
        await send_and_print(ws, {"type": "ping"})
        await send_and_print(
            ws, {"type": "subscribe", "traffic_object_ids": args.subscribe}
        )
        await send_and_print(ws, {"type": "unknown"})
        if args.listen > 0:
            print(f"Ожидание событий {args.listen} с (Ctrl+C - выход)")
            try:
                while True:
                    message = await asyncio.wait_for(
                        ws.recv(), timeout=args.listen
                    )
                    print(f"<- {message}")
            except TimeoutError:
                pass

    print("Подключение с неверным токеном")
    async with connect(f"{ws_url}?token=invalid") as ws:
        print(f"<- {await ws.recv()}")
        try:
            await ws.recv()
        except ConnectionClosed as exc:
            code = exc.rcvd.code if exc.rcvd else None
            print(f"соединение закрыто сервером, код {code}")

def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--http", default="http://127.0.0.1:8000")
    parser.add_argument("--login", required=True)
    parser.add_argument(
        "--subscribe",
        type=int,
        nargs="*",
        default=None,
        help="идентификаторы объектов (без параметра - все доступные)",
    )
    parser.add_argument("--listen", type=float, default=0)
    asyncio.run(run(parser.parse_args()))

if __name__ == "__main__":
    main()