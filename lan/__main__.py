import argparse

from .server import Server


def main():
    parser = argparse.ArgumentParser(description="LAN 本地面板，仅监听 127.0.0.1")
    parser.add_argument("--demo", action="store_true", help="使用四种演示场景")
    parser.add_argument("--port", type=int, default=8765, help="端口，0 由系统分配（默认 8765）")
    parser.add_argument("--data-dir", default=None, help="SQLite 数据目录（默认读取 LAN_DATA_DIR）")
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error("端口须在 0 到 65535 之间")
    try:
        with Server(args.port, demo=args.demo, data_dir=args.data_dir) as server:
            if args.demo:
                mode = "演示数据（只读）"
            elif server.config.write_enabled:
                mode = f"普通模式（SQLite 已启用，受 LAN_ADMIN_TOKEN 保护） · 数据目录 {server.config.data_dir}"
            elif server.config.data_dir is not None:
                mode = f"普通模式（未配置 LAN_ADMIN_TOKEN：返回空清单并禁用真实库读写，原数据保留）"
            else:
                mode = "本机空清单 · 尚未接入真实数据"
            print(f"{mode} · http://127.0.0.1:{server.server_port}/", flush=True)
            server.serve_forever()
    except KeyboardInterrupt:
        return
    except (OSError, ValueError, RuntimeError) as error:
        parser.exit(1, f"HTTP 服务错误：{error}\n")


if __name__ == "__main__":
    main()
