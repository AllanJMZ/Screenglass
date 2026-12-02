from __future__ import annotations

import argparse
from pathlib import Path
import sys

from screenglass.config import ReceiverConfig
from screenglass.protocol import PacketType
from screenglass.settings import load_settings
from screenglass.transport import AdbHelper, BluetoothServerTransport, TcpServerTransport
from screenglass.ui import ScreenViewerApp


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="screenglass",
        description="Receptor local en PC para Screenglass (Android -> Windows).",
    )
    parser.add_argument("--host", default=None, help="Dirección IP de escucha (por defecto según configuración guardada)")
    parser.add_argument("--port", type=int, default=None, help="Puerto TCP (por defecto según configuración guardada)")
    parser.add_argument(
        "--mode",
        choices=("tcp", "usb", "bluetooth"),
        default=None,
        help="Modo de conexión: tcp (Wi-Fi/LAN), usb (adb reverse) o bluetooth",
    )
    parser.add_argument(
        "--recordings-dir",
        type=Path,
        default=None,
        help="Carpeta donde se guardarán las grabaciones de video",
    )
    parser.add_argument(
        "--format",
        dest="recording_format",
        choices=("mp4", "mkv"),
        default=None,
        help="Contenedor para grabación sin recodificación: mp4 (fragmentado) o mkv",
    )
    parser.add_argument(
        "--headless",
        action="store_true",
        help="Ejecuta el receptor solo en consola (sin interfaz PySide6) para depuración",
    )
    return parser


def _run_headless(config: ReceiverConfig) -> int:
    adb: AdbHelper | None = None
    if config.mode == "bluetooth":
        transport = BluetoothServerTransport()
    else:
        if config.mode == "usb":
            adb = AdbHelper(config.adb_executable)
            adb.setup_reverse(config.port)
        transport = TcpServerTransport(host=config.host, port=config.port)

    print(f"[Screenglass] Esperando conexión ({config.mode}) en {config.host}:{config.port}...")
    frame_count = 0
    try:
        transport.start()
        for packet in transport.iter_packets():
            if packet.packet_type == PacketType.HELLO:
                print(f"[Screenglass] Cliente conectado: {packet.decode_json()}")
            elif packet.packet_type in (PacketType.VIDEO_FRAME, PacketType.VIDEO_KEYFRAME):
                frame_count += 1
                if frame_count % 60 == 0:
                    print(f"[Screenglass] Fotogramas recibidos: {frame_count}")
            elif packet.packet_type == PacketType.STOP:
                print(f"[Screenglass] Transmisión finalizada ({frame_count} fotogramas recibidos).")
                break
    except KeyboardInterrupt:
        print("\n[Screenglass] Receptor detenido por el usuario.")
    finally:
        transport.close()
        if adb is not None:
            adb.remove_reverse(config.port)

    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    config = load_settings()

    if args.host is not None:
        config.host = args.host
    if args.port is not None:
        config.port = args.port
    if args.mode is not None:
        config.mode = args.mode
    if args.recordings_dir is not None:
        config.recordings_dir = args.recordings_dir
    if args.recording_format is not None:
        config.recording_format = args.recording_format
    config.headless = bool(args.headless)

    if config.headless:
        return _run_headless(config)

    return ScreenViewerApp(config).run()


if __name__ == "__main__":
    sys.exit(main())
