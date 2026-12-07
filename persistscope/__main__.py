import argparse
from pathlib import Path

from .server import open_server


def main():
    parser = argparse.ArgumentParser(description='启动稳界本机服务')
    parser.add_argument('--port', type=int, default=8764)
    parser.add_argument('--db', type=Path, default=Path('.persistscope/catalog.sqlite3'))
    args = parser.parse_args()
    with open_server(args.port, args.db) as server:
        print(f'稳界已监听 http://127.0.0.1:{server.server_port}', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()
