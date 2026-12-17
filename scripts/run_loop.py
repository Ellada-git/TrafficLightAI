from __future__ import annotations

import argparse
import asyncio
import logging
import signal
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from src.server.modeling.sumo_runtime import SumoRuntime, SumoSettings  # noqa: E402
from src.server.operational.control_listener import ControlListener  # noqa: E402
from src.server.operational.worker import OperationalWorker, WorkerConfig  # noqa: E402
from src.shared.db import dispose_async_engine  # noqa: E402

DEFAULT_CONFIG = PROJECT_ROOT / "data" / "sumo" / "demo.sumocfg"

logger = logging.getLogger("run_loop")

def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Оперативный контур TrafficLightAI")
    parser.add_argument(
        "--config", type=Path, default=DEFAULT_CONFIG, help="файл .sumocfg"
    )
    parser.add_argument("--gui", action="store_true", help="показать окно sumo-gui")
    parser.add_argument("--seed", type=int, help="зерно случайных чисел SUMO")
    parser.add_argument(
        "--log-level", default="INFO", choices=("DEBUG", "INFO", "WARNING", "ERROR")
    )
    return parser.parse_args()

def install_stop_handlers(stop: asyncio.Event) -> None:
    loop = asyncio.get_running_loop()

    def handle(signum: int, _frame: object) -> None:
        logger.info("Получен сигнал остановки")
        signal.signal(signum, signal.SIG_DFL)
        loop.call_soon_threadsafe(stop.set)

    # loop.add_signal_handler на Windows не поддерживается
    for name in ("SIGINT", "SIGTERM", "SIGBREAK"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), handle)

async def serve(args: argparse.Namespace) -> None:
    stop = asyncio.Event()
    install_stop_handlers(stop)

    runtime = SumoRuntime(SumoSettings(args.config, gui=args.gui, seed=args.seed))
    queue: asyncio.Queue = asyncio.Queue()
    listener = ControlListener(queue)
    worker = OperationalWorker(runtime, queue, config=WorkerConfig())

    listener.start()
    try:
        await worker.run(stop)
    finally:
        await listener.stop()
        await dispose_async_engine()
        logger.info("Оперативный контур остановлен")

def main() -> int:
    args = parse_args()
    logging.basicConfig(
        level=args.log_level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    if not args.config.is_file():
        logger.error("Нет файла %s", args.config)
        return 1
    if args.config.resolve() == DEFAULT_CONFIG and not DEFAULT_CONFIG.with_name(
        "demo.net.xml"
    ).is_file():
        logger.error("Сеть не собрана: запустите scripts/build_sumo_network.py")
        return 1

    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    try:
        asyncio.run(serve(args))
    except KeyboardInterrupt:
        return 130
    except Exception:  # noqa: BLE001
        logger.exception("Контур остановлен из-за ошибки (проверьте БД и .env)")
        return 1
    return 0

if __name__ == "__main__":
    raise SystemExit(main())